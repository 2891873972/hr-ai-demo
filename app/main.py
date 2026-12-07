import json
import os
from dataclasses import dataclass
from hashlib import sha256, scrypt
from hmac import compare_digest
from pathlib import Path
from secrets import token_bytes, token_urlsafe
from threading import Lock
from time import monotonic
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, FastAPI, Header, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import StringConstraints
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .contracts import ID, Application, Contract, Role, ScreeningAction, Text
from .store import Conflict, Forbidden, NotFound, Store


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


def create_app(store=None, *, passwords=None):
    sessions = Sessions(demo_passwords(passwords))
    if store is None:
        data_dir = Path(__file__).resolve().parents[1] / "data"
        data_dir.mkdir(exist_ok=True)
        store = Store(data_dir / "demo.db")
        for job in DEMO_JOBS:
            store.create_job(*job, if_missing=True)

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

    @app.exception_handler(Conflict)
    async def write_conflict(_request, error):
        return error_response(409, "conflict", "记录已更新或请求编号冲突", error.latest_version)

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

    @routes.post("/applications/{application_id}/actions", response_model=Application)
    def screening_action(
        application_id: ID,
        actor: CurrentActor,
        request: Request,
        action: Annotated[ScreeningAction, Body()],
        idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
    ):
        require_same_origin(request)
        if actor.role != Role.HR:
            raise Forbidden("Only HR may perform screening actions")
        return store.apply_screening_action(actor.user_id, idempotency_key, application_id, action)

    app.include_router(routes)
    return app


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:create_app", factory=True, host="127.0.0.1", port=8000, proxy_headers=False)
