from __future__ import annotations

import asyncio
import os
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.config.settings import clear_settings_cache, get_settings
from app.core.clock import FixedClock
from app.core.security import hash_password
from app.database.session import dispose_engines, platform_sessionmaker
from app.main import create_app
from app.models import Clinic, Plan, Professional, User

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_INTEGRATION_TESTS") != "1",
        reason="Set RUN_INTEGRATION_TESTS=1 with Docker Postgres/Redis running.",
    ),
]


async def _seed_clinic_and_user(
    *,
    role: str = "clinic_admin",
    active: bool = True,
    clinic_status: str = "ativa",
    password: str = "SenhaForte#2026",
) -> dict[str, str]:
    plan_id = uuid.uuid4()
    clinic_id = uuid.uuid4()
    user_id = uuid.uuid4()
    email = f"{role}-{str(user_id)[:8]}@clinica.dev"

    async with platform_sessionmaker() as session, session.begin():
        session.add(Plan(id=plan_id, name=f"plan-{plan_id}", price_cents=9900))
        await session.flush()
        session.add(
            Clinic(
                id=clinic_id,
                slug=f"c-{str(clinic_id)[:12]}",
                name="Clínica Teste",
                plan_id=plan_id,
                status=clinic_status,
            )
        )
        await session.flush()
        session.add(
            User(
                id=user_id,
                clinic_id=clinic_id,
                email=email,
                password_hash=hash_password(password),
                full_name="Usuário Teste",
                role=role,
                active=active,
            )
        )
        await session.flush()
        if role == "professional":
            prof_id = uuid.uuid4()
            session.add(
                Professional(
                    id=prof_id,
                    clinic_id=clinic_id,
                    user_id=user_id,
                    display_name="Prof Teste",
                )
            )
    return {
        "clinic_id": str(clinic_id),
        "user_id": str(user_id),
        "email": email,
        "password": password,
    }


async def test_login_success_and_generic_failure() -> None:
    seeded = await _seed_clinic_and_user()
    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            ok = await ac.post(
                "/api/v1/auth/login",
                json={"email": seeded["email"], "password": seeded["password"]},
            )
            assert ok.status_code == 200
            body = ok.json()
            assert body["token_type"] == "bearer"
            assert body["access_token"]
            assert "refresh_token=" in ok.headers.get("set-cookie", "")

            t0 = time.perf_counter()
            bad_pw = await ac.post(
                "/api/v1/auth/login",
                json={"email": seeded["email"], "password": "WrongPassword#999"},
            )
            dt_pw = time.perf_counter() - t0

            t1 = time.perf_counter()
            missing = await ac.post(
                "/api/v1/auth/login",
                json={
                    "email": f"nobody-{uuid.uuid4()}@clinica.dev",
                    "password": "WrongPassword#999",
                },
            )
            dt_missing = time.perf_counter() - t1

            assert bad_pw.status_code == 401
            assert missing.status_code == 401
            assert bad_pw.json()["code"] == missing.json()["code"] == "authentication_failed"
            assert bad_pw.json()["detail"] == missing.json()["detail"]
            # Dummy argon2 verify keeps response timings in the same order of magnitude
            assert max(dt_pw, dt_missing) < max(0.5, min(dt_pw, dt_missing) * 5)
    finally:
        await dispose_engines()


async def test_login_lockout() -> None:
    seeded = await _seed_clinic_and_user()
    t0 = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    clock = FixedClock(t0)

    from app.core.clock import get_clock

    app = create_app()
    app.dependency_overrides[get_clock] = lambda: clock
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            for _ in range(5):
                r = await ac.post(
                    "/api/v1/auth/login",
                    json={"email": seeded["email"], "password": "WrongPassword#999"},
                )
                assert r.status_code == 401

            # Even with valid password, locked for 15 min
            locked = await ac.post(
                "/api/v1/auth/login",
                json={"email": seeded["email"], "password": seeded["password"]},
            )
            assert locked.status_code == 401

            # Advance clock 16 min -> unlocks and resets counter
            clock.set(t0 + timedelta(minutes=16))
            unlocked = await ac.post(
                "/api/v1/auth/login",
                json={"email": seeded["email"], "password": seeded["password"]},
            )
            assert unlocked.status_code == 200
    finally:
        await dispose_engines()


