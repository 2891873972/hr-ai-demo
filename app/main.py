import json
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import sha256, scrypt
from hmac import compare_digest
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from threading import Lock, Thread
from time import monotonic, sleep
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AwareDatetime, Field as Rule, StringConstraints, model_validator
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .ai import (
    AIClient,
    AIConfigurationError,
    AIError,
    Fact,
    Issue,
    build_summary,
    extract_fields,
    generate_questions,
)
from .contracts import (
    ID,
    Application,
    Contract,
    Draft,
    FieldKey,
    Role,
    Stage,
    Text,
    Version,
)
from .integrations import LedgerRow, SimulationView, SyncView
from .resume import MAX_FILE_BYTES, ResumeParseError, parse_resume
from .store import (
    ApplicationExists,
    Conflict,
    DraftNotReady,
    Forbidden,
    InvalidDeadline,
    NotFound,
    Store,
)
from .workflow import WorkflowAction


COOKIE = "hr_ai_session"
SESSION_SECONDS = 8 * 60 * 60
PASSWORDS_ENV = "HR_AI_DEMO_PASSWORDS"
PASSWORD = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=500)]
DEMO_JOBS = (
    ("backend", "后端开发", "hr-1"),
    ("analyst", "数据分析", "hr-2"),
    ("frontend", "前端开发", "hr-1"),
)


@dataclass(frozen=True)
class Actor:
    user_id: str
    role: Role
    job_ids: tuple[str, ...] = ()


DEMO_ACCOUNTS = {
    "candidate-01": Actor("candidate-01", Role.CANDIDATE),
    "candidate-02": Actor("candidate-02", Role.CANDIDATE),
    "candidate-03": Actor("candidate-03", Role.CANDIDATE),
    "hr-1": Actor("hr-1", Role.HR),
    "hr-2": Actor("hr-2", Role.HR),
    "interviewer-1": Actor("interviewer-1", Role.INTERVIEWER, ("backend",)),
    "manager-1": Actor("manager-1", Role.MANAGER, ("analyst", "backend")),
}


class Login(Contract):
    account: Text
    password: PASSWORD


class Identity(Contract):
    user_id: ID
    role: Role


class Job(Contract):
    id: ID
    title: Text


class DraftAnswer(Contract):
    key: FieldKey
    value: Text | None


class DraftAnswers(Contract):
    version: Version
    answers: list[DraftAnswer]

    @model_validator(mode="after")
    def unique_keys(self):
        if len({answer.key for answer in self.answers}) != len(self.answers):
            raise ValueError("Each field may be answered only once")
        return self


class DraftConfirmation(Contract):
    version: Version


class RemarkUpdate(Contract):
    version: Version
    remark: Text | None


class SyncRetry(Contract):
    version: Version


class StageCount(Contract):
    job_id: ID
    stage: Stage
    count: Annotated[int, Rule(ge=0)]


class TodoItem(Contract):
    application_id: ID
    owner_id: ID
    kind: str
    due_at: AwareDatetime | None


class OfferBatch(Contract):
    batch: ID
    sent: Annotated[int, Rule(ge=0)]
    accepted: Annotated[int, Rule(ge=0)]
    declined: Annotated[int, Rule(ge=0)]
    pending: Annotated[int, Rule(ge=0)]
    overdue: Annotated[int, Rule(ge=0)]
    rate: float | None


class Dashboard(Contract):
    revision: Version
    stages: list[StageCount]
    todos: list[TodoItem]
    offers: list[OfferBatch]
    simulated: Literal[True]


class ApiError(Exception):
    def __init__(self, status_code, code, message):
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def error_response(status_code, code, message, latest_version=None):
    return JSONResponse(
        status_code=status_code,
        content={"code": code, "message": message, "latest_version": latest_version},
    )


def password_digest(password, salt):
    return scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)


