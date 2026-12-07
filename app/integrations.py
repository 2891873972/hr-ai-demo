from collections import deque
from dataclasses import dataclass
from threading import Lock
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime

from .contracts import Contract, ID, Stage, Text, Version


SyncState = Literal["pending", "sending", "succeeded", "failed", "unknown", "superseded"]


class SyncView(Contract):
    id: ID
    platform: Literal["wecom", "tencent"]
    mode: Literal["live", "simulation"]
    state: SyncState
    attempted_at: AwareDatetime | None
    error_code: str | None


class Message(Contract):
    application_id: ID
    body: str
    at: AwareDatetime


class LedgerRow(Contract):
    application_id: ID
    job_title: Text
    stage: Stage
    owner_id: ID
    updated_at: AwareDatetime
    remark: Text | None
    version: Version


class SimulationView(Contract):
    messages: list[Message]
    rows: list[LedgerRow]


@dataclass(frozen=True)
class Receipt:
    state: Literal["succeeded", "failed", "unknown"]
    error_code: str | None = None


class SimulationPlatform:
    """In-memory stand-in for WeCom and Tencent Docs. It never uses the network."""

    def __init__(self):
        self._lock = Lock()
        self._wecom_receipts = deque()
        self._tencent_receipts = deque()
        self.messages = []
        self.rows = {}
        self.calls = {"wecom": 0, "tencent": 0}

    def script(self, platform, *states):
        """Queue scripted receipts for the next simulated requests."""
        if platform not in ("wecom", "tencent"):
            raise ValueError("Unknown platform")
        receipts = self._wecom_receipts if platform == "wecom" else self._tencent_receipts
        with self._lock:
            receipts.extend(states)

    def _receipt(self, platform):
        receipts = self._wecom_receipts if platform == "wecom" else self._tencent_receipts
        state = receipts.popleft() if receipts else "succeeded"
        return Receipt(state)

    def send_wecom(self, application_id, job_id, body, at):
        with self._lock:
            self.calls["wecom"] += 1
            receipt = self._receipt("wecom")
            if receipt.state == "succeeded":
                self.messages.append(
                    {"application_id": application_id, "job_id": job_id, "body": body, "at": at}
                )
            return receipt

    def sync_tencent(self, payload, at):
        with self._lock:
            self.calls["tencent"] += 1
            receipt = self._receipt("tencent")
            if receipt.state != "succeeded":
                return receipt
            key = payload["application_id"]
            existing = self.rows.get(key)
            if existing is None:
                self.rows[key] = {
                    "record_id": uuid4().hex,
                    "application_id": key,
                    "job_id": payload["job_id"],
                    "job_title": payload["job_title"],
                    "stage": payload["stage"],
                    "owner_id": payload["owner_id"],
                    "updated_at": payload["updated_at"],
                    "version": payload["version"],
                    "remark": None,
                }
            else:
                for field in ("job_id", "job_title", "stage", "owner_id", "updated_at", "version"):
                    existing[field] = payload[field]
            return receipt

    def ledger_rows(self):
        with self._lock:
            return [dict(row) for row in sorted(self.rows.values(), key=lambda row: row["application_id"])]

    def get_row(self, application_id):
        with self._lock:
            row = self.rows.get(application_id)
            return dict(row) if row else None

    def set_remark(self, application_id, remark):
        with self._lock:
            row = self.rows.get(application_id)
            if row is None:
                return None
            row["remark"] = remark
            return dict(row)

    def visible_messages(self, job_ids):
        with self._lock:
            return [
                {"application_id": message["application_id"], "body": message["body"], "at": message["at"]}
                for message in self.messages
                if message["job_id"] in job_ids
            ]
