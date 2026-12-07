"""Pauses made on the watch: daily-metrics-sync splits the activity at them (the FIT's timer events) and keeps
them in the watch note's `pauses`."""
import datetime as dt
import importlib.util
import struct
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
spec = importlib.util.spec_from_file_location("daily_metrics_sync", HERE.parent / "daily-metrics-sync.py")
dms = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dms)
import activities  # noqa: E402

SUN = dt.date(2026, 11, 15)
T = lambda h, m=0, s=0: dt.datetime.combine(SUN, dt.time(h, m, s))  # noqa: E731
START, STOP = 0, 4  # timer event types (stop_all is what a pause writes)
HAND, AUTO = 0, 1  # timer triggers


def fit(events):
    """A FIT holding only timer events [(seconds after the first, event type, trigger)]."""
    body = bytes([0x40, 0, 0]) + struct.pack("<HB", 21, 4) + bytes([253, 4, 0x86, 0, 1, 0, 1, 1, 0, 3, 4, 0x86])
    body += b"".join(b"\0" + struct.pack("<IBBI", 1_100_000_000 + t, 0, kind, trig) for t, kind, trig in events)
    return bytes([12, 0x10]) + struct.pack("<HI", 2100, len(body)) + b".FIT" + body + b"\0\0"


class FitRuns(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = dms.BRIDGE_DIR
        dms.BRIDGE_DIR = Path(self.tmp.name)
        (dms.BRIDGE_DIR / "fits").mkdir()

    def tearDown(self):
        dms.BRIDGE_DIR = self.old
        self.tmp.cleanup()

    def runs(self, events):
        (dms.BRIDGE_DIR / "fits" / "1.fit").write_bytes(fit(events))
        return dms.fit_runs(1, T(9))

    def test_a_pause_by_hand_splits(self):
        self.assertEqual(self.runs([(0, START, HAND), (600, STOP, HAND), (900, START, HAND), (1500, STOP, HAND)]),
                         [(T(9), T(9, 10)), (T(9, 15), T(9, 25))])

    def test_fumbles_and_auto_pause_do_not(self):
        self.assertEqual(self.runs([(0, START, HAND), (100, STOP, AUTO), (200, START, AUTO), (600, STOP, HAND), (609, START, HAND),
                                    (1500, STOP, HAND), (1511, START, HAND), (1512, STOP, HAND)]), [])

    def test_a_resume_just_before_saving_is_dropped(self):
        self.assertEqual(self.runs([(0, START, HAND), (600, STOP, HAND), (900, START, HAND), (905, STOP, HAND)]),
                         [(T(9), T(9, 10))])

    def test_never_paused_or_no_file(self):
        self.assertEqual(self.runs([(0, START, HAND), (600, STOP, HAND)]), [])
        self.assertEqual(dms.fit_runs(2, T(9)), [])


class Mirror(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = activities.ACT_DIR, activities.RULES_FILE
        activities.ACT_DIR = Path(self.tmp.name) / "Activities"
        activities.RULES_FILE = Path(self.tmp.name) / "Activities.md"
        activities.RULES_FILE.write_text("---\ngarmin_rules:\n  - {name: Study, tag: study}\n---\n", encoding="utf-8")

    def tearDown(self):
        activities.ACT_DIR, activities.RULES_FILE = self.old
        self.tmp.cleanup()

    def study(self, runs):
        return {"start": T(9), "end": T(9, 25), "minutes": 25, "type": "Other", "name": "Library Study",
                "description": "", "profile": "", "garmin_id": 1, "runs": runs}

    def note(self):
        [n] = activities.read_notes()
        return n["name"], n["act"], n["log"], n["pauses"]

    def test_runs_become_entries_and_the_gap_a_pause(self):
        dms.mirror_garmin([self.study([(T(9), T(9, 10)), (T(9, 15), T(9, 25))])], dry=False)
        self.assertEqual(self.note(), ("Study", "study", [(T(9), T(9, 10)), (T(9, 15), T(9, 25))], [(T(9, 10), T(9, 15))]))

    def test_a_pause_garmin_no_longer_has_goes(self):
        dms.mirror_garmin([self.study([(T(9), T(9, 10)), (T(9, 15), T(9, 25))])], dry=False)
        dms.mirror_garmin([self.study([])], dry=False, prune=(SUN, SUN))
        self.assertEqual(self.note(), ("Study", "study", [(T(9), T(9, 25))], []))


if __name__ == "__main__":
    unittest.main()
