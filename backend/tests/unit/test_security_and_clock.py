from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.clock import FixedClock
from app.core.errors import AuthenticationError
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    validate_password_strength,
    verify_password,
)

_TEST_SECRET = "s" * 64


def test_password_hash_and_strength_policy() -> None:
    with pytest.raises(ValueError):
        validate_password_strength("short")
    with pytest.raises(ValueError):
        validate_password_strength("password123")

    validate_password_strength("ClinicaForte#2026")
    hashed = hash_password("ClinicaForte#2026")
    assert hashed.startswith("$argon2id$")
    assert verify_password("ClinicaForte#2026", hashed) is True
    assert verify_password("wrong-password", hashed) is False


def test_jwt_validation() -> None:
    now = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    clock = FixedClock(now)
    user_id = uuid.uuid4()
    clinic_id = uuid.uuid4()
    prof_id = uuid.uuid4()

    token = create_access_token(
        user_id=user_id,
        role="professional",
        clinic_id=clinic_id,
        professional_id=prof_id,
        secret=_TEST_SECRET,
        expires_minutes=15,
        now=clock.now(),
    )
    claims = decode_access_token(token, secret=_TEST_SECRET, now=clock.now())
    assert claims.sub == user_id
    assert claims.role == "professional"
    assert claims.clinic_id == clinic_id
    assert claims.professional_id == prof_id

    # alg=none must be rejected
    alg_none = jwt.encode(
        {
            "sub": str(user_id),
            "role": "clinic_admin",
            "clinic_id": str(clinic_id),
            "jti": uuid.uuid4().hex,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(minutes=15)).timestamp()),
        },
        key="",
        algorithm="none",
    )
    with pytest.raises(AuthenticationError):
        decode_access_token(alg_none, secret=_TEST_SECRET, now=clock.now())

    # Expired token must be rejected
    with pytest.raises(AuthenticationError):
        decode_access_token(
            token,
            secret=_TEST_SECRET,
            now=now + timedelta(minutes=16),
        )

    # Invalid signature must be rejected
    with pytest.raises(AuthenticationError):
        decode_access_token(token, secret="z" * 64, now=clock.now())

    # Missing required claims (exp / jti) must be rejected
    missing_exp = jwt.encode(
        {
            "sub": str(user_id),
            "role": "clinic_admin",
            "clinic_id": str(clinic_id),
            "iat": int(now.timestamp()),
        },
        key=_TEST_SECRET,
        algorithm="HS256",
    )
    with pytest.raises(AuthenticationError):
        decode_access_token(missing_exp, secret=_TEST_SECRET, now=clock.now())
