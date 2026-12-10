"""Create idempotency_keys table with RLS, FORCE RLS, and app_user grants."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0004_idempotency_keys"
down_revision: str | Sequence[str] | None = "0003_appointment_max_span_check"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UPGRADE_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE idempotency_keys (
        id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        clinic_id UUID NOT NULL REFERENCES clinics(id),
        user_id UUID NOT NULL REFERENCES users(id),
        route TEXT NOT NULL,
        key_hash TEXT NOT NULL,
        request_hash TEXT NOT NULL,
        appointment_id UUID NULL REFERENCES appointments(id) ON DELETE CASCADE,
        status_code INTEGER NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        CONSTRAINT uq_idempotency_keys_scope UNIQUE (clinic_id, user_id, route, key_hash)
    );
    """,
    "CREATE INDEX ix_idempotency_keys_expires_at ON idempotency_keys (expires_at);",
    "ALTER TABLE idempotency_keys ENABLE ROW LEVEL SECURITY;",
    "ALTER TABLE idempotency_keys FORCE ROW LEVEL SECURITY;",
    """
    CREATE POLICY tenant_isolation ON idempotency_keys
      USING (clinic_id = nullif(current_setting('app.clinic_id', true), '')::uuid)
      WITH CHECK (clinic_id = nullif(current_setting('app.clinic_id', true), '')::uuid);
    """,
    "GRANT SELECT, INSERT, UPDATE, DELETE ON idempotency_keys TO app_user, app_platform;",
)

_DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "DROP POLICY IF EXISTS tenant_isolation ON idempotency_keys;",
    "DROP TABLE IF EXISTS idempotency_keys;",
)


def upgrade() -> None:
    for stmt in _UPGRADE_STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in _DOWNGRADE_STATEMENTS:
        op.execute(stmt)
