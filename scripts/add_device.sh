#!/usr/bin/env bash
# Create MQTT login + ACL for one device.
# Usage:  sudo scripts/add_device.sh CME TU_EVT MYNAME01
set -euo pipefail
cd "$(dirname "$0")/.."

if [ $# -ne 3 ]; then
    echo "usage: $0 PROJECT GROUP DEVICE" >&2
    exit 1
fi
PROJECT=$1 GROUP=$2 DEVICE=$3

for v in "$PROJECT" "$GROUP" "$DEVICE"; do
    if [[ ! $v =~ ^[A-Za-z0-9_-]+$ ]]; then
        echo "invalid name '$v' (use letters, digits, _ or -)" >&2
        exit 1
    fi
done
if [ ${#DEVICE} -gt 10 ]; then
    echo "device name must be 10 characters or fewer" >&2
    exit 1
fi

USERNAME="$PROJECT.$GROUP.$DEVICE"
PASSWORD=$(openssl rand -base64 18 | tr -d '/+=')
ACL=mosquitto/config/acl

if grep -qx "user $USERNAME" "$ACL"; then
    echo "$USERNAME already in ACL; only the password will change"
else
    cat >> "$ACL" <<EOF

user $USERNAME
topic readwrite /$PROJECT/$GROUP/$DEVICE/#
topic write /ACTION
topic read /LISTALL
EOF
fi

docker compose exec -T mosquitto mosquitto_passwd -b /mosquitto/config/passwd "$USERNAME" "$PASSWORD"
docker compose exec -T mosquitto sh -c \
    'chown mosquitto:mosquitto /mosquitto/config/passwd /mosquitto/config/acl &&
     chmod 0700 /mosquitto/config/passwd /mosquitto/config/acl'
docker compose kill -s HUP mosquitto

echo
echo "MQTT username: $USERNAME"
echo "MQTT password: $PASSWORD"
echo "Put these into the device firmware. The password is not stored anywhere else."
