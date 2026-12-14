from __future__ import annotations

import uuid

import httpx
import structlog

from app.core.errors import ServiceUnavailableError

logger = structlog.get_logger(__name__)

_WHATSAPP_TIMEOUT = httpx.Timeout(connect=2.0, read=5.0, write=2.0, pool=2.0)


class WhatsAppOtpAdapter:
    """Minimal synchronous Meta WhatsApp Cloud API adapter exclusively for OTP (ADR-033)."""

    def __init__(
        self,
        *,
        phone_number_id: str,
        access_token: str,
        template_name: str,
        language_code: str = "pt_BR",
        base_url: str = "https://graph.facebook.com/v21.0",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._phone_number_id = phone_number_id.strip()
        self._access_token = access_token.strip()
        self._template_name = template_name.strip()
        self._language_code = language_code.strip() or "pt_BR"
        self._base_url = base_url.rstrip("/")
        self._transport = transport

    async def send_otp(
        self,
        *,
        clinic_name: str,
        phone_e164: str,
        code: str,
        clinic_id: uuid.UUID | None = None,
    ) -> None:
        if not self._phone_number_id or not self._access_token or not self._template_name:
            logger.error("whatsapp_otp_not_configured_fail_closed")
            raise ServiceUnavailableError(
                "Envio de código de verificação indisponível no momento."
            )

        url = f"{self._base_url}/{self._phone_number_id}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "to": phone_e164.lstrip("+"),
            "type": "template",
            "template": {
                "name": self._template_name,
                "language": {"code": self._language_code},
                "components": [
                    {
                        "type": "body",
                        "parameters": [{"type": "text", "text": code}],
                    }
                ],
            },
        }
        headers = {
            "Authorization": f"Bearer {self._access_token}",
            "Content-Type": "application/json",
        }

        try:
            async with httpx.AsyncClient(
                timeout=_WHATSAPP_TIMEOUT,
                transport=self._transport,
            ) as client:
                response = await client.post(url, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            logger.error("whatsapp_otp_transport_failed", error_class=type(exc).__name__)
            raise ServiceUnavailableError(
                "Não foi possível enviar o código de verificação. Tente novamente."
            ) from exc

        if response.status_code < 200 or response.status_code >= 300:
            logger.error("whatsapp_otp_api_rejected", status_code=response.status_code)
            raise ServiceUnavailableError(
                "Não foi possível enviar o código de verificação. Tente novamente."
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
        # Bloco 3E will dispatch appointment notifications asynchronously via notification_outbox.
        return
