# Databox server - status and handoff (updated 2026-12-08)

## Stack (decided)
On-premises Ubuntu server, Docker Compose:
Mosquitto (MQTT) + PostgreSQL/TimescaleDB + Grafana OSS + Caddy (HTTPS) + Python services.
All code lives in this `databox-server/` folder.

## Staging and production (files ready 2026-12-08, NOT yet applied to the server)
Two environments on DCNTIPPS01: staging (git branch `main`) and production (branch `production`),
one Compose project each, with separate data, passwords and ports. Deploys are automatic
(git -> tests -> restart -> rollback on failure). Steps: `STAGING_PRODUCTION.md`.
The server already runs a Caddy (80/443), mosquitto (127.0.0.1:1883), postgres (127.0.0.1:5432) and the
Node dashboard (3000), so the new stack uses other host ports and the existing Caddy.
Security findings about the server (SSH shared password, FTP, Node-RED, public ports) are in
`SECURITY_NOTES.md`; nothing was changed yet, a team meeting is needed first.

## DATA message format - DECISION 2026-12-04: BINARY (protocol version 2)
Davis decided on 2026-12-04: the DATA payload follows the BINARY format used by the current
Node.js server (`databox_nikom_(20261204_backup_server_code)/dnode_pro2_1.js`), because that is what
the devices in the field send now. The comma-separated TEXT format below (agreed 2026-11-09) is
SUPERSEDED and no device has been seen sending it.

### Binary layout (little-endian), confirmed against real messages from /YELLOW/DATABOX30 and DATABOX31
| Bytes | Field | Type |
|---|---|---|
| 0-1 | first value (`intVal` in Node code; meaning to confirm - frame counter?) | uint16 |
| 2-3 | serial number (both DATABOX30 and 31 sent 30 - to confirm) | uint16 |
| 4-5 | HW status (bit 15 = IMU present) | uint16 |
| 6 | protocol version (= 2) | uint8 |
| 7 | number of records N | uint8 |
| 8-13 | RTC year-2000, month, day, hour, minute, second | uint8 x 6 |
| 14-18 | GPS speed | 5 ASCII chars |
| 20-30 | GPS longitude, NMEA DDDMM.MMMM | 11 ASCII chars |
| 32-42 | GPS latitude, NMEA DDMM.MMMM | 11 ASCII chars |
| 44-47 | input voltage (vIn) | float32 |
| 48-51 | MCU voltage (vMCU) | float32 |
| 52-63 | IMU x, y, z (zeros when bit 15 is clear, but the bytes are ALWAYS present) | float32 x 3 |
| 64 + 6i | record i: index (uint8), status (uint8), value (float32) | 6 bytes each |

Total length = 64 + 6N. No CRC in this format.
Bytes 19, 31, 43 are not read by the Node code (separators? to confirm).
GPS sends ASCII '0' when there is no fix.

Sample messages: `databox_nikom/yellow_hex.txt` on DCNTIPPS01 (2026-11-09). Decoded:
- DATABOX31, 64 bytes: first=1467, serial=30, hw=0x0000, proto=2, N=0, RTC 2026-11-09 16:24:04,
  no GPS fix, vIn=11.10, vMCU=5.00
- DATABOX30, 82 bytes: first=4701, serial=30, proto=2, N=3, RTC 16:24:16, vIn=14.76, vMCU=4.98,
  records: var1=149130.75 (status 111), var5=2304.0 (status 28), var7=189.44 (status 29)

### Known bug in the Node server (dnode_pro2_1.js)
When HW status bit 15 is clear it starts reading records at byte 52 instead of 64, so it stores two
fake records (index 0, value 0) and loses the last two real ones. Records must ALWAYS start at 64.
Data already stored in `vehicle_logs` for multi-record messages is likely wrong.

### Other observations
- Device RTC ran about 20 s ahead of server receive time. Store server receive time as well.

### Open questions (binary format)
1. Meaning of bytes 0-1 and 2-3 (frame counter? serial? why both boxes report serial 30?)
2. Meaning of the record status byte (111, 28, 29 seen)
3. Bytes 19, 31, 43
4. Index table: index -> signal name -> unit

### SUPERSEDED: text format (2026-11-09), kept for reference only
One line of comma-separated ASCII; field order from `DATAFRAME_DATBOX_ncV1_20261105.xlsx`;
RTC yymmddhhmmss; GPS decimal degrees; N records x 3 values; CRC16-CCITT low/high byte at the end.
The current `ingest/decoder.py` and `frame_format.py` implement THIS format and must be replaced
by a binary decoder (tests: use the three sample messages above).

