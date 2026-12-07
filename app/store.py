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
REVIEW_FIELDS = {FieldKey.SCHOOL, FieldKey.DEGREE, FieldKey.MAJOR, FieldKey.DIRECTION}
SCREENING_TRANSITIONS = {
    "invite": (Stage.ASSESSMENT, "等待测评结果", "assessment"),
    "request_info": (Stage.SUPPLEMENT, "等待候选人补充资料", "supplement"),
    "close": (Stage.CLOSED, None, None),
}
FIELDS = TypeAdapter(list[Field])
SCREENING_ACTION = TypeAdapter(ScreeningAction)
IDENTIFIER = TypeAdapter(ID)
SHORT_TEXT = TypeAdapter(Text)
BUDGET_MICRO = 10_000_000
AI_PURPOSES = ("extract", "question", "summary")


class NotFound(LookupError):
    pass


class Forbidden(PermissionError):
    pass


class Conflict(Exception):
    def __init__(self, message, latest_version=None):
        super().__init__(message)
        self.latest_version = latest_version


class BudgetExceeded(RuntimeError):
    pass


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

    def create_job(self, job_id, title, owner_id, *, hr_ids=(), if_missing=False):
        """Provision a demo job and its initial HR grants."""
        job_id = IDENTIFIER.validate_python(job_id)
        title = SHORT_TEXT.validate_python(title)
        owner_id = IDENTIFIER.validate_python(owner_id)
        authorized = {IDENTIFIER.validate_python(user_id) for user_id in hr_ids} | {owner_id}
        with self.transaction() as conn:
            sql = "INSERT INTO jobs (id, title, owner_id) VALUES (?, ?, ?)"
            if if_missing:
                sql += " ON CONFLICT (id) DO NOTHING"
            if conn.execute(sql, (job_id, title, owner_id)).rowcount == 0:
                return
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
            return self._history(conn, application_id)

    @staticmethod
    def _history(conn, application_id):
        rows = conn.execute(
            """SELECT actor_id, role, action, from_stage AS "from", to_stage AS "to", at, note
               FROM application_history WHERE application_id = ? ORDER BY version""",
            (application_id,),
        )
        return [History.model_validate(dict(row)) for row in rows]

    @staticmethod
    def _visible_jobs(conn, actor_id, role, assigned_job_ids):
        if role == Role.CANDIDATE:
            rows = conn.execute("SELECT id, title FROM jobs ORDER BY id")
        elif role == Role.HR:
            rows = conn.execute(
                """SELECT jobs.id, jobs.title FROM jobs
                   JOIN job_hr_access ON job_hr_access.job_id = jobs.id
                   WHERE job_hr_access.user_id = ? ORDER BY jobs.id""",
                (actor_id,),
            )
        elif role in (Role.INTERVIEWER, Role.MANAGER):
            if not assigned_job_ids:
                return []
            markers = ", ".join("?" for _ in assigned_job_ids)
            rows = conn.execute(
                f"SELECT id, title FROM jobs WHERE id IN ({markers}) ORDER BY id",
                tuple(assigned_job_ids),
            )
        else:
            raise Forbidden("Role cannot access jobs")
        return [dict(row) for row in rows]

    def list_jobs(self, actor_id, role, assigned_job_ids=()):
        with closing(self._connect()) as conn:
            return self._visible_jobs(conn, actor_id, role, assigned_job_ids)

    def list_applications(self, actor_id, role, assigned_job_ids=(), job_id=None):
        with closing(self._connect()) as conn:
            # The access check and the list read share one SQLite snapshot.
            conn.execute("BEGIN")
            visible = {job["id"] for job in self._visible_jobs(conn, actor_id, role, assigned_job_ids)}
            if job_id is not None:
                if not conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone():
                    raise NotFound("Job does not exist")
                if job_id not in visible:
                    raise Forbidden("The user has no access to this job")
                visible = {job_id}

            if not visible:
                return []
            markers = ", ".join("?" for _ in visible)
            sql = f"SELECT * FROM applications WHERE job_id IN ({markers})"
            params = list(visible)
            if role == Role.CANDIDATE:
                sql += " AND candidate_id = ?"
                params.append(actor_id)
            rows = conn.execute(sql + " ORDER BY updated_at DESC, id", params)
            return [self._visible_application(row, role) for row in rows]

    @staticmethod
    def _visible_application(row, role):
        application = application_from_row(row)
        if role in (Role.INTERVIEWER, Role.MANAGER):
            return application.model_copy(update={"offer": None})
        return application

    def get_application_detail(self, application_id, actor_id, role, assigned_job_ids=()):
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            row = self._get_row(conn, application_id)
            if role == Role.CANDIDATE:
                permitted = row["candidate_id"] == actor_id
            else:
                permitted = any(
                    job["id"] == row["job_id"]
                    for job in self._visible_jobs(conn, actor_id, role, assigned_job_ids)
                )
            if not permitted:
                raise Forbidden("The user has no access to this application")

            fields = list(self._get_snapshot(conn, application_id, row["version"]).values())
            history = self._history(conn, application_id)
            sync = []
            if role == Role.HR:
                sync = [dict(event) for event in conn.execute(
                    """SELECT id, platform, mode, state, attempted_at, error_code
                       FROM sync_events WHERE application_id = ? ORDER BY version, platform""",
                    (application_id,),
                )]
            elif role == Role.CANDIDATE:
                history = [
                    item for item in history if item.actor_id == actor_id and item.role == Role.CANDIDATE
                ]
            else:
                fields = [
                    field.model_copy(update={
                        "sources": [
                            source.model_copy(update={"quote": source.value})
                            for source in field.sources if source.value == field.value
                        ],
                    })
                    for field in fields if field.key in REVIEW_FIELDS and field.value is not None
                ]
                history = []
            return {
                "application": self._visible_application(row, role),
                "fields": fields,
                "history": [item.model_dump(by_alias=True) for item in history],
                "summary": None,
                "summary_origin": None,
                "summary_state": "pending",
                "sync": sync,
            }

    @staticmethod
    def _budget_used(conn):
        row = conn.execute(
            """SELECT COALESCE(SUM(
                   CASE WHEN state = 'settled' THEN settled_micro ELSE reserved_micro END
               ), 0) FROM ai_calls"""
        ).fetchone()
        return int(row[0])

    def reserve_ai_call(
        self, call_id, purpose, model, mode, reserved_micro, *,
        application_id=None, draft_id=None,
    ):
        """Hold a conservative amount before any paid request is sent."""
        if purpose not in AI_PURPOSES:
            raise ValueError("Invalid AI call purpose")
        if mode not in ("live", "replay"):
            raise ValueError("Invalid AI call mode")
        if (
            not isinstance(reserved_micro, int)
            or isinstance(reserved_micro, bool)
            or reserved_micro <= 0
        ):
            raise ValueError("A reservation must be a positive integer")
        call_id = IDENTIFIER.validate_python(call_id)
        model = SHORT_TEXT.validate_python(model)
        at = utc_now()
        with self.transaction() as conn:
            if self._budget_used(conn) + reserved_micro > BUDGET_MICRO:
                raise BudgetExceeded("The model budget would be exceeded")
            conn.execute(
                """INSERT INTO ai_calls
                   (id, purpose, model, mode, state, reserved_micro, application_id,
                    draft_id, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 'reserved', ?, ?, ?, ?, ?)""",
                (call_id, purpose, model, mode, reserved_micro, application_id, draft_id, at, at),
            )

    def settle_ai_call(self, call_id, settled_micro, input_tokens, output_tokens, elapsed_ms):
        """Replace the reservation with actual usage and release the excess."""
        for name, value in (
            ("settled_micro", settled_micro),
            ("input_tokens", input_tokens),
            ("output_tokens", output_tokens),
            ("elapsed_ms", elapsed_ms),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        with self.transaction() as conn:
            row = conn.execute(
                "SELECT reserved_micro, state FROM ai_calls WHERE id = ?", (call_id,)
            ).fetchone()
            if row is None:
                raise NotFound("AI call does not exist")
            if row["state"] != "reserved":
                return False
            at = utc_now()
            if settled_micro > row["reserved_micro"]:
                conn.execute(
                    """UPDATE ai_calls SET state = 'unverified',
                       error_code = 'usage_exceeds_reservation', input_tokens = ?,
                       output_tokens = ?, elapsed_ms = ?, updated_at = ? WHERE id = ?""",
                    (input_tokens, output_tokens, elapsed_ms, at, call_id),
                )
                return False
            conn.execute(
                """UPDATE ai_calls SET state = 'settled', settled_micro = ?,
                   input_tokens = ?, output_tokens = ?, elapsed_ms = ?, updated_at = ?
                   WHERE id = ?""",
                (settled_micro, input_tokens, output_tokens, elapsed_ms, at, call_id),
            )
            return True

    def mark_ai_call_unverified(self, call_id, error_code, elapsed_ms=None):
        """Keep the full reservation when usage or the bill cannot be confirmed."""
        if not isinstance(error_code, str) or not error_code or len(error_code) > 100:
            raise ValueError("An error code is required")
        if elapsed_ms is not None and (
            not isinstance(elapsed_ms, int)
            or isinstance(elapsed_ms, bool)
            or elapsed_ms < 0
        ):
            raise ValueError("elapsed_ms must be a non-negative integer")
        with self.transaction() as conn:
            changed = conn.execute(
                """UPDATE ai_calls SET state = 'unverified', error_code = ?,
                   elapsed_ms = COALESCE(?, elapsed_ms), updated_at = ?
                   WHERE id = ? AND state = 'reserved'""",
                (error_code, elapsed_ms, utc_now(), call_id),
            ).rowcount
            if conn.execute("SELECT 1 FROM ai_calls WHERE id = ?", (call_id,)).fetchone() is None:
                raise NotFound("AI call does not exist")
            return changed > 0

    def ai_budget_used(self):
        with closing(self._connect()) as conn:
            return self._budget_used(conn)

    def get_ai_call(self, call_id):
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT * FROM ai_calls WHERE id = ?", (call_id,)).fetchone()
            if row is None:
                raise NotFound("AI call does not exist")
            return dict(row)
