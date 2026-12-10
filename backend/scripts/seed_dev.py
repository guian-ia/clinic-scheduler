"""Idempotent development seed script for multi-tenant local testing.

NOTE: Appointments are intentionally NOT seeded yet because BookingService (Bloco 3C.3)
has not been implemented. They will be added after Bloco 3C.3 using BookingService.
"""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import (
    Settings,
    SettingsConfigurationError,
    format_settings_validation_error,
    get_settings,
)
from app.core.rbac import Role
from app.core.security import hash_password, validate_password_strength
from app.database.session import dispose_engines, platform_sessionmaker
from app.models import (
    Clinic,
    InsurancePlan,
    Patient,
    PatientConsent,
    Plan,
    Professional,
    ProfessionalService,
    Room,
    ScheduleBlock,
    Service,
    Specialty,
    User,
    WorkingHour,
)

_ALLOWED_ENVS = frozenset({"development", "test"})

_VIDA_PLENA_PATIENT_NAMES: tuple[str, ...] = (
    "Ana Paula Ferreira",
    "Bruno Henrique Almeida",
    "Carla Cristina Souza",
    "Diego Martins Pereira",
    "Eduarda Oliveira Lima",
    "Felipe Augusto Rodrigues",
    "Gabriela Santos Costa",
    "Henrique Barbosa Silva",
    "Isabela Rocha Mendes",
    "João Pedro Carvalho",
    "Larissa Gomes Ribeiro",
    "Marcos Vinícius Teixeira",
    "Natália Dias Araújo",
    "Otávio Correia Pinto",
    "Patrícia Cavalcanti Nunes",
    "Rafael Monteiro Cardoso",
    "Sabrina Vieira Campos",
    "Thiago Nascimento Freitas",
    "Vanessa Moraes Castro",
    "Wesley Ramos Duarte",
    "Yasmin Duarte Nogueira",
    "André Luiz Batista",
    "Bianca Rezende Azevedo",
    "Caio Eduardo Guimarães",
    "Daniela Soares Santana",
)

_ODONTO_PATIENT_NAMES: tuple[str, ...] = (
    "Aline Tavares Moura",
    "Bernardo Cunha Lopes",
    "Camila Bezerra Farias",
    "Danilo Pacheco Borges",
    "Elaine Braga Siqueira",
    "Fabiano Neves Coelho",
    "Giovana Melo Macedo",
    "Heitor Fonseca Dantas",
    "Ingrid Vasconcelos Reis",
    "Jonas Albuquerque Braga",
)


def validate_seed_environment(settings: Settings) -> None:
    """Refuse execution outside development/test before touching any DB engine."""
    if settings.ENV not in _ALLOWED_ENVS:
        raise RuntimeError(
            f"seed_dev recusado no ambiente ENV={settings.ENV!r}. "
            "Permitido apenas em 'development' ou 'test'."
        )


def resolve_seed_password() -> str:
    """Read and validate SEED_PASSWORD without logging or echoing its value."""
    password = os.getenv("SEED_PASSWORD", "")
    if not password:
        raise ValueError("SEED_PASSWORD deve ser definida no ambiente (mínimo 10 caracteres).")
    validate_password_strength(password)
    return password


async def _upsert_plan(
    session: AsyncSession,
    *,
    name: str,
    price_cents: int,
    max_professionals: int | None,
    max_appointments_month: int | None,
) -> Plan:
    plan = (await session.execute(select(Plan).where(Plan.name == name))).scalar_one_or_none()
    if plan is None:
        plan = Plan(
            name=name,
            price_cents=price_cents,
            max_professionals=max_professionals,
            max_appointments_month=max_appointments_month,
            active=True,
        )
        session.add(plan)
        await session.flush()
    else:
        plan.price_cents = price_cents
        plan.max_professionals = max_professionals
        plan.max_appointments_month = max_appointments_month
        plan.active = True
    return plan


