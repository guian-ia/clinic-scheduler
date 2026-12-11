from __future__ import annotations

import asyncio
import uuid
from unittest.mock import AsyncMock

import httpx
import pytest
from pydantic import ValidationError
from redis.exceptions import ConnectionError as RedisConnectionError

from app.config.settings import Settings
from app.core.errors import AppError, ServiceUnavailableError
from app.integrations.whatsapp import WhatsAppOtpAdapter
from app.schemas.public import PublicAppointmentCreateRequest, PublicOtpRequest
from app.services.otp import OtpService, compute_otp_hmac, compute_phone_hmac


class _InMemoryRedisForOtp:
    """Minimal async Redis stub supporting HSET/EXPIRE/DEL/EVAL for unit tests."""

    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.ttls: dict[str, int] = {}

    async def hset(self, key: str, mapping: dict[str, str]) -> int:
        self.hashes[key] = dict(mapping)
        return len(mapping)

    async def expire(self, key: str, ttl: int) -> bool:
        self.ttls[key] = ttl
        return True

    async def delete(self, key: str) -> int:
        existed = 1 if key in self.hashes else 0
        self.hashes.pop(key, None)
        self.ttls.pop(key, None)
        return existed

    async def eval(
        self,
        _script: str,
        _numkeys: int,
        key: str,
        expected_hmac: str,
        max_attempts_str: str,
    ) -> int:
        data = self.hashes.get(key)
        if not data:
            return 0
        attempts = int(data.get("attempts", "0")) + 1
        data["attempts"] = str(attempts)
        if attempts > int(max_attempts_str):
            self.hashes.pop(key, None)
            return -1
        stored = data.get("code_hmac", "")
        if len(stored) == len(expected_hmac) and stored == expected_hmac:
            self.hashes.pop(key, None)
            return 1
        if attempts >= int(max_attempts_str):
            self.hashes.pop(key, None)
        return 0


def test_public_otp_and_create_schemas_validate_phone_and_forbid_extra() -> None:
    with pytest.raises(ValidationError):
        PublicOtpRequest(
            phone_e164="11999990000",
            turnstile_token="tok-ok",
        )
    with pytest.raises(ValidationError):
        PublicOtpRequest.model_validate(
            {
                "phone_e164": "+5511999990000",
                "turnstile_token": "tok-ok",
                "clinic_id": str(uuid.uuid4()),
            }
        )
    with pytest.raises(ValidationError):
        PublicAppointmentCreateRequest.model_validate(
            {
                "professional_id": str(uuid.uuid4()),
                "service_id": str(uuid.uuid4()),
                "starts_at": "2027-06-07T12:00:00Z",
                "full_name": "Maria Silva",
                "phone_e164": "+5511999990000",
                "otp_code": "12ab56",
                "consent_booking": True,
            }
        )


def test_otp_hmac_secret_validation_in_production() -> None:
    from tests.unit.test_settings import _valid_prod_env

    env = _valid_prod_env()
    env["OTP_HMAC_SECRET"] = "short"
    with pytest.raises(ValidationError, match="OTP_HMAC_SECRET"):
        Settings(_env_file=None, **env)  # type: ignore[arg-type]

    env["OTP_HMAC_SECRET"] = env["JWT_SECRET"]
    with pytest.raises(ValidationError, match="JWT_SECRET"):
        Settings(_env_file=None, **env)  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_otp_service_valid_invalid_attempts_replay_and_cross_clinic() -> None:
    redis_stub = _InMemoryRedisForOtp()
    secret = b"S" * 64
    clinic_a = uuid.uuid4()
    clinic_b = uuid.uuid4()
    phone = "+5511999991111"

    svc = OtpService(redis_client=redis_stub, hmac_secret=secret)  # type: ignore[arg-type]
    code, redis_key = await svc.issue_otp(clinic_id=clinic_a, phone_e164=phone)

    assert len(code) == 6
    assert code.isdigit()
    assert phone not in redis_key
    assert redis_stub.ttls[redis_key] == 300
    assert redis_stub.hashes[redis_key]["code_hmac"] == compute_otp_hmac(
        secret, clinic_a, phone, code
    )
    assert redis_key == f"otp:{clinic_a}:{compute_phone_hmac(secret, clinic_a, phone)}"

    # Cross-clinic code fails
    with pytest.raises(AppError) as exc_cross:
        await svc.verify_and_consume_otp(clinic_id=clinic_b, phone_e164=phone, code=code)
    assert exc_cross.value.error_code == "invalid_or_expired_otp"

    # Valid code succeeds once and is consumed
    await svc.verify_and_consume_otp(clinic_id=clinic_a, phone_e164=phone, code=code)
    assert redis_key not in redis_stub.hashes

    # Replay fails
    with pytest.raises(AppError) as exc_replay:
        await svc.verify_and_consume_otp(clinic_id=clinic_a, phone_e164=phone, code=code)
    assert exc_replay.value.error_code == "invalid_or_expired_otp"

    # Exceeding 5 attempts invalidates OTP
    code2, key2 = await svc.issue_otp(clinic_id=clinic_a, phone_e164=phone)
    wrong = "000000" if code2 != "000000" else "999999"
    for _ in range(5):
        with pytest.raises(AppError):
            await svc.verify_and_consume_otp(clinic_id=clinic_a, phone_e164=phone, code=wrong)
    assert key2 not in redis_stub.hashes
    with pytest.raises(AppError):
        await svc.verify_and_consume_otp(clinic_id=clinic_a, phone_e164=phone, code=code2)


