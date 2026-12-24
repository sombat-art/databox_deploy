#!/usr/bin/env bash
# Run after editing ingest/frame_format.py.
# Usage:  sudo scripts/sync_schema.sh
set -euo pipefail
cd "$(dirname "$0")/.."

# Read POSTGRES_PASSWORD from .env
set -a
source .env
set +a

echo "== 1. Checking frame_format.py and running decoder tests"
docker compose build ingest
docker compose run --rm --no-deps ingest python -m unittest test_decoder.py test_listvar.py

echo "== 2. Adding new columns to the database"
docker compose run --rm --no-deps \
    -e DB_DSN="host=db port=5432 dbname=databox user=postgres password=${POSTGRES_PASSWORD}" \
    ingest python sync_schema.py

echo "== 3. Restarting the ingest service with the new format"
docker compose up -d ingest

echo "All done. Watch the log with:  docker compose logs -f ingest"
