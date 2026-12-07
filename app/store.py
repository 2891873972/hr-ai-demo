import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from pydantic import TypeAdapter, model_validator

from .contracts import (
    ID,
    Application,
    Contract,
    Field,
    FieldKey,
    History,
    RequestInfo,
    Role,
    ScreeningAction,
    Stage,
    Text,
    Version,
)


PROFILE_KEYS = {FieldKey.NAME, FieldKey.SCHOOL, FieldKey.DEGREE, FieldKey.MAJOR}
SCREENING_TRANSITIONS = {
    "invite": (Stage.ASSESSMENT, "等待测评结果", "assessment"),
    "request_info": (Stage.SUPPLEMENT, "等待候选人补充资料", "supplement"),
    "close": (Stage.CLOSED, None, None),
}
FIELDS = TypeAdapter(list[Field])
SCREENING_ACTION = TypeAdapter(ScreeningAction)
IDENTIFIER = TypeAdapter(ID)
SHORT_TEXT = TypeAdapter(Text)


class NotFound(LookupError):
    pass


class Forbidden(PermissionError):
    pass


class Conflict(Exception):
    def __init__(self, message, latest_version=None):
        super().__init__(message)
        self.latest_version = latest_version


class Confirmation(Contract):
    job_id: ID
    fields: list[Field]
    application_id: ID | None = None
    version: Version | None = None

    @model_validator(mode="after")
    def check_confirmation(self):
        if (self.application_id is None) != (self.version is None):
            raise ValueError("A supplement requires both an application ID and its version")
        if len({field.key for field in self.fields}) != len(self.fields):
            raise ValueError("Confirmed fields must be unique")
        if any(field.state not in ("confirmed", "withheld") for field in self.fields):
            raise ValueError("Resolve pending fields before confirming")
        return self


def utc_now():
    return datetime.now(UTC).isoformat()


def field_map(payload):
    return {field.key: field for field in FIELDS.validate_json(payload)}


def encode_fields(fields):
    return FIELDS.dump_json([fields[key] for key in sorted(fields)]).decode("utf-8")


def application_from_row(row):
    return Application(
        id=row["id"],
        job_id=row["job_id"],
        owner_id=row["owner_id"],
        stage=row["stage"],
        version=row["version"],
        next_action=row["next_action"],
        updated_at=row["updated_at"],
        offer=json.loads(row["offer_json"]) if row["offer_json"] else None,
    )


