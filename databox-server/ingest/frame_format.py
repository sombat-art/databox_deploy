"""
================================================================================
 DATABOX FRAME FORMAT (binary, protocol version 2)
================================================================================

This is the format the devices in the field send now (the same one the old Node.js
server reads). It is decoded by decoder.py. All numbers are little-endian.

One DATA message = 64 header bytes + N records of 6 bytes:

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
  52-63   IMU x, y, z (bytes always present)           float32 x 3
  64+6i   record i: idx (uint8), status (uint8), value (float32)

  Bytes 19, 31 and 43 are not used. There is no CRC.
  GPS "0" (or anything that is not a position) means no fix and is stored empty.
  Records ALWAYS start at byte 64, whatever bit 15 of hw_status says.
  The message length must be exactly 64 + 6 x N bytes.

If the format changes: edit the numbers/columns here and the reading code in decoder.py,
then run  python -m unittest test_decoder.py  and  scripts/sync_schema.sh
(sync_schema.sh adds new database columns for HEADER_COLUMNS / RECORD_COLUMNS).
"""

PROTOCOL_VERSION = 2
HEADER_SIZE = 64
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