async def test_inactive_user_cannot_login_and_jwt_rejected() -> None:
    seeded = await _seed_clinic_and_user(active=False)
    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.post(
                "/api/v1/auth/login",
                json={"email": seeded["email"], "password": seeded["password"]},
            )
            assert resp.status_code == 401

            # Even if a valid JWT were crafted for an inactive user, /auth/me rejects it
            token = jwt.encode(
                {
                    "sub": seeded["user_id"],
                    "role": "clinic_admin",
                    "clinic_id": seeded["clinic_id"],
                    "jti": uuid.uuid4().hex,
                    "iat": int(datetime.now(UTC).timestamp()),
                    "exp": int((datetime.now(UTC) + timedelta(minutes=10)).timestamp()),
                },
                get_settings().JWT_SECRET.get_secret_value(),
                algorithm="HS256",
            )
            me = await ac.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
            assert me.status_code == 401
    finally:
        await dispose_engines()


async def test_refresh_rotation_and_reuse_detection() -> None:
    seeded = await _seed_clinic_and_user()
    t0 = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
    clock = FixedClock(t0)

    from app.core.clock import get_clock

    app = create_app()
    app.dependency_overrides[get_clock] = lambda: clock
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            login = await ac.post(
                "/api/v1/auth/login",
                json={"email": seeded["email"], "password": seeded["password"]},
            )
            assert login.status_code == 200
            token_1 = login.cookies["refresh_token"]

            # Normal rotation
            r1 = await ac.post(
                "/api/v1/auth/refresh",
                headers={"X-Requested-With": "XMLHttpRequest"},
                cookies={"refresh_token": token_1},
            )
            assert r1.status_code == 200
            token_2 = r1.cookies["refresh_token"]
            assert token_2 != token_1

            # Reuse within 10s grace window -> 401 refresh_in_progress, family NOT revoked
            clock.set(t0 + timedelta(seconds=5))
            in_grace = await ac.post(
                "/api/v1/auth/refresh",
                headers={"X-Requested-With": "XMLHttpRequest"},
                cookies={"refresh_token": token_1},
            )
            assert in_grace.status_code == 401
            assert in_grace.json()["code"] == "refresh_in_progress"

            # token_2 still works because family was preserved
            r2 = await ac.post(
                "/api/v1/auth/refresh",
                headers={"X-Requested-With": "XMLHttpRequest"},
                cookies={"refresh_token": token_2},
            )
            assert r2.status_code == 200
            token_3 = r2.cookies["refresh_token"]

            # Reuse outside 10s grace window -> revokes entire family
            clock.set(t0 + timedelta(seconds=25))
            reused = await ac.post(
                "/api/v1/auth/refresh",
                headers={"X-Requested-With": "XMLHttpRequest"},
                cookies={"refresh_token": token_1},
            )
            assert reused.status_code == 401
            assert reused.json()["code"] == "refresh_reuse_detected"

            # token_3 is now revoked as part of the compromised family
            after_revoke = await ac.post(
                "/api/v1/auth/refresh",
                headers={"X-Requested-With": "XMLHttpRequest"},
                cookies={"refresh_token": token_3},
            )
            assert after_revoke.status_code == 401
    finally:
        await dispose_engines()


async def test_refresh_concurrent_requests() -> None:
    seeded = await _seed_clinic_and_user()
    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            login = await ac.post(
                "/api/v1/auth/login",
                json={"email": seeded["email"], "password": seeded["password"]},
            )
            token_1 = login.cookies["refresh_token"]

            resp_a, resp_b = await asyncio.gather(
                ac.post(
                    "/api/v1/auth/refresh",
                    headers={"X-Requested-With": "XMLHttpRequest"},
                    cookies={"refresh_token": token_1},
                ),
                ac.post(
                    "/api/v1/auth/refresh",
                    headers={"X-Requested-With": "XMLHttpRequest"},
                    cookies={"refresh_token": token_1},
                ),
            )
            statuses = sorted([resp_a.status_code, resp_b.status_code])
            assert statuses == [200, 401]
            winner = resp_a if resp_a.status_code == 200 else resp_b
            loser = resp_b if resp_a.status_code == 200 else resp_a
            assert loser.json()["code"] == "refresh_in_progress"

            # Family must remain intact and usable with the winner's new token
            follow_up = await ac.post(
                "/api/v1/auth/refresh",
                headers={"X-Requested-With": "XMLHttpRequest"},
                cookies={"refresh_token": winner.cookies["refresh_token"]},
            )
            assert follow_up.status_code == 200
    finally:
        await dispose_engines()


