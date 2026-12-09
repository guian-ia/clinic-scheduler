from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.schemas.appointments import AvailabilitySlotResponse
from app.services.availability import (
    AVAILABILITY_CACHE_TTL_SECONDS,
    AvailabilityCache,
    build_availability_cache_key,
    build_clinic_version_key,
    build_professional_version_key,
)
from app.services.scheduling_rules import generate_grid_slots_for_window


def test_fixed_grid_slot_generation_unit() -> None:
    w_start = datetime(2026, 12, 10, 11, 0, tzinfo=UTC)
    w_end = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)

    # Partial block [11:10, 11:50) -> 11:00 overlaps, 11:15 overlaps, 11:30 overlaps,
    # 11:45 overlaps; next valid grid slot is 12:00 (NOT 11:50).
    slots = generate_grid_slots_for_window(
        window_start=w_start,
        window_end=w_end,
        blocks=[
            (
                datetime(2026, 12, 10, 11, 10, tzinfo=UTC),
                datetime(2026, 12, 10, 11, 50, tzinfo=UTC),
            )
        ],
        occupied_appointments=[],
        duration_minutes=30,
        buffer_minutes=15,
        slot_step_minutes=15,
    )
    assert slots[0][0] == datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    assert slots[-1][0] == datetime(2026, 12, 10, 14, 15, tzinfo=UTC)

    # Window smaller than duration+buffer yields no slots
    assert (
        generate_grid_slots_for_window(
            window_start=w_start,
            window_end=datetime(2026, 12, 10, 11, 30, tzinfo=UTC),
            blocks=[],
            occupied_appointments=[],
            duration_minutes=30,
            buffer_minutes=15,
            slot_step_minutes=15,
        )
        == []
    )


def test_cache_key_isolation_and_version_uniqueness() -> None:
    c1, c2 = uuid.uuid4(), uuid.uuid4()
    p1, p2 = uuid.uuid4(), uuid.uuid4()
    s1, s2 = uuid.uuid4(), uuid.uuid4()
    d1, d2 = date(2026, 12, 10), date(2026, 12, 11)

    k1 = build_availability_cache_key(
        clinic_id=c1,
        professional_id=p1,
        prof_version=1,
        clinic_version=1,
        service_id=s1,
        day=d1,
    )
    assert ":v1:cv1:" in k1
    assert k1 != build_availability_cache_key(
        clinic_id=c2,
        professional_id=p1,
        prof_version=1,
        clinic_version=1,
        service_id=s1,
        day=d1,
    )
    assert k1 != build_availability_cache_key(
        clinic_id=c1,
        professional_id=p2,
        prof_version=1,
        clinic_version=1,
        service_id=s1,
        day=d1,
    )
    assert k1 != build_availability_cache_key(
        clinic_id=c1,
        professional_id=p1,
        prof_version=2,
        clinic_version=1,
        service_id=s1,
        day=d1,
    )
    assert k1 != build_availability_cache_key(
        clinic_id=c1,
        professional_id=p1,
        prof_version=1,
        clinic_version=2,
        service_id=s1,
        day=d1,
    )
    assert k1 != build_availability_cache_key(
        clinic_id=c1,
        professional_id=p1,
        prof_version=1,
        clinic_version=1,
        service_id=s2,
        day=d1,
    )
    assert k1 != build_availability_cache_key(
        clinic_id=c1,
        professional_id=p1,
        prof_version=1,
        clinic_version=1,
        service_id=s1,
        day=d2,
    )
    assert build_clinic_version_key(c1) != build_clinic_version_key(c2)
    assert build_professional_version_key(c1, p1) != build_professional_version_key(c1, p2)


async def test_availability_cache_versioned_hit_miss_corrupt_and_degradation() -> None:
    c_id, p_id, s_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    day = date(2026, 12, 10)
    slot = AvailabilitySlotResponse(
        starts_at=datetime(2026, 12, 10, 11, 0, tzinfo=UTC),
        ends_at=datetime(2026, 12, 10, 11, 30, tzinfo=UTC),
    )
    p_ver_key = build_professional_version_key(c_id, p_id)
    c_ver_key = build_clinic_version_key(c_id)
    day_key = build_availability_cache_key(
        clinic_id=c_id,
        professional_id=p_id,
        prof_version=1,
        clinic_version=1,
        service_id=s_id,
        day=day,
    )

    # 1. Missing version counters -> safe bypass (returns None, never reads day_key)
    redis_no_ver = SimpleNamespace(
        get=AsyncMock(return_value=None),
    )
    cache_no_ver = AvailabilityCache(redis_no_ver)  # type: ignore[arg-type]
    assert (
        await cache_no_ver.get_day_slots(
            clinic_id=c_id, professional_id=p_id, service_id=s_id, day=day
        )
        is None
    )
    called_keys = [call.args[0] for call in redis_no_ver.get.await_args_list]
    assert day_key not in called_keys

    # 2. Write ensures versions via set(..., nx=True) and sets TTL 30s; hit reads versioned key;
    #    corrupted JSON returns None without raising.
    day_reads = iter(
        [
            None,
            '[{"starts_at": "2026-12-10T11:00:00+00:00", '
            '"ends_at": "2026-12-10T11:30:00+00:00"}]',
            "{not-valid-json",
        ]
    )

    async def _fake_get(key: str) -> str | None:
        if key in (p_ver_key, c_ver_key):
            return "1"
        return next(day_reads)

    redis_ok = SimpleNamespace(
        get=AsyncMock(side_effect=_fake_get),
        set=AsyncMock(return_value=True),
        incr=AsyncMock(return_value=2),
    )
    cache = AvailabilityCache(redis_ok)  # type: ignore[arg-type]
    assert (
        await cache.get_day_slots(
            clinic_id=c_id, professional_id=p_id, service_id=s_id, day=day
        )
        is None
    )
    await cache.set_day_slots(
        clinic_id=c_id, professional_id=p_id, service_id=s_id, day=day, slots=[slot]
    )
    # Last set call is the day key with ex=30
    assert redis_ok.set.await_args_list[-1].args[0] == day_key
    assert redis_ok.set.await_args_list[-1].kwargs["ex"] == AVAILABILITY_CACHE_TTL_SECONDS == 30

    hit = await cache.get_day_slots(
        clinic_id=c_id, professional_id=p_id, service_id=s_id, day=day
    )
    assert hit == [slot]

    corrupt = await cache.get_day_slots(
        clinic_id=c_id, professional_id=p_id, service_id=s_id, day=day
    )
    assert corrupt is None

    # Bumps call INCR
    await cache.bump_professional(c_id, p_id)
    await cache.bump_clinic(c_id)
    assert redis_ok.incr.await_count == 2

    # 3. Redis failures on read, write, and bump degrade gracefully
    redis_broken = SimpleNamespace(
        get=AsyncMock(side_effect=RedisConnectionError("read down")),
        set=AsyncMock(side_effect=RedisTimeoutError("write timeout")),
        incr=AsyncMock(side_effect=RedisConnectionError("incr down")),
    )
    broken_cache = AvailabilityCache(redis_broken)  # type: ignore[arg-type]
    assert (
        await broken_cache.get_day_slots(
            clinic_id=c_id, professional_id=p_id, service_id=s_id, day=day
        )
        is None
    )
    await broken_cache.set_day_slots(
        clinic_id=c_id, professional_id=p_id, service_id=s_id, day=day, slots=[slot]
    )
    await broken_cache.bump_professional(c_id, p_id)
    await broken_cache.bump_clinic(c_id)
