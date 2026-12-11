from __future__ import annotations

from prometheus_client import Counter

BOOKING_CONFLICTS_TOTAL = Counter(
    "booking_conflicts_total",
    "Total booking conflicts mapped to HTTP 409 slot_unavailable.",
    labelnames=["reason"],
)

BOOKING_DEADLOCKS_TOTAL = Counter(
    "booking_deadlocks_total",
    "Total PostgreSQL 40P01/40001 concurrency aborts mapped safely during booking writes.",
)

for _reason in ("overlap_professional", "overlap_room", "deadlock_retry"):
    BOOKING_CONFLICTS_TOTAL.labels(reason=_reason)
