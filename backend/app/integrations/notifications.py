from __future__ import annotations

import json
import os
import uuid
from collections.abc import Awaitable
from typing import Protocol

import redis.asyncio as aioredis


class NotificationPort(Protocol):
    """Decoupled notification port for Bloco 3D (OTP + creation dispatch)."""

    async def send_otp(
        self,
        *,
        clinic_name: str,
        phone_e164: str,
        code: str,
        clinic_id: uuid.UUID | None = None,
    ) -> None: ...

    async def notify_appointment_created(
        self,
        *,
        clinic_id: uuid.UUID,
        appointment_id: uuid.UUID,
        patient_phone_e164: str,
        patient_email: str | None,
        raw_token: str,
    ) -> None: ...


class FakeNotificationAdapter:
    """Development/test adapter that stores messages in memory and short-TTL Redis list."""

    def __init__(
        self,
        *,
        env: str | None = None,
        redis_client: aioredis.Redis | None = None,
        ttl_seconds: int = 300,
    ) -> None:
        resolved_env = (env if env is not None else os.getenv("ENV", "development")).strip().lower()
        if resolved_env not in ("development", "test"):
            raise RuntimeError(
                "FakeNotificationAdapter só pode ser utilizado em development ou test."
            )
        self._redis = redis_client
        self._ttl_seconds = ttl_seconds
        self.sent_otps: list[dict[str, str]] = []
        self.created_notifications: list[dict[str, str | None]] = []

    async def _push_dev_message(
        self,
        *,
        clinic_id: uuid.UUID | None,
        payload: dict[str, str | None],
    ) -> None:
        if self._redis is None or clinic_id is None:
            return
        key = f"dev:messages:{clinic_id}"
        lpush_res = self._redis.lpush(key, json.dumps(payload, ensure_ascii=False))
        if isinstance(lpush_res, Awaitable):
            await lpush_res
        ltrim_res = self._redis.ltrim(key, 0, 49)
        if isinstance(ltrim_res, Awaitable):
            await ltrim_res
        await self._redis.expire(key, self._ttl_seconds)

    async def send_otp(
        self,
        *,
        clinic_name: str,
        phone_e164: str,
        code: str,
        clinic_id: uuid.UUID | None = None,
    ) -> None:
        self.sent_otps.append(
            {
                "clinic_name": clinic_name,
                "phone_e164": phone_e164,
                "code": code,
            }
        )
        await self._push_dev_message(
            clinic_id=clinic_id,
            payload={
                "kind": "otp",
                "clinic_name": clinic_name,
                "phone_e164": phone_e164,
                "code": code,
            },
        )

    async def notify_appointment_created(
        self,
        *,
        clinic_id: uuid.UUID,
        appointment_id: uuid.UUID,
        patient_phone_e164: str,
        patient_email: str | None,
        raw_token: str,
    ) -> None:
        self.created_notifications.append(
            {
                "clinic_id": str(clinic_id),
                "appointment_id": str(appointment_id),
                "patient_phone_e164": patient_phone_e164,
                "patient_email": patient_email,
                "raw_token": raw_token,
            }
        )
        await self._push_dev_message(
            clinic_id=clinic_id,
            payload={
                "kind": "appointment_created",
                "appointment_id": str(appointment_id),
                "phone_e164": patient_phone_e164,
                "token": raw_token,
            },
        )
