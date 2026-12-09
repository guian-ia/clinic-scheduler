"""Enforce maximum 24-hour occupied span on appointments."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0003_appointment_max_span_check"
down_revision: str | Sequence[str] | None = "0002_grants_and_slug_resolver"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_appointments_max_span_24h",
        "appointments",
        "occupied_until - starts_at <= INTERVAL '24 hours'",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_appointments_max_span_24h",
        "appointments",
        type_="check",
    )
