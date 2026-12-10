from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    """Injectable UTC clock interface for deterministic time-based tests."""

    def now(self) -> datetime: ...


class SystemClock:
    """Production clock returning current UTC timestamp."""

    def now(self) -> datetime:
        return datetime.now(UTC)


class FixedClock:
    """Deterministic clock for unit and integration tests."""

    def __init__(self, initial: datetime) -> None:
        self._now = initial if initial.tzinfo is not None else initial.replace(tzinfo=UTC)

    def now(self) -> datetime:
        return self._now

    def set(self, value: datetime) -> None:
        self._now = value if value.tzinfo is not None else value.replace(tzinfo=UTC)

    def advance(self, delta: timedelta) -> None:
        self._now = self._now + delta


_SYSTEM_CLOCK = SystemClock()


def get_clock() -> Clock:
    """FastAPI dependency returning the active Clock implementation."""
    return _SYSTEM_CLOCK


def get_booking_clock() -> Clock:
    """Dedicated Clock dependency for booking/scheduling rules (isolated from auth JWT clock)."""
    return _SYSTEM_CLOCK
