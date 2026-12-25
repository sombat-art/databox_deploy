import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from listvar import (
    export_device_signals_json,
    parse_label_ack,
    parse_name_and_unit,
    resolve_display,
)


class TestLabelAck(unittest.TestCase):
    def test_real_databox31_labelack_payload(self):
        payload = (
            '{"4":"Torque","5":"Motor Speed","7":"Battery Voltage",'
            '"8":"Battery Current","9":"Battery Temp","10":"Controller Temp",'
            '"11":"Motor Temp","20":"Battery SOC","25":"Hand Throttle"}'
        )
        parsed, seen_idxs, warnings = parse_label_ack(payload)
        self.assertEqual(parsed[4], ("Torque", None))
        self.assertEqual(parsed[5], ("Motor Speed", None))
        self.assertEqual(parsed[25], ("Hand Throttle", None))
        self.assertEqual(seen_idxs, {4, 5, 7, 8, 9, 10, 11, 20, 25})
        self.assertEqual(warnings, [])

    def test_real_databox30_clean_payload(self):
        parsed, seen_idxs, warnings = parse_label_ack('{"12":"ADC 1","15":"ADC 4"}')
        self.assertEqual(parsed, {12: ("ADC 1", None), 15: ("ADC 4", None)})
        self.assertEqual(seen_idxs, {12, 15})
        self.assertEqual(warnings, [])

    def test_real_databox30_malformed_payload_rejected(self):
        with self.assertRaises(ValueError):
            parse_label_ack('{"12":"ADC 1","15":"ADC 4",DATABOX30,TOPIC:/YELLOW}')

    def test_partial_corrupted_payload_preserves_seen_keys(self):
        bad = "\ufffd" * 20
        payload = json.dumps({
            "4": bad,
            "5": "Motor Speed",
            "7": bad,
        })
        parsed, seen_idxs, warnings = parse_label_ack(payload)
        self.assertEqual(parsed, {5: ("Motor Speed", None)})
        self.assertEqual(seen_idxs, {4, 5, 7})
        self.assertEqual(len(warnings), 2)
        self.assertIn("corrupted encoding", warnings[0])

    def test_all_corrupted_raises(self):
        bad = "\ufffd" * 10
        with self.assertRaises(ValueError):
            parse_label_ack(json.dumps({"4": bad, "7": bad}))

    def test_var_prefix_and_units_still_supported(self):
        payload = '{"var1": "Odometer[km]", "var5": "Motor_Speed[rpm]", "var7": "Gear"}'
        parsed, seen_idxs, warnings = parse_label_ack(payload)
        self.assertEqual(
            parsed,
            {1: ("Odometer", "km"), 5: ("Motor_Speed", "rpm"), 7: ("Gear", None)},
        )
        self.assertEqual(seen_idxs, {1, 5, 7})
        self.assertEqual(warnings, [])

    def test_empty_brackets_gives_none_unit(self):
        self.assertEqual(parse_name_and_unit("Gear[]"), ("Gear", None))

    def test_40_char_boundary(self):
        name_ok = "A" * 37
        self.assertEqual(parse_name_and_unit(f"{name_ok}[rpm]"), (name_ok, "rpm"))

        long_val = ("A" * 38) + "[rpm]"
        parsed, seen_idxs, warnings = parse_label_ack(json.dumps({"1": "Odo[km]", "2": long_val}))
        self.assertEqual(parsed, {1: ("Odo", "km")})
        self.assertEqual(seen_idxs, {1, 2})
        self.assertEqual(len(warnings), 1)
        self.assertIn("exceeds 40", warnings[0])

    def test_incomplete_and_malformed_brackets_dropped(self):
        payload = json.dumps({
            "1": "Odometer[km]",
            "2": "Speed[km/h",
            "3": "VoltageV]",
            "4": "Temp]C[",
            "5": "Power[kW][extra]",
            "6": "Current[A]trailing",
            "7": "[km]",
        })
        parsed, seen_idxs, warnings = parse_label_ack(payload)
        self.assertEqual(parsed, {1: ("Odometer", "km")})
        self.assertEqual(seen_idxs, {1, 2, 3, 4, 5, 6, 7})
        self.assertEqual(len(warnings), 6)

    def test_control_characters_dropped(self):
        with self.assertRaises(ValueError):
            parse_name_and_unit("Torque\x00Bad")

    def test_rejects_non_json_quotes(self):
        with self.assertRaises(ValueError):
            parse_label_ack("{'1':'name1[unit1]'}")

    def test_independent_name_and_unit_sources(self):
        name, unit = resolve_display(
            7, "Box_Batt", "V", "Battery_Voltage", "V", "My_Pack", "Vdc", "signals", "custom"
        )
        self.assertEqual((name, unit), ("Battery_Voltage", "Vdc"))

        name, unit = resolve_display(
            7, "Box_Batt", "V", "Battery_Voltage", "V", "My_Pack", "Vdc", "custom", "firmware"
        )
        self.assertEqual((name, unit), ("My_Pack", "V"))

        name, unit = resolve_display(
            7, "Box_Batt", "mV", "Battery_Voltage", "V", "My_Pack", "Vdc", "firmware", "signals"
        )
        self.assertEqual((name, unit), ("Box_Batt", "V"))

    def test_export_writes_readable_json(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out = Path(tmpdir) / "device_signals.json"
            now = datetime(2026, 12, 24, 9, 17, tzinfo=timezone.utc)
            rows = [
                ("YELLOW", "-", "DATABOX31", 7, "Battery Voltage", None, "Battery_Voltage", "V",
                 "My_Pack", "Vdc", "firmware", "custom", False, now),
            ]
            export_device_signals_json(rows, str(out))
            data = json.loads(out.read_text(encoding="utf-8"))
            entry = data["YELLOW/DATABOX31"]["var7"]
            self.assertEqual(entry["name"], "Battery Voltage")
            self.assertEqual(entry["unit"], "Vdc")
            self.assertEqual(entry["name_source"], "firmware")
            self.assertEqual(entry["unit_source"], "custom")
            self.assertFalse(entry["active"])


if __name__ == "__main__":
    unittest.main()