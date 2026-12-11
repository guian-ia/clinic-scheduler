from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from collections.abc import Awaitable

import redis.asyncio as aioredis
import structlog
from redis.exceptions import RedisError

from app.core.errors import AppError, ServiceUnavailableError

logger = structlog.get_logger(__name__)

OTP_TTL_SECONDS = 300
OTP_MAX_ATTEMPTS = 5

# Atomic Redis Lua script for OTP verification & single-use consumption:
# KEYS[1] = otp:{clinic_id}:{phone_hmac}
# ARGV[1] = expected code_hmac (64 hex chars)
# ARGV[2] = max attempts (5)
# Returns: 1 = verified & consumed, 0 = invalid/missing/expired, -1 = max attempts exceeded
_VERIFY_AND_CONSUME_OTP_LUA = """
local stored = redis.call('HGET', KEYS[1], 'code_hmac')
if not stored then
  return 0
end
local attempts = redis.call('HINCRBY', KEYS[1], 'attempts', 1)
local max_attempts = tonumber(ARGV[2])
if attempts > max_attempts then
  redis.call('DEL', KEYS[1])
  return -1
end
local expected = ARGV[1]
local diff = 0
if #stored ~= #expected then
  diff = 1
else
  for i = 1, #expected do
    if string.byte(stored, i) ~= string.byte(expected, i) then
      diff = diff + 1
    end
  end
end
if diff == 0 then
  redis.call('DEL', KEYS[1])
  return 1
end
if attempts >= max_attempts then
  redis.call('DEL', KEYS[1])
end
return 0
"""


def compute_phone_hmac(secret: bytes, clinic_id: uuid.UUID, phone_e164: str) -> str:
    """Compute domain-separated HMAC-SHA256 for Redis key indexing without plaintext PII."""
    msg = f"phone:v1:{clinic_id}:{phone_e164}".encode()
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


def compute_otp_hmac(secret: bytes, clinic_id: uuid.UUID, phone_e164: str, code: str) -> str:
    """Compute domain-separated HMAC-SHA256 for a 6-digit OTP code."""
    msg = f"otp:v1:{clinic_id}:{phone_e164}:{code}".encode()
    return hmac.new(secret, msg, hashlib.sha256).hexdigest()


class OtpService:
    """Redis-backed 6-digit OTP issuance and atomic single-use verification."""

    def __init__(self, *, redis_client: aioredis.Redis, hmac_secret: bytes) -> None:
        self._redis = redis_client
        self._hmac_secret = hmac_secret

    def build_redis_key(self, clinic_id: uuid.UUID, phone_e164: str) -> str:
        phone_hmac = compute_phone_hmac(self._hmac_secret, clinic_id, phone_e164)
        return f"otp:{clinic_id}:{phone_hmac}"

    async def issue_otp(self, *, clinic_id: uuid.UUID, phone_e164: str) -> tuple[str, str]:
        code = f"{secrets.randbelow(1_000_000):06d}"
        code_hmac = compute_otp_hmac(self._hmac_secret, clinic_id, phone_e164, code)
        key = self.build_redis_key(clinic_id, phone_e164)
        try:
            hset_res = self._redis.hset(
                key,
                mapping={"code_hmac": code_hmac, "attempts": "0"},
            )
            if isinstance(hset_res, Awaitable):
                await hset_res
            await self._redis.expire(key, OTP_TTL_SECONDS)
        except (RedisError, TimeoutError, OSError) as exc:
            logger.error("otp_redis_issue_failed", error_class=type(exc).__name__)
            raise ServiceUnavailableError(
                "Serviço de verificação temporariamente indisponível."
            ) from exc
        return code, key

    async def delete_otp(self, *, clinic_id: uuid.UUID, phone_e164: str) -> None:
        key = self.build_redis_key(clinic_id, phone_e164)
        try:
            await self._redis.delete(key)
        except (RedisError, TimeoutError, OSError) as exc:
            logger.warning("otp_redis_cleanup_failed", error_class=type(exc).__name__)

    async def verify_and_consume_otp(
        self,
        *,
        clinic_id: uuid.UUID,
        phone_e164: str,
        code: str,
    ) -> None:
        key = self.build_redis_key(clinic_id, phone_e164)
        expected_hmac = compute_otp_hmac(self._hmac_secret, clinic_id, phone_e164, code)
        try:
            result = await self._redis.eval(  # type: ignore[misc]
                _VERIFY_AND_CONSUME_OTP_LUA,
                1,
                key,
                expected_hmac,
                str(OTP_MAX_ATTEMPTS),
            )
        except (RedisError, TimeoutError, OSError) as exc:
            logger.error("otp_redis_verify_failed", error_class=type(exc).__name__)
            raise ServiceUnavailableError(
                "Serviço de verificação temporariamente indisponível."
            ) from exc

        if int(result) != 1:
            raise AppError(
                "Código de verificação inválido ou expirado.",
                status_code=422,
                error_code="invalid_or_expired_otp",
                title="Código OTP inválido ou expirado",
            )
