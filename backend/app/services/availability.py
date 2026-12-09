from __future__ import annotations

import asyncio
import json
import time as pytime
import uuid
from datetime import date, datetime, time, timedelta

import redis.asyncio as aioredis
import structlog
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.appointments import local_wall_time_to_utc, resolve_clinic_timezone
from app.core.clock import Clock
from app.core.errors import AppError, NotFoundError
from app.repositories.availability import AvailabilityRepository
from app.schemas.appointments import (
    AvailabilityQueryParams,
    AvailabilityResponse,
    AvailabilitySlotResponse,
)
from app.services.scheduling_rules import generate_grid_slots_for_window

logger = structlog.get_logger(__name__)

AVAILABILITY_CACHE_TTL_SECONDS = 30
_REDIS_OP_TIMEOUT_SECONDS = 0.5


def build_clinic_version_key(clinic_id: uuid.UUID) -> str:
    """Redis counter key for clinic-wide availability cache version."""
    return f"avail:ver:clinic:{clinic_id}"


def build_professional_version_key(clinic_id: uuid.UUID, professional_id: uuid.UUID) -> str:
    """Redis counter key for professional-scoped availability cache version."""
    return f"avail:ver:prof:{clinic_id}:{professional_id}"


def build_availability_cache_key(
    *,
    clinic_id: uuid.UUID,
    professional_id: uuid.UUID,
    prof_version: int,
    clinic_version: int,
    service_id: uuid.UUID,
    day: date,
) -> str:
    """Build deterministic versioned key: avail:{clinic}:{prof}:v{pv}:cv{cv}:{service}:{day}."""
    return (
        f"avail:{clinic_id}:{professional_id}:v{prof_version}:cv{clinic_version}:"
        f"{service_id}:{day.isoformat()}"
    )


