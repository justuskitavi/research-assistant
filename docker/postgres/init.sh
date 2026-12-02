#!/bin/bash
# Runs once, on first start of the Postgres container (as the superuser).
# Creates a NON-superuser application role: superusers bypass row-level security,
# so the API/worker must connect as this role for RLS to be enforced.
set -euo pipefail
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
  CREATE ROLE ${APP_DB_USER} LOGIN PASSWORD '${APP_DB_PASSWORD}' NOSUPERUSER NOBYPASSRLS;
  ALTER DATABASE ${POSTGRES_DB} OWNER TO ${APP_DB_USER};
  ALTER SCHEMA public OWNER TO ${APP_DB_USER};
  CREATE EXTENSION IF NOT EXISTS vector;
EOSQL
