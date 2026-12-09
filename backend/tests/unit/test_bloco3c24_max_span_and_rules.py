from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.services.scheduling_rules import (
    MAX_APPOINTMENT_SPAN,
    validate_appointment_span,
    validate_booking_interval,
)


def test_validate_appointment_span_invariant() -> None:
    base = datetime(2027, 6, 10, 8, 0, tzinfo=UTC)
    assert MAX_APPOINTMENT_SPAN == timedelta(hours=24)

    # Strictly under 24h -> ok
    validate_appointment_span(base, base + timedelta(minutes=45))
    # Exactly 24h -> ok
    validate_appointment_span(base, base + timedelta(hours=24))

    # Over 24h -> rejected
    with pytest.raises(ValueError, match="24 horas"):
        validate_appointment_span(base, base + timedelta(hours=24, seconds=1))

    # Equal or inverted -> rejected
    with pytest.raises(ValueError, match="posterior"):
        validate_appointment_span(base, base)
    with pytest.raises(ValueError, match="posterior"):
        validate_appointment_span(base, base - timedelta(minutes=1))


def test_validate_booking_interval_rejects_above_max_span() -> None:
    base = datetime(2027, 6, 10, 8, 0, tzinfo=UTC)
    ok, reason = validate_booking_interval(
        candidate_start=base,
        duration_minutes=24 * 60,
        buffer_minutes=15,
        working_windows=[(base, base + timedelta(hours=48))],
        blocks=[],
        occupied_appointments=[],
        slot_step_minutes=15,
        mode="normal",
    )
    assert ok is False
    assert reason == "exceeds_max_appointment_span"