class AvailabilityCache:
    """Disposable versioned Redis cache for availability slots with graceful degradation."""

    def __init__(
        self,
        redis: aioredis.Redis | None,
        *,
        ttl_seconds: int = AVAILABILITY_CACHE_TTL_SECONDS,
        op_timeout_seconds: float = _REDIS_OP_TIMEOUT_SECONDS,
    ) -> None:
        self._redis = redis
        self._ttl_seconds = ttl_seconds
        self._op_timeout_seconds = op_timeout_seconds

    async def _read_versions(
        self,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
    ) -> tuple[int, int] | None:
        """Read (pv, cv). Returns None if Redis failed or version counters are missing."""
        if self._redis is None:
            return None
        p_key = build_professional_version_key(clinic_id, professional_id)
        c_key = build_clinic_version_key(clinic_id)
        try:
            pv_raw, cv_raw = await asyncio.wait_for(
                asyncio.gather(self._redis.get(p_key), self._redis.get(c_key)),
                timeout=self._op_timeout_seconds,
            )
        except (RedisError, TimeoutError, OSError) as exc:
            logger.warning(
                "availability_cache_version_read_failed",
                clinic_id=str(clinic_id),
                error_class=type(exc).__name__,
            )
            return None

        if pv_raw is None or cv_raw is None:
            logger.warning(
                "availability_cache_version_missing_bypass",
                clinic_id=str(clinic_id),
                professional_id=str(professional_id),
            )
            return None

        try:
            return int(pv_raw), int(cv_raw)
        except (TypeError, ValueError):
            return None

    async def _ensure_versions_for_write(
        self,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
    ) -> tuple[int, int] | None:
        """Ensure version counters exist in Redis before writing newly computed slots."""
        if self._redis is None:
            return None
        p_key = build_professional_version_key(clinic_id, professional_id)
        c_key = build_clinic_version_key(clinic_id)
        seed_val = int(pytime.time() * 1000)
        try:
            await asyncio.wait_for(
                asyncio.gather(
                    self._redis.set(p_key, seed_val, nx=True),
                    self._redis.set(c_key, seed_val, nx=True),
                ),
                timeout=self._op_timeout_seconds,
            )
            pv_raw, cv_raw = await asyncio.wait_for(
                asyncio.gather(self._redis.get(p_key), self._redis.get(c_key)),
                timeout=self._op_timeout_seconds,
            )
            if pv_raw is None or cv_raw is None:
                return None
            return int(pv_raw), int(cv_raw)
        except (RedisError, TimeoutError, OSError, TypeError, ValueError) as exc:
            logger.warning(
                "availability_cache_version_init_failed",
                clinic_id=str(clinic_id),
                error_class=type(exc).__name__,
            )
            return None

    async def get_day_slots(
        self,
        *,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
        service_id: uuid.UUID,
        day: date,
        versions: tuple[int, int] | None = None,
    ) -> list[AvailabilitySlotResponse] | None:
        if self._redis is None:
            return None
        resolved = versions if versions is not None else await self._read_versions(
            clinic_id, professional_id
        )
        if resolved is None:
            return None
        pv, cv = resolved
        key = build_availability_cache_key(
            clinic_id=clinic_id,
            professional_id=professional_id,
            prof_version=pv,
            clinic_version=cv,
            service_id=service_id,
            day=day,
        )
        try:
            raw = await asyncio.wait_for(
                self._redis.get(key),
                timeout=self._op_timeout_seconds,
            )
        except (RedisError, TimeoutError, OSError) as exc:
            logger.warning(
                "availability_cache_read_failed",
                clinic_id=str(clinic_id),
                error_class=type(exc).__name__,
            )
            return None

        if raw is None:
            return None

        try:
            decoded = json.loads(raw)
            if not isinstance(decoded, list):
                return None
            return [
                AvailabilitySlotResponse(
                    starts_at=datetime.fromisoformat(item["starts_at"]),
                    ends_at=datetime.fromisoformat(item["ends_at"]),
                )
                for item in decoded
            ]
        except (ValueError, KeyError, TypeError):
            logger.warning(
                "availability_cache_corrupted_json",
                clinic_id=str(clinic_id),
            )
            return None

    async def set_day_slots(
        self,
        *,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
        service_id: uuid.UUID,
        day: date,
        slots: list[AvailabilitySlotResponse],
        versions: tuple[int, int] | None = None,
    ) -> None:
        if self._redis is None:
            return
        resolved = (
            versions
            if versions is not None
            else await self._ensure_versions_for_write(clinic_id, professional_id)
        )
        if resolved is None:
            return
        pv, cv = resolved
        key = build_availability_cache_key(
            clinic_id=clinic_id,
            professional_id=professional_id,
            prof_version=pv,
            clinic_version=cv,
            service_id=service_id,
            day=day,
        )
        payload = json.dumps(
            [
                {
                    "starts_at": slot.starts_at.isoformat(),
                    "ends_at": slot.ends_at.isoformat(),
                }
                for slot in slots
            ]
        )
        try:
            await asyncio.wait_for(
                self._redis.set(key, payload, ex=self._ttl_seconds),
                timeout=self._op_timeout_seconds,
            )
        except (RedisError, TimeoutError, OSError) as exc:
            logger.warning(
                "availability_cache_write_failed",
                clinic_id=str(clinic_id),
                error_class=type(exc).__name__,
            )

    async def bump_professional(
        self,
        clinic_id: uuid.UUID,
        professional_id: uuid.UUID,
    ) -> None:
        """Increment professional cache version via Redis INCR (no TTL)."""
        if self._redis is None:
            return
        key = build_professional_version_key(clinic_id, professional_id)
        try:
            await asyncio.wait_for(self._redis.incr(key), timeout=self._op_timeout_seconds)
        except (RedisError, TimeoutError, OSError) as exc:
            logger.warning(
                "availability_cache_professional_bump_failed",
                clinic_id=str(clinic_id),
                professional_id=str(professional_id),
                error_class=type(exc).__name__,
            )

    async def bump_clinic(self, clinic_id: uuid.UUID) -> None:
        """Increment clinic cache version via Redis INCR (no TTL)."""
        if self._redis is None:
            return
        key = build_clinic_version_key(clinic_id)
        try:
            await asyncio.wait_for(self._redis.incr(key), timeout=self._op_timeout_seconds)
        except (RedisError, TimeoutError, OSError) as exc:
            logger.warning(
                "availability_cache_clinic_bump_failed",
                clinic_id=str(clinic_id),
                error_class=type(exc).__name__,
            )