async def test_refresh_requires_custom_header_and_cookie_flags() -> None:
    seeded = await _seed_clinic_and_user()
    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            login = await ac.post(
                "/api/v1/auth/login",
                json={"email": seeded["email"], "password": seeded["password"]},
            )
            set_cookie = login.headers["set-cookie"].lower()
            assert "httponly" in set_cookie
            assert "samesite=strict" in set_cookie
            assert "path=/api/v1/auth" in set_cookie

            no_hdr_refresh = await ac.post(
                "/api/v1/auth/refresh",
                cookies={"refresh_token": login.cookies["refresh_token"]},
            )
            assert no_hdr_refresh.status_code == 403

            no_hdr_logout = await ac.post(
                "/api/v1/auth/logout",
                cookies={"refresh_token": login.cookies["refresh_token"]},
            )
            assert no_hdr_logout.status_code == 403

            logout_ok = await ac.post(
                "/api/v1/auth/logout",
                headers={"X-Requested-With": "XMLHttpRequest"},
                cookies={"refresh_token": login.cookies["refresh_token"]},
            )
            assert logout_ok.status_code == 204
    finally:
        await dispose_engines()


async def test_rate_limit_login_and_refresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RATE_LIMIT_LOGIN_IP_MAX", "3")
    monkeypatch.setenv("RATE_LIMIT_REFRESH_IP_MAX", "2")
    monkeypatch.setenv("TRUSTED_PROXIES", "127.0.0.1/32,::1/128")
    clear_settings_cache()

    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            login_ip = f"198.51.100.{int(uuid.uuid4().int % 200) + 10}"
            login_statuses: list[int] = []
            for _ in range(4):
                r = await ac.post(
                    "/api/v1/auth/login",
                    headers={"X-Forwarded-For": login_ip},
                    json={
                        "email": f"rl-{uuid.uuid4()}@clinica.dev",
                        "password": "WrongPassword#999",
                    },
                )
                login_statuses.append(r.status_code)
                if r.status_code == 429:
                    assert "retry-after" in r.headers
                    assert r.json()["code"] == "rate_limit_exceeded"
            assert 429 in login_statuses

            refresh_ip = f"198.51.100.{int(uuid.uuid4().int % 200) + 10}"
            refresh_429 = False
            for _ in range(3):
                rr = await ac.post(
                    "/api/v1/auth/refresh",
                    headers={
                        "X-Forwarded-For": refresh_ip,
                        "X-Requested-With": "XMLHttpRequest",
                    },
                )
                if rr.status_code == 429:
                    refresh_429 = True
                    assert "retry-after" in rr.headers
                    assert rr.json()["code"] == "rate_limit_exceeded"
            assert refresh_429 is True
    finally:
        await dispose_engines()


async def test_rls_isolation_via_api() -> None:
    clinic_a = await _seed_clinic_and_user()
    clinic_b = await _seed_clinic_and_user()
    app = create_app()
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            login_a = await ac.post(
                "/api/v1/auth/login",
                json={"email": clinic_a["email"], "password": clinic_a["password"]},
            )
            token_a = login_a.json()["access_token"]
            me_a = await ac.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {token_a}"},
            )
            assert me_a.status_code == 200
            assert me_a.json()["clinic_id"] == clinic_a["clinic_id"]
            assert me_a.json()["clinic_id"] != clinic_b["clinic_id"]

            # Forged token claiming clinic B for user A must fail under tenant RLS
            forged = jwt.encode(
                {
                    "sub": clinic_a["user_id"],
                    "role": "clinic_admin",
                    "clinic_id": clinic_b["clinic_id"],
                    "jti": uuid.uuid4().hex,
                    "iat": int(datetime.now(UTC).timestamp()),
                    "exp": int((datetime.now(UTC) + timedelta(minutes=10)).timestamp()),
                },
                get_settings().JWT_SECRET.get_secret_value(),
                algorithm="HS256",
            )
            forged_resp = await ac.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {forged}"},
            )
            assert forged_resp.status_code == 401
    finally:
        await dispose_engines()


async def test_create_super_admin_script() -> None:
    email = f"super-{str(uuid.uuid4())[:8]}@plataforma.dev"
    env = os.environ.copy()
    env["SUPER_ADMIN_EMAIL"] = email
    env["SUPER_ADMIN_PASSWORD"] = "SuperAdminForte#2026"

    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "scripts.create_super_admin",
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    _stdout, stderr = await proc.communicate()
    assert proc.returncode == 0, stderr.decode()

    # Duplicate email must fail cleanly
    dup = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "scripts.create_super_admin",
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    await dup.communicate()
    assert dup.returncode != 0

    async with platform_sessionmaker() as session:
        row = (
            await session.execute(
                text("SELECT role, clinic_id FROM users WHERE email = :email"),
                {"email": email},
            )
        ).one()
        assert row.role == "super_admin"
        assert row.clinic_id is None
    await dispose_engines()
