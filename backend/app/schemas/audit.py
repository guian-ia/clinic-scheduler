from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, field_validator


class AuditLogResponse(BaseModel):
    """Sanitized clinic audit log entry (§8, §9.3)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    clinic_id: uuid.UUID | None
    actor_user_id: uuid.UUID | None
    actor_type: str
    action: str
    entity: str
    entity_id: uuid.UUID | None
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    ip: str | None
    request_id: str | None
    created_at: datetime

    @field_validator("ip", mode="before")
    @classmethod
    def _coerce_ip(cls, value: object) -> str | None:
        return str(value) if value is not None else None
