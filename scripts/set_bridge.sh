#!/usr/bin/env bash
# TEST ONLY: make this environment's mosquitto pull /YELLOW/# from the old broker.
# Creates mosquitto/config/conf.d/bridge-legacy.conf. It holds a password, so it is not in git.
# Usage (inside the environment folder):
#   scripts/set_bridge.sh             ask for the login, write the file
#   docker compose restart mosquitto  then restart mosquitto to start the bridge
#   scripts/set_bridge.sh --remove    delete the file (restart mosquitto to stop the bridge)
set -euo pipefail
cd "$(dirname "$0")/.."

FILE=mosquitto/config/conf.d/bridge-legacy.conf
REMOTE="${BRIDGE_ADDRESS:-203.185.145.56:1883}"

if [ "${1:-}" = "--remove" ]; then
    rm -f "$FILE"
    echo "Removed $FILE - run: docker compose restart mosquitto"
    exit 0
fi

set -a
source .env
set +a
CLIENT_ID="bridge-${COMPOSE_PROJECT_NAME:-test}"

read -r -p "Login name on $REMOTE: " REMOTE_USER
read -r -s -p "Password (not shown): " REMOTE_PASSWORD
echo
[ -n "$REMOTE_USER" ] && [ -n "$REMOTE_PASSWORD" ] || { echo "Name and password are both needed"; exit 1; }

# Written by a one-off root container so the file belongs to the mosquitto user (like passwd)
docker compose run --rm --no-deps --user root --entrypoint sh mosquitto -c '
    F=/mosquitto/config/conf.d/bridge-legacy.conf
    umask 077
    {
        printf "%s\n" "connection legacy-in"
        printf "%s\n" "address $1"
        printf "%s\n" "bridge_protocol_version mqttv311"
        printf "%s\n" "remote_clientid $4"
        printf "%s\n" "remote_username $2"
        printf "%s\n" "remote_password $3"
        printf "%s\n" "cleansession true"
        printf "%s\n" "try_private true"
        printf "%s\n" "notifications false"
        printf "%s\n" "topic /YELLOW/# in 1"
        printf "%s\n" "topic /ACTION in 1"
    } > "$F" &&
    chown mosquitto:mosquitto "$F" &&
    chmod 0600 "$F"
' _ "$REMOTE" "$REMOTE_USER" "$REMOTE_PASSWORD" "$CLIENT_ID"

echo "Wrote $FILE (pulls /YELLOW/# from $REMOTE, receive only)"
echo "Next: docker compose restart mosquitto"
