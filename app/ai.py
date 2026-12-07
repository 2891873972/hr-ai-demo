"""Budgeted model calls, field extraction, follow-up questions and summaries."""

import json
import os
from dataclasses import dataclass
from time import perf_counter
from typing import Callable, Literal, Sequence
from uuid import uuid4

from .contracts import Field, FieldKey, Question, Source
from .resume import Page
from .store import Store


MODEL = "deepseek-flash"
MODEL_ENV = "HR_AI_DEEPSEEK_MODEL"
# The first non-empty name wins; the first entry is the one used on this machine.
API_KEY_ENVS = ("DEEPSEEK_API_KEY", "HR_AI_DEEPSEEK_API_KEY", "DS_API_KEY")
API_KEY_ENV = API_KEY_ENVS[0]
BASE_URL_ENV = "HR_AI_DEEPSEEK_BASE_URL"
DEFAULT_BASE_URL = "https://api.deepseek.com"
CHAT_PATH = "/chat/completions"
MODEL_TIMEOUT_SECONDS = 45
CONTEXT_TOKENS = 1_048_576
MAX_OUTPUT_TOKENS = {"extract": 2048, "question": 512, "summary": 512}
# deepseek-flash peak price: 2 yuan per 1M cache-miss input, 8 yuan per 1M output.
INPUT_MICRO_PER_TOKEN = 2
OUTPUT_MICRO_PER_TOKEN = 8

EXTRACT_SYSTEM = (
    "你是简历字段提取器。只输出 JSON，格式为 "
    '{"items":[{"key":"name","value":"原值","page":1,"quote":"原文片段"}]}。'
    "key 只能是 name、school、degree、major、direction、city、availability。"
    "value 必须逐字来自 quote，quote 必须逐字来自对应页。"
    "简历可能有多段教育经历：school、degree、major 只输出最高学历"
    "（博士高于硕士，硕士高于本科，本科高于大专）对应的同一段，"
    "不得同时输出本科和其他学历，也不得把不同学校的字段拼在一起。"
    "direction 必须从“求职意向、期望岗位、求职方向、目标岗位”等明确字段提取完整原文，"
    "存在时必须输出。city 只取页面明确写出的城市或意向工作地，不要用学校所在地。"
    "未在页面出现的字段不要输出，不要推测，不要合并不同页的不同取值。"
)
QUESTION_SYSTEM = (
    "你是招聘资料补问助手。只输出 JSON，格式为 "
    '{"questions":[{"key":"school","prompt":"一句话问题"}]}。'
    "key 必须与给定待核字段完全一致，每个字段只问一次，不得增加或遗漏字段。"
    "问题要直接指向待补或待核内容，不要重复询问已确认字段。"
)
SUMMARY_SYSTEM = (
    "你是招聘摘要助手。只输出 JSON，格式为 "
    '{"clauses":[{"fact_id":"f1","phrasing":"brief"}]}。'
    "只能引用给定 fact_id，不得新增事实、改写取值或引用列表外内容。"
    "phrasing 只能是 brief 或 full。已确认的意向城市必须引用且只引用一次。"
)

FIELD_LABELS = {
    FieldKey.SCHOOL: "学校",
    FieldKey.DEGREE: "学历",
    FieldKey.MAJOR: "专业",
    FieldKey.DIRECTION: "求职方向",
    FieldKey.CITY: "意向工作地",
    FieldKey.AVAILABILITY: "到岗时间",
}
SUMMARY_KEYS = frozenset(FIELD_LABELS)


@dataclass(frozen=True)
class Pricing:
    context_tokens: int
    input_micro_per_token: int
    output_micro_per_token: int


DEFAULT_PRICING = Pricing(CONTEXT_TOKENS, 2, 8)


def reservation_micro(purpose, pricing):
    """The most a single call may cost under the documented prices."""
    return (
        pricing.context_tokens * pricing.input_micro_per_token
        + MAX_OUTPUT_TOKENS[purpose] * pricing.output_micro_per_token
    )


class AIError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class PriceUnavailable(AIError):
    pass


class AIConfigurationError(AIError):
    pass


class AITransportError(AIError):
    pass


class AIOutputError(AIError):
    pass


@dataclass(frozen=True)
class ExtractionResult:
    fields: list[Field]
    origin: Literal["api", "replay"]


