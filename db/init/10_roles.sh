#!/bin/bash
# Creates the database login used by the ingest service.
# Runs once, before 20_schema.sql, the first time the database starts.
set -euo pipefail

psql -v ON_ERROR_STOP=1 \
     --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v ingest_pw="$INGEST_DB_PASSWORD" <<'EOSQL'
CREATE ROLE ingest WITH LOGIN PASSWORD :'ingest_pw';
EOSQL
