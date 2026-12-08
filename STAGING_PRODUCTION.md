# Staging and production setup (runbook)

Status 2026-12-08: files are ready in this repo; **nothing has been applied to the server yet.**
These steps do not touch SSH, the firewall or FTP. Those wait for the team meeting (see `SECURITY_NOTES.md`).

## Layout

| | staging | production |
|---|---|---|
| Git branch | `main` | `production` |
| Folder on server | `/opt/databox/staging` | `/opt/databox/production` |
| `COMPOSE_PROJECT_NAME` | `databox-staging` | `databox-prod` |
| Web address (`DOMAIN`) | `staging.dash.<your domain>` | `dash.<your domain>` |
| MQTT host port | 1884 | 1885 (becomes 1883 at cutover) |
| DB host port (127.0.0.1 only) | 5433 | 5434 |
| Grafana host port (127.0.0.1 only) | 3101 | 3100 |
| Passwords | own set | **different** set |

Different project names give each environment its own volumes (data) and network. Ports 1883 and 5432 on this server are already used by the existing mosquitto and postgres, and 80/443 by the existing Caddy, so the stack avoids them.

## What changed in the repo

- `docker-compose.yml`: host ports come from `.env`; Grafana is published on 127.0.0.1 only; the Caddy container is off by default (profile `standalone-caddy`); MQTT is bound to `MQTT_BIND` (default 127.0.0.1).
- `env.example`: new variables (project name, ports, `MQTT_BIND`).
- `.gitignore`: `.env`, `mosquitto/config/passwd`, `mosquitto/certs/`.
- `caddy/host-caddy-snippet.Caddyfile`: two blocks for the Caddy that already runs on the server.
- `scripts/init_mosquitto.sh`: creates the first `passwd` file (Mosquitto will not start without it).
- `deploy/deploy.sh`, `deploy/databox-deploy@.service`, `deploy/databox-deploy@.timer`: automatic deploy with tests and rollback.

## One-time setup on the server

**1. Put the repo on a git server and push both branches** (from the folder you work in)
```bash
git init && git add . && git commit -m "initial"
git branch -M main && git branch production
git remote add origin <repo URL>
git push -u origin main production
```
Check that `.env` is not in the commit (`git ls-files | grep -c '^.env$'` should print 0).

**2. Clone twice**
```bash
sudo mkdir -p /opt/databox && sudo chown $USER /opt/databox
git clone -b main       <repo URL> /opt/databox/staging
git clone -b production <repo URL> /opt/databox/production
```

**3. Create `.env` in each folder** from `env.example` using the table above. Generate each password with `openssl rand -hex 24`, then `chmod 600 .env`. Do not paste real passwords into chat or tickets.
Keep `MQTT_BIND=127.0.0.1` until devices should reach the broker from outside.

**4. Create the Mosquitto password file** (once per environment)
```bash
cd /opt/databox/staging && scripts/init_mosquitto.sh
cd /opt/databox/production && scripts/init_mosquitto.sh
```

**5. Start staging and check it**
```bash
cd /opt/databox/staging
docker compose config -q                      # no output = .env and YAML are valid
docker compose up -d --build --wait --wait-timeout 120
docker compose ps
docker compose logs --tail 50 ingest
curl -sI http://127.0.0.1:3101 | head -1      # Grafana answers (302 or 200)
```

**6. Make the web addresses work.** Add the two blocks from `caddy/host-caddy-snippet.Caddyfile` to the host Caddy (replace the example domains), then
```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```
This edits a service the other applications share, so do it after the team agrees. DNS for both names must point at this server.

**7. Start production**: same as step 5 in `/opt/databox/production` (Grafana port 3100).

**8. Automatic deploy**
```bash
# a read-only deploy key so the server can fetch without a password
ssh-keygen -t ed25519 -f ~/.ssh/databox_deploy -N "" -C databox-deploy
# add ~/.ssh/databox_deploy.pub as a READ-ONLY deploy key on the git server, then in ~/.ssh/config:
#   Host <git host>
#     IdentityFile ~/.ssh/databox_deploy
#     IdentitiesOnly yes
git -C /opt/databox/staging fetch origin       # must work without asking for a password

sudo install -m 755 /opt/databox/staging/deploy/deploy.sh /opt/databox/deploy.sh
sudo cp /opt/databox/staging/deploy/databox-deploy@.service /opt/databox/staging/deploy/databox-deploy@.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now databox-deploy@staging.timer databox-deploy@production.timer
```
Check with `systemctl list-timers 'databox-*'` and `journalctl -u databox-deploy@staging -n 50`.
The service runs as user `kittisak`; change `User=` in the `.service` file if another account should run it.

## Everyday use

- Push to `main`: staging deploys itself within about 5 minutes.
- When staging looks good:
  ```bash
  git checkout production && git merge --ff-only main && git push origin production && git checkout main
  ```
  Production deploys itself within about 5 minutes. If the merge refuses (`--ff-only`), someone changed `production` directly. Sort that out first.
- A failed deploy (build, tests, or a service that will not start) rolls back to the previous commit, writes the bad commit to `/var/tmp/databox-deploy-<env>.failed`, and does not retry that commit. Push a fix and it deploys normally.
- Add devices with `scripts/add_device.sh` inside the environment folder. Do this on staging for test devices and on production for real ones.
- After editing `ingest/frame_format.py`, run `scripts/sync_schema.sh` by hand in that environment. The deploy script does not change the database schema.

## Things to know

- **Not tested before:** the HANDOFF notes say the full Docker stack has never been run. The first start of staging may show problems. Finding them there is the point of staging.
- **Real device data will not decode yet:** `ingest` still implements the old text format and subscribes to 4-level topics, while the devices send binary frames on `/YELLOW/<device>/DATA`. Until the binary decoder is written, staging will start but device frames will end up as bad frames.
- **`mosquitto/config/acl` is edited on the server** by `add_device.sh`, but it is also tracked in git. The deploy handles this (`git reset --keep` keeps local changes), but a pull fails if a commit changes `acl` at the same time as a local edit. Avoid committing changes to `acl` once devices exist, or move device lines to a separate untracked file later.
- **Database passwords are set only when the volume is first created.** Changing `POSTGRES_PASSWORD` in `.env` afterwards does not change the existing database.
- **Cutover:** when the old services on 1883 and 5432 are retired, set production `MQTT_HOST_PORT=1883` (and `MQTT_BIND=0.0.0.0` when devices should connect) and run `docker compose up -d` there.
- **Image versions:** `latest` tags (TimescaleDB, Grafana) should be pinned to specific versions before real use.
- **Firewall:** no firewall rule is added by this setup. Ports 1884/1885 are bound to 127.0.0.1 by default, so they are not exposed.
