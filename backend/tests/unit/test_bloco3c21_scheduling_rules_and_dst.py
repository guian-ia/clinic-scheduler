from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.core.appointments import (
    ensure_min_booking_notice,
    ensure_not_in_past,
    ensure_within_booking_horizon,
    is_ambiguous_local_time,
    local_wall_time_to_utc,
)
from app.core.clock import FixedClock
from app.services.scheduling_rules import (
    generate_grid_slots_for_window,
    validate_booking_interval,
)


def test_scheduling_rules_matrix_and_half_open_intervals() -> None:
    # Working window: 08:00-12:00 UTC, step 15m, duration 30m, buffer 15m
    w_start = datetime(2026, 12, 10, 8, 0, tzinfo=UTC)
    w_end = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    windows = [(w_start, w_end)]

    # Adjacent appointments [08:00, 08:45) and [08:45, 09:30) do not conflict
    existing = [
        (datetime(2026, 12, 10, 8, 0, tzinfo=UTC), datetime(2026, 12, 10, 8, 45, tzinfo=UTC))
    ]
    ok, reason = validate_booking_interval(
        candidate_start=datetime(2026, 12, 10, 8, 45, tzinfo=UTC),
        duration_minutes=30,
        buffer_minutes=15,
        working_windows=windows,
        blocks=[],
        occupied_appointments=existing,
        slot_step_minutes=15,
        mode="normal",
    )
    assert ok is True
    assert reason is None

    # Partial overlap rejected
    ok_ov, reason_ov = validate_booking_interval(
        candidate_start=datetime(2026, 12, 10, 8, 30, tzinfo=UTC),
        duration_minutes=30,
        buffer_minutes=15,
        working_windows=windows,
        blocks=[],
        occupied_appointments=existing,
        slot_step_minutes=15,
        mode="normal",
    )
    assert ok_ov is False
    assert reason_ov == "conflict_with_appointment"

    # Block at window start [08:00, 08:30) and end [11:30, 12:00)
    blocks = [
        (datetime(2026, 12, 10, 8, 0, tzinfo=UTC), datetime(2026, 12, 10, 8, 30, tzinfo=UTC)),
        (datetime(2026, 12, 10, 11, 30, tzinfo=UTC), datetime(2026, 12, 10, 12, 0, tzinfo=UTC)),
    ]
    ok_blk, reason_blk = validate_booking_interval(
        candidate_start=datetime(2026, 12, 10, 8, 15, tzinfo=UTC),
        duration_minutes=30,
        buffer_minutes=0,
        working_windows=windows,
        blocks=blocks,
        occupied_appointments=[],
        slot_step_minutes=15,
        mode="normal",
    )
    assert ok_blk is False
    assert reason_blk == "conflict_with_block"

    # Normal booking at 11:30 with 20m duration + 15m buffer exceeds 12:00 -> rejected
    ok_buf, reason_buf = validate_booking_interval(
        candidate_start=datetime(2026, 12, 10, 11, 30, tzinfo=UTC),
        duration_minutes=20,
        buffer_minutes=15,
        working_windows=windows,
        blocks=[],
        occupied_appointments=[],
        slot_step_minutes=15,
        mode="normal",
    )
    assert ok_buf is False
    assert reason_buf == "outside_working_hours"

    # Walk-in at 11:35 (unaligned) with 20m duration + 15m buffer:
    # duration fits <= 12:00 (11:55 <= 12:00), buffer ignored for window, alignment waived
    ok_walk, reason_walk = validate_booking_interval(
        candidate_start=datetime(2026, 12, 10, 11, 35, tzinfo=UTC),
        duration_minutes=20,
        buffer_minutes=15,
        working_windows=windows,
        blocks=[],
        occupied_appointments=[],
        slot_step_minutes=15,
        mode="walk_in",
    )
    assert ok_walk is True
    assert reason_walk is None

    # Normal booking unaligned to grid rejected
    ok_align, reason_align = validate_booking_interval(
        candidate_start=datetime(2026, 12, 10, 9, 10, tzinfo=UTC),
        duration_minutes=30,
        buffer_minutes=0,
        working_windows=windows,
        blocks=[],
        occupied_appointments=[],
        slot_step_minutes=15,
        mode="normal",
    )
    assert ok_align is False
    assert reason_align == "not_aligned_to_grid"