@pytest.mark.asyncio
async def test_otp_service_redis_failure_raises_503() -> None:
    fake_redis = AsyncMock()
    fake_redis.hset = AsyncMock(side_effect=RedisConnectionError("down"))
    fake_redis.eval = AsyncMock(side_effect=RedisConnectionError("down"))

    svc = OtpService(redis_client=fake_redis, hmac_secret=b"S" * 64)
    with pytest.raises(ServiceUnavailableError):
        await svc.issue_otp(clinic_id=uuid.uuid4(), phone_e164="+5511999991111")
    with pytest.raises(ServiceUnavailableError):
        await svc.verify_and_consume_otp(
            clinic_id=uuid.uuid4(), phone_e164="+5511999991111", code="123456"
        )


@pytest.mark.asyncio
async def test_whatsapp_otp_adapter_fail_closed_and_error_handling() -> None:
    # Missing credentials or template -> 503
    missing_creds = WhatsAppOtpAdapter(
        phone_number_id="",
        access_token="",
        template_name="otp_auth",
    )
    with pytest.raises(ServiceUnavailableError):
        await missing_creds.send_otp(
            clinic_name="Clínica A", phone_e164="+5511999991111", code="123456"
        )

    missing_tpl = WhatsAppOtpAdapter(
        phone_number_id="12345",
        access_token="secret-wa-token",
        template_name="",
    )
    with pytest.raises(ServiceUnavailableError):
        await missing_tpl.send_otp(
            clinic_name="Clínica A", phone_e164="+5511999991111", code="123456"
        )

    # 4xx / 5xx / timeout / connection error -> 503 without leaking token
    for status_code in (400, 500):
        transport = httpx.MockTransport(
            lambda _req, sc=status_code: httpx.Response(sc, json={"error": "bad"})
        )
        adapter = WhatsAppOtpAdapter(
            phone_number_id="12345",
            access_token="secret-wa-token",
            template_name="otp_auth",
            transport=transport,
        )
        with pytest.raises(ServiceUnavailableError) as exc_info:
            await adapter.send_otp(
                clinic_name="Clínica A", phone_e164="+5511999991111", code="123456"
            )
        assert "secret-wa-token" not in str(exc_info.value)

    def _raise_timeout(_req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    timeout_adapter = WhatsAppOtpAdapter(
        phone_number_id="12345",
        access_token="secret-wa-token",
        template_name="otp_auth",
        transport=httpx.MockTransport(_raise_timeout),
    )
    with pytest.raises(ServiceUnavailableError):
        await timeout_adapter.send_otp(
            clinic_name="Clínica A", phone_e164="+5511999991111", code="123456"
        )


@pytest.mark.asyncio
async def test_whatsapp_otp_adapter_sends_meta_payload_without_plus() -> None:
    captured: list[tuple[str, str, bytes]] = []

    def _ok(request: httpx.Request) -> httpx.Response:
        captured.append(
            (
                request.headers.get("authorization", ""),
                str(request.url),
                request.content,
            )
        )
        return httpx.Response(200, json={"messages": [{"id": "wamid.1"}]})

    adapter = WhatsAppOtpAdapter(
        phone_number_id="998877",
        access_token="secret-wa-token",
        template_name="otp_auth",
        transport=httpx.MockTransport(_ok),
    )
    await adapter.send_otp(
        clinic_name="Clínica A", phone_e164="+5511999991111", code="654321"
    )
    assert len(captured) == 1
    auth_header, url, body_bytes = captured[0]
    assert auth_header == "Bearer secret-wa-token"
    assert "/998877/messages" in url
    assert b'"to":"5511999991111"' in body_bytes
    assert b'"name":"otp_auth"' in body_bytes
    assert b'"code":"pt_BR"' in body_bytes
    assert b'"text":"654321"' in body_bytes


@pytest.mark.asyncio
async def test_otp_concurrent_verify_consumes_only_once() -> None:
    redis_stub = _InMemoryRedisForOtp()
    svc = OtpService(redis_client=redis_stub, hmac_secret=b"S" * 64)  # type: ignore[arg-type]
    cid = uuid.uuid4()
    phone = "+5511999991111"
    code, _ = await svc.issue_otp(clinic_id=cid, phone_e164=phone)

    async def _try() -> str:
        try:
            await svc.verify_and_consume_otp(clinic_id=cid, phone_e164=phone, code=code)
            return "ok"
        except AppError:
            return "rejected"

    results = await asyncio.gather(_try(), _try())
    assert sorted(results) == ["ok", "rejected"]