class Store:
    def __init__(self, db_path, *, ledger_mode="simulation"):
        if ledger_mode not in ("simulation", "live"):
            raise ValueError("Invalid ledger mode")
        if str(db_path) == ":memory:":
            raise ValueError("Use a SQLite file so that requests share a database")
        self.db_path = Path(db_path).resolve()
        self.ledger_mode = ledger_mode
        schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        with closing(self._connect()) as conn:
            conn.executescript("BEGIN IMMEDIATE;\n" + schema + "\nCOMMIT;")

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def transaction(self):
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
                conn.commit()
            except BaseException:
                conn.rollback()
                raise

    def create_job(self, job_id, title, owner_id, *, hr_ids=()):
        """Provision a demo job and its initial HR grants."""
        job_id = IDENTIFIER.validate_python(job_id)
        title = SHORT_TEXT.validate_python(title)
        owner_id = IDENTIFIER.validate_python(owner_id)
        authorized = {IDENTIFIER.validate_python(user_id) for user_id in hr_ids} | {owner_id}
        with self.transaction() as conn:
            conn.execute(
                "INSERT INTO jobs (id, title, owner_id) VALUES (?, ?, ?)",
                (job_id, title, owner_id),
            )
            conn.executemany(
                "INSERT INTO job_hr_access (job_id, user_id) VALUES (?, ?)",
                [(job_id, user_id) for user_id in sorted(authorized)],
            )

    def _run_write(self, conn, actor_id, request_id, payload, operation):
        request_id = str(UUID(str(request_id)))
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
        receipt = conn.execute(
            """SELECT request_sha256, response_json FROM write_receipts
               WHERE actor_id = ? AND request_id = ?""",
            (actor_id, request_id),
        ).fetchone()
        if receipt:
            original = Application.model_validate_json(receipt["response_json"])
            if receipt["request_sha256"] != digest:
                latest = self._get_row(conn, original.id)["version"]
                raise Conflict("The request ID is already bound to another write", latest)
            return original

        response = operation()
        conn.execute(
            """INSERT INTO write_receipts
               (actor_id, request_id, request_sha256, response_json) VALUES (?, ?, ?, ?)""",
            (actor_id, request_id, digest, response.model_dump_json()),
        )
        return response

    @staticmethod
    def _get_row(conn, application_id):
        row = conn.execute("SELECT * FROM applications WHERE id = ?", (application_id,)).fetchone()
        if row is None:
            raise NotFound("Application does not exist")
        return row

    @staticmethod
    def _get_snapshot(conn, application_id, version):
        row = conn.execute(
            """SELECT fields_json FROM application_snapshots
               WHERE application_id = ? AND version <= ? ORDER BY version DESC LIMIT 1""",
            (application_id, version),
        ).fetchone()
        if row is None:
            raise NotFound("No snapshot at this application version")
        return field_map(row["fields_json"])

    @staticmethod
    def _expect_stage(row, version, stage):
        if row["version"] != version or row["stage"] != stage:
            raise Conflict("Application version or stage has changed", row["version"])

    def confirm_application(self, candidate_id, request_id, confirmation):
        """Confirm candidate-reviewed fields for an initial or supplemental application."""
        candidate_id = IDENTIFIER.validate_python(candidate_id)
        command = Confirmation.model_validate(confirmation)
        payload = {"operation": "confirm", "data": command.model_dump(mode="json")}

        def confirm():
            job = conn.execute("SELECT * FROM jobs WHERE id = ?", (command.job_id,)).fetchone()
            if job is None:
                raise NotFound("Job does not exist")

            application_id = command.application_id
            old_stage = None
            version = 0
            intent_fields = {}
            owner_id = job["owner_id"]

            if application_id is None:
                existing = conn.execute(
                    "SELECT version FROM applications WHERE candidate_id = ? AND job_id = ?",
                    (candidate_id, command.job_id),
                ).fetchone()
                if existing:
                    raise Conflict("An application already exists for this job", existing["version"])
                application_id = uuid4().hex
            else:
                old = self._get_row(conn, application_id)
                if old["candidate_id"] != candidate_id:
                    raise Forbidden("The application belongs to another candidate")
                if old["job_id"] != command.job_id:
                    raise Conflict("A supplement must keep the original job", old["version"])
                self._expect_stage(old, command.version, Stage.SUPPLEMENT)
                old_stage = Stage.SUPPLEMENT
                version = old["version"] + 1
                owner_id = old["owner_id"]
                prior_fields = self._get_snapshot(conn, application_id, old["version"])
                intent_fields = {
                    key: field for key, field in prior_fields.items() if key not in PROFILE_KEYS
                }

            existing_profile = conn.execute(
                "SELECT fields_json FROM candidate_profiles WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
            profile = field_map(existing_profile["fields_json"]) if existing_profile else {}
            for field in command.fields:
                target = profile if field.key in PROFILE_KEYS else intent_fields
                target[field.key] = field
            if FieldKey.NAME not in profile or profile[FieldKey.NAME].state != "confirmed":
                raise ValueError("A confirmed candidate name is required")

            at = utc_now()
            conn.execute(
                """INSERT INTO candidate_profiles (candidate_id, fields_json, updated_at)
                   VALUES (?, ?, ?) ON CONFLICT (candidate_id) DO UPDATE
                   SET fields_json = excluded.fields_json, updated_at = excluded.updated_at""",
                (candidate_id, encode_fields(profile), at),
            )
            if old_stage is None:
                conn.execute(
                    """INSERT INTO applications
                       (id, candidate_id, job_id, owner_id, stage, version, next_action, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        application_id, candidate_id, command.job_id, owner_id,
                        Stage.SCREENING, version, "HR 初筛", at,
                    ),
                )
            else:
                self._update_stage(conn, application_id, Stage.SCREENING, version, "HR 初筛", at)
            conn.execute(
                """INSERT INTO application_snapshots
                   (application_id, version, fields_json, created_at) VALUES (?, ?, ?, ?)""",
                (application_id, version, encode_fields(profile | intent_fields), at),
            )
            self._record_change(
                conn, application_id, version, at, candidate_id, Role.CANDIDATE, "confirm",
                old_stage, Stage.SCREENING, todo=("screening", owner_id),
            )
            return application_from_row(self._get_row(conn, application_id))

        with self.transaction() as conn:
            return self._run_write(conn, candidate_id, request_id, payload, confirm)

    def apply_screening_action(self, actor_id, request_id, application_id, action):
        actor_id = IDENTIFIER.validate_python(actor_id)
        application_id = IDENTIFIER.validate_python(application_id)
        command = SCREENING_ACTION.validate_python(action)
        payload = {
            "operation": "screening",
            "application_id": application_id,
            "data": command.model_dump(mode="json"),
        }

        def change():
            self._expect_stage(row, command.version, Stage.SCREENING)

            stage, next_action, todo_kind = SCREENING_TRANSITIONS[command.action]
            todo_owner = row["candidate_id"] if isinstance(command, RequestInfo) else row["owner_id"]
            keys = command.keys if isinstance(command, RequestInfo) else []
            version = row["version"] + 1
            at = utc_now()
            self._update_stage(conn, application_id, stage, version, next_action, at)
            self._record_change(
                conn, application_id, version, at, actor_id, Role.HR, command.action,
                Stage.SCREENING, stage, note=getattr(command, "note", None), keys=keys,
                todo=(todo_kind, todo_owner) if todo_kind else None,
            )
            return application_from_row(self._get_row(conn, application_id))

        with self.transaction() as conn:
            row = self._get_row(conn, application_id)
            grant = conn.execute(
                "SELECT 1 FROM job_hr_access WHERE job_id = ? AND user_id = ?",
                (row["job_id"], actor_id),
            ).fetchone()
            if grant is None:
                raise Forbidden("The user has no HR access to this job")
            return self._run_write(conn, actor_id, request_id, payload, change)

    @staticmethod
    def _update_stage(conn, application_id, stage, version, next_action, at):
        conn.execute(
            """UPDATE applications SET stage = ?, version = ?, next_action = ?, updated_at = ?
               WHERE id = ?""",
            (stage, version, next_action, at, application_id),
        )

    def _record_change(
        self, conn, application_id, version, at, actor_id, role, action, from_stage, stage,
        *, note=None, keys=(), todo=None,
    ):
        conn.execute(
            """INSERT INTO application_history
               (application_id, version, at, actor_id, role, action, from_stage, to_stage,
                note, requested_keys_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (application_id, version, at, actor_id, role, action, from_stage, stage,
             note, json.dumps(keys)),
        )
        conn.execute("DELETE FROM todos WHERE application_id = ?", (application_id,))
        if todo is not None:
            kind, owner_id = todo
            conn.execute(
                "INSERT INTO todos (application_id, kind, owner_id) VALUES (?, ?, ?)",
                (application_id, kind, owner_id),
            )
        conn.execute("UPDATE dashboard_state SET revision = revision + 1 WHERE id = 1")
        conn.execute(
            """UPDATE sync_events SET state = 'superseded'
               WHERE application_id = ? AND version < ? AND state IN ('pending', 'failed')""",
            (application_id, version),
        )
        conn.execute(
            """INSERT INTO sync_events (id, application_id, version, platform, mode, state)
               VALUES (?, ?, ?, 'tencent', ?, 'pending')""",
            (uuid4().hex, application_id, version, self.ledger_mode),
        )

    def get_application(self, application_id):
        with closing(self._connect()) as conn:
            return application_from_row(self._get_row(conn, application_id))

    def get_snapshot(self, application_id, version=None):
        with closing(self._connect()) as conn:
            current = self._get_row(conn, application_id)["version"]
            if version is None:
                version = current
            if not 0 <= version <= current:
                raise NotFound("Application version does not exist")
            return self._get_snapshot(conn, application_id, version)

    def get_history(self, application_id):
        with closing(self._connect()) as conn:
            self._get_row(conn, application_id)
            rows = conn.execute(
                """SELECT actor_id, role, action, from_stage AS "from", to_stage AS "to", at, note
                   FROM application_history WHERE application_id = ? ORDER BY version""",
                (application_id,),
            )
            return [History.model_validate(dict(row)) for row in rows]
