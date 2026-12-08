#!/bin/bash
set -euo pipefail

# Creates the runtime roles used by the application (see docs/DECISIONS.md ADR-001 and ADR-009).
# Passwords are passed as psql variables and quoted with format(%L) to avoid SQL injection.
psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  -v app_db_password="$APP_DB_PASSWORD" \
  -v platform_db_password="$PLATFORM_DB_PASSWORD" <<-'EOSQL'
SELECT format(
  'CREATE ROLE app_user LOGIN PASSWORD %L NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE',
  :'app_db_password'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user')
\gexec

SELECT format(
  'CREATE ROLE app_platform LOGIN PASSWORD %L NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE',
  :'platform_db_password'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_platform')
\gexec

-- NOLOGIN owner of the SECURITY DEFINER function resolve_clinic_slug (ADR-009).
SELECT 'CREATE ROLE clinic_resolver NOLOGIN NOSUPERUSER BYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT'
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clinic_resolver')
\gexec
EOSQL
