"""Harden grants and make resolve_clinic_slug independent of superuser ownership."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_grants_and_slug_resolver"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Dedicated resolver role constants (ADR-009)

_UPGRADE_STATEMENTS: tuple[str, ...] = (
    # Only the platform engine (app_platform) may touch these tables.
    "REVOKE ALL ON refresh_tokens, payment_webhook_events FROM app_user;",
    # Dedicated NOLOGIN owner with BYPASSRLS (normally created by docker/postgres/init/00-roles.sh;
    # on managed databases an administrator must create it, see ADR-009).
    """
    DO $$
    BEGIN
      IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clinic_resolver') THEN
        CREATE ROLE clinic_resolver NOLOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT;
      END IF;
    END $$;
    """,
    # A non-superuser migration owner must be able to SET ROLE clinic_resolver to transfer ownership.
    """
    DO $$
    BEGIN
      IF NOT (SELECT rolsuper FROM pg_roles WHERE rolname = current_user)
         AND NOT pg_has_role(current_user, 'clinic_resolver', 'MEMBER') THEN
        EXECUTE format('GRANT clinic_resolver TO %I', current_user);
      END IF;
    END $$;
    """,
    "GRANT USAGE ON SCHEMA public TO clinic_resolver;",
    "GRANT SELECT (id, slug, name, logo_url, primary_color, timezone, status, booking_horizon_days, min_booking_notice_minutes, min_cancel_notice_minutes, slot_step_minutes) ON clinics TO clinic_resolver;",
    # ALTER ... OWNER requires CREATE on the schema for the new owner; granted only for the transfer.
    "GRANT CREATE ON SCHEMA public TO clinic_resolver;",
    "ALTER FUNCTION resolve_clinic_slug(citext) OWNER TO clinic_resolver;",
    "REVOKE CREATE ON SCHEMA public FROM clinic_resolver;",
    "REVOKE ALL ON FUNCTION resolve_clinic_slug(citext) FROM PUBLIC;",
    "GRANT EXECUTE ON FUNCTION resolve_clinic_slug(citext) TO app_user, app_platform;",
)

_DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    "ALTER FUNCTION resolve_clinic_slug(citext) OWNER TO CURRENT_USER;",
    "GRANT EXECUTE ON FUNCTION resolve_clinic_slug(citext) TO app_user, app_platform;",
    "REVOKE SELECT (id, slug, name, logo_url, primary_color, timezone, status, booking_horizon_days, min_booking_notice_minutes, min_cancel_notice_minutes, slot_step_minutes) ON clinics FROM clinic_resolver;",
    "REVOKE USAGE ON SCHEMA public FROM clinic_resolver;",
)


def upgrade() -> None:
    for stmt in _UPGRADE_STATEMENTS:
        op.execute(stmt)


def downgrade() -> None:
    for stmt in _DOWNGRADE_STATEMENTS:
        op.execute(stmt)
