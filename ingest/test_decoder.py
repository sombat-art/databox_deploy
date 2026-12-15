"""Tests for decoder.py (binary DATA frame, protocol version 2, and MQTT topic parsing).

Run:  python -m unittest test_decoder.py

Frames are built here with struct from the layout in frame_format.py. The two "sample"
tests use the values decoded from real messages of DATABOX30 and DATABOX31 (2026-11-09).
"""
import math
import struct
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from decoder import HEADER_COLUMNS, RECORD_COLUMNS, FrameError, decode_frame, parse_topic

TZ = ZoneInfo("Asia/Bangkok")


def field(text, width):
    """ASCII text padded with spaces to a fixed width."""
    return text.encode("ascii").ljust(width, b" ")[:width]


def build_frame(first=1, sn=30, hw=0, proto=2, n=None, rtc=(26, 11, 9, 16, 24, 4),
                speed="0", lon="0", lat="0", vin=11.1, vmcu=5.0, imu=(0.0, 0.0, 0.0),
                records=(), extra=b""):
    """Build one frame. n defaults to len(records); pass n to make a wrong count.

    imu=None builds the short (52-byte) header that boxes without an IMU send.
    """
    n = len(records) if n is None else n
    data = struct.pack("<HHHBB6B", first, sn, hw, proto, n, *rtc)           # bytes 0-13
    data += field(speed, 5) + b"," + field(lon, 11) + b"," + field(lat, 11) + b","   # 14-43
    data += struct.pack("<2f", vin, vmcu)                                    # 44-51
    if imu is not None:
        data += struct.pack("<3f", *imu)                                     # 52-63
    for idx, status, value in records:
        data += struct.pack("<BBf", idx, status, value)                      # 64 (or 52) + 6 * i
    return data + extra