@dataclass(frozen=True)
class SummaryResult:
    text: str
    origin: Literal["api", "replay"]
    fact_ids: tuple[str, ...]


@dataclass(frozen=True)
class Issue:
    key: FieldKey
    reason: Literal["missing", "conflict", "requested"]
    values: Sequence[str] = ()


@dataclass(frozen=True)
class Fact:
    id: str
    key: FieldKey
    value: str


def _chat_endpoint(base_url):
    base_url = base_url.rstrip("/")
    if base_url.endswith(CHAT_PATH):
        return base_url
    return base_url + CHAT_PATH


def _environment_api_key():
    for name in API_KEY_ENVS:
        value = os.environ.get(name)
        if value:
            return value, name
    return None, None


def _http_transport(api_key, base_url, timeout):
    endpoint = _chat_endpoint(base_url)

    def send(body):
        import httpx

        try:
            with httpx.Client(timeout=timeout, follow_redirects=False) as client:
                response = client.post(
                    endpoint,
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                    },
                    json=body,
                )
                response.raise_for_status()
                return response.json()
        except httpx.TimeoutException as exc:
            raise TimeoutError("The model request timed out") from exc

    return send


class AIClient:
    """Send JSON-only model requests through a budget ledger.

    A transport is required for replay tests. Without one, the live client reads
    the first non-empty key from ``DEEPSEEK_API_KEY``, ``HR_AI_DEEPSEEK_API_KEY``
    or ``DS_API_KEY`` in the process environment.
    """

    def __init__(
        self,
        store: Store,
        *,
        transport: Callable[[dict], dict] | None = None,
        api_key=None,
        base_url=None,
        pricing: Pricing | None = DEFAULT_PRICING,
        model=None,
        timeout=MODEL_TIMEOUT_SECONDS,
    ):
        self.store = store
        self.pricing = pricing
        self.model = model or os.environ.get(MODEL_ENV, MODEL)
        self.timeout = timeout
        if transport is not None:
            self.transport = transport
            self.mode = "replay"
            self.origin = "replay"
            return
        if api_key:
            self.api_key_source = "explicit"
        else:
            api_key, self.api_key_source = _environment_api_key()
        if not api_key:
            raise AIConfigurationError(
                "missing_api_key",
                "未找到模型 API Key，请设置 " + "、".join(API_KEY_ENVS),
            )
        self.transport = _http_transport(
            api_key, base_url or os.environ.get(BASE_URL_ENV, DEFAULT_BASE_URL), timeout
        )
        self.mode = "live"
        self.origin = "api"

    def _request(self, purpose, system, user):
        return {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "response_format": {"type": "json_object"},
            "max_tokens": MAX_OUTPUT_TOKENS[purpose],
            "thinking": {"type": "disabled"},
            "stream": False,
        }

    @staticmethod
    def _usage(response):
        if not isinstance(response, dict):
            return None
        usage = response.get("usage")
        if not isinstance(usage, dict):
            return None
        prompt = usage.get("prompt_tokens")
        completion = usage.get("completion_tokens")
        if any(
            not isinstance(value, int) or isinstance(value, bool) or value < 0
            for value in (prompt, completion)
        ):
            return None
        return prompt, completion

    @staticmethod
    def _content(response):
        try:
            choice = response["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise AIOutputError("invalid_response", "模型返回格式无效") from None
        if choice.get("finish_reason") == "length":
            raise AIOutputError("truncated_output", "模型输出被截断")
        if not isinstance(content, str) or not content.strip():
            raise AIOutputError("empty_output", "模型返回为空")
        return content

    def call(self, purpose, system, user, *, application_id=None, draft_id=None):
        if self.pricing is None:
            raise PriceUnavailable("price_unavailable", "模型价格未确认，不发出请求")
        call_id = uuid4().hex
        self.store.reserve_ai_call(
            call_id,
            purpose,
            self.model,
            self.mode,
            reservation_micro(purpose, self.pricing),
            application_id=application_id,
            draft_id=draft_id,
        )
        started = perf_counter()
        try:
            response = self.transport(self._request(purpose, system, user))
        except TimeoutError as exc:
            self.store.mark_ai_call_unverified(
                call_id, "timeout", int((perf_counter() - started) * 1000)
            )
            raise AITransportError("timeout", "模型调用超时，预留额度保留待账单核实") from exc
        except Exception as exc:
            self.store.mark_ai_call_unverified(
                call_id, "transport_error", int((perf_counter() - started) * 1000)
            )
            raise AITransportError(
                "transport_error", "模型调用未完成，预留额度保留待账单核实"
            ) from exc

        elapsed_ms = int((perf_counter() - started) * 1000)
        usage = self._usage(response)
        if usage is None:
            self.store.mark_ai_call_unverified(call_id, "missing_usage", elapsed_ms)
            raise AIOutputError("missing_usage", "模型返回缺少可用用量，预留额度保留待账单核实")

        input_tokens, output_tokens = usage
        settled = (
            input_tokens * self.pricing.input_micro_per_token
            + output_tokens * self.pricing.output_micro_per_token
        )
        if not self.store.settle_ai_call(
            call_id, settled, input_tokens, output_tokens, elapsed_ms
        ):
            raise AIOutputError(
                "usage_exceeds_reservation", "实际用量超过预留额度，保留预留待账单核实"
            )
        return self._content(response)


def _clean_text(value, name):
    if not isinstance(value, str):
        raise AIOutputError("invalid_text", f"{name} 必须是文本")
    value = value.strip()
    if not 1 <= len(value) <= 500:
        raise AIOutputError("invalid_text", f"{name} 长度必须在 1 到 500 之间")
    return value


def _normalize(text):
    return " ".join(text.split())


def _decode(content):
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        raise AIOutputError("invalid_json", "模型输出不是完整 JSON") from None
    if not isinstance(payload, dict):
        raise AIOutputError("invalid_json", "模型输出必须是 JSON 对象")
    return payload


def _fields_from_payload(payload, pages):
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise AIOutputError("invalid_items", "字段提取结果为空")
    collected = {}
    for item in items:
        if not isinstance(item, dict):
            raise AIOutputError("invalid_item", "字段项格式无效")
        try:
            key = FieldKey(item.get("key"))
        except ValueError:
            raise AIOutputError("unknown_field", "模型返回了未知字段") from None
        page = item.get("page")
        if (
            not isinstance(page, int)
            or isinstance(page, bool)
            or not 1 <= page <= len(pages)
        ):
            raise AIOutputError("invalid_source", "来源页码无效")
        value = _clean_text(item.get("value"), "value")
        quote = _clean_text(item.get("quote"), "quote")
        page_text = _normalize(pages[page - 1].text)
        if _normalize(quote) not in page_text or _normalize(value) not in _normalize(quote):
            raise AIOutputError("invalid_source", "来源片段或取值未在对应页出现")
        collected.setdefault(key, []).append(
            Source(kind=pages[page - 1].kind, page=page, quote=quote, value=value)
        )

    fields = []
    for key in FieldKey:
        sources = collected.get(key, [])
        if not sources:
            fields.append(Field(key=key, value=None, state="missing", sources=[]))
            continue
        values = {_normalize(source.value) for source in sources}
        if len(values) > 1:
            fields.append(Field(key=key, value=None, state="conflict", sources=sources))
        else:
            fields.append(
                Field(key=key, value=sources[0].value, state="extracted", sources=sources)
            )
    return fields


def extract_fields(client, pages: Sequence[Page], *, application_id=None, draft_id=None):
    """Extract sourced fields; the model never supplies unsourced values."""
    if not pages:
        raise AIOutputError("invalid_input", "至少需要一页简历")
    user = "\n\n".join(f"[第{page.page}页]\n{page.text}" for page in pages)
    content = client.call(
        "extract", EXTRACT_SYSTEM, user, application_id=application_id, draft_id=draft_id
    )
    return ExtractionResult(_fields_from_payload(_decode(content), pages), client.origin)


def generate_questions(client, issues, *, application_id=None, draft_id=None):
    """Ask one question per pending field, skipping availability by default."""
    pending = []
    seen = set()
    for issue in issues:
        if not isinstance(issue, Issue):
            raise ValueError("issues must contain Issue values")
        key = FieldKey(issue.key)
        if key in seen:
            raise ValueError("Each field may appear only once")
        if issue.reason not in ("missing", "conflict", "requested"):
            raise ValueError("Invalid issue reason")
        if any(not isinstance(value, str) for value in issue.values):
            raise ValueError("Issue values must be text")
        seen.add(key)
        if issue.reason == "missing" and key == FieldKey.AVAILABILITY:
            continue
        pending.append(issue)
    if not pending:
        return []

    payload = {
        "issues": [
            {"key": issue.key.value, "reason": issue.reason, "values": list(issue.values)}
            for issue in pending
        ]
    }
    content = client.call(
        "question",
        QUESTION_SYSTEM,
        json.dumps(payload, ensure_ascii=False),
        application_id=application_id,
        draft_id=draft_id,
    )
    questions = _decode(content).get("questions")
    if not isinstance(questions, list) or not questions:
        raise AIOutputError("invalid_questions", "补问结果为空")

    expected = {issue.key for issue in pending}
    found = {}
    for item in questions:
        if not isinstance(item, dict):
            raise AIOutputError("invalid_question", "补问项格式无效")
        try:
            key = FieldKey(item.get("key"))
        except ValueError:
            raise AIOutputError("unknown_field", "补问返回了未知字段") from None
        if key not in expected or key in found:
            raise AIOutputError("unexpected_question", "补问字段重复或不在待核范围内")
        found[key] = Question(
            key=key,
            prompt=_clean_text(item.get("prompt"), "prompt"),
            origin=client.origin,
        )
    if set(found) != expected:
        raise AIOutputError("missing_question", "每个待核字段必须恰好一个问题")
    return [found[issue.key] for issue in pending]


def _clause(fact, phrasing):
    label = FIELD_LABELS[fact.key]
    if phrasing == "brief":
        return f"{label}：{fact.value}"
    return f"{label}为{fact.value}"


def build_summary(client, facts, *, job_title, application_id, draft_id=None):
    """Compose a sentence-traceable summary from confirmed, allowed facts."""
    job_title = _clean_text(job_title, "job_title")
    application_id = _clean_text(application_id, "application_id")
    if not facts:
        raise AIOutputError("invalid_facts", "摘要至少需要一个已确认事实")

    prepared = []
    by_id = {}
    seen_keys = set()
    for fact in facts:
        if not isinstance(fact, Fact):
            raise ValueError("facts must contain Fact values")
        fact_id = _clean_text(fact.id, "fact.id")
        if fact_id in by_id:
            raise ValueError("Fact IDs must be unique")
        key = FieldKey(fact.key)
        if key not in SUMMARY_KEYS:
            raise AIOutputError("forbidden_fact", "摘要不得包含姓名等禁显字段")
        if key in seen_keys:
            raise ValueError("Each field may contribute only one fact")
        value = _clean_text(fact.value, "fact.value")
        clean = Fact(id=fact_id, key=key, value=value)
        prepared.append(clean)
        by_id[fact_id] = clean
        seen_keys.add(key)

    payload = {
        "job_title": job_title,
        "facts": [
            {"id": fact.id, "key": fact.key.value, "value": fact.value}
            for fact in prepared
        ],
    }
    content = client.call(
        "summary",
        SUMMARY_SYSTEM,
        json.dumps(payload, ensure_ascii=False),
        draft_id=draft_id,
    )
    clauses = _decode(content).get("clauses")
    if not isinstance(clauses, list) or not clauses:
        raise AIOutputError("invalid_clauses", "摘要结果为空")

    referenced = set()
    ordered = []
    parts = []
    for clause in clauses:
        if not isinstance(clause, dict):
            raise AIOutputError("invalid_clause", "摘要句格式无效")
        fact_id = clause.get("fact_id")
        if not isinstance(fact_id, str) or fact_id not in by_id:
            raise AIOutputError("unknown_fact", "摘要引用了不存在的来源")
        if fact_id in referenced:
            raise AIOutputError("duplicate_fact", "同一来源被重复引用")
        phrasing = clause.get("phrasing")
        if phrasing not in ("brief", "full"):
            raise AIOutputError("invalid_phrasing", "摘要句式无效")
        referenced.add(fact_id)
        ordered.append(fact_id)
        parts.append(_clause(by_id[fact_id], phrasing))

    city_ids = {fact.id for fact in prepared if fact.key == FieldKey.CITY}
    if city_ids - referenced:
        raise AIOutputError("missing_city", "摘要漏写已确认的意向城市")

    text = (
        f"应聘编号：{application_id}；岗位：{job_title}。"
        + "；".join(parts)
        + "。待办：等待 HR 初筛。"
    )
    return SummaryResult(text=text, origin=client.origin, fact_ids=tuple(ordered))
