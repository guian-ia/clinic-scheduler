"""Initial schema with RLS, exclusion constraints, triggers, and grants."""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0001_initial_schema"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TENANT_TABLES: tuple[str, ...] = (
    "users",
    "specialties",
    "rooms",
    "insurance_plans",
    "professionals",
    "services",
    "professional_services",
    "working_hours",
    "schedule_blocks",
    "patients",
    "patient_consents",
    "appointments",
    "appointment_status_history",
    "waitlist",
    "notification_outbox",
    "audit_logs",
    "subscriptions",
    "invoices",
)


def upgrade() -> None:
    # Extensions
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist;")
    op.execute("CREATE EXTENSION IF NOT EXISTS citext;")
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto;")

    # ===================== PLATAFORMA (sem RLS) =====================
    op.execute(
        """
        CREATE TABLE plans (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          name text NOT NULL UNIQUE,
          price_cents integer NOT NULL CHECK (price_cents >= 0),
          max_professionals integer,
          max_appointments_month integer,
          active boolean NOT NULL DEFAULT true
        );
        """
    )

    op.execute(
        """
        CREATE TABLE clinics (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          slug citext NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9]([a-z0-9-]{1,38}[a-z0-9])$'),
          name text NOT NULL,
          logo_url text,
          primary_color text NOT NULL DEFAULT '#0f766e' CHECK (primary_color ~ '^#[0-9a-fA-F]{6}$'),
          timezone text NOT NULL DEFAULT 'America/Sao_Paulo',
          min_booking_notice_minutes integer NOT NULL DEFAULT 60 CHECK (min_booking_notice_minutes >= 0),
          min_cancel_notice_minutes integer NOT NULL DEFAULT 120 CHECK (min_cancel_notice_minutes >= 0),
          booking_horizon_days integer NOT NULL DEFAULT 60 CHECK (booking_horizon_days BETWEEN 1 AND 365),
          slot_step_minutes integer NOT NULL DEFAULT 15 CHECK (slot_step_minutes IN (5,10,15,20,30,60)),
          pending_expiry_hours integer NOT NULL DEFAULT 24 CHECK (pending_expiry_hours >= 0),
          data_retention_months integer NOT NULL DEFAULT 60,
          status text NOT NULL DEFAULT 'trial'
                 CHECK (status IN ('trial','ativa','inadimplente','suspensa')),
          trial_ends_at timestamptz,
          plan_id uuid REFERENCES plans(id),
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_clinics_plan_id ON clinics (plan_id);
        """
    )

    op.execute(
        """
        CREATE TABLE subscriptions (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          plan_id uuid NOT NULL REFERENCES plans(id),
          gateway text NOT NULL DEFAULT 'asaas',
          gateway_customer_id text,
          gateway_subscription_id text UNIQUE,
          status text NOT NULL CHECK (status IN ('trial','ativa','inadimplente','suspensa','cancelada')),
          current_period_end timestamptz,
          created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_subscriptions_clinic_id ON subscriptions (clinic_id);
        CREATE INDEX ix_subscriptions_plan_id ON subscriptions (plan_id);
        """
    )

    op.execute(
        """
        CREATE TABLE invoices (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          subscription_id uuid REFERENCES subscriptions(id),
          gateway_payment_id text UNIQUE,
          amount_cents integer NOT NULL,
          status text NOT NULL CHECK (status IN ('pendente','paga','vencida','cancelada','estornada')),
          due_date date NOT NULL,
          paid_at timestamptz,
          invoice_url text
        );
        CREATE INDEX ix_invoices_clinic_due_date ON invoices (clinic_id, due_date DESC);
        CREATE INDEX ix_invoices_subscription_id ON invoices (subscription_id);
        """
    )

    op.execute(
        """
        CREATE TABLE payment_webhook_events (
          id bigserial PRIMARY KEY,
          provider text NOT NULL,
          event_id text NOT NULL,
          event_type text NOT NULL,
          payload jsonb NOT NULL,
          received_at timestamptz NOT NULL DEFAULT now(),
          processed_at timestamptz,
          UNIQUE (provider, event_id)
        );
        """
    )

    # ===================== USUARIOS =====================
    op.execute(
        """
        CREATE TABLE users (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid REFERENCES clinics(id),
          email citext NOT NULL UNIQUE,
          password_hash text NOT NULL,
          full_name text NOT NULL,
          role text NOT NULL CHECK (role IN ('super_admin','clinic_admin','professional','receptionist')),
          permissions jsonb NOT NULL DEFAULT '{}'::jsonb,
          active boolean NOT NULL DEFAULT true,
          failed_login_count integer NOT NULL DEFAULT 0,
          locked_until timestamptz,
          last_login_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now(),
          CHECK ((role = 'super_admin') = (clinic_id IS NULL))
        );
        CREATE INDEX ix_users_clinic_id ON users (clinic_id);
        """
    )

    op.execute(
        """
        CREATE TABLE refresh_tokens (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
          family_id uuid NOT NULL,
          token_hash text NOT NULL UNIQUE,
          expires_at timestamptz NOT NULL,
          rotated_at timestamptz,
          revoked_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now(),
          user_agent text,
          ip inet
        );
        CREATE INDEX ix_refresh_tokens_user_id ON refresh_tokens (user_id);
        CREATE INDEX ix_refresh_tokens_family_id ON refresh_tokens (family_id);
        """
    )

    # ===================== ESTRUTURA DA CLINICA =====================
    op.execute(
        """
        CREATE TABLE specialties (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          name text NOT NULL,
          active boolean NOT NULL DEFAULT true,
          UNIQUE (clinic_id, name)
        );
        """
    )

    op.execute(
        """
        CREATE TABLE rooms (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          name text NOT NULL,
          active boolean NOT NULL DEFAULT true,
          UNIQUE (clinic_id, name)
        );
        """
    )

    op.execute(
        """
        CREATE TABLE insurance_plans (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          name text NOT NULL,
          active boolean NOT NULL DEFAULT true,
          UNIQUE (clinic_id, name)
        );
        """
    )

    op.execute(
        """
        CREATE TABLE professionals (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          user_id uuid UNIQUE REFERENCES users(id),
          specialty_id uuid REFERENCES specialties(id),
          display_name text NOT NULL,
          registration_number text,
          public_bookable boolean NOT NULL DEFAULT true,
          active boolean NOT NULL DEFAULT true
        );
        CREATE INDEX ix_professionals_clinic_specialty ON professionals (clinic_id, specialty_id);
        """
    )

    op.execute(
        """
        CREATE TABLE services (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          specialty_id uuid REFERENCES specialties(id),
          name text NOT NULL,
          duration_minutes integer NOT NULL CHECK (duration_minutes BETWEEN 5 AND 480),
          buffer_minutes integer NOT NULL DEFAULT 0 CHECK (buffer_minutes BETWEEN 0 AND 120),
          price_cents integer CHECK (price_cents >= 0),
          active boolean NOT NULL DEFAULT true
        );
        CREATE INDEX ix_services_clinic_specialty ON services (clinic_id, specialty_id);
        """
    )

    op.execute(
        """
        CREATE TABLE professional_services (
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          professional_id uuid NOT NULL REFERENCES professionals(id) ON DELETE CASCADE,
          service_id uuid NOT NULL REFERENCES services(id) ON DELETE CASCADE,
          PRIMARY KEY (professional_id, service_id)
        );
        CREATE INDEX ix_professional_services_clinic_service ON professional_services (clinic_id, service_id);
        """
    )

    op.execute(
        """
        CREATE TABLE working_hours (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          professional_id uuid NOT NULL REFERENCES professionals(id) ON DELETE CASCADE,
          weekday smallint NOT NULL CHECK (weekday BETWEEN 0 AND 6),
          start_time time NOT NULL,
          end_time time NOT NULL,
          CHECK (end_time > start_time)
        );
        CREATE INDEX ix_working_hours_professional_weekday ON working_hours (professional_id, weekday);
        CREATE INDEX ix_working_hours_clinic_professional ON working_hours (clinic_id, professional_id, weekday);
        """
    )

    op.execute(
        """
        CREATE TABLE schedule_blocks (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          professional_id uuid NOT NULL REFERENCES professionals(id) ON DELETE CASCADE,
          starts_at timestamptz NOT NULL,
          ends_at timestamptz NOT NULL,
          reason text,
          created_by uuid REFERENCES users(id),
          CHECK (ends_at > starts_at)
        );
        CREATE INDEX ix_schedule_blocks_professional_starts ON schedule_blocks (professional_id, starts_at);
        CREATE INDEX ix_schedule_blocks_clinic_prof_starts ON schedule_blocks (clinic_id, professional_id, starts_at);
        """
    )

    # ===================== PACIENTES E LGPD =====================
    op.execute(
        """
        CREATE TABLE patients (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          full_name text NOT NULL,
          phone_e164 text NOT NULL CHECK (phone_e164 ~ '^\\+[1-9][0-9]{7,14}$'),
          email citext,
          birth_date_enc bytea,
          notes_enc bytea,
          anonymized_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          UNIQUE (clinic_id, phone_e164)
        );
        CREATE INDEX ix_patients_clinic_full_name ON patients (clinic_id, full_name);
        """
    )

    op.execute(
        """
        CREATE TABLE patient_consents (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          patient_id uuid NOT NULL REFERENCES patients(id),
          purpose text NOT NULL CHECK (purpose IN ('agendamento','whatsapp_lembretes','email_lembretes')),
          policy_version text NOT NULL,
          granted_at timestamptz NOT NULL DEFAULT now(),
          revoked_at timestamptz,
          source_ip inet,
          user_agent text
        );
        CREATE INDEX ix_patient_consents_patient_purpose ON patient_consents (patient_id, purpose);
        CREATE INDEX ix_patient_consents_clinic_patient ON patient_consents (clinic_id, patient_id, purpose);
        """
    )

    # ===================== AGENDAMENTOS =====================
    op.execute(
        """
        CREATE TABLE appointments (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          patient_id uuid NOT NULL REFERENCES patients(id),
          professional_id uuid NOT NULL REFERENCES professionals(id),
          service_id uuid NOT NULL REFERENCES services(id),
          room_id uuid REFERENCES rooms(id),
          insurance_id uuid REFERENCES insurance_plans(id),
          payment_type text NOT NULL DEFAULT 'particular' CHECK (payment_type IN ('particular','convenio')),
          starts_at timestamptz NOT NULL,
          ends_at timestamptz NOT NULL,
          occupied_until timestamptz NOT NULL,
          status text NOT NULL DEFAULT 'pendente'
                 CHECK (status IN ('pendente','confirmado','aguardando_atendimento',
                                   'em_atendimento','concluido','cancelado','nao_compareceu')),
          source text NOT NULL DEFAULT 'staff' CHECK (source IN ('portal','staff','waitlist')),
          is_walk_in boolean NOT NULL DEFAULT false,
          token_hash text UNIQUE,
          token_expires_at timestamptz,
          cancelled_reason text,
          reschedule_count integer NOT NULL DEFAULT 0,
          created_by uuid REFERENCES users(id),
          created_at timestamptz NOT NULL DEFAULT now(),
          updated_at timestamptz NOT NULL DEFAULT now(),
          CHECK (ends_at > starts_at AND occupied_until >= ends_at),
          CHECK ((payment_type = 'convenio') = (insurance_id IS NOT NULL))
        );
        CREATE INDEX ix_appointments_clinic_starts ON appointments (clinic_id, starts_at);
        CREATE INDEX ix_appointments_professional_starts ON appointments (professional_id, starts_at);
        CREATE INDEX ix_appointments_patient_starts ON appointments (patient_id, starts_at DESC);
        CREATE INDEX ix_appointments_clinic_status_starts ON appointments (clinic_id, status, starts_at);
        CREATE INDEX ix_appointments_clinic_service ON appointments (clinic_id, service_id);
        CREATE INDEX ix_appointments_clinic_room ON appointments (clinic_id, room_id);

        ALTER TABLE appointments ADD CONSTRAINT no_overlap_professional
          EXCLUDE USING gist (
            professional_id WITH =,
            tstzrange(starts_at, occupied_until, '[)') WITH &&
          ) WHERE (status NOT IN ('cancelado','nao_compareceu'));

        ALTER TABLE appointments ADD CONSTRAINT no_overlap_room
          EXCLUDE USING gist (
            room_id WITH =,
            tstzrange(starts_at, occupied_until, '[)') WITH &&
          ) WHERE (room_id IS NOT NULL AND status NOT IN ('cancelado','nao_compareceu'));
        """
    )

    op.execute(
        """
        CREATE TABLE appointment_status_history (
          id bigserial PRIMARY KEY,
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          appointment_id uuid NOT NULL REFERENCES appointments(id),
          from_status text,
          to_status text NOT NULL,
          changed_by uuid REFERENCES users(id),
          reason text,
          changed_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_appointment_status_history_appt_changed
          ON appointment_status_history (appointment_id, changed_at);
        """
    )

    op.execute(
        """
        CREATE TABLE waitlist (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          patient_id uuid NOT NULL REFERENCES patients(id),
          professional_id uuid REFERENCES professionals(id),
          service_id uuid NOT NULL REFERENCES services(id),
          desired_from timestamptz,
          desired_to timestamptz,
          status text NOT NULL DEFAULT 'aguardando'
                 CHECK (status IN ('aguardando','ofertado','atendido','removido')),
          offered_at timestamptz,
          created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_waitlist_clinic_status_created ON waitlist (clinic_id, status, created_at);
        """
    )

    # ===================== NOTIFICACOES (OUTBOX) E AUDITORIA =====================
    op.execute(
        """
        CREATE TABLE notification_outbox (
          id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          clinic_id uuid NOT NULL REFERENCES clinics(id),
          appointment_id uuid REFERENCES appointments(id),
          patient_id uuid REFERENCES patients(id),
          channel text NOT NULL CHECK (channel IN ('whatsapp','email')),
          template text NOT NULL,
          payload jsonb NOT NULL,
          dedupe_key text NOT NULL UNIQUE,
          scheduled_for timestamptz NOT NULL DEFAULT now(),
          status text NOT NULL DEFAULT 'pendente'
                 CHECK (status IN ('pendente','enviando','enviado','falhou','cancelado')),
          attempts smallint NOT NULL DEFAULT 0,
          next_attempt_at timestamptz NOT NULL DEFAULT now(),
          provider_message_id text,
          last_error text,
          sent_at timestamptz
        );
        CREATE INDEX ix_notification_outbox_status_next_attempt
          ON notification_outbox (status, next_attempt_at);
        CREATE INDEX ix_notification_outbox_clinic_status_next
          ON notification_outbox (clinic_id, status, next_attempt_at);
        CREATE INDEX ix_notification_outbox_appointment_id
          ON notification_outbox (appointment_id);
        """
    )

    op.execute(
        """
        CREATE TABLE audit_logs (
          id bigserial PRIMARY KEY,
          clinic_id uuid,
          actor_user_id uuid,
          actor_type text NOT NULL DEFAULT 'user'
                     CHECK (actor_type IN ('user','patient','system','platform')),
          action text NOT NULL,
          entity text NOT NULL,
          entity_id uuid,
          before jsonb,
          after jsonb,
          ip inet,
          request_id text,
          created_at timestamptz NOT NULL DEFAULT now()
        );
        CREATE INDEX ix_audit_logs_clinic_created ON audit_logs (clinic_id, created_at DESC);
        CREATE INDEX ix_audit_logs_entity_entity_id ON audit_logs (entity, entity_id);
        """
    )

    # Append-only immutability triggers
    op.execute(
        """
        CREATE OR REPLACE FUNCTION forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
        END $$;

        CREATE TRIGGER audit_logs_immutable
          BEFORE UPDATE OR DELETE ON audit_logs
          FOR EACH ROW EXECUTE FUNCTION forbid_mutation();

        CREATE TRIGGER status_history_immutable
          BEFORE UPDATE OR DELETE ON appointment_status_history
          FOR EACH ROW EXECUTE FUNCTION forbid_mutation();
        """
    )

    # Public slug resolution via SECURITY DEFINER
    op.execute(
        """
        CREATE OR REPLACE FUNCTION resolve_clinic_slug(p_slug citext)
        RETURNS TABLE (
          id uuid,
          slug citext,
          name text,
          logo_url text,
          primary_color text,
          timezone text,
          status text,
          booking_horizon_days int,
          min_booking_notice_minutes int,
          min_cancel_notice_minutes int,
          slot_step_minutes int
        )
        LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
          SELECT c.id, c.slug, c.name, c.logo_url, c.primary_color, c.timezone, c.status,
                 c.booking_horizon_days, c.min_booking_notice_minutes, c.min_cancel_notice_minutes,
                 c.slot_step_minutes
          FROM public.clinics c
          WHERE c.slug = p_slug;
        $$;
        """
    )

    # Enable & Force RLS across all tenant tables and clinics
    op.execute(
        """
        DO $$
        DECLARE t text;
        BEGIN
          FOREACH t IN ARRAY ARRAY[
            'users','specialties','rooms','insurance_plans','professionals','services',
            'professional_services','working_hours','schedule_blocks','patients','patient_consents',
            'appointments','appointment_status_history','waitlist','notification_outbox',
            'audit_logs','subscriptions','invoices'
          ] LOOP
            EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
            EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', t);
            EXECUTE format($p$
              CREATE POLICY tenant_isolation ON %I
                USING (clinic_id = nullif(current_setting('app.clinic_id', true), '')::uuid)
                WITH CHECK (clinic_id = nullif(current_setting('app.clinic_id', true), '')::uuid)
            $p$, t);
          END LOOP;
        END $$;

        ALTER TABLE clinics ENABLE ROW LEVEL SECURITY;
        ALTER TABLE clinics FORCE ROW LEVEL SECURITY;
        CREATE POLICY tenant_isolation ON clinics
          USING (id = nullif(current_setting('app.clinic_id', true), '')::uuid);
        """
    )

    # Least-privilege grants (ADR-002 includes REVOKE ALL ON refresh_tokens FROM app_user)
    op.execute(
        """
        GRANT USAGE ON SCHEMA public TO app_user, app_platform;
        GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO app_user, app_platform;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO app_user, app_platform;
        REVOKE INSERT, UPDATE, DELETE ON plans FROM app_user;
        REVOKE UPDATE, DELETE ON audit_logs, appointment_status_history FROM app_user, app_platform;
        REVOKE ALL ON payment_webhook_events FROM app_user;
        REVOKE ALL ON refresh_tokens FROM app_user;
        GRANT EXECUTE ON FUNCTION resolve_clinic_slug(citext) TO app_user, app_platform;
        ALTER DEFAULT PRIVILEGES IN SCHEMA public
          GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO app_user, app_platform;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        ALTER DEFAULT PRIVILEGES IN SCHEMA public
          REVOKE SELECT, INSERT, UPDATE, DELETE ON TABLES FROM app_user, app_platform;
        REVOKE EXECUTE ON FUNCTION resolve_clinic_slug(citext) FROM app_user, app_platform;
        DROP FUNCTION IF EXISTS resolve_clinic_slug(citext);
        DROP TRIGGER IF EXISTS status_history_immutable ON appointment_status_history;
        DROP TRIGGER IF EXISTS audit_logs_immutable ON audit_logs;
        DROP FUNCTION IF EXISTS forbid_mutation();
        """
    )

    for table in reversed(_TENANT_TABLES):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {table};")

    op.execute("DROP POLICY IF EXISTS tenant_isolation ON clinics;")

    drop_order = (
        "audit_logs",
        "notification_outbox",
        "waitlist",
        "appointment_status_history",
        "appointments",
        "patient_consents",
        "patients",
        "schedule_blocks",
        "working_hours",
        "professional_services",
        "services",
        "professionals",
        "insurance_plans",
        "rooms",
        "specialties",
        "refresh_tokens",
        "users",
        "payment_webhook_events",
        "invoices",
        "subscriptions",
        "clinics",
        "plans",
    )
    for table in drop_order:
        op.execute(f"DROP TABLE IF EXISTS {table} CASCADE;")
