"""Decode a Databox DATA message (binary, protocol version 2) and split MQTT topics.

The byte layout is described in frame_format.py.
"""
import math
import struct
from dataclasses import dataclass, field
from datetime import datetime
from typing import NamedTuple

from frame_format import (  # noqa: F401  (the column lists are used by main.py and sync_schema.py)
    DEFAULT_GROUP,
    HEADER_COLUMNS,
    HEADER_SIZE,
    PROTOCOL_VERSION,
    RECORD_COLUMNS,
    RECORD_SIZE,
    SHORT_HEADER_SIZE,
)

_HEAD = struct.Struct("<HHHBB6B")      # bytes 0-13
_VOLTS = struct.Struct("<2f")          # bytes 44-51: vin, vmcu
_IMU = struct.Struct("<3f")            # bytes 52-63: imu x, y, z (full header only)
_RECORD = struct.Struct("<BBf")        # idx, status, value


class FrameError(Exception):
    """A message could not be decoded; the text says why."""


@dataclass
class Frame:
    header: dict                                   # column name -> value (None when empty)
    readings: list = field(default_factory=list)   # one dict per record
    rtc_time: datetime | None = None


# =============================================================================
# Converting values
# =============================================================================
def _finite(value):
    """A float, or None for NaN and infinity (they break charts and averages)."""
    return value if math.isfinite(value) else None


def _number(raw):
    """Number from ASCII bytes, or None when it is not one."""
    text = raw.decode("ascii", errors="replace").strip(" \x00")
    try:
        return _finite(float(text))
    except ValueError:
        return None


def _degrees(raw, max_degrees):
    """NMEA (d)ddmm.mmmm -> decimal degrees. None = no fix / not a valid position."""
    value = _number(raw)
    if value is None or value <= 0:
        return None
    whole = int(value // 100)
    minutes = value - whole * 100
    if minutes >= 60:
        return None
    result = whole + minutes / 60
    return result if result <= max_degrees else None


def _rtc(parts, tz):
    year, month, day, hour, minute, second = parts
    try:
        return datetime(2000 + year, month, day, hour, minute, second, tzinfo=tz)
    except ValueError:
        return None


# =============================================================================
# Decoding a whole message
# =============================================================================
def decode_frame(payload, tz):
    payload = bytes(payload)
    if len(payload) < SHORT_HEADER_SIZE:
        raise FrameError(f"too short ({len(payload)} bytes, need at least {SHORT_HEADER_SIZE})")

    frame_counter, sn, hw_status, protocol_ver, count, *rtc = _HEAD.unpack_from(payload, 0)
    if protocol_ver != PROTOCOL_VERSION:
        raise FrameError(f"unsupported protocol version {protocol_ver}")

    # The length tells which header the box sent (see frame_format.py)
    full_length = HEADER_SIZE + count * RECORD_SIZE
    short_length = SHORT_HEADER_SIZE + count * RECORD_SIZE
    if len(payload) == full_length:
        records_start = HEADER_SIZE
        imu_x, imu_y, imu_z = (_finite(v) for v in _IMU.unpack_from(payload, SHORT_HEADER_SIZE))
    elif len(payload) == short_length:
        records_start = SHORT_HEADER_SIZE
        imu_x = imu_y = imu_z = None               # box has no IMU
    else:
        raise FrameError(f"{len(payload)} bytes, expected {full_length} "
                         f"(or {short_length} without IMU) for {count} records")

    vin, vmcu = _VOLTS.unpack_from(payload, 44)
    rtc_time = _rtc(rtc, tz)

    header = {
        "frame_counter": frame_counter,
        "sn": sn,
        "hw_status": hw_status,
        "protocol_ver": protocol_ver,
        "rtc_time": rtc_time,
        "gps_speed": _number(payload[14:19]),
        "lon": _degrees(payload[20:31], 180),
        "lat": _degrees(payload[32:43], 90),
        "vin": _finite(vin),
        "vmcu": _finite(vmcu),
        "imu_x": imu_x,
        "imu_y": imu_y,
        "imu_z": imu_z,
    }

    readings = []
    for i in range(count):
        idx, status, value = _RECORD.unpack_from(payload, records_start + i * RECORD_SIZE)
        readings.append({"idx": idx, "status": status, "value": _finite(value)})

    return Frame(header=header, readings=readings, rtc_time=rtc_time)


# =============================================================================
# MQTT topics
# =============================================================================
class Topic(NamedTuple):
    project: str
    group: str
    device: str
    msg_type: str


def parse_topic(topic):
    """/PROJECT/DEVICE/TYPE or /PROJECT/GROUP/DEVICE/TYPE -> Topic. Anything else -> None."""
    parts = topic.split("/")
    if parts[0] != "" or "" in parts[1:]:
        return None
    names = parts[1:]
    if len(names) == 3:
        project, device, msg_type = names
        return Topic(project, DEFAULT_GROUP, device, msg_type)
    if len(names) == 4:
        return Topic(*names)
    return None