class Sessions:
    def __init__(self, passwords):
        self._credentials = {}
        self._sessions = {}
        self._lock = Lock()
        self._unknown_salt = token_bytes(16)
        self._unknown_digest = token_bytes(64)
        for account, password in passwords.items():
            salt = token_bytes(16)
            self._credentials[account] = (salt, password_digest(password, salt))

    def authenticate(self, account, password):
        credential = self._credentials.get(account)
        salt, digest = credential or (self._unknown_salt, self._unknown_digest)
        if not compare_digest(password_digest(password, salt), digest) or credential is None:
            raise ApiError(401, "invalid_credentials", "账号或密码错误")
        return DEMO_ACCOUNTS[account]

    @staticmethod
    def _key(token):
        return sha256(token.encode("utf-8")).digest()

    def open(self, actor, prior_token):
        token = token_urlsafe(32)
        now = monotonic()
        with self._lock:
            for key, (_, deadline) in tuple(self._sessions.items()):
                if deadline <= now:
                    del self._sessions[key]
            if prior_token:
                self._sessions.pop(self._key(prior_token), None)
            self._sessions[self._key(token)] = (actor, now + SESSION_SECONDS)
        return token

    def get(self, token):
        if not token:
            return None
        key = self._key(token)
        with self._lock:
            session = self._sessions.get(key)
            if session is None:
                return None
            actor, deadline = session
            if deadline <= monotonic():
                del self._sessions[key]
                return None
            return actor

    def close(self, token):
        if token:
            with self._lock:
                self._sessions.pop(self._key(token), None)


def demo_passwords(passwords):
    if passwords is None:
        try:
            passwords = json.loads(os.environ.get(PASSWORDS_ENV, "{}"))
        except ValueError:
            raise ValueError(f"{PASSWORDS_ENV} must be a JSON object") from None
    if not isinstance(passwords, dict) or any(
        account not in DEMO_ACCOUNTS
        or not isinstance(password, str)
        or not 1 <= len(password) <= 500
        for account, password in passwords.items()
    ):
        raise ValueError(f"{PASSWORDS_ENV} must map known demo accounts to nonempty passwords")
    return passwords


def require_same_origin(request):
    expected = f"{request.url.scheme}://{request.url.netloc}"
    if request.headers.get("origin") != expected:
        raise ApiError(403, "origin_forbidden", "写请求必须来自本服务页面")


_AUTO = object()


