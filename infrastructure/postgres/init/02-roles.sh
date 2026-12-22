#!/usr/bin/env bash
set -eu

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" <<'SQL'

\getenv app_password DOCUMIND_APP_PASSWORD
\getenv migration_password DOCUMIND_MIGRATOR_PASSWORD

SELECT 'CREATE ROLE documind_app LOGIN'
WHERE NOT EXISTS (
    SELECT 1 FROM pg_roles
    WHERE rolname = 'documind_app'
)
\gexec

SELECT 'CREATE ROLE documind_migrator LOGIN'
WHERE NOT EXISTS (
    SELECT 1 FROM pg_roles
    WHERE rolname = 'documind_migrator'
)
\gexec

ALTER ROLE documind_app
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
    PASSWORD :'app_password';

ALTER ROLE documind_migrator
    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION
    PASSWORD :'migration_password';

CREATE SCHEMA IF NOT EXISTS documind
    AUTHORIZATION documind_migrator;

CREATE SCHEMA IF NOT EXISTS documind_migrations
    AUTHORIZATION documind_migrator;

GRANT CONNECT ON DATABASE documind
    TO documind_app, documind_migrator;

GRANT USAGE ON SCHEMA documind TO documind_app;

GRANT SELECT, INSERT, UPDATE, DELETE
    ON ALL TABLES IN SCHEMA documind
    TO documind_app;

GRANT USAGE, SELECT
    ON ALL SEQUENCES IN SCHEMA documind
    TO documind_app;

ALTER DEFAULT PRIVILEGES FOR ROLE documind_migrator
    IN SCHEMA documind
    GRANT SELECT, INSERT, UPDATE, DELETE
    ON TABLES TO documind_app;

ALTER DEFAULT PRIVILEGES FOR ROLE documind_migrator
    IN SCHEMA documind
    GRANT USAGE, SELECT ON SEQUENCES TO documind_app;

SQL
