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

OTP_BUDGET_EXCEEDED_TOTAL = Counter(
    "otp_budget_exceeded_total",
    "Total OTP requests rejected due to clinic hourly or daily budget.",
    labelnames=["clinic"],
)

for _reason in ("overlap_professional", "overlap_room", "deadlock_retry", "lock_timeout"):
    BOOKING_CONFLICTS_TOTAL.labels(reason=_reason)
