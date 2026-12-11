from __future__ import annotations

import uuid
from typing import Protocol


class NotificationPort(Protocol):
    """Decoupled notification port for Bloco 3D (OTP + creation dispatch)."""

    async def send_otp(self, *, clinic_name: str, phone_e164: str, code: str) -> None: ...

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
    """In-memory adapter for development and tests (never logs OTP, phone, or tokens)."""

    def __init__(self) -> None:
        self.sent_otps: list[dict[str, str]] = []
        self.created_notifications: list[dict[str, str | None]] = []

    async def send_otp(self, *, clinic_name: str, phone_e164: str, code: str) -> None:
        self.sent_otps.append(
            {
                "clinic_name": clinic_name,
                "phone_e164": phone_e164,
                "code": code,
            }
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
