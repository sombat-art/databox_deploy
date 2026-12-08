"""
================================================================================
 DATABOX FRAME FORMAT  -  the ONLY file you edit when the frame changes
================================================================================

The DATA message is ONE line of ASCII text, values separated by commas:

    header fields , N x record fields , CRC low byte , CRC high byte

Example with 2 records:
    44759,1234,5,1,2,250405123009,15.600,100.6201648,14.08422243,12.75,4.995,-10.23,0.074,23.447,1.0,0.0,76.12,2.0,0.0,36.1,243,167

After editing this file:
    1. python -m unittest test_decoder.py      (on your PC, optional but quick)
    2. sudo scripts/sync_schema.sh             (on the server: adds new DB columns,
                                                rebuilds the ingest service, restarts it)

Each field is one line:   (name, kind)

  name   column name in the database. lowercase letters, digits and _ only.

  kind   how to read the text between two commas:
           "int"    whole number. "12" and "12.0" are both fine; "12.5" is an error.
           "float"  decimal number, e.g. "4.995", "15.600". Empty -> stored as empty.
           "gps"    position in decimal degrees, e.g. "100.6201648" (11 ASCII chars).
                    A value above 180 is read as NMEA ddmm.mmmm instead. Empty -> empty.
           "rtc"    date/time as digits, no dash or colon:
                    yymmddhhmmss (12 digits) or yyyymmddhhmmss (14 digits).
                    Exactly ONE field may be "rtc"; it is used as the frame time.
           "text"   any text, stored as it is.
           "count"  how many records follow. Exactly ONE header field must be "count".
                    It is not stored.
           "skip"   a value that is sent but not needed. Not stored.

Fields are read in the order written below.
"""

# ---- Header: at the start of every line ---------------------------------------
HEADER = [
    # name             kind
    ("frame_counter",  "int"),
    ("sn",             "int"),
    ("hw_status",      "int"),       # 16-bit status bits, sent as a whole number
    ("protocol_ver",   "int"),
    ("numdata",        "count"),
    ("rtc_time",       "rtc"),
    ("gps_speed",      "float"),     # 6-char ASCII, e.g. "15.600"; unit per device setting
    ("lon",            "gps"),       # 11-char ASCII
    ("lat",            "gps"),       # 11-char ASCII
    ("vin",            "float"),     # input voltage
    ("vmcu",           "float"),     # MCU voltage
    ("imu_x",          "float"),
    ("imu_y",          "float"),
    ("imu_z",          "float"),
]

# ---- Data record: repeated "count" times after the header ---------------------
RECORD = [
    # name       kind
    ("idx",      "int"),      # sent as a float, e.g. "7.0"
    ("status",   "float"),
    ("value",    "float"),
]

# ---- CRC at the end of the line -------------------------------------------------
# Two values: low byte, then high byte (0-255 each).
# The CRC16-CCITT is calculated over the text before them.
