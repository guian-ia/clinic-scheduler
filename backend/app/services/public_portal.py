from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import time

import redis.asyncio as aioredis
from sqlalchemy.ext.asyncio import AsyncSession

from app.config.settings import Settings
from app.core.appointments import local_wall_time_to_utc, utc_to_clinic_local
from app.core.clock import Clock
from app.core.errors import (
    AppError,
    AuthorizationError,
    NotFoundError,
    PlanLimitError,
    RateLimitError,
    ServiceUnavailableError,
)
from app.core.metrics import OTP_BUDGET_EXCEEDED_TOTAL
from app.core.security import generate_refresh_token, hash_refresh_token
from app.integrations.notifications import NotificationPort
from app.integrations.turnstile import TurnstileVerifier
from app.integrations.whatsapp import WhatsAppOtpAdapter
from app.middlewares.rate_limit import SlidingWindowRateLimiter
from app.models import PatientConsent
from app.repositories.public import PublicRepository, ResolvedPublicClinic
from app.schemas.appointments import AvailabilityQueryParams, AvailabilityResponse
from app.schemas.public import (
    PublicAppointmentCreateRequest,
    PublicAppointmentCreateResponse,
    PublicCatalogResponse,
    PublicClinicResponse,
    PublicOtpRequest,
    PublicOtpResponse,
    PublicProfessionalResponse,
    PublicServiceResponse,
)
from app.services.availability import AvailabilityService
from app.services.bookings import BookingService
from app.services.otp import OTP_TTL_SECONDS, OtpService, compute_phone_hmac

_ALLOWED_PUBLIC_CLINIC_STATUSES = frozenset({"trial", "ativa", "inadimplente"})
_OTP_IP_RATE_LIMIT_MAX = 20
_OTP_IP_RATE_LIMIT_WINDOW_SECONDS = 60
_OTP_PHONE_RATE_LIMIT_MAX = 5
_OTP_PHONE_RATE_LIMIT_WINDOW_SECONDS = 3600
_PUBLIC_BOOKING_IP_RATE_LIMIT_MAX = 15
_PUBLIC_BOOKING_IP_RATE_LIMIT_WINDOW_SECONDS = 300


