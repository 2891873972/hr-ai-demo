from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import Field as Rule, TypeAdapter, model_validator

from .contracts import Contract, FieldKey, Role, Stage, Text, Version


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


class AssessmentPass(Contract):
    action: Literal["assessment_pass"]
    version: Version
    note: Text


class TechnicalFeedback(Contract):
    action: Literal["technical_feedback"]
    version: Version
    note: Text


class HrFeedback(Contract):
    action: Literal["hr_feedback"]
    version: Version
    note: Text


class Advance(Contract):
    action: Literal["advance"]
    version: Version


class FinalPass(Contract):
    action: Literal["final_pass"]
    version: Version
    note: Text


WorkflowAction = Annotated[
    Invite
    | RequestInfo
    | Close
    | AssessmentPass
    | TechnicalFeedback
    | HrFeedback
    | Advance
    | FinalPass,
    Rule(discriminator="action"),
]
WORKFLOW_ACTION = TypeAdapter(WorkflowAction)
FEEDBACK_ACTIONS = frozenset({"technical_feedback", "hr_feedback"})


@dataclass(frozen=True)
class Transition:
    roles: frozenset
    to: Stage
    next_action: str | None
    todo_kind: str | None
    owner: str = "owner"
    requires_feedback: bool = False


_TRANSITIONS = {
    (Stage.SCREENING, "invite"): Transition(
        frozenset({Role.HR}), Stage.ASSESSMENT, "等待测评结果", "assessment"
    ),
    (Stage.SCREENING, "request_info"): Transition(
        frozenset({Role.HR}), Stage.SUPPLEMENT, "等待候选人补充资料", "supplement", "candidate"
    ),
    (Stage.SCREENING, "close"): Transition(frozenset({Role.HR}), Stage.CLOSED, None, None),
    (Stage.ASSESSMENT, "assessment_pass"): Transition(
        frozenset({Role.HR}), Stage.FIRST_INTERVIEW, "等待人工初面反馈", "first_interview"
    ),
    (Stage.ASSESSMENT, "close"): Transition(frozenset({Role.HR}), Stage.CLOSED, None, None),
    (Stage.FIRST_INTERVIEW, "technical_feedback"): Transition(
        frozenset({Role.INTERVIEWER}), Stage.FIRST_INTERVIEW, "等待人工初面反馈", "first_interview"
    ),
    (Stage.FIRST_INTERVIEW, "hr_feedback"): Transition(
        frozenset({Role.HR}), Stage.FIRST_INTERVIEW, "等待人工初面反馈", "first_interview"
    ),
    (Stage.FIRST_INTERVIEW, "advance"): Transition(
        frozenset({Role.HR}), Stage.FINAL_INTERVIEW, "等待主管终面", "final_interview",
        requires_feedback=True,
    ),
    (Stage.FIRST_INTERVIEW, "close"): Transition(frozenset({Role.HR}), Stage.CLOSED, None, None),
    (Stage.FINAL_INTERVIEW, "final_pass"): Transition(
        frozenset({Role.MANAGER}), Stage.NEGOTIATION, "等待谈薪确认", "negotiation"
    ),
    (Stage.FINAL_INTERVIEW, "close"): Transition(
        frozenset({Role.MANAGER}), Stage.CLOSED, None, None
    ),
}


def transition(stage, action):
    """Return the allowed transition for a stage and action, or None."""
    return _TRANSITIONS.get((Stage(stage), action))


def feedback_complete(conn, application_id):
    """Check that both interview feedbacks exist since entering the first interview."""
    entry = conn.execute(
        """SELECT MAX(version) FROM application_history
           WHERE application_id = ? AND to_stage = ? AND COALESCE(from_stage, '') != ?""",
        (application_id, Stage.FIRST_INTERVIEW.value, Stage.FIRST_INTERVIEW.value),
    ).fetchone()[0]
    if entry is None:
        return False
    actions = {
        row[0]
        for row in conn.execute(
            """SELECT DISTINCT action FROM application_history
               WHERE application_id = ? AND version > ?""",
            (application_id, entry),
        )
    }
    return FEEDBACK_ACTIONS <= actions
