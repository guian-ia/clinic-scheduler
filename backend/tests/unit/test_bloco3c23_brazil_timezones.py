from __future__ import annotations

import importlib.metadata
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, available_timezones

import pytest
from pydantic import ValidationError

from app.core.appointments import (
    ensure_min_booking_notice,
    ensure_not_in_past,
    ensure_within_booking_horizon,
    is_ambiguous_local_time,
    local_wall_time_to_utc,
)
from app.core.clock import FixedClock
from app.models.platform import Clinic
from app.schemas.clinic import ClinicUpdateRequest
from app.services.scheduling_rules import generate_grid_slots_for_window, validate_booking_interval

BRAZILIAN_TIMEZONES = (
    "America/Sao_Paulo",
    "America/Manaus",
    "America/Rio_Branco",
    "America/Noronha",
)


def _find_dst_transitions_in_range(
    tz_name: str, start_utc: datetime, end_utc: datetime
) -> list[tuple[datetime, timedelta]]:
    tz = ZoneInfo(tz_name)
    cursor = start_utc
    prev_offset = cursor.astimezone(tz).utcoffset()
    found: list[tuple[datetime, timedelta]] = []
    while cursor < end_utc:
        nxt = cursor + timedelta(minutes=30)
        cur_offset = nxt.astimezone(tz).utcoffset()
        if prev_offset is not None and cur_offset is not None and cur_offset != prev_offset:
            found.append((nxt, cur_offset - prev_offset))
        prev_offset = cur_offset
        cursor = nxt
    return found


@pytest.mark.parametrize("tz_name", BRAZILIAN_TIMEZONES)
def test_brazilian_timezones_constant_offset_and_zero_slot_drift_2027(tz_name: str) -> None:
    tz = ZoneInfo(tz_name)
    transitions = _find_dst_transitions_in_range(
        tz_name,
        datetime(2027, 1, 1, 0, 0, tzinfo=UTC),
        datetime(2028, 1, 1, 0, 0, tzinfo=UTC),
    )
    assert transitions == []

    # Check 1st of every month in 2027: same local 08:00-10:00 yields identical UTC time-of-day
    expected_utc_times: set[tuple[int, int]] = set()
    for month in range(1, 13):
        d = date(2027, month, 1)
        win_start = local_wall_time_to_utc(d, time(8, 0), tz_name, fold=0)
        win_end = local_wall_time_to_utc(d, time(10, 0), tz_name, fold=1)
        slots = generate_grid_slots_for_window(
            window_start=win_start,
            window_end=win_end,
            duration_minutes=30,
            buffer_minutes=0,
            slot_step_minutes=30,
            blocks=[],
            occupied_appointments=[],
        )
        assert len(slots) == 4
        assert slots[0][0].astimezone(tz).time() == time(8, 0)
        expected_utc_times.add((slots[0][0].hour, slots[0][0].minute))
        for s_start, _ in slots:
            ok, reason = validate_booking_interval(
                candidate_start=s_start,
                duration_minutes=30,
                buffer_minutes=0,
                working_windows=[(win_start, win_end)],
                blocks=[],
                occupied_appointments=[],
                slot_step_minutes=30,
                grid_origin=win_start,
                mode="normal",
            )
            assert ok is True, reason

    # Only 1 unique UTC start hour:minute across all 12 months of 2027
    assert len(expected_utc_times) == 1


