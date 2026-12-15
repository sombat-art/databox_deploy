"""
================================================================================
 DATABOX FRAME FORMAT (binary, protocol version 2)
================================================================================

This is the format the devices in the field send now (the same one the old Node.js
server reads). It is decoded by decoder.py. All numbers are little-endian.

One DATA message = a header + N records of 6 bytes. The header has two sizes:

  Full header (64 bytes): IMU bytes 52-63 are present.  Length = 64 + 6 x N
  Short header (52 bytes): boxes without an IMU leave out bytes 52-63.
                           Length = 52 + 6 x N

  Bytes   Field                                        Type
  0-1     frame_counter  (meaning to confirm)          uint16
  2-3     sn  serial number                            uint16
  4-5     hw_status  (bit 15 = IMU present)            uint16
  6       protocol_ver  (must be 2)                    uint8
  7       N = number of records                        uint8
  8-13    RTC: year-2000, month, day, hour, min, sec   uint8 x 6
  14-18   GPS speed                                    5 ASCII chars
  20-30   GPS longitude, NMEA dddmm.mmmm               11 ASCII chars
  32-42   GPS latitude,  NMEA ddmm.mmmm                11 ASCII chars
  44-47   vin  input voltage                           float32
  48-51   vmcu MCU voltage                             float32
  52-63   IMU x, y, z (full header only)               float32 x 3
  H+6i    record i: idx (uint8), status (uint8), value (float32)
          where H = 64 (full header) or 52 (short header)

  Bytes 19, 31 and 43 are not used. There is no CRC.
  GPS "0" (or anything that is not a position) means no fix and is stored empty.

  Which header a message has is decided by its LENGTH, not by bit 15:
  the old Node server used bit 15, but a real DATABOX31 message (2026-11-09) had
  bit 15 clear and still a 64-byte header. Confirmed 2026-12-15 with the firmware
  author that boxes without an IMU send the 52-byte header (e.g. DATABOX33).
  For a given N the two lengths differ by 12 bytes, so they can never be confused.
  A short-header frame stores the IMU columns empty.

If the format changes: edit the numbers/columns here and the reading code in decoder.py,
then run  python -m unittest test_decoder.py  and  scripts/sync_schema.sh
(sync_schema.sh adds new database columns for HEADER_COLUMNS / RECORD_COLUMNS).
"""

PROTOCOL_VERSION = 2
HEADER_SIZE = 64            # full header, with IMU bytes
SHORT_HEADER_SIZE = 52      # header without IMU bytes
RECORD_SIZE = 6

# MQTT topics are /PROJECT/DEVICE/TYPE (what the devices send) or /PROJECT/GROUP/DEVICE/TYPE.
# For the 3-level form the group column of the database gets this value.
DEFAULT_GROUP = "-"

# (column name, PostgreSQL type) of the frames table, in the order main.py writes them
HEADER_COLUMNS = [
    ("frame_counter", "integer"),
    ("sn",            "integer"),
    ("hw_status",     "integer"),
    ("protocol_ver",  "integer"),
    ("rtc_time",      "timestamp with time zone"),
    ("gps_speed",     "real"),
    ("lon",           "double precision"),
    ("lat",           "double precision"),
    ("vin",           "real"),
    ("vmcu",          "real"),
    ("imu_x",         "real"),
    ("imu_y",         "real"),
    ("imu_z",         "real"),
]

# (column name, PostgreSQL type) of the readings table (one row per record)
RECORD_COLUMNS = [
    ("idx",    "integer"),
    ("status", "real"),
    ("value",  "real"),
]