async def _upsert_clinic(
    session: AsyncSession,
    *,
    slug: str,
    name: str,
    timezone_name: str,
    plan_id: uuid.UUID,
    status: str,
    primary_color: str = "#0f766e",
) -> Clinic:
    clinic = (
        await session.execute(select(Clinic).where(Clinic.slug == slug))
    ).scalar_one_or_none()
    if clinic is None:
        clinic = Clinic(
            slug=slug,
            name=name,
            timezone=timezone_name,
            plan_id=plan_id,
            status=status,
            primary_color=primary_color,
        )
        session.add(clinic)
        await session.flush()
    else:
        clinic.name = name
        clinic.timezone = timezone_name
        clinic.plan_id = plan_id
        clinic.status = status
        clinic.primary_color = primary_color
    return clinic


async def _upsert_user(
    session: AsyncSession,
    *,
    clinic_id: uuid.UUID,
    email: str,
    full_name: str,
    role: str,
    password_hash: str,
    permissions: dict[str, bool] | None = None,
) -> User:
    user = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user is None:
        user = User(
            clinic_id=clinic_id,
            email=email,
            full_name=full_name,
            role=role,
            password_hash=password_hash,
            permissions=permissions or {},
            active=True,
        )
        session.add(user)
        await session.flush()
    else:
        user.clinic_id = clinic_id
        user.full_name = full_name
        user.role = role
        user.password_hash = password_hash
        user.permissions = permissions or {}
        user.active = True
    return user


async def _upsert_specialty(
    session: AsyncSession,
    *,
    clinic_id: uuid.UUID,
    name: str,
) -> Specialty:
    spec = (
        await session.execute(
            select(Specialty).where(Specialty.clinic_id == clinic_id, Specialty.name == name)
        )
    ).scalar_one_or_none()
    if spec is None:
        spec = Specialty(clinic_id=clinic_id, name=name, active=True)
        session.add(spec)
        await session.flush()
    else:
        spec.active = True
    return spec


async def _upsert_room(session: AsyncSession, *, clinic_id: uuid.UUID, name: str) -> Room:
    room = (
        await session.execute(select(Room).where(Room.clinic_id == clinic_id, Room.name == name))
    ).scalar_one_or_none()
    if room is None:
        room = Room(clinic_id=clinic_id, name=name, active=True)
        session.add(room)
        await session.flush()
    else:
        room.active = True
    return room


async def _upsert_insurance(
    session: AsyncSession,
    *,
    clinic_id: uuid.UUID,
    name: str,
) -> InsurancePlan:
    plan = (
        await session.execute(
            select(InsurancePlan).where(
                InsurancePlan.clinic_id == clinic_id, InsurancePlan.name == name
            )
        )
    ).scalar_one_or_none()
    if plan is None:
        plan = InsurancePlan(clinic_id=clinic_id, name=name, active=True)
        session.add(plan)
        await session.flush()
    else:
        plan.active = True
    return plan


async def _upsert_professional(
    session: AsyncSession,
    *,
    clinic_id: uuid.UUID,
    display_name: str,
    specialty_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
    registration_number: str,
) -> Professional:
    prof = (
        await session.execute(
            select(Professional).where(
                Professional.clinic_id == clinic_id,
                Professional.display_name == display_name,
            )
        )
    ).scalar_one_or_none()
    if prof is None:
        prof = Professional(
            clinic_id=clinic_id,
            display_name=display_name,
            specialty_id=specialty_id,
            user_id=user_id,
            registration_number=registration_number,
            public_bookable=True,
            active=True,
        )
        session.add(prof)
        await session.flush()
    else:
        prof.specialty_id = specialty_id
        prof.user_id = user_id
        prof.registration_number = registration_number
        prof.public_bookable = True
        prof.active = True
    return prof


async def _upsert_service(
    session: AsyncSession,
    *,
    clinic_id: uuid.UUID,
    name: str,
    specialty_id: uuid.UUID | None,
    duration_minutes: int,
    buffer_minutes: int,
    price_cents: int,
) -> Service:
    service = (
        await session.execute(
            select(Service).where(Service.clinic_id == clinic_id, Service.name == name)
        )
    ).scalar_one_or_none()
    if service is None:
        service = Service(
            clinic_id=clinic_id,
            name=name,
            specialty_id=specialty_id,
            duration_minutes=duration_minutes,
            buffer_minutes=buffer_minutes,
            price_cents=price_cents,
            active=True,
        )
        session.add(service)
        await session.flush()
    else:
        service.specialty_id = specialty_id
        service.duration_minutes = duration_minutes
        service.buffer_minutes = buffer_minutes
        service.price_cents = price_cents
        service.active = True
    return service


