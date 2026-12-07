from enum import Enum
import json

from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

class AuditStatus(str, Enum):
    SUCCEEDED = "succeeded"
    REJECTED = "rejected"
    FAILED = "failed"


class AuthorizationDecision(str, Enum):
    ALLOWED = "allowed"
    DENIED = "denied"
    NOT_CHECKED = "not_checked"

@dataclass(frozen=True)
class ToolAuditEvent:

    tool_call_id: str
    tool_name: str

    authorization: AuthorizationDecision
    status: AuditStatus

    duration_ms: float

    argument_keys: tuple[str, ...]

    access_level: str | None = None
    result_type: str | None = None
    error_type: str | None = None
    error_code: str | None = None
    error_category: str | None = None

    timestamp: str = field(
        default_factory=lambda:
            datetime.now(timezone.utc).isoformat()
    )

    event_id: str = field(
        default_factory=lambda: str(uuid4())
    )

class ToolAuditLogger:

    def __init__(self, log_path: str | Path | None = None):

        self.log_path = (
            Path(log_path) if log_path is not None else None
        )

        self._events: list[ToolAuditEvent] = []

    @property
    def events(self) -> tuple[ToolAuditEvent, ...]:

        return tuple(self._events)

    def record(self, event: ToolAuditEvent) -> None:

        self._events.append(event)

        if self.log_path is not None:

            self.log_path.parent.mkdir(
                parents=True,
                exist_ok=True
            )

            with self.log_path.open(
                "a",
                encoding="utf-8"
            ) as file:

                file.write(
                    json.dumps(
                        asdict(event),
                        ensure_ascii=False
                    ) + "\n"
                )