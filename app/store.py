import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from pydantic import TypeAdapter, model_validator

from .contracts import (
    ID,
    Application,
    Contract,
    Draft,
    Field,
    FieldKey,
    History,
    Offer,
    Question,
    Role,
    Source,
    Stage,
    Text,
    Version,
)
from .integrations import LedgerRow, Receipt, SimulationPlatform, SimulationView, SyncView
from .workflow import (
    WORKFLOW_ACTION,
    beijing_batch,
    feedback_complete,
    summarize_offers,
    transition,
)


PROFILE_KEYS = {FieldKey.NAME, FieldKey.SCHOOL, FieldKey.DEGREE, FieldKey.MAJOR}
REVIEW_FIELDS = {FieldKey.SCHOOL, FieldKey.DEGREE, FieldKey.MAJOR, FieldKey.DIRECTION}
SUMMARY_FIELDS = (
    FieldKey.SCHOOL, FieldKey.DEGREE, FieldKey.MAJOR,
    FieldKey.DIRECTION, FieldKey.CITY, FieldKey.AVAILABILITY,
)
FIELDS = TypeAdapter(list[Field])
QUESTIONS = TypeAdapter(list[Question])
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


class InvalidDeadline(ValueError):
    pass


class ApplicationExists(Conflict):
    pass


class DraftNotReady(ValueError):
    def __init__(self, keys):
        super().__init__("Draft still has unresolved required fields")
        self.keys = list(keys)


DRAFT_STEPS = (
    "queued", "reading", "extracting", "questioning", "review", "error", "confirmed",
)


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


def draft_from_row(row):
    return Draft(
        id=row["id"],
        version=row["version"],
        job_id=row["job_id"],
        application_id=row["application_id"],
        extraction_origin=row["extraction_origin"],
        step=row["step"],
        fields=[Field.model_validate(item) for item in json.loads(row["fields_json"])],
        questions=[Question.model_validate(item) for item in json.loads(row["questions_json"])],
        error_code=row["error_code"],
    )