class PublicPortalService:
    """Public storefront, catalog, and availability service under app_user + RLS."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        clock: Clock,
        redis: aioredis.Redis | None = None,
    ) -> None:
        self._session = session
        self._clock = clock
        self._redis = redis
        self._repo = PublicRepository(session)

    async def _resolve_allowed_clinic(self, slug: str) -> ResolvedPublicClinic:
        clinic = await self._repo.resolve_clinic_by_slug(slug)
        if clinic is None:
            raise NotFoundError(
                "Clínica não encontrada.",
                error_code="clinic_not_found",
                title="Clínica não encontrada",
            )
        if clinic.status not in _ALLOWED_PUBLIC_CLINIC_STATUSES:
            raise AppError(
                "Clínica indisponível para agendamento público no momento.",
                status_code=403,
                error_code="clinic_unavailable",
                title="Clínica indisponível",
            )
        await self._repo.set_tenant_context(clinic.id)
        return clinic

    async def get_clinic_info(self, slug: str) -> PublicClinicResponse:
        clinic = await self._resolve_allowed_clinic(slug)
        return PublicClinicResponse(
            slug=clinic.slug,
            name=clinic.name,
            logo_url=clinic.logo_url,
            primary_color=clinic.primary_color,
            timezone=clinic.timezone,
            booking_horizon_days=clinic.booking_horizon_days,
            min_booking_notice_minutes=clinic.min_booking_notice_minutes,
            min_cancel_notice_minutes=clinic.min_cancel_notice_minutes,
            slot_step_minutes=clinic.slot_step_minutes,
        )

    async def get_catalog(self, slug: str) -> PublicCatalogResponse:
        clinic = await self._resolve_allowed_clinic(slug)
        services = await self._repo.list_public_services(clinic.id)
        professionals = await self._repo.list_public_professionals(clinic.id)
        links = await self._repo.list_professional_services(clinic.id)

        active_service_ids = {s.id for s in services}
        services_by_prof: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
        for prof_id, svc_id in links:
            if svc_id in active_service_ids:
                services_by_prof[prof_id].append(svc_id)

        return PublicCatalogResponse(
            professionals=[
                PublicProfessionalResponse(
                    id=prof.id,
                    display_name=prof.display_name,
                    specialty_id=prof.specialty_id,
                    registration_number=prof.registration_number,
                    service_ids=services_by_prof.get(prof.id, []),
                )
                for prof in professionals
            ],
            services=[
                PublicServiceResponse(
                    id=svc.id,
                    name=svc.name,
                    specialty_id=svc.specialty_id,
                    duration_minutes=svc.duration_minutes,
                    buffer_minutes=svc.buffer_minutes,
                    price_cents=svc.price_cents,
                )
                for svc in services
            ],
        )

    async def get_availability(
        self,
        *,
        slug: str,
        query: AvailabilityQueryParams,
    ) -> AvailabilityResponse:
        clinic = await self._resolve_allowed_clinic(slug)
        public_prof = await self._repo.get_public_professional(clinic.id, query.professional_id)
        if public_prof is None:
            raise NotFoundError("Profissional não encontrado.")
        return await AvailabilityService(
            session=self._session,
            clock=self._clock,
            redis=self._redis,
        ).get_availability(clinic_id=clinic.id, query=query)

    async def request_otp(
        self,
        *,
        slug: str,
        payload: PublicOtpRequest,
        client_ip: str,
        settings: Settings,
        turnstile: TurnstileVerifier,
        notifications: NotificationPort,
    ) -> PublicOtpResponse:
        if self._redis is None:
            raise AppError(
                "Serviço de verificação temporariamente indisponível.",
                status_code=503,
                error_code="service_unavailable",
                title="Serviço indisponível",
            )

        clinic = await self._resolve_allowed_clinic(slug)

        if (
            clinic.status == "trial"
            and not settings.WHATSAPP_ALLOW_TRIAL_OTP
            and isinstance(notifications, WhatsAppOtpAdapter)
        ):
            raise ServiceUnavailableError(
                "Envio de código via WhatsApp indisponível para clínicas em período de teste."
            )

        if not await turnstile.verify(token=payload.turnstile_token, remote_ip=client_ip):
            raise AuthorizationError("Falha na verificação antifraude (captcha).")

        hmac_secret = settings.get_otp_hmac_secret()
        phone_hmac = compute_phone_hmac(hmac_secret, clinic.id, payload.phone_e164)
        limiter = SlidingWindowRateLimiter(self._redis)
        await limiter.enforce(
            key=f"rl:public:otp:ip:{client_ip}",
            max_requests=_OTP_IP_RATE_LIMIT_MAX,
            window_seconds=_OTP_IP_RATE_LIMIT_WINDOW_SECONDS,
        )
        await limiter.enforce(
            key=f"rl:public:otp:phone:{clinic.id}:{phone_hmac}",
            max_requests=_OTP_PHONE_RATE_LIMIT_MAX,
            window_seconds=_OTP_PHONE_RATE_LIMIT_WINDOW_SECONDS,
        )
        try:
            await limiter.enforce(
                key=f"rl:public:otp:clinic:1h:{clinic.id}",
                max_requests=settings.OTP_CLINIC_HOURLY_LIMIT,
                window_seconds=3600,
            )
            await limiter.enforce(
                key=f"rl:public:otp:clinic:24h:{clinic.id}",
                max_requests=settings.OTP_CLINIC_DAILY_LIMIT,
                window_seconds=86400,
            )
        except RateLimitError as exc:
            OTP_BUDGET_EXCEEDED_TOTAL.labels(clinic=str(clinic.id)).inc()
            raise RateLimitError(
                "Limite de solicitações de código atingido. Tente novamente mais tarde.",
                headers=exc.headers,
            ) from exc

        otp_service = OtpService(redis_client=self._redis, hmac_secret=hmac_secret)
        code, _ = await otp_service.issue_otp(clinic_id=clinic.id, phone_e164=payload.phone_e164)
        try:
            await notifications.send_otp(
                clinic_name=clinic.name,
                phone_e164=payload.phone_e164,
                code=code,
                clinic_id=clinic.id,
            )
        except Exception:
            await otp_service.delete_otp(clinic_id=clinic.id, phone_e164=payload.phone_e164)
            raise

        return PublicOtpResponse(
            message="Se o telefone informado for válido, você receberá o código em instantes.",
            expires_in_seconds=OTP_TTL_SECONDS,
        )

    async def create_public_appointment(
        self,
        *,
        slug: str,
        payload: PublicAppointmentCreateRequest,
        client_ip: str,
        user_agent: str | None,
        request_id: str | None,
        settings: Settings,
        booking_clock: Clock,
    ) -> tuple[PublicAppointmentCreateResponse, str, uuid.UUID, uuid.UUID]:
        if self._redis is None:
            raise AppError(
                "Serviço de verificação temporariamente indisponível.",
                status_code=503,
                error_code="service_unavailable",
                title="Serviço indisponível",
            )

        clinic = await self._resolve_allowed_clinic(slug)

        limiter = SlidingWindowRateLimiter(self._redis)
        await limiter.enforce(
            key=f"rl:public:book:ip:{client_ip}",
            max_requests=_PUBLIC_BOOKING_IP_RATE_LIMIT_MAX,
            window_seconds=_PUBLIC_BOOKING_IP_RATE_LIMIT_WINDOW_SECONDS,
        )

        hmac_secret = settings.get_otp_hmac_secret()
        otp_service = OtpService(redis_client=self._redis, hmac_secret=hmac_secret)
        await otp_service.verify_and_consume_otp(
            clinic_id=clinic.id,
            phone_e164=payload.phone_e164,
            code=payload.otp_code,
        )

        # Monthly plan limit under transaction advisory lock (prevents race over max_appointments)
        max_month = await self._repo.get_clinic_max_appointments_month(clinic.id)
        if max_month is not None:
            await self._repo.acquire_monthly_limit_lock(clinic.id)
            local_dt = utc_to_clinic_local(payload.starts_at, clinic.timezone)
            month_start_local = local_dt.date().replace(day=1)
            next_month_local = (
                month_start_local.replace(year=month_start_local.year + 1, month=1)
                if month_start_local.month == 12
                else month_start_local.replace(month=month_start_local.month + 1)
            )
            month_start_utc = local_wall_time_to_utc(
                month_start_local, time(0, 0), clinic.timezone, fold=0
            )
            month_end_utc = local_wall_time_to_utc(
                next_month_local, time(0, 0), clinic.timezone, fold=0
            )
            current_month_count = await self._repo.count_clinic_appointments_in_range(
                clinic_id=clinic.id,
                start_utc=month_start_utc,
                end_utc=month_end_utc,
            )
            if current_month_count >= max_month:
                raise PlanLimitError("Limite mensal de agendamentos do plano atingido.")

        patient = await self._repo.get_or_create_patient_by_phone(
            clinic_id=clinic.id,
            full_name=payload.full_name,
            phone_e164=payload.phone_e164,
            email=str(payload.email) if payload.email is not None else None,
        )

        pending_count = await self._repo.count_pending_appointments_for_patient(
            clinic_id=clinic.id,
            patient_id=patient.id,
        )
        if pending_count >= settings.PUBLIC_MAX_PENDING_APPOINTMENTS_PER_PHONE:
            raise AppError(
                "Limite de agendamentos pendentes simultâneos atingido para este telefone.",
                status_code=422,
                error_code="pending_appointments_limit_reached",
                title="Limite de agendamentos pendentes",
            )

        now = booking_clock.now()
        purposes = ["agendamento"]
        if payload.consent_whatsapp:
            purposes.append("whatsapp_lembretes")
        if payload.consent_email:
            purposes.append("email_lembretes")
        for purpose in purposes:
            self._repo.add_patient_consent(
                PatientConsent(
                    clinic_id=clinic.id,
                    patient_id=patient.id,
                    purpose=purpose,
                    policy_version=payload.policy_version,
                    granted_at=now,
                    source_ip=client_ip,
                    user_agent=user_agent[:500] if user_agent else None,
                )
            )

        raw_token = generate_refresh_token()
        token_hash = hash_refresh_token(raw_token)
        created = await BookingService(
            session=self._session, clock=booking_clock
        ).create_portal_appointment(
            clinic_id=clinic.id,
            patient_id=patient.id,
            professional_id=payload.professional_id,
            service_id=payload.service_id,
            starts_at=payload.starts_at,
            token_hash=token_hash,
            token_expires_at=payload.starts_at,
            ip=client_ip,
            request_id=request_id,
        )

        resp = PublicAppointmentCreateResponse(
            id=created.id,
            professional_id=created.professional_id,
            service_id=created.service_id,
            starts_at=created.starts_at,
            ends_at=created.ends_at,
            status=created.status,
            message="Agendamento solicitado com sucesso.",
        )
        return resp, raw_token, clinic.id, patient.id