def create_app(
    store=None,
    *,
    passwords=None,
    ai_client=_AUTO,
    resume_parser=parse_resume,
    draft_executor=None,
):
    sessions = Sessions(demo_passwords(passwords))
    owned_store = store is None
    if owned_store:
        data_dir = Path(__file__).resolve().parents[1] / "data"
        data_dir.mkdir(exist_ok=True)
        store = Store(data_dir / "demo.db")
        for job in DEMO_JOBS:
            store.create_job(*job, if_missing=True)
        store.fail_unfinished_drafts()
    store.check_offer_deadlines()
    store.flush_sync()
    if owned_store:
        def check_deadlines():
            while True:
                sleep(30)
                try:
                    store.check_offer_deadlines()
                except Exception:
                    pass

        Thread(target=check_deadlines, daemon=True).start()
    if ai_client is _AUTO:
        try:
            ai_client = AIClient(store)
        except AIConfigurationError:
            ai_client = None
    executor = draft_executor or ThreadPoolExecutor(
        max_workers=1, thread_name_prefix="hr-ai-draft"
    )
    draft_files = {}
    draft_files_lock = Lock()

    def pending_issues(fields):
        issues = []
        for field in fields:
            if field.state == "missing":
                issues.append(Issue(field.key, "missing"))
            elif field.state == "conflict":
                issues.append(
                    Issue(field.key, "conflict", tuple(source.value for source in field.sources))
                )
        return issues

    def process_draft(draft_id):
        with draft_files_lock:
            uploaded = draft_files.pop(draft_id, None)
        try:
            store.set_draft_step(draft_id, "reading")
            if uploaded is None:
                raise ResumeParseError("interrupted", 409, "草稿处理已中断，请重新上传")
            data, mime = uploaded
            pages = resume_parser(data, mime)
            store.set_draft_step(draft_id, "extracting")
            if ai_client is None:
                raise AIError("ai_unavailable", "未配置模型，可手工补录")
            extracted = extract_fields(ai_client, pages, draft_id=draft_id)
            store.set_draft_step(draft_id, "questioning")
            questions = []
            error_code = None
            issues = pending_issues(extracted.fields)
            if issues:
                try:
                    questions = generate_questions(ai_client, issues, draft_id=draft_id)
                except AIError as error:
                    error_code = error.code
            store.finish_draft(
                draft_id,
                extracted.fields,
                questions,
                extraction_origin=extracted.origin,
                error_code=error_code,
            )
        except ResumeParseError as error:
            store.fail_draft(draft_id, error.code)
        except AIError as error:
            store.fail_draft(draft_id, error.code)
        except Exception:
            store.fail_draft(draft_id, "processing_failed")

    def generate_summary(application):
        """Build a traceable summary once; failures never block the workflow."""
        state, job_title, facts = store.summary_inputs(application.id)
        if state == "ready":
            return True
        if ai_client is None or not facts:
            store.fail_summary(application.id, application.version)
            return False
        try:
            result = build_summary(
                ai_client,
                [Fact(item["id"], FieldKey(item["key"]), item["value"]) for item in facts],
                job_title=job_title,
                application_id=application.id,
            )
        except AIError:
            store.fail_summary(application.id, application.version)
            return False
        return store.set_summary(
            application.id, application.version, result.text, result.origin
        )

    app = FastAPI(title="HR_AI")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    routes = APIRouter(prefix="/api")

    @app.middleware("http")
    async def prevent_api_caching(request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_request, _error):
        return error_response(422, "invalid_request", "请求字段缺失或格式无效")

    @app.exception_handler(ApiError)
    async def api_error(_request, error):
        return error_response(error.status_code, error.code, str(error))

    @app.exception_handler(NotFound)
    async def missing_record(_request, _error):
        return error_response(404, "not_found", "记录不存在")

    @app.exception_handler(Forbidden)
    async def insufficient_access(_request, _error):
        return error_response(403, "forbidden", "无权访问此岗位或应聘记录")

    @app.exception_handler(ApplicationExists)
    async def application_exists(_request, error):
        return error_response(409, "application_exists", str(error), error.latest_version)

    @app.exception_handler(Conflict)
    async def write_conflict(_request, error):
        return error_response(409, "conflict", "记录已更新或请求编号冲突", error.latest_version)

    @app.exception_handler(DraftNotReady)
    async def draft_not_ready(_request, error):
        keys = "、".join(key.value for key in error.keys)
        return error_response(422, "draft_incomplete", f"请先补全必填字段：{keys}")

    @app.exception_handler(InvalidDeadline)
    async def invalid_deadline(_request, error):
        return error_response(422, "invalid_deadline", str(error))

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_request, error):
        return error_response(error.status_code, "http_error", str(error.detail))

    def current_actor(request: Request):
        actor = sessions.get(request.cookies.get(COOKIE))
        if actor is None:
            raise ApiError(401, "unauthenticated", "请先登录")
        return actor

    CurrentActor = Annotated[Actor, Depends(current_actor)]

    @routes.post("/session", response_model=Identity)
    def login(request: Request, response: Response, credentials: Login):
        require_same_origin(request)
        actor = sessions.authenticate(credentials.account, credentials.password)
        token = sessions.open(actor, request.cookies.get(COOKIE))
        response.set_cookie(
            COOKIE, token, max_age=SESSION_SECONDS, path="/api",
            httponly=True, samesite="strict", secure=request.url.scheme == "https",
        )
        return Identity(user_id=actor.user_id, role=actor.role)

    @routes.delete("/session", status_code=204)
    def logout(request: Request, actor: CurrentActor):
        require_same_origin(request)
        sessions.close(request.cookies.get(COOKIE))
        response = Response(status_code=204)
        response.delete_cookie(
            COOKIE, path="/api", httponly=True, samesite="strict",
            secure=request.url.scheme == "https",
        )
        return response

    @routes.get("/jobs", response_model=list[Job])
    def jobs(actor: CurrentActor):
        return store.list_jobs(actor.user_id, actor.role, actor.job_ids)

    @routes.get("/applications", response_model=list[Application])
    def applications(actor: CurrentActor, job_id: ID | None = None):
        return store.list_applications(actor.user_id, actor.role, actor.job_ids, job_id)

    @routes.get("/applications/{application_id}")
    def application_detail(application_id: ID, actor: CurrentActor):
        return store.get_application_detail(application_id, actor.user_id, actor.role, actor.job_ids)

    @routes.get("/dashboard", response_model=Dashboard, response_model_exclude_none=False)
    def dashboard(
        actor: CurrentActor,
        job_id: ID | None = None,
        batch: str | None = None,
        since: int | None = None,
    ):
        snapshot = store.dashboard(
            actor.user_id,
            actor.role,
            actor.job_ids,
            job_id=job_id,
            batch=batch,
            since=since,
        )
        if snapshot is None:
            return Response(status_code=204)
        return snapshot

    @routes.post("/applications/{application_id}/actions", response_model=Application)
    def application_action(
        application_id: ID,
        actor: CurrentActor,
        request: Request,
        action: Annotated[WorkflowAction, Body()],
        idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    ):
        require_same_origin(request)
        result = store.apply_action(
            actor.user_id, actor.role, actor.job_ids, idempotency_key, application_id, action
        )
        store.flush_sync(application_id)
        return result

    @routes.get("/simulation", response_model=SimulationView)
    def simulation(actor: CurrentActor):
        return store.simulation_view(actor.user_id, actor.role, actor.job_ids)

    @routes.patch("/simulation/rows/{application_id}", response_model=LedgerRow)
    def simulation_remark(
        application_id: ID,
        actor: CurrentActor,
        request: Request,
        update: RemarkUpdate,
    ):
        require_same_origin(request)
        return store.update_simulation_remark(
            actor.user_id, application_id, update.version, update.remark
        )

    @routes.post("/sync/{event_id}/retry", response_model=SyncView, status_code=202)
    def retry_sync(
        event_id: ID,
        actor: CurrentActor,
        request: Request,
        retry: SyncRetry,
    ):
        require_same_origin(request)
        return store.retry_sync(actor.user_id, event_id, retry.version)

    @routes.post("/drafts", response_model=Draft, status_code=202)
    async def upload_draft(actor: CurrentActor, request: Request, job_id: ID):
        require_same_origin(request)
        if actor.role != Role.CANDIDATE:
            raise Forbidden("Only candidates may upload resumes")
        visible = {
            job["id"] for job in store.list_jobs(actor.user_id, actor.role, actor.job_ids)
        }
        if job_id not in visible:
            raise NotFound("Job does not exist")
        declared = request.headers.get("content-length")
        if declared is not None:
            try:
                declared = int(declared)
            except ValueError:
                declared = 0
            if declared > MAX_FILE_BYTES:
                raise ApiError(413, "file_limit", "简历文件超过 10 MiB")
        data = await request.body()
        if not data:
            raise ApiError(422, "empty_file", "请上传非空简历")
        draft = store.create_draft(actor.user_id, job_id)
        with draft_files_lock:
            draft_files[draft.id] = (data, request.headers.get("content-type", ""))
        executor.submit(process_draft, draft.id)
        return store.get_draft(draft.id, actor.user_id)

    @routes.get("/drafts/{draft_id}", response_model=Draft)
    def read_draft(draft_id: ID, actor: CurrentActor):
        if actor.role != Role.CANDIDATE:
            raise Forbidden("Only the candidate may read this draft")
        return store.get_draft(draft_id, actor.user_id)

    @routes.patch("/drafts/{draft_id}", response_model=Draft)
    def answer_draft(
        draft_id: ID,
        actor: CurrentActor,
        request: Request,
        answers: DraftAnswers,
    ):
        require_same_origin(request)
        if actor.role != Role.CANDIDATE:
            raise Forbidden("Only the candidate may update this draft")
        return store.update_draft_answers(
            actor.user_id,
            draft_id,
            answers.version,
            [(answer.key, answer.value) for answer in answers.answers],
        )

    @routes.post("/drafts/{draft_id}/confirm", response_model=Application)
    def confirm_draft(
        draft_id: ID,
        actor: CurrentActor,
        request: Request,
        confirmation: DraftConfirmation,
    ):
        require_same_origin(request)
        if actor.role != Role.CANDIDATE:
            raise Forbidden("Only the candidate may confirm this draft")
        application = store.confirm_draft(actor.user_id, draft_id, confirmation.version)
        if generate_summary(application):
            try:
                store.queue_wecom(application.id)
            except Conflict:
                pass
        store.flush_sync(application.id)
        return application

    @routes.post("/applications/{application_id}/supplement", response_model=Draft)
    def supplement_application(
        application_id: ID,
        actor: CurrentActor,
        request: Request,
        confirmation: DraftConfirmation,
    ):
        require_same_origin(request)
        if actor.role != Role.CANDIDATE:
            raise Forbidden("Only the candidate may supplement this application")
        return store.create_supplement_draft(
            actor.user_id, application_id, confirmation.version
        )

    app.include_router(routes)
    static_dir = Path(__file__).with_name("static")
    if static_dir.is_dir():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="static")
    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:create_app", factory=True, host="127.0.0.1", port=8000, proxy_headers=False)