async def _ensure_professional_service(
    session: AsyncSession,
    *,
    clinic_id: uuid.UUID,
    professional_id: uuid.UUID,
    service_id: uuid.UUID,
) -> None:
    link = (
        await session.execute(
            select(ProfessionalService).where(
                ProfessionalService.professional_id == professional_id,
                ProfessionalService.service_id == service_id,
            )
        )
    ).scalar_one_or_none()
    if link is None:
        session.add(
            ProfessionalService(
                clinic_id=clinic_id,
                professional_id=professional_id,
                service_id=service_id,
            )
        )


async def _ensure_working_hour(
    session: AsyncSession,
    *,
    clinic_id: uuid.UUID,
    professional_id: uuid.UUID,
    weekday: int,
    start_time: time,
    end_time: time,
) -> None:
    existing = (
        await session.execute(
            select(WorkingHour).where(
                WorkingHour.clinic_id == clinic_id,
                WorkingHour.professional_id == professional_id,
                WorkingHour.weekday == weekday,
                WorkingHour.start_time == start_time,
                WorkingHour.end_time == end_time,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            WorkingHour(
                clinic_id=clinic_id,
                professional_id=professional_id,
                weekday=weekday,
                start_time=start_time,
                end_time=end_time,
            )
        )


async def _ensure_schedule_block(
    session: AsyncSession,
    *,
    clinic_id: uuid.UUID,
    professional_id: uuid.UUID,
    starts_at: datetime,
    ends_at: datetime,
    reason: str,
    created_by: uuid.UUID,
) -> None:
    existing = (
        await session.execute(
            select(ScheduleBlock).where(
                ScheduleBlock.clinic_id == clinic_id,
                ScheduleBlock.professional_id == professional_id,
                ScheduleBlock.reason == reason,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            ScheduleBlock(
                clinic_id=clinic_id,
                professional_id=professional_id,
                starts_at=starts_at,
                ends_at=ends_at,
                reason=reason,
                created_by=created_by,
            )
        )


async def _upsert_patient(
    session: AsyncSession,
    *,
    clinic_id: uuid.UUID,
    full_name: str,
    phone_e164: str,
    email: str,
    birth_date_iso: str,
    notes: str,
) -> Patient:
    patient = (
        await session.execute(
            select(Patient).where(
                Patient.clinic_id == clinic_id,
                Patient.phone_e164 == phone_e164,
            )
        )
    ).scalar_one_or_none()
    if patient is None:
        patient = Patient(
            clinic_id=clinic_id,
            full_name=full_name,
            phone_e164=phone_e164,
            email=email,
            birth_date_enc=birth_date_iso,
            notes_enc=notes,
        )
        session.add(patient)
        await session.flush()
    else:
        patient.full_name = full_name
        patient.email = email
        patient.birth_date_enc = birth_date_iso
        patient.notes_enc = notes
    return patient


async def _ensure_consent(
    session: AsyncSession,
    *,
    clinic_id: uuid.UUID,
    patient_id: uuid.UUID,
    purpose: str,
) -> None:
    existing = (
        await session.execute(
            select(PatientConsent).where(
                PatientConsent.clinic_id == clinic_id,
                PatientConsent.patient_id == patient_id,
                PatientConsent.purpose == purpose,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            PatientConsent(
                clinic_id=clinic_id,
                patient_id=patient_id,
                purpose=purpose,
                policy_version="v1.0",
            )
        )


def _next_friday_afternoon_utc(tz_name: str) -> tuple[datetime, datetime]:
    tz = ZoneInfo(tz_name)
    today_local = datetime.now(tz).date()
    days_ahead = (4 - today_local.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    friday = today_local + timedelta(days=days_ahead)
    start_local = datetime.combine(friday, time(13, 30), tzinfo=tz)
    end_local = datetime.combine(friday, time(18, 0), tzinfo=tz)
    return start_local.astimezone(UTC), end_local.astimezone(UTC)


async def run_seed() -> dict[str, int]:
    """Execute idempotent development seed inside a single platform transaction."""
    settings = get_settings()
    validate_seed_environment(settings)
    password_hash = hash_password(resolve_seed_password())

    try:
        async with platform_sessionmaker() as session, session.begin():
            # 1. Planos
            starter = await _upsert_plan(
                session,
                name="Starter",
                price_cents=9900,
                max_professionals=3,
                max_appointments_month=300,
            )
            profissional_plan = await _upsert_plan(
                session,
                name="Profissional",
                price_cents=24900,
                max_professionals=15,
                max_appointments_month=2000,
            )
            await _upsert_plan(
                session,
                name="Business",
                price_cents=49900,
                max_professionals=None,
                max_appointments_month=None,
            )

            # 2. Clínicas
            vida_plena = await _upsert_clinic(
                session,
                slug="vida-plena",
                name="Clínica Vida Plena",
                timezone_name="America/Sao_Paulo",
                plan_id=profissional_plan.id,
                status="ativa",
                primary_color="#0f766e",
            )
            odonto = await _upsert_clinic(
                session,
                slug="odonto-sorriso",
                name="Odonto Sorriso",
                timezone_name="America/Manaus",
                plan_id=starter.id,
                status="trial",
                primary_color="#0f766e",
            )
            horizonte = await _upsert_clinic(
                session,
                slug="horizonte",
                name="Clínica Horizonte",
                timezone_name="America/Sao_Paulo",
                plan_id=starter.id,
                status="suspensa",
                primary_color="#0f766e",
            )

            # 3. Usuários (super_admin continua exclusivo de create_super_admin)
            vp_admin = await _upsert_user(
                session,
                clinic_id=vida_plena.id,
                email="admin@vidaplena.dev",
                full_name="Mariana Vasconcelos",
                role=Role.CLINIC_ADMIN.value,
                password_hash=password_hash,
            )
            await _upsert_user(
                session,
                clinic_id=vida_plena.id,
                email="recepcao@vidaplena.dev",
                full_name="Camila Nunes",
                role=Role.RECEPTIONIST.value,
                password_hash=password_hash,
                permissions={
                    "can_cancel_appointments": True,
                    "can_view_patient_contact": True,
                    "can_manage_waitlist": True,
                    "can_create_walk_in": True,
                },
            )
            helena_user = await _upsert_user(
                session,
                clinic_id=vida_plena.id,
                email="dra.helena@vidaplena.dev",
                full_name="Dra. Helena Duarte",
                role=Role.PROFESSIONAL.value,
                password_hash=password_hash,
            )
            rafael_user = await _upsert_user(
                session,
                clinic_id=vida_plena.id,
                email="dr.rafael@vidaplena.dev",
                full_name="Dr. Rafael Moreira",
                role=Role.PROFESSIONAL.value,
                password_hash=password_hash,
            )
            await _upsert_user(
                session,
                clinic_id=odonto.id,
                email="admin@odontosorriso.dev",
                full_name="Lucas Andrade",
                role=Role.CLINIC_ADMIN.value,
                password_hash=password_hash,
            )
            await _upsert_user(
                session,
                clinic_id=horizonte.id,
                email="admin@horizonte.dev",
                full_name="Fernanda Costa",
                role=Role.CLINIC_ADMIN.value,
                password_hash=password_hash,
            )

            # 4. Estrutura Clínica Vida Plena
            clinica_geral = await _upsert_specialty(
                session, clinic_id=vida_plena.id, name="Clínica Geral"
            )
            cardiologia = await _upsert_specialty(
                session, clinic_id=vida_plena.id, name="Cardiologia"
            )
            dermatologia = await _upsert_specialty(
                session, clinic_id=vida_plena.id, name="Dermatologia"
            )

            helena = await _upsert_professional(
                session,
                clinic_id=vida_plena.id,
                display_name="Dra. Helena Duarte",
                specialty_id=cardiologia.id,
                user_id=helena_user.id,
                registration_number="CRM-SP 112233",
            )
            rafael = await _upsert_professional(
                session,
                clinic_id=vida_plena.id,
                display_name="Dr. Rafael Moreira",
                specialty_id=clinica_geral.id,
                user_id=rafael_user.id,
                registration_number="CRM-SP 223344",
            )
            beatriz = await _upsert_professional(
                session,
                clinic_id=vida_plena.id,
                display_name="Dra. Beatriz Albuquerque",
                specialty_id=dermatologia.id,
                user_id=None,
                registration_number="CRM-SP 334455",
            )

            svc_clinica = await _upsert_service(
                session,
                clinic_id=vida_plena.id,
                name="Consulta clínica",
                specialty_id=clinica_geral.id,
                duration_minutes=30,
                buffer_minutes=0,
                price_cents=22000,
            )
            svc_cardio = await _upsert_service(
                session,
                clinic_id=vida_plena.id,
                name="Consulta cardiológica",
                specialty_id=cardiologia.id,
                duration_minutes=40,
                buffer_minutes=5,
                price_cents=35000,
            )
            svc_retorno = await _upsert_service(
                session,
                clinic_id=vida_plena.id,
                name="Retorno",
                specialty_id=clinica_geral.id,
                duration_minutes=20,
                buffer_minutes=0,
                price_cents=0,
            )
            svc_dermato = await _upsert_service(
                session,
                clinic_id=vida_plena.id,
                name="Consulta dermatológica",
                specialty_id=dermatologia.id,
                duration_minutes=30,
                buffer_minutes=10,
                price_cents=30000,
            )

            for prof_id, svc_id in (
                (helena.id, svc_cardio.id),
                (helena.id, svc_retorno.id),
                (rafael.id, svc_clinica.id),
                (rafael.id, svc_retorno.id),
                (beatriz.id, svc_dermato.id),
                (beatriz.id, svc_retorno.id),
            ):
                await _ensure_professional_service(
                    session,
                    clinic_id=vida_plena.id,
                    professional_id=prof_id,
                    service_id=svc_id,
                )

            for room_name in ("Consultório 1", "Consultório 2", "Consultório 3"):
                await _upsert_room(session, clinic_id=vida_plena.id, name=room_name)

            for ins_name in ("Unimed Exemplo", "Saúde Total Exemplo"):
                await _upsert_insurance(session, clinic_id=vida_plena.id, name=ins_name)

            for prof_id in (helena.id, rafael.id):
                for weekday in range(5):
                    await _ensure_working_hour(
                        session,
                        clinic_id=vida_plena.id,
                        professional_id=prof_id,
                        weekday=weekday,
                        start_time=time(8, 0),
                        end_time=time(12, 0),
                    )
                    await _ensure_working_hour(
                        session,
                        clinic_id=vida_plena.id,
                        professional_id=prof_id,
                        weekday=weekday,
                        start_time=time(13, 30),
                        end_time=time(18, 0),
                    )

            for weekday in (1, 3):
                await _ensure_working_hour(
                    session,
                    clinic_id=vida_plena.id,
                    professional_id=beatriz.id,
                    weekday=weekday,
                    start_time=time(9, 0),
                    end_time=time(17, 0),
                )

            block_start, block_end = _next_friday_afternoon_utc("America/Sao_Paulo")
            await _ensure_schedule_block(
                session,
                clinic_id=vida_plena.id,
                professional_id=rafael.id,
                starts_at=block_start,
                ends_at=block_end,
                reason="Reunião clínica semanal",
                created_by=vp_admin.id,
            )

            for idx, name in enumerate(_VIDA_PLENA_PATIENT_NAMES, start=1):
                birth_date = (date(1975, 1, 15) + timedelta(days=idx * 250)).isoformat()
                patient = await _upsert_patient(
                    session,
                    clinic_id=vida_plena.id,
                    full_name=name,
                    phone_e164=f"+551199999{idx:04d}",
                    email=f"paciente{idx:02d}@vidaplena.dev",
                    birth_date_iso=birth_date,
                    notes=f"Cadastro de desenvolvimento #{idx:02d} (sem dados reais).",
                )
                if idx <= 15:
                    await _ensure_consent(
                        session,
                        clinic_id=vida_plena.id,
                        patient_id=patient.id,
                        purpose="agendamento",
                    )
                if idx <= 10:
                    await _ensure_consent(
                        session,
                        clinic_id=vida_plena.id,
                        patient_id=patient.id,
                        purpose="whatsapp_lembretes",
                    )

            # 5. Estrutura Odonto Sorriso (America/Manaus, trial)
            odontologia = await _upsert_specialty(
                session, clinic_id=odonto.id, name="Odontologia"
            )
            odonto_p1 = await _upsert_professional(
                session,
                clinic_id=odonto.id,
                display_name="Dr. Thiago Peixoto",
                specialty_id=odontologia.id,
                user_id=None,
                registration_number="CRO-AM 4411",
            )
            odonto_p2 = await _upsert_professional(
                session,
                clinic_id=odonto.id,
                display_name="Dra. Larissa Monteiro",
                specialty_id=odontologia.id,
                user_id=None,
                registration_number="CRO-AM 5522",
            )
            for room_name in ("Sala Odonto 1", "Sala Odonto 2"):
                await _upsert_room(session, clinic_id=odonto.id, name=room_name)

            odonto_svc_30 = await _upsert_service(
                session,
                clinic_id=odonto.id,
                name="Avaliação odontológica",
                specialty_id=odontologia.id,
                duration_minutes=30,
                buffer_minutes=0,
                price_cents=15000,
            )
            odonto_svc_60 = await _upsert_service(
                session,
                clinic_id=odonto.id,
                name="Profilaxia e restauração",
                specialty_id=odontologia.id,
                duration_minutes=60,
                buffer_minutes=5,
                price_cents=28000,
            )
            for prof_id in (odonto_p1.id, odonto_p2.id):
                for svc_id in (odonto_svc_30.id, odonto_svc_60.id):
                    await _ensure_professional_service(
                        session,
                        clinic_id=odonto.id,
                        professional_id=prof_id,
                        service_id=svc_id,
                    )
                for weekday in range(5):
                    await _ensure_working_hour(
                        session,
                        clinic_id=odonto.id,
                        professional_id=prof_id,
                        weekday=weekday,
                        start_time=time(8, 0),
                        end_time=time(12, 0),
                    )
                    await _ensure_working_hour(
                        session,
                        clinic_id=odonto.id,
                        professional_id=prof_id,
                        weekday=weekday,
                        start_time=time(14, 0),
                        end_time=time(18, 0),
                    )

            for idx, name in enumerate(_ODONTO_PATIENT_NAMES, start=1):
                birth_date = (date(1982, 3, 10) + timedelta(days=idx * 300)).isoformat()
                await _upsert_patient(
                    session,
                    clinic_id=odonto.id,
                    full_name=name,
                    phone_e164=f"+551199999{100 + idx:04d}",
                    email=f"paciente{idx:02d}@odontosorriso.dev",
                    birth_date_iso=birth_date,
                    notes=f"Cadastro odonto dev #{idx:02d}.",
                )

        return {
            "plans": 3,
            "clinics": 3,
            "users": 6,
            "vida_plena_patients": len(_VIDA_PLENA_PATIENT_NAMES),
            "odonto_patients": len(_ODONTO_PATIENT_NAMES),
        }
    finally:
        await dispose_engines()


def main() -> int:
    try:
        validate_seed_environment(get_settings())
        resolve_seed_password()
        counts = asyncio.run(run_seed())
    except SettingsConfigurationError as exc:
        print(f"Erro de configuração no seed de desenvolvimento: {exc}", file=sys.stderr)
        return 1
    except ValidationError as exc:
        msg = format_settings_validation_error(exc)
        print(f"Erro de configuração no seed de desenvolvimento: {msg}", file=sys.stderr)
        return 1
    except (RuntimeError, ValueError) as exc:
        print(f"Erro no seed de desenvolvimento: {exc}", file=sys.stderr)
        return 1
    print(f"Seed de desenvolvimento concluído: {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
