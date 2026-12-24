import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from listvar import (
    export_device_signals_json,
    parse_listvar_ack,
    parse_name_and_unit,
    resolve_display,
)


class TestListVarAck(unittest.TestCase):
    def test_valid_name_and_unit(self):
        payload = '{"var1": "Odometer[km]", "var5": "Motor_Speed[rpm]", "var7": "Gear"}'
        parsed, warnings = parse_listvar_ack(payload)
        self.assertEqual(
            parsed,
            {1: ("Odometer", "km"), 5: ("Motor_Speed", "rpm"), 7: ("Gear", None)},
        )
        self.assertEqual(warnings, [])

    def test_empty_brackets_gives_none_unit(self):
        self.assertEqual(parse_name_and_unit("Gear[]"), ("Gear", None))

    def test_40_char_boundary(self):
        # 37 + 3 = 40 -> accepted
        name_ok = "A" * 37
        self.assertEqual(parse_name_and_unit(f"{name_ok}[rpm]"), (name_ok, "rpm"))

        # 38 + 3 = 41 -> dropped
        long_val = ("A" * 38) + "[rpm]"
        parsed, warnings = parse_listvar_ack(json.dumps({"var1": "Odo[km]", "var2": long_val}))
        self.assertEqual(parsed, {1: ("Odo", "km")})
        self.assertEqual(len(warnings), 1)
        self.assertIn("exceeds 40", warnings[0])

    def test_incomplete_and_malformed_brackets_dropped(self):
        payload = json.dumps({
            "var1": "Odometer[km]",
            "var2": "Speed[km/h",
            "var3": "VoltageV]",
            "var4": "Temp]C[",
            "var5": "Power[kW][extra]",
            "var6": "Current[A]trailing",
            "var7": "[km]",
        })
        parsed, warnings = parse_listvar_ack(payload)
        self.assertEqual(parsed, {1: ("Odometer", "km")})
        self.assertEqual(len(warnings), 6)

    def test_all_entries_invalid_raises(self):
        with self.assertRaises(ValueError):
            parse_listvar_ack('{"var1": "Broken[unit", "var2": "' + ("X" * 41) + '"}')

    def test_rejects_non_json_quotes(self):
        with self.assertRaises(ValueError):
            parse_listvar_ack("{'var1':'name1[unit1]'}")

    def test_independent_name_and_unit_sources(self):
        # signals name + custom unit
        name, unit = resolve_display(
            7, "Box_Batt", "V", "Battery_Voltage", "V", "My_Pack", "Vdc", "signals", "custom"
        )
        self.assertEqual((name, unit), ("Battery_Voltage", "Vdc"))

        # custom name + firmware unit
        name, unit = resolve_display(
            7, "Box_Batt", "V", "Battery_Voltage", "V", "My_Pack", "Vdc", "custom", "firmware"
        )
        self.assertEqual((name, unit), ("My_Pack", "V"))

        # firmware name + signals unit
        name, unit = resolve_display(
            7, "Box_Batt", "mV", "Battery_Voltage", "V", "My_Pack", "Vdc", "firmware", "signals"
        )
        self.assertEqual((name, unit), ("Box_Batt", "V"))

    def test_export_writes_readable_json(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out = Path(tmpdir) / "device_signals.json"
            now = datetime(2026, 12, 24, 6, 51, tzinfo=timezone.utc)
            rows = [
                ("YELLOW", "-", "DATABOX30", 7, "Box_Batt", "V", "Battery_Voltage", "V",
                 "My_Pack", "Vdc", "signals", "custom", False, now),
            ]
            export_device_signals_json(rows, str(out))
            data = json.loads(out.read_text(encoding="utf-8"))
            entry = data["YELLOW/DATABOX30"]["var7"]
            self.assertEqual(entry["name"], "Battery_Voltage")
            self.assertEqual(entry["unit"], "Vdc")
            self.assertEqual(entry["name_source"], "signals")
            self.assertEqual(entry["unit_source"], "custom")
            self.assertFalse(entry["active"])


if __name__ == "__main__":
    unittest.main()