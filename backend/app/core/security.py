from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.errors import AuthenticationError

_PASSWORD_HASHER = PasswordHasher()
# Precomputed dummy argon2id hash used when login email does not exist (timing equalization).
_DUMMY_PASSWORD_HASH = _PASSWORD_HASHER.hash("dummy-timing-equalization-password")

_COMMON_BREACHED_PASSWORDS = frozenset(
    {
        "1234567890",
        "123456789012",
        "password123",
        "password1234",
        "qwerty1234",
        "qwertyuiop",
        "admin12345",
        "changeme123",
        "letmein123",
        "welcome123",
        "clinica123",
        "senha12345",
    }
)


@dataclass(frozen=True)
class TokenClaims:
    """Validated JWT access token claims."""

    sub: uuid.UUID
    role: str
    clinic_id: uuid.UUID | None
    professional_id: uuid.UUID | None
    jti: str
    iat: datetime
    exp: datetime


def validate_password_strength(password: str) -> None:
    """Enforce minimum length (>= 10) and reject common breached passwords."""
    if len(password) < 10:
        raise ValueError("A senha deve ter pelo menos 10 caracteres.")
    if len(password) > 128:
        raise ValueError("A senha deve ter no máximo 128 caracteres.")
    if password.strip().lower() in _COMMON_BREACHED_PASSWORDS:
        raise ValueError("A senha escolhida é muito comum e insegura.")


def hash_password(password: str) -> str:
    """Hash password using argon2id."""
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify plaintext password against an argon2id hash."""
    try:
        return bool(_PASSWORD_HASHER.verify(password_hash, password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def verify_dummy_password(password: str) -> None:
    """Spend argon2id verification time when an account does not exist."""
    verify_password(password, _DUMMY_PASSWORD_HASH)


def create_access_token(
    *,
    user_id: uuid.UUID,
    role: str,
    clinic_id: uuid.UUID | None,
    secret: str,
    professional_id: uuid.UUID | None = None,
    expires_minutes: int = 15,
    now: datetime | None = None,
) -> str:
    """Issue a signed HS256 JWT access token."""
    issued_at = now or datetime.now(UTC)
    expires_at = issued_at + timedelta(minutes=expires_minutes)
    payload: dict[str, object] = {
        "sub": str(user_id),
        "role": role,
        "clinic_id": str(clinic_id) if clinic_id is not None else None,
        "jti": uuid.uuid4().hex,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    if professional_id is not None:
        payload["professional_id"] = str(professional_id)
    return jwt.encode(payload, secret, algorithm="HS256")


def decode_access_token(
    token: str,
    *,
    secret: str,
    now: datetime | None = None,
) -> TokenClaims:
    """Validate HS256 JWT signature, algorithm, required claims, and expiration."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise AuthenticationError("Token de acesso inválido.") from exc

    if header.get("alg") != "HS256":
        raise AuthenticationError("Algoritmo de token não permitido.")

    try:
        raw = jwt.decode(
            token,
            secret,
            algorithms=["HS256"],
            options={
                "require": ["exp", "iat", "sub", "role", "jti"],
                "verify_exp": False,
            },
        )
    except jwt.PyJWTError as exc:
        raise AuthenticationError("Token de acesso inválido.") from exc

    if not isinstance(raw, dict):
        raise AuthenticationError("Token de acesso inválido.")

    current_ts = (now or datetime.now(UTC)).timestamp()
    exp_val = raw.get("exp")
    iat_val = raw.get("iat")
    if not isinstance(exp_val, int | float) or not isinstance(iat_val, int | float):
        raise AuthenticationError("Token de acesso inválido.")
    if exp_val <= current_ts:
        raise AuthenticationError("Token de acesso expirado.")

    try:
        sub = uuid.UUID(str(raw["sub"]))
        raw_clinic = raw.get("clinic_id")
        clinic_id = uuid.UUID(str(raw_clinic)) if raw_clinic is not None else None
        raw_prof = raw.get("professional_id")
        prof_id = uuid.UUID(str(raw_prof)) if raw_prof is not None else None
        role = str(raw["role"])
        jti = str(raw["jti"])
    except (ValueError, KeyError) as exc:
        raise AuthenticationError("Claims de token inválidas.") from exc

    if not role or not jti:
        raise AuthenticationError("Claims de token inválidas.")

    return TokenClaims(
        sub=sub,
        role=role,
        clinic_id=clinic_id,
        professional_id=prof_id,
        jti=jti,
        iat=datetime.fromtimestamp(float(iat_val), tz=UTC),
        exp=datetime.fromtimestamp(float(exp_val), tz=UTC),
    )


def generate_refresh_token() -> str:
    """Generate a 256-bit cryptographically random opaque refresh token."""
    return secrets.token_urlsafe(32)


def hash_refresh_token(raw_token: str) -> str:
    """Compute SHA-256 hex digest of an opaque refresh token."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def hash_email_for_audit(email: str) -> str:
    """Return a non-reversible truncated SHA-256 digest of a normalized email for audit logs."""
    normalized = email.strip().lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