class Store:
    def __init__(self, db_path, *, ledger_mode="simulation", platform=None):
        if ledger_mode not in ("simulation", "live"):
            raise ValueError("Invalid ledger mode")
        if str(db_path) == ":memory:":
            raise ValueError("Use a SQLite file so that requests share a database")
        self.db_path = Path(db_path).resolve()
        self.ledger_mode = ledger_mode
        self.platform = platform or SimulationPlatform()
        schema = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")
        with closing(self._connect()) as conn:
            conn.executescript("BEGIN IMMEDIATE;\n" + schema + "\nCOMMIT;")
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(applications)")}
            if "summary_state" not in columns:
                conn.executescript(
                    """BEGIN IMMEDIATE;
                       ALTER TABLE applications ADD COLUMN summary_text TEXT;
                       ALTER TABLE applications ADD COLUMN summary_origin TEXT;
                       ALTER TABLE applications ADD COLUMN summary_state TEXT NOT NULL
                           DEFAULT 'pending';
                       COMMIT;"""
                )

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
                    raise ApplicationExists(
                        "该岗位已有应聘记录，不能重复创建", existing["version"]
                    )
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
                    """UPDATE applications
                       SET summary_text = NULL, summary_origin = NULL, summary_state = 'pending'
                       WHERE id = ?""",
                    (application_id,),
                )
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
        """Keep the original HR-only entry point for screening requests."""
        return self.apply_action(
            actor_id, Role.HR, (), request_id, application_id, action
        )

    def apply_action(self, actor_id, role, assigned_job_ids, request_id, application_id, action):
        actor_id = IDENTIFIER.validate_python(actor_id)
        application_id = IDENTIFIER.validate_python(application_id)
        role = Role(role)
        command = WORKFLOW_ACTION.validate_python(action)
        payload = {
            "operation": "action",
            "application_id": application_id,
            "data": command.model_dump(mode="json"),
        }

        def change():
            current = Stage(row["stage"])
            rule = transition(current, command.action)
            if rule is None:
                raise Conflict("This action is not allowed at the current stage", row["version"])
            if role not in rule.roles:
                raise Forbidden("The role cannot perform this action")
            if row["version"] != command.version:
                raise Conflict("Application version or stage has changed", row["version"])
            if rule.requires_feedback and not feedback_complete(conn, application_id):
                raise Conflict(
                    "Both interview feedbacks are required before advancing", row["version"]
                )

            now = datetime.fromisoformat(utc_now())
            offer_json = row["offer_json"]
            if command.action == "issue":
                if command.deadline <= now:
                    raise InvalidDeadline("Offer deadline must be in the future")
                offer_json = Offer(
                    batch=beijing_batch(now),
                    sent_at=now,
                    deadline=command.deadline,
                    status="pending",
                    answered_at=None,
                    simulated=True,
                ).model_dump_json()
            elif command.action == "extend":
                offered = Offer.model_validate_json(offer_json) if offer_json else None
                if offered is None or offered.status != "pending":
                    raise Conflict("There is no pending offer to extend", row["version"])
                if command.deadline <= offered.deadline:
                    raise InvalidDeadline("An extension must move the deadline later")
                if command.deadline <= now:
                    raise InvalidDeadline("An extension must be later than now")
                offer_json = offered.model_copy(
                    update={"deadline": command.deadline}
                ).model_dump_json()
            elif command.action in ("accept", "decline"):
                offered = Offer.model_validate_json(offer_json) if offer_json else None
                if offered is None or offered.status != "pending":
                    raise Conflict("There is no pending offer to answer", row["version"])
                offer_json = offered.model_copy(
                    update={
                        "status": {"accept": "accepted", "decline": "declined"}[command.action],
                        "answered_at": now,
                    }
                ).model_dump_json()

            keys = getattr(command, "keys", ())
            version = row["version"] + 1
            at = now.isoformat()
            self._update_stage(conn, application_id, rule.to, version, rule.next_action, at)
            if offer_json != row["offer_json"]:
                conn.execute(
                    "UPDATE applications SET offer_json = ? WHERE id = ?",
                    (offer_json, application_id),
                )
            if rule.todo_kind is None:
                todo = None
            else:
                owner_id = row["candidate_id"] if rule.owner == "candidate" else row["owner_id"]
                todo = (rule.todo_kind, owner_id)
            self._record_change(
                conn, application_id, version, at, actor_id, role, command.action,
                current, rule.to, note=getattr(command, "note", None), keys=keys, todo=todo,
            )
            return application_from_row(self._get_row(conn, application_id))

        with self.transaction() as conn:
            row = self._get_row(conn, application_id)
            self._authorize(conn, row, actor_id, role, assigned_job_ids)
            return self._run_write(conn, actor_id, request_id, payload, change)

    @staticmethod
    def _authorize(conn, row, actor_id, role, assigned_job_ids):
        if role == Role.HR:
            grant = conn.execute(
                "SELECT 1 FROM job_hr_access WHERE job_id = ? AND user_id = ?",
                (row["job_id"], actor_id),
            ).fetchone()
            if grant is None:
                raise Forbidden("The user has no HR access to this job")
        elif role in (Role.INTERVIEWER, Role.MANAGER):
            if row["job_id"] not in assigned_job_ids:
                raise Forbidden("The user is not assigned to this job")
        else:
            raise Forbidden("The role cannot act on applications")

    def check_offer_deadlines(self, now=None):
        """Create one overdue todo per pending offer whose deadline has passed."""
        moment = datetime.fromisoformat(now) if now else datetime.fromisoformat(utc_now())
        created = 0
        with self.transaction() as conn:
            rows = conn.execute(
                """SELECT id, owner_id, offer_json FROM applications
                   WHERE stage = ? AND offer_json IS NOT NULL""",
                (Stage.OFFER_PENDING,),
            ).fetchall()
            for row in rows:
                offer = Offer.model_validate_json(row["offer_json"])
                if offer.status != "pending" or offer.deadline > moment:
                    continue
                created += conn.execute(
                    """INSERT INTO todos (application_id, kind, owner_id, due_at)
                       VALUES (?, 'offer_overdue', ?, ?)
                       ON CONFLICT (application_id, kind) DO NOTHING""",
                    (row["id"], row["owner_id"], offer.deadline.isoformat()),
                ).rowcount
            if created:
                conn.execute(
                    "UPDATE dashboard_state SET revision = revision + 1 WHERE id = 1"
                )
        return created

    def offer_statistics(self, actor_id, role, assigned_job_ids=(), *, batch=None, now=None):
        """Aggregate visible simulated offers by their Beijing send-date batch."""
        role = Role(role)
        if role != Role.HR:
            raise Forbidden("Only HR may read offer statistics")
        if batch is not None:
            batch = IDENTIFIER.validate_python(batch)
        moment = datetime.fromisoformat(now) if now else datetime.fromisoformat(utc_now())
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            visible = {
                job["id"] for job in self._visible_jobs(conn, actor_id, role, assigned_job_ids)
            }
            if visible:
                markers = ", ".join("?" for _ in visible)
                rows = conn.execute(
                    f"""SELECT offer_json FROM applications
                        WHERE job_id IN ({markers}) AND offer_json IS NOT NULL""",
                    tuple(visible),
                ).fetchall()
            else:
                rows = []
            offers = [Offer.model_validate_json(row["offer_json"]) for row in rows]
        if batch is not None:
            offers = [offer for offer in offers if offer.batch == batch]
            if not offers:
                return [
                    {
                        "batch": batch,
                        "sent": 0,
                        "accepted": 0,
                        "declined": 0,
                        "pending": 0,
                        "overdue": 0,
                        "rate": None,
                    }
                ]
        return summarize_offers(offers, moment)

    def dashboard(self, actor_id, role, assigned_job_ids=(), *, job_id=None, batch=None, since=None, now=None):
        """Return the HR dashboard snapshot, or None when the revision is unchanged."""
        role = Role(role)
        if role != Role.HR:
            raise Forbidden("Only HR may read the dashboard")
        if batch is not None:
            batch = IDENTIFIER.validate_python(batch)
        moment = datetime.fromisoformat(now) if now else datetime.fromisoformat(utc_now())
        with closing(self._connect()) as conn:
            conn.execute("BEGIN")
            visible = {
                job["id"] for job in self._visible_jobs(conn, actor_id, role, assigned_job_ids)
            }
            if job_id is not None:
                job_id = IDENTIFIER.validate_python(job_id)
                if not conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone():
                    raise NotFound("Job does not exist")
                if job_id not in visible:
                    raise Forbidden("The user has no access to this job")
                visible = {job_id}
            revision = conn.execute(
                "SELECT revision FROM dashboard_state WHERE id = 1"
            ).fetchone()[0]
            if since is not None and since == revision:
                return None
            stages = []
            todos = []
            offers = []
            if visible:
                markers = ", ".join("?" for _ in visible)
                stages = [
                    {"job_id": row["job_id"], "stage": row["stage"], "count": row["count"]}
                    for row in conn.execute(
                        f"""SELECT job_id, stage, count(*) AS count FROM applications
                            WHERE job_id IN ({markers}) GROUP BY job_id, stage""",
                        tuple(visible),
                    )
                ]
                order = {stage: index for index, stage in enumerate(Stage)}
                stages.sort(key=lambda item: (item["job_id"], order[Stage(item["stage"])]))
                todos = [
                    {
                        "application_id": row["application_id"],
                        "owner_id": row["owner_id"],
                        "kind": row["kind"],
                        "due_at": row["due_at"],
                    }
                    for row in conn.execute(
                        f"""SELECT todos.application_id, todos.owner_id, todos.kind,
                                   todos.due_at
                            FROM todos JOIN applications ON applications.id = todos.application_id
                            WHERE applications.job_id IN ({markers})
                            ORDER BY todos.due_at, todos.application_id""",
                        tuple(visible),
                    )
                ]
                offers = [
                    Offer.model_validate_json(row["offer_json"])
                    for row in conn.execute(
                        f"""SELECT offer_json FROM applications
                            WHERE job_id IN ({markers}) AND offer_json IS NOT NULL""",
                        tuple(visible),
                    )
                ]
        if batch is not None:
            offers = [offer for offer in offers if offer.batch == batch]
            stats = summarize_offers(offers, moment) if offers else [{
                "batch": batch, "sent": 0, "accepted": 0, "declined": 0,
                "pending": 0, "overdue": 0, "rate": None,
            }]
        else:
            stats = summarize_offers(offers, moment)
        return {
            "revision": revision,
            "stages": stages,
            "todos": todos,
            "offers": stats,
            "simulated": True,
        }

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

    @staticmethod
    def _sync_view(row):
        return SyncView(
            id=row["id"],
            platform=row["platform"],
            mode=row["mode"],
            state=row["state"],
            attempted_at=row["attempted_at"],
            error_code=row["error_code"],
        )

    @staticmethod
    def _event_row(conn, event_id):
        row = conn.execute("SELECT * FROM sync_events WHERE id = ?", (event_id,)).fetchone()
        if row is None:
            raise NotFound("Sync event does not exist")
        return row

    def get_sync_event(self, event_id):
        event_id = IDENTIFIER.validate_python(event_id)
        with closing(self._connect()) as conn:
            return self._sync_view(self._event_row(conn, event_id))

    def queue_wecom(self, application_id):
        """Queue one simulated WeCom push for the latest candidate confirmation."""
        application_id = IDENTIFIER.validate_python(application_id)
        with self.transaction() as conn:
            row = self._get_row(conn, application_id)
            latest = conn.execute(
                """SELECT action, version FROM application_history
                   WHERE application_id = ? ORDER BY version DESC LIMIT 1""",
                (application_id,),
            ).fetchone()
            if latest is None or latest["action"] != "confirm":
                raise Conflict(
                    "Webhook requires a candidate-confirmed version", row["version"]
                )
            version = latest["version"]
            existing = conn.execute(
                """SELECT * FROM sync_events
                   WHERE application_id = ? AND version = ? AND platform = 'wecom'""",
                (application_id, version),
            ).fetchone()
            if existing:
                return self._sync_view(existing)
            conn.execute(
                """UPDATE sync_events SET state = 'superseded'
                   WHERE application_id = ? AND platform = 'wecom' AND version < ?
                   AND state IN ('pending', 'failed')""",
                (application_id, version),
            )
            event_id = uuid4().hex
            conn.execute(
                """INSERT INTO sync_events (id, application_id, version, platform, mode, state)
                   VALUES (?, ?, ?, 'wecom', ?, 'pending')""",
                (event_id, application_id, version, self.ledger_mode),
            )
            return self._sync_view(self._event_row(conn, event_id))

    def flush_sync(self, application_id=None):
        """Claim and deliver pending sync events without touching business state."""
        if application_id is not None:
            application_id = IDENTIFIER.validate_python(application_id)
        with closing(self._connect()) as conn:
            sql = "SELECT id FROM sync_events WHERE state = 'pending'"
            params = []
            if application_id is not None:
                sql += " AND application_id = ?"
                params.append(application_id)
            sql += " ORDER BY application_id, version, platform"
            event_ids = [row["id"] for row in conn.execute(sql, params)]
        return [
            self._deliver(event_id)
            for event_id in event_ids
            if self._claim_event(event_id)
        ]

    def _claim_event(self, event_id):
        with self.transaction() as conn:
            return conn.execute(
                """UPDATE sync_events SET state = 'sending', attempted_at = ?
                   WHERE id = ? AND state = 'pending'""",
                (utc_now(), event_id),
            ).rowcount == 1

    def _finish(self, event_id, state, error_code):
        with self.transaction() as conn:
            conn.execute(
                """UPDATE sync_events SET state = ?, error_code = ?
                   WHERE id = ? AND state IN ('sending', 'pending')""",
                (state, error_code, event_id),
            )

    def _deliver(self, event_id):
        with closing(self._connect()) as conn:
            event = self._event_row(conn, event_id)
            app = self._get_row(conn, event["application_id"])
            stale = event["version"] != app["version"]
            if stale:
                body = payload = job_title = None
            else:
                job = conn.execute(
                    "SELECT title FROM jobs WHERE id = ?", (app["job_id"],)
                ).fetchone()
                job_title = job["title"]
                body = payload = None
                if event["mode"] == "simulation":
                    if event["platform"] == "wecom":
                        body = self._wecom_body(conn, app, job_title, event["version"])
                    else:
                        payload = {
                            "application_id": app["id"],
                            "job_id": app["job_id"],
                            "job_title": job_title,
                            "stage": app["stage"],
                            "owner_id": app["owner_id"],
                            "updated_at": app["updated_at"],
                            "version": event["version"],
                        }
        if stale:
            self._finish(event_id, "superseded", None)
            return self.get_sync_event(event_id)
        if event["mode"] != "simulation":
            self._finish(event_id, "unknown", "live_not_configured")
            return self.get_sync_event(event_id)
        try:
            if event["platform"] == "wecom":
                receipt = self.platform.send_wecom(
                    app["id"], app["job_id"], body, utc_now()
                )
            else:
                receipt = self.platform.sync_tencent(payload, utc_now())
        except Exception:
            receipt = Receipt("failed", "platform_error")
        if receipt.state == "unknown" and event["platform"] == "tencent":
            row = self.platform.get_row(app["id"])
            if row is not None and row["version"] == event["version"]:
                receipt = Receipt("succeeded")
        with closing(self._connect()) as conn:
            current = self._get_row(conn, event["application_id"])["version"]
        if receipt.state == "succeeded" and event["version"] != current:
            self._finish(event_id, "superseded", None)
        else:
            self._finish(event_id, receipt.state, receipt.error_code)
        return self.get_sync_event(event_id)

    @staticmethod
    def _wecom_body(conn, app, job_title, version):
        if app["summary_text"]:
            return app["summary_text"]
        labels = (
            (FieldKey.SCHOOL, "学校"),
            (FieldKey.DEGREE, "学历"),
            (FieldKey.MAJOR, "专业"),
            (FieldKey.DIRECTION, "求职方向"),
            (FieldKey.CITY, "意向工作地"),
            (FieldKey.AVAILABILITY, "到岗时间"),
        )
        fields = Store._get_snapshot(conn, app["id"], version)
        lines = [f"应聘编号：{app['id']}", f"应聘岗位：{job_title}"]
        for key, label in labels:
            field = fields.get(key)
            if field is not None and field.value:
                lines.append(f"{label}：{field.value}")
        lines.append("请在 HR 工作台处理下一步。")
        return "\n".join(lines)

    def retry_sync(self, actor_id, event_id, version):
        actor_id = IDENTIFIER.validate_python(actor_id)
        event_id = IDENTIFIER.validate_python(event_id)
        with self.transaction() as conn:
            event = self._event_row(conn, event_id)
            app = self._get_row(conn, event["application_id"])
            self._authorize(conn, app, actor_id, Role.HR, ())
            if event["state"] != "failed":
                raise Conflict("Only a failed sync event can be retried", app["version"])
            if event["mode"] != "simulation":
                raise Forbidden("Live delivery is not configured")
            if event["version"] != version or event["version"] != app["version"]:
                raise Conflict(
                    "The sync event is not for the current application version",
                    app["version"],
                )
            conn.execute(
                "UPDATE sync_events SET state = 'pending', error_code = NULL WHERE id = ?",
                (event_id,),
            )
        if self._claim_event(event_id):
            return self._deliver(event_id)
        return self.get_sync_event(event_id)

    def simulation_view(self, actor_id, role, assigned_job_ids=()):
        role = Role(role)
        if role != Role.HR:
            raise Forbidden("Only HR may read the simulation ledger")
        with closing(self._connect()) as conn:
            visible = {
                job["id"] for job in self._visible_jobs(conn, actor_id, role, assigned_job_ids)
            }
        rows = [
            LedgerRow(
                application_id=row["application_id"],
                job_title=row["job_title"],
                stage=row["stage"],
                owner_id=row["owner_id"],
                updated_at=row["updated_at"],
                remark=row["remark"],
                version=row["version"],
            )
            for row in self.platform.ledger_rows()
            if row["job_id"] in visible
        ]
        messages = [
            {
                "application_id": message["application_id"],
                "body": message["body"],
                "at": message["at"],
            }
            for message in self.platform.visible_messages(visible)
        ]
        return SimulationView(messages=messages, rows=rows)

    def update_simulation_remark(self, actor_id, application_id, version, remark):
        actor_id = IDENTIFIER.validate_python(actor_id)
        application_id = IDENTIFIER.validate_python(application_id)
        if remark is not None:
            remark = SHORT_TEXT.validate_python(remark)
        with closing(self._connect()) as conn:
            app = self._get_row(conn, application_id)
            self._authorize(conn, app, actor_id, Role.HR, ())
        row = self.platform.get_row(application_id)
        if row is None:
            raise NotFound("Simulation row does not exist")
        if row["version"] != version:
            raise Conflict("Simulation row version has changed", app["version"])
        row = self.platform.set_remark(application_id, remark)
        return LedgerRow(
            application_id=row["application_id"],
            job_title=row["job_title"],
            stage=row["stage"],
            owner_id=row["owner_id"],
            updated_at=row["updated_at"],
            remark=row["remark"],
            version=row["version"],
        )

    def get_application(self, application_id):
        with closing(self._connect()) as conn:
            return application_from_row(self._get_row(conn, application_id))

    def summary_inputs(self, application_id):
        """Return the summary state plus confirmed facts for the current snapshot."""
        application_id = IDENTIFIER.validate_python(application_id)
        with closing(self._connect()) as conn:
            row = self._get_row(conn, application_id)
            job = conn.execute(
                "SELECT title FROM jobs WHERE id = ?", (row["job_id"],)
            ).fetchone()
            fields = self._get_snapshot(conn, application_id, row["version"])
            facts = []
            for index, key in enumerate(SUMMARY_FIELDS, 1):
                field = fields.get(key)
                if field is not None and field.state == "confirmed" and field.value:
                    facts.append({"id": f"f{index}", "key": key.value, "value": field.value})
            return row["summary_state"], job["title"], facts

    def set_summary(self, application_id, version, text, origin):
        """Store a validated summary for the exact confirmed version."""
        application_id = IDENTIFIER.validate_python(application_id)
        if origin not in ("api", "replay", "manual"):
            raise ValueError("Invalid summary origin")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 2000:
            raise ValueError("Invalid summary text")
        with self.transaction() as conn:
            row = self._get_row(conn, application_id)
            if row["version"] != version:
                return False
            conn.execute(
                """UPDATE applications
                   SET summary_text = ?, summary_origin = ?, summary_state = 'ready'
                   WHERE id = ? AND version = ?""",
                (text.strip(), origin, application_id, version),
            )
            return True

    def fail_summary(self, application_id, version):
        """Mark the summary as failed so that no group message is queued."""
        application_id = IDENTIFIER.validate_python(application_id)
        with self.transaction() as conn:
            row = self._get_row(conn, application_id)
            if row["version"] != version:
                return False
            conn.execute(
                """UPDATE applications
                   SET summary_text = NULL, summary_origin = NULL, summary_state = 'failed'
                   WHERE id = ? AND version = ?""",
                (application_id, version),
            )
            return True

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
                "summary": row["summary_text"],
                "summary_origin": row["summary_origin"],
                "summary_state": row["summary_state"],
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

    @staticmethod
    def _get_draft_row(conn, draft_id):
        row = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
        if row is None:
            raise NotFound("Draft does not exist")
        return row

    def create_draft(self, candidate_id, job_id, *, application_id=None, application_version=None):
        candidate_id = IDENTIFIER.validate_python(candidate_id)
        job_id = IDENTIFIER.validate_python(job_id)
        if (application_id is None) != (application_version is None):
            raise ValueError("A supplement draft needs both application ID and version")
        draft_id = uuid4().hex
        at = utc_now()
        with self.transaction() as conn:
            if conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone() is None:
                raise NotFound("Job does not exist")
            if application_id is not None:
                old = self._get_row(conn, application_id)
                if old["candidate_id"] != candidate_id:
                    raise Forbidden("The application belongs to another candidate")
                if old["job_id"] != job_id:
                    raise Conflict("A supplement must keep the original job", old["version"])
                if old["stage"] != Stage.SUPPLEMENT or old["version"] != application_version:
                    raise Conflict("The application is not awaiting this supplement", old["version"])
                fields = list(self._get_snapshot(conn, application_id, old["version"]).values())
                fields_json = encode_fields({field.key: field for field in fields})
                step = "review"
            else:
                fields_json = "[]"
                step = "queued"
            conn.execute(
                """INSERT INTO drafts
                   (id, candidate_id, job_id, application_id, application_version, version,
                    step, fields_json, questions_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 0, ?, ?, '[]', ?, ?)""",
                (
                    draft_id, candidate_id, job_id, application_id, application_version,
                    step, fields_json, at, at,
                ),
            )
        return self.get_draft(draft_id)

    def create_supplement_draft(self, candidate_id, application_id, version):
        candidate_id = IDENTIFIER.validate_python(candidate_id)
        application_id = IDENTIFIER.validate_python(application_id)
        with closing(self._connect()) as conn:
            row = self._get_row(conn, application_id)
            if row["candidate_id"] != candidate_id:
                raise Forbidden("The application belongs to another candidate")
            if row["stage"] != Stage.SUPPLEMENT:
                raise Conflict("The application is not awaiting a supplement", row["version"])
            if row["version"] != version:
                raise Conflict("Application version has changed", row["version"])
            job_id = row["job_id"]
        return self.create_draft(
            candidate_id, job_id, application_id=application_id, application_version=version
        )

    def get_draft(self, draft_id, candidate_id=None):
        draft_id = IDENTIFIER.validate_python(draft_id)
        with closing(self._connect()) as conn:
            row = self._get_draft_row(conn, draft_id)
            if candidate_id is not None and row["candidate_id"] != candidate_id:
                raise Forbidden("The draft belongs to another candidate")
            return draft_from_row(row)

    def set_draft_step(self, draft_id, step):
        if step not in DRAFT_STEPS:
            raise ValueError("Invalid draft step")
        with self.transaction() as conn:
            row = self._get_draft_row(conn, draft_id)
            if row["step"] == "confirmed":
                return
            conn.execute(
                "UPDATE drafts SET step = ?, updated_at = ? WHERE id = ?",
                (step, utc_now(), draft_id),
            )

    def finish_draft(self, draft_id, fields, questions=(), *, extraction_origin=None, error_code=None):
        if extraction_origin not in (None, "api", "replay", "manual"):
            raise ValueError("Invalid extraction origin")
        fields = FIELDS.validate_python(fields)
        questions = QUESTIONS.validate_python(list(questions))
        with self.transaction() as conn:
            row = self._get_draft_row(conn, draft_id)
            if row["step"] == "confirmed":
                return
            conn.execute(
                """UPDATE drafts SET step = 'review', fields_json = ?, questions_json = ?,
                   extraction_origin = ?, error_code = ?, updated_at = ? WHERE id = ?""",
                (
                    encode_fields({field.key: field for field in fields}),
                    QUESTIONS.dump_json(questions).decode("utf-8"),
                    extraction_origin,
                    error_code,
                    utc_now(),
                    draft_id,
                ),
            )

    def fail_draft(self, draft_id, error_code):
        if not isinstance(error_code, str) or not error_code or len(error_code) > 100:
            raise ValueError("An error code is required")
        with self.transaction() as conn:
            row = self._get_draft_row(conn, draft_id)
            if row["step"] == "confirmed":
                return
            conn.execute(
                "UPDATE drafts SET step = 'error', error_code = ?, updated_at = ? WHERE id = ?",
                (error_code, utc_now(), draft_id),
            )

    def fail_unfinished_drafts(self):
        with self.transaction() as conn:
            return conn.execute(
                """UPDATE drafts SET step = 'error', error_code = 'interrupted', updated_at = ?
                   WHERE step IN ('queued', 'reading', 'extracting', 'questioning')""",
                (utc_now(),),
            ).rowcount

    def update_draft_answers(self, candidate_id, draft_id, version, answers):
        candidate_id = IDENTIFIER.validate_python(candidate_id)
        draft_id = IDENTIFIER.validate_python(draft_id)
        with self.transaction() as conn:
            row = self._get_draft_row(conn, draft_id)
            if row["candidate_id"] != candidate_id:
                raise Forbidden("The draft belongs to another candidate")
            if row["step"] in ("queued", "reading", "extracting", "questioning"):
                raise Conflict("The draft is still being processed", row["version"])
            if row["step"] == "confirmed":
                raise Conflict("The draft is already confirmed", row["version"])
            if row["version"] != version:
                raise Conflict("Draft version has changed", row["version"])

            fields = field_map(row["fields_json"])
            questions = QUESTIONS.validate_python(json.loads(row["questions_json"]))
            seen = set()
            for key, value in answers:
                key = FieldKey(key)
                if key in seen:
                    raise ValueError("Each field may be answered only once")
                seen.add(key)
                if value is None:
                    if key == FieldKey.NAME:
                        raise DraftNotReady([FieldKey.NAME])
                    prior = fields.get(key)
                    fields[key] = Field(
                        key=key,
                        value=None,
                        state="withheld",
                        sources=list(prior.sources) if prior else [],
                    )
                    continue
                if not isinstance(value, str):
                    raise ValueError("An answer must be text or null")
                value = value.strip()
                if not 1 <= len(value) <= 500:
                    raise ValueError("An answer must contain 1 to 500 characters")
                prior = fields.get(key)
                sources = list(prior.sources) if prior else []
                sources.append(Source(kind="answer", page=None, quote=value, value=value))
                fields[key] = Field(key=key, value=value, state="confirmed", sources=sources)

            remaining = [question for question in questions if question.key not in seen]
            conn.execute(
                """UPDATE drafts SET version = ?, step = 'review', fields_json = ?,
                   questions_json = ?, error_code = NULL, updated_at = ? WHERE id = ?""",
                (
                    row["version"] + 1,
                    encode_fields(fields),
                    QUESTIONS.dump_json(remaining).decode("utf-8"),
                    utc_now(),
                    draft_id,
                ),
            )
        return self.get_draft(draft_id, candidate_id)

    def confirm_draft(self, candidate_id, draft_id, version):
        candidate_id = IDENTIFIER.validate_python(candidate_id)
        draft_id = IDENTIFIER.validate_python(draft_id)
        with closing(self._connect()) as conn:
            row = self._get_draft_row(conn, draft_id)
            if row["candidate_id"] != candidate_id:
                raise Forbidden("The draft belongs to another candidate")
            if row["step"] == "confirmed" and row["application_id"]:
                return self.get_application(row["application_id"])
            if row["step"] != "review":
                raise Conflict("The draft is not ready for confirmation", row["version"])
            if row["version"] != version:
                raise Conflict("Draft version has changed", row["version"])

            fields = FIELDS.validate_python(json.loads(row["fields_json"]))
            present = {field.key for field in fields}
            for key in FieldKey:
                if key not in present:
                    fields.append(Field(key=key, value=None, state="withheld", sources=[]))

            confirmed = []
            unresolved = []
            for field in fields:
                if field.state == "conflict":
                    unresolved.append(field.key)
                elif field.state == "extracted":
                    confirmed.append(field.model_copy(update={"state": "confirmed"}))
                elif field.state == "missing":
                    if field.key == FieldKey.NAME:
                        unresolved.append(field.key)
                    else:
                        confirmed.append(field.model_copy(update={"state": "withheld"}))
                else:
                    confirmed.append(field)
            if unresolved:
                raise DraftNotReady(unresolved)

        payload = {
            "job_id": row["job_id"],
            "fields": [field.model_dump(mode="json") for field in confirmed],
        }
        if row["application_id"]:
            payload["application_id"] = row["application_id"]
            payload["version"] = row["application_version"]

        request_id = uuid5(NAMESPACE_URL, f"hr-ai-draft:{draft_id}")
        application = self.confirm_application(candidate_id, request_id, payload)
        with self.transaction() as conn:
            conn.execute(
                """UPDATE drafts SET step = 'confirmed', application_id = ?,
                   application_version = COALESCE(application_version, ?),
                   version = version + 1, error_code = NULL, updated_at = ?
                   WHERE id = ? AND step != 'confirmed'""",
                (application.id, application.version, utc_now(), draft_id),
            )
        return application
