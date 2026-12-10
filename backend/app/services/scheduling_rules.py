from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from typing import Literal

from app.core.appointments import local_wall_time_to_utc

TimeWindow = tuple[datetime, datetime]
BusyInterval = tuple[datetime, datetime]
BookingMode = Literal["normal", "walk_in"]

MAX_APPOINTMENT_SPAN = timedelta(hours=24)


def validate_appointment_span(starts_at: datetime, occupied_until: datetime) -> None:
    """Enforce global domain invariant: occupied_until - starts_at <= MAX_APPOINTMENT_SPAN."""
    if occupied_until <= starts_at:
        raise ValueError("occupied_until deve ser posterior a starts_at.")
    if (occupied_until - starts_at) > MAX_APPOINTMENT_SPAN:
        raise ValueError("Duração total ocupada do agendamento não pode exceder 24 horas.")


def intervals_overlap(
    a_start: datetime,
    a_end: datetime,
    b_start: datetime,
    b_end: datetime,
) -> bool:
    """Return True iff half-open intervals [a_start, a_end) and [b_start, b_end) overlap."""
    return a_start < b_end and b_start < a_end


def validate_booking_interval(
    *,
    candidate_start: datetime,
    duration_minutes: int,
    buffer_minutes: int,
    working_windows: Sequence[TimeWindow],
    blocks: Sequence[BusyInterval],
    occupied_appointments: Sequence[BusyInterval],
    slot_step_minutes: int,
    grid_origin: datetime | None = None,
    enforce_grid_alignment: bool = True,
    enforce_buffer_in_working_hours: bool = True,
    mode: BookingMode = "normal",
    now: datetime | None = None,
) -> tuple[bool, str | None]:
    """Pure, deterministic validator shared between AvailabilityService and BookingService."""
    if now is not None and candidate_start < now:
        return False, "in_past"

    if mode == "walk_in":
        align = False
        buffer_in_wh = False
    else:
        align = enforce_grid_alignment
        buffer_in_wh = enforce_buffer_in_working_hours

    total_span = timedelta(minutes=duration_minutes + buffer_minutes)
    if total_span > MAX_APPOINTMENT_SPAN:
        return False, "exceeds_max_appointment_span"

    candidate_end = candidate_start + timedelta(minutes=duration_minutes)
    candidate_occupied_until = candidate_end + timedelta(minutes=buffer_minutes)
    required_window_end = candidate_occupied_until if buffer_in_wh else candidate_end

    containing_window: TimeWindow | None = None
    for win_start, win_end in working_windows:
        if candidate_start >= win_start and required_window_end <= win_end:
            containing_window = (win_start, win_end)
            break

    if containing_window is None:
        return False, "outside_working_hours"

    if align:
        anchor = grid_origin if grid_origin is not None else containing_window[0]
        step_delta = timedelta(minutes=slot_step_minutes)
        if (candidate_start - anchor) % step_delta != timedelta(0):
            return False, "not_aligned_to_grid"

    for blk_start, blk_end in blocks:
        if intervals_overlap(candidate_start, candidate_occupied_until, blk_start, blk_end):
            return False, "conflict_with_block"

    for appt_start, appt_occupied_until in occupied_appointments:
        if intervals_overlap(
            candidate_start,
            candidate_occupied_until,
            appt_start,
            appt_occupied_until,
        ):
            return False, "conflict_with_appointment"

    return True, None


def generate_grid_slots_for_window(
    *,
    window_start: datetime,
    window_end: datetime,
    duration_minutes: int,
    buffer_minutes: int,
    slot_step_minutes: int,
    blocks: Sequence[BusyInterval],
    occupied_appointments: Sequence[BusyInterval],
) -> list[tuple[datetime, datetime]]:
    """Generate fixed-grid [start, end) slots anchored strictly at `window_start`."""
    if window_end <= window_start:
        return []

    step = timedelta(minutes=slot_step_minutes)
    duration = timedelta(minutes=duration_minutes)
    slots: list[tuple[datetime, datetime]] = []
    windows = [(window_start, window_end)]

    k = 0
    while True:
        candidate = window_start + (k * step)
        if candidate + duration > window_end:
            break
        ok, _ = validate_booking_interval(
            candidate_start=candidate,
            duration_minutes=duration_minutes,
            buffer_minutes=buffer_minutes,
            working_windows=windows,
            blocks=blocks,
            occupied_appointments=occupied_appointments,
            slot_step_minutes=slot_step_minutes,
            grid_origin=window_start,
            mode="normal",
        )
        if ok:
            slots.append((candidate, candidate + duration))
        k += 1

    return slots


def build_working_windows_for_day(
    *,
    local_day: date,
    timezone_name: str,
    weekday_windows: Sequence[tuple[time, time]],
) -> list[TimeWindow]:
    """Convert a professional's local working windows for `local_day` into UTC [start, end)."""
    windows: list[TimeWindow] = []
    for start_t, end_t in weekday_windows:
        utc_start = local_wall_time_to_utc(
            local_day,
            start_t,
            timezone_name,
            fold=0,
            nonexistent_policy="shift_forward",
        )
        utc_end = local_wall_time_to_utc(
            local_day,
            end_t,
            timezone_name,
            fold=1,
            nonexistent_policy="shift_forward",
        )
        if utc_end > utc_start:
            windows.append((utc_start, utc_end))
    return windows