def test_brazil_historical_dst_2018_2019_sao_paulo() -> None:
    tz_name = "America/Sao_Paulo"
    tz = ZoneInfo(tz_name)
    transitions = _find_dst_transitions_in_range(
        tz_name,
        datetime(2018, 10, 1, 0, 0, tzinfo=UTC),
        datetime(2019, 4, 1, 0, 0, tzinfo=UTC),
    )
    assert len(transitions) == 2
    spring_utc, spring_delta = transitions[0]
    fall_utc, fall_delta = transitions[1]
    assert spring_delta == timedelta(hours=1)
    assert fall_delta == timedelta(hours=-1)

    # Historical spring-forward: nonexistent 00:15 local shifts forward to 01:15
    pre_local = (spring_utc - timedelta(minutes=1)).astimezone(tz)
    gap_dt = datetime.combine(pre_local.date(), pre_local.time()) + timedelta(minutes=16)
    with pytest.raises(ValueError, match="inexistente"):
        local_wall_time_to_utc(gap_dt.date(), gap_dt.time(), tz_name, nonexistent_policy="raise")

    shifted = local_wall_time_to_utc(
        gap_dt.date(), gap_dt.time(), tz_name, nonexistent_policy="shift_forward"
    )
    slots = generate_grid_slots_for_window(
        window_start=shifted,
        window_end=shifted + timedelta(minutes=60),
        duration_minutes=30,
        buffer_minutes=0,
        slot_step_minutes=30,
        blocks=[],
        occupied_appointments=[],
    )
    assert len(slots) == 2
    for s_start, _ in slots:
        ok, _ = validate_booking_interval(
            candidate_start=s_start,
            duration_minutes=30,
            buffer_minutes=0,
            working_windows=[(shifted, shifted + timedelta(minutes=60))],
            blocks=[],
            occupied_appointments=[],
            slot_step_minutes=30,
            grid_origin=shifted,
            mode="normal",
        )
        assert ok is True

    # Historical fall-back: ambiguous local time in Feb/2019 + crossing window with FixedClock
    ambig_local = (fall_utc + timedelta(minutes=15)).astimezone(tz)
    assert is_ambiguous_local_time(ambig_local.date(), ambig_local.time(), tz_name) is True
    fb0 = local_wall_time_to_utc(ambig_local.date(), ambig_local.time(), tz_name, fold=0)
    fb1 = local_wall_time_to_utc(ambig_local.date(), ambig_local.time(), tz_name, fold=1)
    assert fb1 - fb0 == timedelta(hours=1)

    # Crossing window across historical spring-forward (pre-transition -> post-transition)
    sp_day = spring_utc.astimezone(tz).date()
    sp_start = local_wall_time_to_utc(
        (spring_utc - timedelta(minutes=30)).astimezone(tz).date(),
        (spring_utc - timedelta(minutes=30)).astimezone(tz).time().replace(second=0, microsecond=0),
        tz_name,
        fold=0,
        nonexistent_policy="shift_forward",
    )
    sp_end = local_wall_time_to_utc(
        sp_day,
        (spring_utc + timedelta(minutes=60)).astimezone(tz).time().replace(second=0, microsecond=0),
        tz_name,
        fold=1,
        nonexistent_policy="shift_forward",
    )
    sp_slots = generate_grid_slots_for_window(
        window_start=sp_start,
        window_end=sp_end,
        duration_minutes=30,
        buffer_minutes=0,
        slot_step_minutes=30,
        blocks=[],
        occupied_appointments=[],
    )
    sp_starts = [s[0] for s in sp_slots]
    assert sp_starts == sorted(sp_starts)
    assert len(sp_starts) == len(set(sp_starts))
    assert any(s < spring_utc for s in sp_starts)
    assert any(s >= spring_utc for s in sp_starts)

    clock_hist = FixedClock(sp_start - timedelta(days=1))
    for s_start, _ in sp_slots:
        ensure_not_in_past(s_start, clock=clock_hist)
        ensure_min_booking_notice(s_start, min_notice_minutes=30, clock=clock_hist)
        ensure_within_booking_horizon(s_start, horizon_days=30, clock=clock_hist)
        ok, reason = validate_booking_interval(
            candidate_start=s_start,
            duration_minutes=30,
            buffer_minutes=0,
            working_windows=[(sp_start, sp_end)],
            blocks=[],
            occupied_appointments=[],
            slot_step_minutes=30,
            grid_origin=sp_start,
            mode="normal",
        )
        assert ok is True, reason


def test_clinic_timezone_validation_default_and_tzdata_package() -> None:
    # Default in model is America/Sao_Paulo
    assert Clinic.timezone.default is None
    assert "America/Sao_Paulo" in str(Clinic.timezone.server_default.arg)

    for tz_name in BRAZILIAN_TIMEZONES:
        assert tz_name in available_timezones()
        req = ClinicUpdateRequest(timezone=tz_name)
        assert req.timezone == tz_name

    for invalid_tz in ("Invalid/Timezone", "BRT", "UTC+3", "Mars/Olympus"):
        with pytest.raises(ValidationError):
            ClinicUpdateRequest(timezone=invalid_tz)

    # Ensure Python tzdata package is installed inside container
    tzdata_version = importlib.metadata.version("tzdata")
    assert tzdata_version
