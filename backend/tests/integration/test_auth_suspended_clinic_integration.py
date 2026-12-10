from __future__ import annotations

import os
import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select, update

from app.core.rbac import Role
from app.core.security import hash_password
from app.database.session import dispose_engines, platform_sessionmaker
from app.main import create_app
from app.models import Clinic, Plan, RefreshToken, User

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_INTEGRATION_TESTS") != "1",
        reason="Set RUN_INTEGRATION_TESTS=1 with Docker Postgres/Redis running.",
    ),
]


async def test_suspended_clinic_blocks_login_refresh_and_me() -> None:
    password = "TestPassword#2026"
    pw_hash = hash_password(password)
    suffix = uuid.uuid4().hex[:8]
    plan_id = uuid.uuid4()
    active_cid = uuid.uuid4()
    trial_cid = uuid.uuid4()
    susp_cid = uuid.uuid4()

    active_email = f"active-{suffix}@clinica.dev"
    trial_email = f"trial-{suffix}@clinica.dev"
    susp_email = f"susp-{suffix}@clinica.dev"
    super_email = f"super-{suffix}@clinica.dev"

    async with platform_sessionmaker() as session, session.begin():
        session.add(Plan(id=plan_id, name=f"Plan-{suffix}", price_cents=9900))
        await session.flush()
        session.add_all(
            [
                Clinic(
                    id=active_cid,
                    slug=f"ativa-{suffix}",
                    name="Ativa",
                    plan_id=plan_id,
                    status="ativa",
                ),
                Clinic(
                    id=trial_cid,
                    slug=f"trial-{suffix}",
                    name="Trial",
                    plan_id=plan_id,
                    status="trial",
                ),
                Clinic(
                    id=susp_cid,
                    slug=f"susp-{suffix}",
                    name="Suspensa",
                    plan_id=plan_id,
                    status="suspensa",
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                User(
                    clinic_id=active_cid,
                    email=active_email,
                    password_hash=pw_hash,
                    full_name="Admin Ativa",
                    role=Role.CLINIC_ADMIN.value,
                    active=True,
                ),
                User(
                    clinic_id=trial_cid,
                    email=trial_email,
                    password_hash=pw_hash,
                    full_name="Admin Trial",
                    role=Role.CLINIC_ADMIN.value,
                    active=True,
                ),
                User(
                    clinic_id=susp_cid,
                    email=susp_email,
                    password_hash=pw_hash,
                    full_name="Admin Suspensa",
                    role=Role.CLINIC_ADMIN.value,
                    active=True,
                ),
                User(
                    clinic_id=None,
                    email=super_email,
                    password_hash=pw_hash,
                    full_name="Super Admin",
                    role=Role.SUPER_ADMIN.value,
                    active=True,
                ),
            ]
        )

    app = create_app()
    try:
        async with (
            app.router.lifespan_context(app),
            AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client,
        ):
            # a) Login com senha correta em clinica suspensa e recusado sem tokens/cookie
            r_susp = await client.post(
                "/api/v1/auth/login",
                json={"email": susp_email, "password": password},
            )
            assert r_susp.status_code == 403
            assert r_susp.json()["code"] == "clinic_suspended"
            assert "access_token" not in r_susp.json()
            assert "refresh_token" not in r_susp.cookies

            # b) Login em clinica ativa e trial retorna 200 (client separado para a ativa)
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://testserver",
            ) as active_client:
                r_active = await active_client.post(
                    "/api/v1/auth/login",
                    json={"email": active_email, "password": password},
                )
                assert r_active.status_code == 200
                active_token = r_active.json()["access_token"]
                refresh_cookie = r_active.cookies["refresh_token"]

                r_trial = await client.post(
                    "/api/v1/auth/login",
                    json={"email": trial_email, "password": password},
                )
                assert r_trial.status_code == 200

                # c) Senha errada em clinica suspensa retorna exatamente o mesmo 401 generico
                r_bad_susp = await client.post(
                    "/api/v1/auth/login",
                    json={"email": susp_email, "password": "WrongPassword#123"},
                )
                r_bad_active = await client.post(
                    "/api/v1/auth/login",
                    json={"email": active_email, "password": "WrongPassword#123"},
                )
                assert r_bad_susp.status_code == 401
                assert r_bad_active.status_code == 401
                assert r_bad_susp.json()["code"] == r_bad_active.json()["code"]
                assert r_bad_susp.json()["detail"] == r_bad_active.json()["detail"]

                # d/e) Suspende a clinica ativa e verifica refresh, /me e /patients
                async with platform_sessionmaker() as session, session.begin():
                    await session.execute(
                        update(Clinic).where(Clinic.id == active_cid).values(status="suspensa")
                    )

                r_refresh = await active_client.post(
                    "/api/v1/auth/refresh",
                    headers={"X-Requested-With": "XMLHttpRequest"},
                    cookies={"refresh_token": refresh_cookie},
                )
                assert r_refresh.status_code == 403, (
                    f"status={r_refresh.status_code} body={r_refresh.text} "
                    f"cookies={dict(r_refresh.cookies)}"
                )
                assert r_refresh.json()["code"] == "clinic_suspended"

                r_me = await active_client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {active_token}"},
                )
                assert r_me.status_code == 403
                assert r_me.json()["code"] == "clinic_suspended"

                r_patients = await active_client.get(
                    "/api/v1/patients",
                    headers={"Authorization": f"Bearer {active_token}"},
                )
                assert r_patients.status_code == 403
                assert r_patients.json()["code"] == "clinic_suspended"

            # f) Super admin continua logando normalmente
            r_super = await client.post(
                "/api/v1/auth/login",
                json={"email": super_email, "password": password},
            )
            assert r_super.status_code == 200
            assert "access_token" in r_super.json()
    finally:
        async with platform_sessionmaker() as session, session.begin():
            user_ids = (
                await session.execute(
                    select(User.id).where(
                        User.email.in_([active_email, trial_email, susp_email, super_email])
                    )
                )
            ).scalars().all()
            if user_ids:
                await session.execute(
                    delete(RefreshToken).where(RefreshToken.user_id.in_(user_ids))
                )
            await session.execute(
                delete(User).where(
                    User.email.in_([active_email, trial_email, susp_email, super_email])
                )
            )
            await session.execute(
                delete(Clinic).where(Clinic.id.in_([active_cid, trial_cid, susp_cid]))
            )
            await session.execute(delete(Plan).where(Plan.id == plan_id))
        await dispose_engines()
