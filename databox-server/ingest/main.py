"""Ingest service: MQTT -> decode -> PostgreSQL/TimescaleDB.

Two tasks run at the same time:
  receive_messages : reads MQTT, decodes each message, adds rows to the waiting lists
  write_to_database: every second, writes all waiting rows in ONE transaction

Topics: /PROJECT/DEVICE/TYPE (what the devices send, e.g. /YELLOW/DATABOX36/DATA)
        /PROJECT/GROUP/DEVICE/TYPE, and the broadcast topic /ACTION.
"""
import asyncio
import logging
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import aiomqtt
import psycopg

from decoder import HEADER_COLUMNS, RECORD_COLUMNS, FrameError, decode_frame, parse_topic

# =============================================================================
# Settings (come from docker-compose.yml)
# =============================================================================
MQTT_HOST = os.environ.get("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.environ.get("MQTT_PORT", "1883"))
MQTT_USER = os.environ["MQTT_USER"]
MQTT_PASSWORD = os.environ["MQTT_PASSWORD"]
DB_DSN = os.environ["DB_DSN"]
DEVICE_TZ = ZoneInfo(os.environ.get("DEVICE_TZ", "Asia/Bangkok"))
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")

WRITE_EVERY_SECONDS = 1
MAX_CLOCK_ERROR = timedelta(hours=24)     # trust the device RTC only if this close to server time

logging.basicConfig(level=LOG_LEVEL, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ingest")

# =============================================================================
# SQL statements
# =============================================================================
SQL_ADD_CUSTOMER = """
    INSERT INTO customers (project) VALUES (%s)
    ON CONFLICT (project) DO UPDATE SET project = EXCLUDED.project
    RETURNING id
"""
SQL_ADD_DEVICE = """
    INSERT INTO devices (customer_id, grp, name) VALUES (%s, %s, %s)
    ON CONFLICT (customer_id, grp, name) DO UPDATE SET name = EXCLUDED.name
    RETURNING id
"""


def make_insert(table, columns):
    """Build 'INSERT INTO table (a, b, c) VALUES (%s, %s, %s)' from a list of column names."""
    names = ", ".join(columns)
    placeholders = ", ".join(["%s"] * len(columns))
    return f"INSERT INTO {table} ({names}) VALUES ({placeholders})"


# The frame/record columns come from frame_format.py, so these follow it automatically
HEADER_NAMES = [name for name, _ in HEADER_COLUMNS]
RECORD_NAMES = [name for name, _ in RECORD_COLUMNS]
SQL_INSERT_FRAME = make_insert("frames", ["time", "received_at", "device_id", "rtc_ok"] + HEADER_NAMES)
SQL_INSERT_READING = make_insert("readings", ["time", "device_id"] + RECORD_NAMES)

SQL_INSERT_EVENT = """
    INSERT INTO events (time, device_id, topic, msg_type, payload)
    VALUES (%s, %s, %s, %s, %s)
"""
SQL_INSERT_BAD_FRAME = """
    INSERT INTO bad_frames (received_at, topic, reason, payload)
    VALUES (%s, %s, %s, %s)
"""
SQL_UPDATE_LAST_SEEN = "UPDATE devices SET last_seen = now(), sn = %s WHERE id = %s"

# =============================================================================
# Data shared by the two tasks
# =============================================================================
device_ids = {}          # (project, group, name) -> device id, so we ask the DB only once

waiting_frames = []      # rows waiting to be written, one list per table
waiting_readings = []
waiting_events = []
waiting_bad_frames = []
waiting_last_seen = {}   # device id -> latest S/N


def take_waiting_rows():
    """Hand over everything that is waiting and start fresh, empty lists.

    There is no 'await' in here, so the receive task cannot add rows halfway.
    """
    global waiting_frames, waiting_readings, waiting_events, waiting_bad_frames, waiting_last_seen

    rows = (waiting_frames, waiting_readings, waiting_events, waiting_bad_frames, waiting_last_seen)

    waiting_frames = []
    waiting_readings = []
    waiting_events = []
    waiting_bad_frames = []
    waiting_last_seen = {}

    return rows


# =============================================================================
# Make sure the database has a column for every field in frame_format.py
# =============================================================================
async def check_database_columns(db):
    missing = []
    for table, columns in (("frames", HEADER_COLUMNS), ("readings", RECORD_COLUMNS)):
        cur = await db.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = %s",
            (table,),
        )
        existing = {row[0] for row in await cur.fetchall()}
        for name, _ in columns:
            if name not in existing:
                missing.append(f"{table}.{name}")

    if missing:
        log.error("database is missing columns %s; run scripts/sync_schema.sh", missing)
        raise SystemExit(1)


# =============================================================================
# Device lookup
# =============================================================================
async def get_device_id(db, project, group, name):
    """Return the device id. Create the customer and device rows if they are new."""
    key = (project, group, name)
    if key in device_ids:
        return device_ids[key]

    cur = await db.execute(SQL_ADD_CUSTOMER, (project,))
    row = await cur.fetchone()
    customer_id = row[0]

    cur = await db.execute(SQL_ADD_DEVICE, (customer_id, group, name))
    row = await cur.fetchone()
    device_id = row[0]

    device_ids[key] = device_id
    log.info("new device %s/%s/%s -> id %d", project, group, name, device_id)
    return device_id


# =============================================================================
# Handling one MQTT message
# =============================================================================
async def handle_message(lookup_db, topic, payload, now):
    # Broadcast topic: no device name in it
    if topic == "/ACTION":
        text = payload.decode("utf-8", errors="replace")
        waiting_events.append((now, None, topic, "ACTION", text))
        return

    # Device topic: /PROJECT/DEVICE/TYPE or /PROJECT/GROUP/DEVICE/TYPE
    parsed = parse_topic(topic)
    if parsed is None:
        return
    project, group, name, msg_type = parsed

    if msg_type == "DATA":
        try:
            frame = decode_frame(payload, DEVICE_TZ)
        except FrameError as e:
            log.warning("bad frame on %s: %s", topic, e)
            waiting_bad_frames.append((now, topic, str(e), payload))
            return

        device_id = await get_device_id(lookup_db, project, group, name)

        # Use the device clock if it looks right, otherwise the server clock
        if frame.rtc_time is not None and abs(frame.rtc_time - now) <= MAX_CLOCK_ERROR:
            t = frame.rtc_time
            rtc_ok = True
        else:
            t = now
            rtc_ok = False

        header_values = [frame.header[name] for name in HEADER_NAMES]
        waiting_frames.append([t, now, device_id, rtc_ok] + header_values)

        for record in frame.readings:
            record_values = [record[name] for name in RECORD_NAMES]
            waiting_readings.append([t, device_id] + record_values)

        waiting_last_seen[device_id] = frame.header.get("sn")

    elif msg_type.endswith("ACK") or msg_type == "ACTION":
        text = payload.decode("utf-8", errors="replace")
        device_id = await get_device_id(lookup_db, project, group, name)
        waiting_events.append((now, device_id, topic, msg_type, text))

    # Any other type is a command sent TO a device: nothing to store


# =============================================================================
# Task 1: receive MQTT messages
# =============================================================================
async def receive_messages(client, lookup_db):
    async for msg in client.messages:
        now = datetime.now(timezone.utc)
        topic = msg.topic.value
        payload = bytes(msg.payload)
        try:
            await handle_message(lookup_db, topic, payload, now)
        except psycopg.Error:
            raise                      # database problem: let main() reconnect
        except Exception:
            log.exception("could not handle message on %s", topic)


# =============================================================================
# Task 2: write waiting rows to the database
# =============================================================================
async def write_to_database(write_db):
    while True:
        await asyncio.sleep(WRITE_EVERY_SECONDS)

        frames, readings, events, bad_frames, last_seen = take_waiting_rows()
        if not (frames or readings or events or bad_frames or last_seen):
            continue

        try:
            async with write_db.transaction():
                async with write_db.cursor() as cur:
                    if frames:
                        await cur.executemany(SQL_INSERT_FRAME, frames)
                    if readings:
                        await cur.executemany(SQL_INSERT_READING, readings)
                    if events:
                        await cur.executemany(SQL_INSERT_EVENT, events)
                    if bad_frames:
                        await cur.executemany(SQL_INSERT_BAD_FRAME, bad_frames)
                    for device_id, sn in last_seen.items():
                        await cur.execute(SQL_UPDATE_LAST_SEEN, (sn, device_id))
        except psycopg.Error:
            log.error("database write failed; %d frames lost", len(frames))
            raise                      # let main() reconnect

        log.debug("wrote %d frames, %d readings, %d events, %d bad frames",
                  len(frames), len(readings), len(events), len(bad_frames))


# =============================================================================
# Start: connect, run both tasks, reconnect if anything drops
# =============================================================================
async def main():
    while True:
        try:
            async with (
                await psycopg.AsyncConnection.connect(DB_DSN, autocommit=True) as lookup_db,
                await psycopg.AsyncConnection.connect(DB_DSN, autocommit=True) as write_db,
                aiomqtt.Client(
                    MQTT_HOST, MQTT_PORT,
                    username=MQTT_USER, password=MQTT_PASSWORD,
                    identifier="ingest", clean_session=False,
                ) as client,
            ):
                await check_database_columns(lookup_db)
                await client.subscribe("/+/+/+", qos=1)       # /PROJECT/DEVICE/TYPE
                await client.subscribe("/+/+/+/+", qos=1)     # /PROJECT/GROUP/DEVICE/TYPE
                await client.subscribe("/ACTION", qos=1)
                log.info("connected to database and MQTT")

                async with asyncio.TaskGroup() as tg:
                    tg.create_task(receive_messages(client, lookup_db))
                    tg.create_task(write_to_database(write_db))

        except* (aiomqtt.MqttError, psycopg.Error, OSError) as group:
            log.error("connection lost (%s); retrying in 5 s", group.exceptions[0])
            device_ids.clear()

        await asyncio.sleep(5)


if __name__ == "__main__":
    asyncio.run(main())