class AvailabilityService:
    """Calculates bookable slots using PostgreSQL as source of truth and Redis as cache."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        clock: Clock,
        redis: aioredis.Redis | None = None,
    ) -> None:
        self._repo = AvailabilityRepository(session)
        self._clock = clock
        self._cache = AvailabilityCache(redis)

    async def get_availability(
        self,
        *,
        clinic_id: uuid.UUID,
        query: AvailabilityQueryParams,
    ) -> AvailabilityResponse:
        clinic = await self._repo.get_clinic(clinic_id)
        if clinic is None:
            raise NotFoundError("Clínica não encontrada.")

        professional = await self._repo.get_active_professional(clinic_id, query.professional_id)
        if professional is None:
            raise NotFoundError("Profissional não encontrado.")

        service = await self._repo.get_active_service(clinic_id, query.service_id)
        if service is None:
            raise NotFoundError("Serviço não encontrado.")

        offers = await self._repo.professional_offers_service(
            clinic_id, query.professional_id, query.service_id
        )
        if not offers:
            raise AppError(
                "Profissional não realiza o serviço selecionado.",
                status_code=422,
                error_code="service_not_offered_by_professional",
                title="Serviço incompatível com o profissional",
            )

        resolve_clinic_timezone(clinic.timezone)
        days: list[date] = []
        cursor = query.date_from
        while cursor <= query.date_to:
            days.append(cursor)
            cursor += timedelta(days=1)

        versions = await self._cache._read_versions(clinic_id, query.professional_id)
        cached_by_day: dict[date, list[AvailabilitySlotResponse]] = {}
        missing_days: list[date] = []
        for day in days:
            hit = (
                await self._cache.get_day_slots(
                    clinic_id=clinic_id,
                    professional_id=query.professional_id,
                    service_id=query.service_id,
                    day=day,
                    versions=versions,
                )
                if versions is not None
                else None
            )
            if hit is not None:
                cached_by_day[day] = hit
            else:
                missing_days.append(day)

        if missing_days:
            range_start_utc = local_wall_time_to_utc(
                missing_days[0],
                time(0, 0),
                clinic.timezone,
                fold=0,
                nonexistent_policy="shift_forward",
            )
            range_end_utc = local_wall_time_to_utc(
                missing_days[-1] + timedelta(days=1),
                time(0, 0),
                clinic.timezone,
                fold=1,
                nonexistent_policy="shift_forward",
            )

            working_hours = await self._repo.list_working_hours(clinic_id, query.professional_id)
            blocks = await self._repo.list_schedule_blocks(
                clinic_id=clinic_id,
                professional_id=query.professional_id,
                window_start_utc=range_start_utc,
                window_end_utc=range_end_utc,
            )
            appointments = await self._repo.list_active_appointment_intervals(
                clinic_id=clinic_id,
                professional_id=query.professional_id,
                window_start_utc=range_start_utc,
                window_end_utc=range_end_utc,
            )

            wh_by_weekday: dict[int, list[tuple[time, time]]] = {}
            for wh in working_hours:
                wh_by_weekday.setdefault(wh.weekday, []).append((wh.start_time, wh.end_time))

            write_versions = (
                versions
                if versions is not None
                else await self._cache._ensure_versions_for_write(
                    clinic_id, query.professional_id
                )
            )

            for day in missing_days:
                day_slots: list[AvailabilitySlotResponse] = []
                for start_t, end_t in wh_by_weekday.get(day.weekday(), []):
                    utc_start = local_wall_time_to_utc(
                        day,
                        start_t,
                        clinic.timezone,
                        fold=0,
                        nonexistent_policy="shift_forward",
                    )
                    utc_end = local_wall_time_to_utc(
                        day,
                        end_t,
                        clinic.timezone,
                        fold=1,
                        nonexistent_policy="shift_forward",
                    )
                    for slot_start, slot_end in generate_grid_slots_for_window(
                        window_start=utc_start,
                        window_end=utc_end,
                        duration_minutes=service.duration_minutes,
                        buffer_minutes=service.buffer_minutes,
                        slot_step_minutes=clinic.slot_step_minutes,
                        blocks=blocks,
                        occupied_appointments=appointments,
                    ):
                        day_slots.append(
                            AvailabilitySlotResponse(starts_at=slot_start, ends_at=slot_end)
                        )

                cached_by_day[day] = day_slots
                await self._cache.set_day_slots(
                    clinic_id=clinic_id,
                    professional_id=query.professional_id,
                    service_id=query.service_id,
                    day=day,
                    slots=day_slots,
                    versions=write_versions,
                )

        now = self._clock.now()
        min_start = now + timedelta(minutes=clinic.min_booking_notice_minutes)
        max_start = now + timedelta(days=clinic.booking_horizon_days)

        filtered_slots: list[AvailabilitySlotResponse] = []
        for day in days:
            for slot in cached_by_day.get(day, []):
                if min_start <= slot.starts_at <= max_start:
                    filtered_slots.append(slot)

        return AvailabilityResponse(
            clinic_id=clinic_id,
            professional_id=query.professional_id,
            service_id=query.service_id,
            duration_minutes=service.duration_minutes,
            buffer_minutes=service.buffer_minutes,
            timezone=clinic.timezone,
            slots=filtered_slots,
        )