class DecodeFrameTest(unittest.TestCase):
    def test_sample_databox31_no_records(self):
        f = decode_frame(build_frame(first=1467, sn=30, vin=11.10, vmcu=5.00,
                                     rtc=(26, 11, 9, 16, 24, 4)), TZ)
        h = f.header
        self.assertEqual(len(build_frame()), 64)
        self.assertEqual((h["frame_counter"], h["sn"], h["hw_status"], h["protocol_ver"]),
                         (1467, 30, 0, 2))
        self.assertEqual(f.rtc_time, datetime(2026, 11, 9, 16, 24, 4, tzinfo=TZ))
        self.assertEqual(h["rtc_time"], f.rtc_time)
        self.assertIsNone(h["lon"])                      # "0" means no GPS fix
        self.assertIsNone(h["lat"])
        self.assertAlmostEqual(h["vin"], 11.10, places=5)
        self.assertAlmostEqual(h["vmcu"], 5.00, places=5)
        self.assertEqual(f.readings, [])

    def test_sample_databox30_three_records(self):
        records = [(1, 111, 149130.75), (5, 28, 2304.0), (7, 29, 189.44)]
        data = build_frame(first=4701, sn=30, vin=14.76, vmcu=4.98,
                           rtc=(26, 11, 9, 16, 24, 16), records=records)
        self.assertEqual(len(data), 82)
        f = decode_frame(data, TZ)
        self.assertEqual(f.header["frame_counter"], 4701)
        self.assertAlmostEqual(f.header["vin"], 14.76, places=5)
        self.assertEqual([r["idx"] for r in f.readings], [1, 5, 7])
        self.assertEqual([r["status"] for r in f.readings], [111, 28, 29])
        self.assertEqual(f.readings[0]["value"], 149130.75)
        self.assertEqual(f.readings[1]["value"], 2304.0)
        self.assertAlmostEqual(f.readings[2]["value"], 189.44, places=4)

    def test_imu_values_are_read(self):
        f = decode_frame(build_frame(hw=0x8000, imu=(1.5, -2.25, 0.5)), TZ)
        self.assertEqual((f.header["imu_x"], f.header["imu_y"], f.header["imu_z"]), (1.5, -2.25, 0.5))

    def test_header_and_reading_keys_match_database_columns(self):
        for imu in ((0.0, 0.0, 0.0), None):
            f = decode_frame(build_frame(imu=imu, records=[(1, 1, 1.0)]), TZ)
            self.assertEqual(set(f.header), {name for name, _ in HEADER_COLUMNS})
            self.assertEqual(set(f.readings[0]), {name for name, _ in RECORD_COLUMNS})

    # ---- full (64-byte) and short (52-byte, no IMU) headers ------------------
    def test_full_header_records_start_at_byte_64_whatever_bit_15_says(self):
        # A real DATABOX31 message had bit 15 clear and still a 64-byte header.
        for hw in (0x0000, 0x8000):
            data = build_frame(hw=hw, records=[(3, 1, 12.5), (4, 2, 99.0)])
            self.assertEqual(len(data), 76)
            f = decode_frame(data, TZ)
            self.assertEqual([(r["idx"], r["value"]) for r in f.readings], [(3, 12.5), (4, 99.0)])

    def test_short_header_without_imu_records_start_at_byte_52(self):
        # Boxes without an IMU (e.g. DATABOX33) leave out bytes 52-63.
        data = build_frame(hw=0x0000, imu=None, vin=13.2, vmcu=4.9,
                           records=[(1, 111, 1234.5), (7, 29, 190.0)])
        self.assertEqual(len(data), 64)                 # 52 + 2 x 6
        f = decode_frame(data, TZ)
        self.assertEqual([(r["idx"], r["status"], r["value"]) for r in f.readings],
                         [(1, 111, 1234.5), (7, 29, 190.0)])
        self.assertAlmostEqual(f.header["vin"], 13.2, places=5)
        self.assertAlmostEqual(f.header["vmcu"], 4.9, places=5)
        self.assertIsNone(f.header["imu_x"])
        self.assertIsNone(f.header["imu_y"])
        self.assertIsNone(f.header["imu_z"])

    def test_short_header_with_no_records(self):
        f = decode_frame(build_frame(imu=None), TZ)
        self.assertEqual(f.readings, [])
        self.assertIsNone(f.header["imu_x"])

    def test_two_records_short_is_not_mistaken_for_zero_records_full(self):
        # 64 bytes: with N=2 it is a short header, with N=0 a full header.
        short = decode_frame(build_frame(imu=None, records=[(1, 1, 1.0), (2, 1, 2.0)]), TZ)
        full = decode_frame(build_frame(imu=(1.0, 2.0, 3.0)), TZ)
        self.assertEqual(len(short.readings), 2)
        self.assertIsNone(short.header["imu_x"])
        self.assertEqual(full.readings, [])
        self.assertEqual(full.header["imu_x"], 1.0)

    def test_short_header_gps_and_time_still_read(self):
        f = decode_frame(build_frame(imu=None, speed="15.60", lon="10036.7950", lat="1404.0463",
                                     rtc=(26, 12, 15, 9, 30, 0)), TZ)
        self.assertAlmostEqual(f.header["gps_speed"], 15.6)
        self.assertAlmostEqual(f.header["lon"], 100.61325, places=6)
        self.assertAlmostEqual(f.header["lat"], 14.0674383, places=6)
        self.assertEqual(f.rtc_time, datetime(2026, 12, 15, 9, 30, 0, tzinfo=TZ))

    # ---- length and version checks ------------------------------------------
    def test_too_short(self):
        with self.assertRaisesRegex(FrameError, "too short"):
            decode_frame(build_frame(imu=None)[:51], TZ)
        with self.assertRaisesRegex(FrameError, "too short"):
            decode_frame(b"", TZ)

    def test_length_must_match_record_count(self):
        with self.assertRaisesRegex(FrameError, r"expected 76 \(or 64 without IMU\)"):
            decode_frame(build_frame(n=2, records=[(1, 1, 1.0)]), TZ)       # one record missing
        with self.assertRaisesRegex(FrameError, "expected 64"):
            decode_frame(build_frame(extra=b"\x00"), TZ)                    # one byte too many
        with self.assertRaisesRegex(FrameError, "expected 64"):
            decode_frame(build_frame()[:63], TZ)                            # one byte missing
        with self.assertRaisesRegex(FrameError, r"or 58 without IMU"):
            decode_frame(build_frame(imu=None, n=1, records=[(1, 1, 1.0)], extra=b"\x00"), TZ)

    def test_other_protocol_version_rejected(self):
        with self.assertRaisesRegex(FrameError, "protocol version 3"):
            decode_frame(build_frame(proto=3), TZ)

    def test_old_text_frame_is_rejected(self):
        text = b"44759,1234,5,1,2,250405123009,15.600,100.6201648,14.08422243,12.75,4.995,-10.23,0.074"
        with self.assertRaises(FrameError):
            decode_frame(text, TZ)

    # ---- time ----------------------------------------------------------------
    def test_invalid_rtc_gives_none(self):
        for rtc in ((0, 0, 0, 0, 0, 0), (26, 13, 1, 0, 0, 0), (26, 2, 30, 0, 0, 0), (26, 1, 1, 24, 0, 0)):
            f = decode_frame(build_frame(rtc=rtc), TZ)
            self.assertIsNone(f.rtc_time)
            self.assertIsNone(f.header["rtc_time"])

    # ---- GPS -----------------------------------------------------------------
    def test_speed(self):
        self.assertAlmostEqual(decode_frame(build_frame(speed="15.60"), TZ).header["gps_speed"], 15.6)
        self.assertEqual(decode_frame(build_frame(speed="0"), TZ).header["gps_speed"], 0.0)
        self.assertIsNone(decode_frame(build_frame(speed="abc"), TZ).header["gps_speed"])

    def test_nmea_position_converted_to_degrees(self):
        h = decode_frame(build_frame(lon="10036.7950", lat="1404.0463"), TZ).header
        self.assertAlmostEqual(h["lon"], 100.61325, places=6)
        self.assertAlmostEqual(h["lat"], 14.0674383, places=6)

    def test_position_padding_is_ignored(self):
        h = decode_frame(build_frame(lon="10036.7950\x00", lat="\x001404.0463"), TZ).header
        self.assertAlmostEqual(h["lon"], 100.61325, places=6)
        self.assertAlmostEqual(h["lat"], 14.0674383, places=6)

    def test_bad_position_gives_none_but_frame_is_kept(self):
        for lon, lat in (("10075.0000", "1475.0000"),      # minutes >= 60
                         ("99999.0000", "9999.0000"),      # degrees out of range
                         ("garbage", "-----"),
                         ("", "")):
            f = decode_frame(build_frame(lon=lon, lat=lat, records=[(1, 1, 2.0)]), TZ)
            self.assertIsNone(f.header["lon"], (lon, lat))
            self.assertIsNone(f.header["lat"], (lon, lat))
            self.assertEqual(len(f.readings), 1)

    # ---- numbers -------------------------------------------------------------
    def test_not_a_number_floats_become_none(self):
        f = decode_frame(build_frame(vin=math.nan, imu=(math.inf, 0.0, 0.0),
                                     records=[(1, 1, math.nan)]), TZ)
        self.assertIsNone(f.header["vin"])
        self.assertIsNone(f.header["imu_x"])
        self.assertIsNone(f.readings[0]["value"])

    def test_many_records(self):
        records = [(i, 1, float(i)) for i in range(1, 41)]
        for imu in ((0.0, 0.0, 0.0), None):
            f = decode_frame(build_frame(imu=imu, records=records), TZ)
            self.assertEqual(len(f.readings), 40)
            self.assertEqual(f.readings[-1]["value"], 40.0)

    def test_bytes_like_payload_accepted(self):
        decode_frame(bytearray(build_frame()), TZ)
        decode_frame(memoryview(build_frame(imu=None)), TZ)


class ParseTopicTest(unittest.TestCase):
    def test_three_levels_like_the_devices_send(self):
        t = parse_topic("/YELLOW/DATABOX36/DATA")
        self.assertEqual((t.project, t.group, t.device, t.msg_type), ("YELLOW", "-", "DATABOX36", "DATA"))

    def test_four_levels_with_group(self):
        t = parse_topic("/CME/TU_EVT/MYNAME01/DATA")
        self.assertEqual((t.project, t.group, t.device, t.msg_type), ("CME", "TU_EVT", "MYNAME01", "DATA"))

    def test_ack_topics(self):
        self.assertEqual(parse_topic("/YELLOW/DATABOX36/REQSTATEACK").msg_type, "REQSTATEACK")

    def test_other_topics_are_not_device_topics(self):
        for topic in ("/ACTION", "/LISTALL", "/YELLOW", "/YELLOW/DATABOX36", "/A/B/C/D/E",
                      "YELLOW/DATABOX36/DATA", "//DATABOX36/DATA", "/YELLOW//DATA", "/YELLOW/X/", ""):
            self.assertIsNone(parse_topic(topic), topic)


if __name__ == "__main__":
    unittest.main()
