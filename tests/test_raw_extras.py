"""Blood-pressure slots (common.bp_keys) and what daily-metrics-sync takes from the bridge's raw archive."""
import datetime as dt
import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from common import bp_keys  # noqa: E402

READINGS = {"measurementSummaries": [{"measurements": [
    {"systolic": 120, "diastolic": 80, "pulse": 60, "measurementTimestampLocal": "2026-11-05T06:41:00.0"},
    {"systolic": 124, "diastolic": 82, "pulse": 62, "measurementTimestampLocal": "2026-11-05T06:43:00.0"},
    {"systolic": 126, "diastolic": 84, "pulse": 70, "measurementTimestampLocal": "2026-11-05T21:02:00.0"}]}]}


class BloodPressure(unittest.TestCase):
    def test_slots_are_averaged(self):
        self.assertEqual(bp_keys(READINGS), {"2026-11-05": {"bp_sys_am": 122, "bp_dia_am": 81, "bp_pulse_am": 61,
                                                            "bp_sys_pm": 126, "bp_dia_pm": 84, "bp_pulse_pm": 70}})

    def test_empty(self):
        self.assertEqual(bp_keys({"measurementSummaries": [], "categoryStats": None}), {})


class RawExtras(unittest.TestCase):
    def test_water_scale_bp_from_the_bridge_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "raw").mkdir()
            day = {"date": "2026-11-05", "data": {
                "blood_pressure": READINGS, "hydration": {"valueInML": 1250.0, "goalInML": 2500.0},
                "body_composition": {"dateWeightList": [{"calendarDate": "2026-11-05", "weight": 70000.0, "muscleMass": 30500.0,
                                                         "boneMass": 3100.0, "bodyWater": 55.5}]}}}
            (Path(tmp) / "raw" / "2026-11-05.json").write_text(json.dumps(day))
            spec = importlib.util.spec_from_file_location("dms", HERE.parent / "daily-metrics-sync.py")
            dms = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(dms)
            dms.BRIDGE_DIR = Path(tmp)
            out = dms.raw_extras(dt.date(2026, 11, 5))
        self.assertEqual(out["water_l"], 1.25)
        self.assertEqual((out["muscle_mass"], out["bone_mass"], out["body_water"]), (30.5, 3.1, 55.5))
        self.assertEqual(out["bp_sys_pm"], 126)


if __name__ == "__main__":
    unittest.main()