def test_fixed_slot_grid_preserved_after_appointments_and_blocks() -> None:
    # Example 1: 08:00-12:00, step 15m, dur 30m, buf 0, appt 09:10-09:40 -> next is 09:45
    w_start = datetime(2026, 12, 10, 8, 0, tzinfo=UTC)
    w_end = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    slots = generate_grid_slots_for_window(
        window_start=w_start,
        window_end=w_end,
        duration_minutes=30,
        buffer_minutes=0,
        slot_step_minutes=15,
        blocks=[],
        occupied_appointments=[
            (datetime(2026, 12, 10, 9, 10, tzinfo=UTC), datetime(2026, 12, 10, 9, 40, tzinfo=UTC))
        ],
    )
    starts = [s[0] for s in slots]
    # 08:00, 08:15, 08:30, 08:45 (ends 09:15 > 09:10 -> excluded!), ... 09:45 is next!
    assert datetime(2026, 12, 10, 8, 30, tzinfo=UTC) in starts
    assert datetime(2026, 12, 10, 8, 45, tzinfo=UTC) not in starts
    assert datetime(2026, 12, 10, 9, 40, tzinfo=UTC) not in starts
    assert datetime(2026, 12, 10, 9, 45, tzinfo=UTC) in starts

    # Example 2: 13:30-17:00, step 20m -> 13:30, 13:50, 14:10, 14:30, 14:50...
    slots_2 = generate_grid_slots_for_window(
        window_start=datetime(2026, 12, 10, 13, 30, tzinfo=UTC),
        window_end=datetime(2026, 12, 10, 17, 0, tzinfo=UTC),
        duration_minutes=20,
        buffer_minutes=0,
        slot_step_minutes=20,
        blocks=[],
        occupied_appointments=[],
    )
    assert [s[0] for s in slots_2[:5]] == [
        datetime(2026, 12, 10, 13, 30, tzinfo=UTC),
        datetime(2026, 12, 10, 13, 50, tzinfo=UTC),
        datetime(2026, 12, 10, 14, 10, tzinfo=UTC),
        datetime(2026, 12, 10, 14, 30, tzinfo=UTC),
        datetime(2026, 12, 10, 14, 50, tzinfo=UTC),
    ]


@pytest.mark.parametrize(
    ("tz_name", "target_date"),
    [
        ("America/Sao_Paulo", date(2027, 3, 14)),
        ("America/Sao_Paulo", date(2027, 11, 7)),
        ("America/Manaus", date(2027, 3, 14)),
        ("America/Manaus", date(2027, 11, 7)),
        ("America/New_York", date(2027, 3, 14)),
        ("America/New_York", date(2027, 11, 7)),
    ],
)
def test_dst_real_iana_transitions_2027(tz_name: str, target_date: date) -> None:
    # Window 01:00 - 04:00 local time
    start_utc = local_wall_time_to_utc(
        target_date,
        time(1, 0),
        tz_name,
        fold=0,
        nonexistent_policy="shift_forward",
    )
    end_utc = local_wall_time_to_utc(
        target_date,
        time(4, 0),
        tz_name,
        fold=1,
        nonexistent_policy="shift_forward",
    )
    slots = generate_grid_slots_for_window(
        window_start=start_utc,
        window_end=end_utc,
        duration_minutes=30,
        buffer_minutes=0,
        slot_step_minutes=30,
        blocks=[],
        occupied_appointments=[],
    )
    # No duplicates in UTC
    starts = [s[0] for s in slots]
    assert len(starts) == len(set(starts))

    # Every slot must be within [start_utc, end_utc) and have exact 30m real duration
    for s_start, s_end in slots:
        assert start_utc <= s_start < s_end <= end_utc
        assert (s_end - s_start) == timedelta(minutes=30)

    if tz_name == "America/New_York" and target_date == date(2027, 3, 14):
        # Spring forward skips 02:00-03:00 -> 2 hours total (4 slots of 30m)
        assert len(slots) == 4
        local_hours = [s[0].astimezone(ZoneInfo(tz_name)).hour for s in slots]
        assert 2 not in local_hours
    elif tz_name == "America/New_York" and target_date == date(2027, 11, 7):
        # Fall back repeats 01:00-02:00 -> 4 hours total (8 slots of 30m)
        assert len(slots) == 8
    else:
        # Sao Paulo and Manaus have no DST in 2027 -> 3 hours total (6 slots of 30m)
        assert len(slots) == 6


