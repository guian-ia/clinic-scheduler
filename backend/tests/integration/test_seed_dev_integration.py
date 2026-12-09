from __future__ import annotations

from datetime import date, timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text

from app.database.session import platform_sessionmaker, tenant_sessionmaker
from app.main import create_app
from app.models import (
    Clinic,
    Patient,
    PatientConsent,
    Plan,
    Professional,
    Room,
    ScheduleBlock,
    Service,
    Specialty,
    User,
    WorkingHour,
)
from scripts.seed_dev import run_seed


def _next_monday_iso() -> str:
    today = date.today()
    days_ahead = (0 - today.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return (today + timedelta(days=days_ahead)).isoformat()


@pytest.mark.integration
async def test_seed_dev_idempotency_isolation_and_api_flows(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seed_secret = "DevSeed#2026Integracao"
    monkeypatch.setenv("ENV", "test")
    monkeypatch.setenv("SEED_PASSWORD", seed_secret)

    first_counts = await run_seed()
    second_counts = await run_seed()

    assert first_counts == second_counts
    assert first_counts["plans"] >= 3
    assert first_counts["clinics"] >= 3
    assert first_counts["vida_plena_patients"] == 25
    assert first_counts["odonto_patients"] == 10

    captured = capsys.readouterr()
    assert seed_secret not in captured.out
    assert seed_secret not in captured.err

    async with platform_sessionmaker() as platform_session:
        vida_plena = (
            await platform_session.execute(
                select(Clinic).where(Clinic.slug == "vida-plena")
            )
        ).scalar_one()
        odonto = (
            await platform_session.execute(
                select(Clinic).where(Clinic.slug == "odonto-sorriso")
            )
        ).scalar_one()
        horizonte = (
            await platform_session.execute(
                select(Clinic).where(Clinic.slug == "horizonte")
            )
        ).scalar_one()

        assert vida_plena.status == "ativa"
        assert odonto.status == "trial"
        assert odonto.timezone == "America/Manaus"
        assert horizonte.status == "suspensa"

        assert (
            await platform_session.scalar(
                select(func.count()).select_from(Plan)
            )
        ) == 3
        assert (
            await platform_session.scalar(
                select(func.count())
                .select_from(User)
                .where(User.clinic_id == vida_plena.id)
            )
        ) == 4
        assert (
            await platform_session.scalar(
                select(func.count())
                .select_from(Specialty)
                .where(Specialty.clinic_id == vida_plena.id)
            )
        ) == 3
        assert (
            await platform_session.scalar(
                select(func.count())
                .select_from(Professional)
                .where(Professional.clinic_id == vida_plena.id)
            )
        ) == 3
        assert (
            await platform_session.scalar(
                select(func.count())
                .select_from(Service)
                .where(Service.clinic_id == vida_plena.id)
            )
        ) == 4
        assert (
            await platform_session.scalar(
                select(func.count())
                .select_from(Room)
                .where(Room.clinic_id == vida_plena.id)
            )
        ) == 3
        assert (
            await platform_session.scalar(
                select(func.count())
                .select_from(WorkingHour)
                .where(WorkingHour.clinic_id == vida_plena.id)
            )
        ) == 22
        assert (
            await platform_session.scalar(
                select(func.count())
                .select_from(ScheduleBlock)
                .where(ScheduleBlock.clinic_id == vida_plena.id)
            )
        ) >= 1
        assert (
            await platform_session.scalar(
                select(func.count())
                .select_from(PatientConsent)
                .where(PatientConsent.clinic_id == vida_plena.id)
            )
        ) >= 15

    # RLS isolation check as app_user scoped to Vida Plena
    async with tenant_sessionmaker() as tenant_session:
        await tenant_session.execute(
            text("SELECT set_config('app.clinic_id', :cid, false)"),
            {"cid": str(vida_plena.id)},
        )
        visible_patients = (
            await tenant_session.execute(select(Patient))
        ).scalars().all()
        assert len(visible_patients) == 25
        assert all(p.clinic_id == vida_plena.id for p in visible_patients)
        assert all(p.birth_date_enc is not None for p in visible_patients)

    # Real FastAPI endpoint checks
    app = create_app()
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            # 1. Login admin@vidaplena.dev -> /auth/me
            login_admin = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@vidaplena.dev", "password": seed_secret},
            )
            assert login_admin.status_code == 200
            admin_token = login_admin.json()["access_token"]

            me_admin = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert me_admin.status_code == 200
            assert me_admin.json()["clinic_id"] == str(vida_plena.id)
            assert me_admin.json()["role"] == "clinic_admin"

            # 2. Login dra.helena@vidaplena.dev -> /auth/me has professional_id
            login_helena = await client.post(
                "/api/v1/auth/login",
                json={"email": "dra.helena@vidaplena.dev", "password": seed_secret},
            )
            assert login_helena.status_code == 200
            helena_token = login_helena.json()["access_token"]
            me_helena = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {helena_token}"},
            )
            assert me_helena.status_code == 200
            helena_prof_id = me_helena.json()["professional_id"]
            assert helena_prof_id is not None

            # 3. Professionals and services listed for Vida Plena
            profs_vp = await client.get(
                "/api/v1/professionals",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert profs_vp.status_code == 200
            vp_prof_names = {item["display_name"] for item in profs_vp.json()["items"]}
            assert "Dra. Helena Duarte" in vp_prof_names

            svcs_vp = await client.get(
                "/api/v1/services",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert svcs_vp.status_code == 200
            cardio_service = next(
                item for item in svcs_vp.json()["items"] if item["name"] == "Consulta cardiológica"
            )

            # 4. Odonto Sorriso admin cannot see Vida Plena professionals
            login_odonto = await client.post(
                "/api/v1/auth/login",
                json={"email": "admin@odontosorriso.dev", "password": seed_secret},
            )
            assert login_odonto.status_code == 200
            odonto_token = login_odonto.json()["access_token"]

            profs_odonto = await client.get(
                "/api/v1/professionals",
                headers={"Authorization": f"Bearer {odonto_token}"},
            )
            assert profs_odonto.status_code == 200
            odonto_prof_names = {item["display_name"] for item in profs_odonto.json()["items"]}
            assert "Dra. Helena Duarte" not in odonto_prof_names

            cross_detail = await client.get(
                f"/api/v1/professionals/{helena_prof_id}",
                headers={"Authorization": f"Bearer {odonto_token}"},
            )
            assert cross_detail.status_code == 404

            # 5. Availability on a future Monday for Dra. Helena + Consulta cardiológica
            monday = _next_monday_iso()
            avail = await client.get(
                "/api/v1/availability",
                params={
                    "professional_id": helena_prof_id,
                    "service_id": cardio_service["id"],
                    "start_date": monday,
                    "end_date": monday,
                },
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            assert avail.status_code == 200
            slots = avail.json()["days"][0]["slots"]
            assert len(slots) > 0
