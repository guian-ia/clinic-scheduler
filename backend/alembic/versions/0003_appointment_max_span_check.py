"""Enforce maximum 24-hour occupied span on appointments."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_appointment_max_span_check"
down_revision: str | Sequence[str] | None = "0002_grants_and_slug_resolver"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UPGRADE_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE appointments ADD CONSTRAINT ck_appointments_max_span_24h "
    "CHECK (occupied_until - starts_at <= INTERVAL '24 hours');",
)

_DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE appointments DROP CONSTRAINT IF EXISTS ck_appointments_max_span_24h;",
)


def upgrade() -> None:
    for stmt in _UPGRADE_STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in _DOWNGRADE_STATEMENTS:
        op.execute(stmt)
