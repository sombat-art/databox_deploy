#!/usr/bin/env bash
# One-time setup of a new environment: create mosquitto/config/passwd with the "ingest" user.
# Mosquitto will not start without this file. The password comes from MQTT_INGEST_PASSWORD in .env.
# Usage:  scripts/init_mosquitto.sh        (run inside the environment folder)
set -euo pipefail
cd "$(dirname "$0")/.."

set -a
source .env
set +a
: "${MQTT_INGEST_PASSWORD:?MQTT_INGEST_PASSWORD is missing in .env}"

PASSWD=mosquitto/config/passwd
if [ -s "$PASSWD" ]; then
    echo "$PASSWD already exists - nothing to do"
    exit 0
fi

[ -e mosquitto/config/acl ] || cp mosquitto/config/acl.example mosquitto/config/acl

docker compose run --rm --no-deps --user root --entrypoint sh mosquitto -c '
    touch /mosquitto/config/passwd &&
    mosquitto_passwd -b /mosquitto/config/passwd ingest "$1" &&
    chown mosquitto:mosquitto /mosquitto/config/passwd /mosquitto/config/acl &&
    chmod 0700 /mosquitto/config/passwd /mosquitto/config/acl
' _ "$MQTT_INGEST_PASSWORD"

echo "Created $PASSWD with user: ingest"