def _find_2027_dst_transitions(tz_name: str) -> tuple[datetime, datetime]:
    """Derive 2027 spring-forward and fall-back UTC instants directly from zoneinfo."""
    tz = ZoneInfo(tz_name)
    cursor = datetime(2027, 1, 1, 0, 0, tzinfo=UTC)
    end = datetime(2028, 1, 1, 0, 0, tzinfo=UTC)
    prev_offset = cursor.astimezone(tz).utcoffset()
    spring_utc: datetime | None = None
    fall_utc: datetime | None = None

    while cursor < end:
        nxt = cursor + timedelta(minutes=30)
        cur_offset = nxt.astimezone(tz).utcoffset()
        if prev_offset is not None and cur_offset is not None and cur_offset != prev_offset:
            if cur_offset > prev_offset:
                spring_utc = nxt
            else:
                fall_utc = nxt
        prev_offset = cur_offset
        cursor = nxt

    assert spring_utc is not None, f"Expected spring-forward transition in 2027 for {tz_name}"
    assert fall_utc is not None, f"Expected fall-back transition in 2027 for {tz_name}"
    return spring_utc, fall_utc


@pytest.mark.parametrize(
    "tz_name",
    [
        "America/New_York",
        "America/Santiago",
        "Australia/Sydney",
        "Australia/Lord_Howe",
    ],
)
def test_dst_dynamic_transitions_2027_all_zones(tz_name: str) -> None:
    tz = ZoneInfo(tz_name)
    spring_utc, fall_utc = _find_2027_dst_transitions(tz_name)

    # 1. Spring-forward: window crossing transition + nonexistent wall time inside gap
    before_spring_local = (spring_utc - timedelta(minutes=60)).astimezone(tz)
    after_spring_local = (spring_utc + timedelta(minutes=120)).astimezone(tz)
    win_start = local_wall_time_to_utc(
        before_spring_local.date(),
        before_spring_local.time(),
        tz_name,
        fold=0,
        nonexistent_policy="shift_forward",
    )
    win_end = local_wall_time_to_utc(
        after_spring_local.date(),
        after_spring_local.time(),
        tz_name,
        fold=1,
        nonexistent_policy="shift_forward",
    )
    slots = generate_grid_slots_for_window(
        window_start=win_start,
        window_end=win_end,
        duration_minutes=30,
        buffer_minutes=0,
        slot_step_minutes=15,
        blocks=[],
        occupied_appointments=[],
    )
    assert len(slots) >= 1
    starts = [s[0] for s in slots]
    assert starts == sorted(starts)
    assert len(starts) == len(set(starts))
    for i in range(len(slots) - 1):
        assert slots[i][1] <= slots[i + 1][0] or slots[i][0] < slots[i + 1][0]

    # Exact nonexistent wall time (15m after the pre-transition minute)
    pre_local = (spring_utc - timedelta(minutes=1)).astimezone(tz)
    gap_dt = datetime.combine(pre_local.date(), pre_local.time()) + timedelta(minutes=16)
    with pytest.raises(ValueError, match="inexistente"):
        local_wall_time_to_utc(
            gap_dt.date(), gap_dt.time(), tz_name, fold=0, nonexistent_policy="raise"
        )
    shifted_start = local_wall_time_to_utc(
        gap_dt.date(), gap_dt.time(), tz_name, fold=0, nonexistent_policy="shift_forward"
    )
    shifted_end = shifted_start + timedelta(minutes=90)
    shifted_slots = generate_grid_slots_for_window(
        window_start=shifted_start,
        window_end=shifted_end,
        duration_minutes=30,
        buffer_minutes=0,
        slot_step_minutes=15,
        blocks=[],
        occupied_appointments=[],
    )
    assert shifted_slots[0][0] == shifted_start
    assert len(shifted_slots) == 5  # 0, 15, 30, 45, 60 -> last ends at +90m

    # Coherence with booking validation & appointment temporal rules
    clock = FixedClock(win_start - timedelta(hours=2))
    for s_start, s_end in [*slots, *shifted_slots]:
        origin = win_start if s_start in starts else shifted_start
        ok, reason = validate_booking_interval(
            candidate_start=s_start,
            duration_minutes=30,
            buffer_minutes=0,
            working_windows=[(origin, win_end if origin == win_start else shifted_end)],
            blocks=[],
            occupied_appointments=[],
            slot_step_minutes=15,
            grid_origin=origin,
            mode="normal",
        )
        assert ok is True, f"Offered slot {s_start} rejected: {reason}"
        assert (s_end - s_start) == timedelta(minutes=30)
        ensure_not_in_past(s_start, clock=clock)
        ensure_min_booking_notice(s_start, min_notice_minutes=30, clock=clock)
        ensure_within_booking_horizon(s_start, horizon_days=365, clock=clock)

    # 2. Fall-back: window starting in ambiguous time (fold=0) and ending in ambiguous (fold=1)
    ambig_local = (fall_utc + timedelta(minutes=15)).astimezone(tz)
    assert is_ambiguous_local_time(ambig_local.date(), ambig_local.time(), tz_name) is True

    fb_start_fold0 = local_wall_time_to_utc(
        ambig_local.date(),
        ambig_local.time(),
        tz_name,
        fold=0,
        nonexistent_policy="shift_forward",
    )
    fb_end_fold1 = local_wall_time_to_utc(
        ambig_local.date(),
        ambig_local.time(),
        tz_name,
        fold=1,
        nonexistent_policy="shift_forward",
    )
    assert fb_start_fold0 < fb_end_fold1

    fb_slots = generate_grid_slots_for_window(
        window_start=fb_start_fold0,
        window_end=fb_end_fold1,
        duration_minutes=30,
        buffer_minutes=0,
        slot_step_minutes=15,
        blocks=[],
        occupied_appointments=[],
    )
    fb_starts = [s[0] for s in fb_slots]
    assert fb_starts == sorted(fb_starts)
    assert len(fb_starts) == len(set(fb_starts))
    # Lord Howe has 30m DST shift -> 1 slot; 60m DST zones -> 3 slots (0, 15, 30)
    expected_count = 1 if tz_name == "Australia/Lord_Howe" else 3
    assert len(fb_slots) == expected_count
    for s_start, _ in fb_slots:
        ok, reason = validate_booking_interval(
            candidate_start=s_start,
            duration_minutes=30,
            buffer_minutes=0,
            working_windows=[(fb_start_fold0, fb_end_fold1)],
            blocks=[],
            occupied_appointments=[],
            slot_step_minutes=15,
            grid_origin=fb_start_fold0,
            mode="normal",
        )
        assert ok is True, f"Ambiguous offered slot {s_start} rejected: {reason}"
