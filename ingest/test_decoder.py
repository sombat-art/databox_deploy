"""Tests for decoder.py and frame_format.py.  Run:  python -m unittest test_decoder.py

build_line() builds a test message FROM frame_format.py, so most tests keep working
after you change the format. Only DecoderKnownLineTest is tied to the current
format; update or delete it when the format changes.
"""
import unittest
from zoneinfo import ZoneInfo

from decoder import CRC_VARIANTS, FrameError, crc16_ccitt, decode_frame
from frame_format import HEADER, RECORD

TZ = ZoneInfo("Asia/Bangkok")

# A sample text value for each kind
SAMPLE = {
    "int": "5",
    "float": "1.5",
    "gps": "100.6201648",
    "rtc": "250405123009",
    "text": "AB",
    "skip": "0",
}
RECORD_SAMPLE = {"int": "7.0", "float": "76.12", "gps": "14.08422243", "text": "X", "skip": "0"}


def with_crc(body, variant="ccitt-false"):
    """Append the two CRC values to a line, like the device does."""
    init, with_comma = CRC_VARIANTS[variant]
    data = (body + "," if with_comma else body).encode("ascii")
    crc = crc16_ccitt(data, init)
    return f"{body},{crc & 0xFF},{crc >> 8}".encode("ascii")


def build_line(n_records=2, variant="ccitt-false", overrides=None):
    overrides = overrides or {}
    values = []
    for name, kind in HEADER:
        if kind == "count":
            values.append(str(n_records))
        else:
            values.append(overrides.get(name, SAMPLE[kind]))
    for _ in range(n_records):
        values += [RECORD_SAMPLE[kind] for _, kind in RECORD]
    return with_crc(",".join(values), variant)


class DecoderTest(unittest.TestCase):
    def test_crc_check_values(self):
        self.assertEqual(crc16_ccitt(b"123456789", 0xFFFF), 0x29B1)
        self.assertEqual(crc16_ccitt(b"123456789", 0x0000), 0x31C3)

    def test_any_valid_line_decodes(self):
        f = decode_frame(build_line(n_records=3), TZ)
        self.assertEqual(len(f.readings), 3)
        self.assertEqual(f.crc_variant, "ccitt-false")
        stored = {name for name, kind in HEADER if kind not in ("count", "skip")}
        self.assertEqual(set(f.header), stored)

    def test_zero_records(self):
        self.assertEqual(decode_frame(build_line(n_records=0), TZ).readings, [])

    def test_crc_variants_detected(self):
        for variant in CRC_VARIANTS:
            self.assertEqual(decode_frame(build_line(variant=variant), TZ).crc_variant, variant)

    def test_bad_crc(self):
        line = bytearray(build_line())
        line[0] = ord("9") if line[0] != ord("9") else ord("8")
        with self.assertRaisesRegex(FrameError, "CRC"):
            decode_frame(bytes(line), TZ)

    def test_wrong_number_of_values(self):
        body = build_line().decode().rsplit(",", 2)[0]
        shorter = body.rsplit(",", 1)[0]                    # one value missing
        with self.assertRaisesRegex(FrameError, "expected"):
            decode_frame(with_crc(shorter), TZ)
        with self.assertRaisesRegex(FrameError, "too few"):
            decode_frame(b"1,2,3", TZ)

    def test_not_text(self):
        with self.assertRaisesRegex(FrameError, "ASCII"):
            decode_frame(b"\xff\xfe\x00", TZ)

    def test_trailing_newline_ignored(self):
        decode_frame(build_line() + b"\r\n", TZ)


class DecoderKnownLineTest(unittest.TestCase):
    """Tied to the CURRENT format. Update when frame_format.py changes."""

    BODY = ("44759,1234,5,1,2,250405123009,15.600,100.6201648,14.08422243,"
            "12.75,4.995,-10.23,0.074,23.447,1.0,0.0,76.12,2.0,0.0,36.1")

    def test_example_line(self):
        f = decode_frame(with_crc(self.BODY), TZ)
        h = f.header
        self.assertEqual(h["frame_counter"], 44759)
        self.assertEqual(h["sn"], 1234)
        self.assertEqual(h["hw_status"], 5)
        self.assertEqual(f.rtc_time.isoformat(), "2025-04-05T12:30:09+07:00")
        self.assertAlmostEqual(h["gps_speed"], 15.6)
        self.assertAlmostEqual(h["lon"], 100.6201648)
        self.assertAlmostEqual(h["lat"], 14.08422243)
        self.assertAlmostEqual(h["imu_x"], -10.23)
        self.assertEqual([r["idx"] for r in f.readings], [1, 2])
        self.assertAlmostEqual(f.readings[0]["value"], 76.12)
        self.assertAlmostEqual(f.readings[1]["value"], 36.1)

    def test_nmea_position_converted(self):
        body = self.BODY.replace("100.6201648", "10036.795").replace("14.08422243", "1404.04633")
        h = decode_frame(with_crc(body), TZ).header
        self.assertAlmostEqual(h["lon"], 100.61325, places=6)
        self.assertAlmostEqual(h["lat"], 14.0674388, places=6)

    def test_empty_gps_is_stored_empty(self):
        body = self.BODY.replace("100.6201648", "           ")
        self.assertIsNone(decode_frame(with_crc(body), TZ).header["lon"])

    def test_rtc_forms(self):
        f = decode_frame(with_crc(self.BODY.replace("250405123009", "20250405123009")), TZ)
        self.assertEqual(f.rtc_time.isoformat(), "2025-04-05T12:30:09+07:00")
        f = decode_frame(with_crc(self.BODY.replace("250405123009", "000000000000")), TZ)
        self.assertIsNone(f.rtc_time)

    def test_index_must_be_whole(self):
        with self.assertRaisesRegex(FrameError, "whole number"):
            decode_frame(with_crc(self.BODY.replace(",1.0,0.0,76.12", ",1.5,0.0,76.12")), TZ)

    def test_text_in_number_field(self):
        with self.assertRaisesRegex(FrameError, "not a number"):
            decode_frame(with_crc(self.BODY.replace("12.75", "abc")), TZ)


if __name__ == "__main__":
    unittest.main()
