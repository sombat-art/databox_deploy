#!/usr/bin/env bash
# Pull new code for one environment, test it, restart it, and roll back if anything fails.
# Install outside the repo (a script must not change itself while running):
#     sudo install -m 755 deploy/deploy.sh /opt/databox/deploy.sh
# Usage:  /opt/databox/deploy.sh staging|production
#   staging    follows branch main        in /opt/databox/staging
#   production follows branch production  in /opt/databox/production
set -euo pipefail

ENVNAME="${1:?usage: deploy.sh staging|production}"
case "$ENVNAME" in
    staging)    BRANCH=main ;;
    production) BRANCH=production ;;
    *) echo "unknown environment: $ENVNAME" >&2; exit 2 ;;
esac
DIR="${DATABOX_BASE:-/opt/databox}/$ENVNAME"
FAILED_FILE="/var/tmp/databox-deploy-$ENVNAME.failed"

# Never run two deploys of the same environment at once
exec 9>"/tmp/databox-deploy-$ENVNAME.lock"
flock -n 9 || { echo "another deploy of $ENVNAME is running"; exit 0; }

cd "$DIR"
if [ "$(git rev-parse --abbrev-ref HEAD)" != "$BRANCH" ]; then
    echo "$DIR is not on branch $BRANCH - fix this by hand" >&2
    exit 1
fi

git fetch origin "$BRANCH" --quiet
LOCAL=$(git rev-parse HEAD)
REMOTE=$(git rev-parse "origin/$BRANCH")
[ "$LOCAL" = "$REMOTE" ] && exit 0                  # nothing new

# Do not retry a commit that already failed (it would rebuild every 5 minutes)
if [ -f "$FAILED_FILE" ] && [ "$(cat "$FAILED_FILE")" = "$REMOTE" ]; then
    exit 0
fi

echo "[$ENVNAME] deploying $LOCAL -> $REMOTE"
git merge --ff-only "origin/$BRANCH"

rollback() {
    echo "[$ENVNAME] FAILED - rolling back to $LOCAL" >&2
    echo "$REMOTE" > "$FAILED_FILE"
    # --keep leaves local changes (such as device lines added to mosquitto/config/acl) alone
    git reset --keep "$LOCAL"
    docker compose up -d --build --wait --wait-timeout 120
    exit 1
}

docker compose build ingest                                                     || rollback
docker compose run --rm --no-deps ingest python -m unittest test_decoder.py     || rollback
docker compose up -d --build --wait --wait-timeout 120                          || rollback

rm -f "$FAILED_FILE"
echo "[$ENVNAME] OK $REMOTE"
