from enum import StrEnum
from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field as Rule,
    StringConstraints,
    model_validator,
)


ID = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1)]
Text = Annotated[
    str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=500)
]
Version = Annotated[int, Rule(strict=True, ge=0)]
PageNumber = Annotated[int, Rule(strict=True, gt=0)]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Role(StrEnum):
    CANDIDATE = "candidate"
    HR = "hr"
    INTERVIEWER = "interviewer"
    MANAGER = "manager"


class Stage(StrEnum):
    SCREENING = "screening"
    SUPPLEMENT = "supplement"
    ASSESSMENT = "assessment"
    FIRST_INTERVIEW = "first_interview"
    FINAL_INTERVIEW = "final_interview"
    NEGOTIATION = "negotiation"
    OFFER_PENDING = "offer_pending"
    ACCEPTED = "accepted"
    DECLINED = "declined"
    CLOSED = "closed"


class FieldKey(StrEnum):
    NAME = "name"
    SCHOOL = "school"
    DEGREE = "degree"
    MAJOR = "major"
    DIRECTION = "direction"
    CITY = "city"
    AVAILABILITY = "availability"


class Source(Contract):
    kind: Literal["text", "ocr", "answer", "profile"]
    page: PageNumber | None
    quote: Text
    value: Text

    @model_validator(mode="after")
    def check_page(self):
        if (self.kind in ("text", "ocr")) != (self.page is not None):
            raise ValueError("Only text and OCR sources have a page number")
        return self


class Field(Contract):
    key: FieldKey
    value: Text | None
    state: Literal["extracted", "missing", "conflict", "confirmed", "withheld"]
    sources: list[Source]

    @model_validator(mode="after")
    def check_value(self):
        has_value = self.state in ("extracted", "confirmed")
        if has_value != (self.value is not None):
            raise ValueError("Extracted and confirmed fields require a value")
        if has_value and not any(source.value == self.value for source in self.sources):
            raise ValueError("The field value requires a matching source")
        return self


class Question(Contract):
    key: FieldKey
    prompt: Text
    origin: Literal["api", "replay", "manual"]


class Draft(Contract):
    id: ID
    version: Version
    job_id: ID
    application_id: ID | None
    extraction_origin: Literal["api", "replay", "manual"] | None
    step: Literal[
        "queued", "reading", "extracting", "questioning", "review", "error", "confirmed"
    ]
    fields: list[Field]
    questions: list[Question]
    error_code: str | None


class Offer(Contract):
    batch: ID
    sent_at: AwareDatetime
    deadline: AwareDatetime
    status: Literal["pending", "accepted", "declined"]
    answered_at: AwareDatetime | None
    simulated: Literal[True]


class Application(Contract):
    id: ID
    job_id: ID
    owner_id: ID
    stage: Stage
    version: Version
    next_action: Text | None
    updated_at: AwareDatetime
    offer: Offer | None


class History(Contract):
    actor_id: ID
    role: Role
    action: ID
    from_stage: Annotated[Stage | None, Rule(alias="from")]
    to: Stage
    at: AwareDatetime
    note: Text | None


class Invite(Contract):
    action: Literal["invite"]
    version: Version


class RequestInfo(Contract):
    action: Literal["request_info"]
    version: Version
    keys: Annotated[list[FieldKey], Rule(min_length=1)]
    note: Text

    @model_validator(mode="after")
    def check_keys(self):
        if len(set(self.keys)) != len(self.keys):
            raise ValueError("Requested fields must be unique")
        return self


class Close(Contract):
    action: Literal["close"]
    version: Version
    note: Text


ScreeningAction = Annotated[Invite | RequestInfo | Close, Rule(discriminator="action")]