## Ingest section - code written for the text format, needs binary decoder
- `ingest/frame_format.py`, `ingest/decoder.py` - text format (superseded, see above).
- `ingest/main.py` - async (aiomqtt + psycopg 3). Two tasks: receive_messages (decode, add rows to
  waiting lists) and write_to_database (one transaction per second with executemany).
  Subscribes `/+/+/+/+` and `/ACTION` (QoS 1, persistent session "ingest").
  Note: current devices publish on `/YELLOW/<device>/DATA` (3 levels) - subscription must cover it.
  Checks at startup that every frame_format field has a DB column; exits with a clear log if not.
- `ingest/sync_schema.py` + `scripts/sync_schema.sh` - after editing frame_format.py: runs tests,
  adds missing DB columns, refreshes customer views, restarts ingest.
- `ingest/test_decoder.py` - 14 tests for the text format.
- `db/init/20_schema.sql` - customers, devices, signals, frames, readings, events, bad_frames;
  hypertables + compression after 7 days; per-customer read-only roles via
  `SELECT add_customer_reader('CME','password')` (schema cust_<project> with filtered views).
- `mosquitto/config/` - no anonymous; passwd + ACL; devices added with
  `sudo scripts/add_device.sh PROJECT GROUP DEVICE`; max_queued_messages 200000.
  A new environment needs `scripts/init_mosquitto.sh` once to create `passwd` (added 2026-12-08).

Tested: decoder unit tests (text), schema/customer isolation on plain PostgreSQL 16.
NOT yet tested: TimescaleDB-specific commands, sync_schema.py against a live DB, full Docker stack.

## Open questions (device side)
1. HW_STATUS bit meanings (bit 15 = IMU known).
2. Do devices publish DATA with QoS 1? (needed for queuing while ingest is down)
3. Payload format of command ACKs (proposed: JSON with an "id" field).

## Existing Node.js server (databox_nikom) - reviewed 2026-12-04
Single file `dnode_pro2_1.js`: MQTT receive + binary decode + PostgreSQL (`vehicle_logs`,
`label_table`) + Express web pages with per-customer login + Socket.IO live dashboard/map + MQTT
command publishing. Runs on DCNTIPPS01 port 3000.
Security issues to fix before internet exposure: hard-coded passwords (change them all),
Socket.IO events need no login (anyone can publish MQTT commands, delete labels, read all data),
SQL injection in `save_var_label`, live data broadcast to all customers (io.emit), unescaped
clientId in login page (XSS), no HTTPS, app uses the postgres superuser.
Bugs: crash on /ACTION UPDATE_VAR_LIST (update_var_label not in scope), shared global float
variables mix values between devices, global change_topic, record offset bug (above),
`pg` missing from package.json.
Crash review 2026-12-08 (reproduced with the real libraries): an undefined payload or a failing
database call in a Socket.IO handler without try/catch exits the whole process (Node 15+ also
exits on unhandled promise rejections). Also confirmed: `update_var_label` is declared inside
`io.on('connection')` but called from the MQTT handler (ReferenceError). Likely but not
reproduced: pg Pool 'error' event with no listener, `get_database_logs` without a row limit,
EADDRINUSE with no `server.on('error')`. The MQTT DATA decode path is already inside try/catch.
Fixes: try/catch in every handler, `pool.on('error')`, `server.on('error')`, row limits, and an
automatic restart (Docker `restart: unless-stopped` or systemd). A script that removes unused
code (comments kept) was written: `node clean_unused.js dnode_pro2_1.js` writes a `.cleaned.js`
copy; it has not yet been run on the real file.
Language decision (Python vs Node for server side) pending.

## Next: API section (LINE bot + future Grafana button) - DESIGN IN PROGRESS
Requirements agreed:
- Users: Davis + team, everyone equal rights; allowlist of LINE user IDs (team_members table).
- Works in private chats and in a team group. Replies in English.
- NO pushed messages at all (no alerts, summary only on request) - replies only (free, no quota).
- Commands: status, errors, summary, device commands.
- Risky device commands (SETURL1/2, ESPUPDATE, VCUPDATE, RESET, UARTSEL) need "YES" within 60 s.
- Tracked problems: devices offline (default 5 min without DATA), bad frames, service health
  (ingest/DB/Mosquitto, Mosquitto drops), server resources (disk, DB size, memory).

Approach chosen: A - one FastAPI `api` service with two entry points
(`/line/webhook` now, `/cmd/...` for the Grafana button later), sharing command sending,
permission checks and the command log. Parts: line_webhook, bot_commands, device_cmds, watchdog
(every 1 min, records problems in health_events, never pushes).

New feature requested 2026-12-04: web dashboard page to set device parameters and send/save them
to the databox. Brainstorming started; requirements not yet gathered.
