"""The env file, the daily-note pattern, and the example rules file routing sample activities."""
import datetime as dt
import importlib
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import activities  # noqa: E402
import common  # noqa: E402

spec = importlib.util.spec_from_file_location("daily_metrics_sync", HERE.parent / "daily-metrics-sync.py")
dms = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dms)


class Env(unittest.TestCase):
    def test_values_are_literal_and_the_environment_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "env"
            f.write_text('# comment\nGIO_T_A="/path/with space/It\'s here"\nGIO_T_B=$(touch nope) %Y\nGIO_T_C=file\n', encoding="utf-8")
            os.environ["GIO_T_C"] = "environment"
            try:
                common.load_env(f)
                self.assertEqual(os.environ["GIO_T_A"], "/path/with space/It's here")
                self.assertEqual(os.environ["GIO_T_B"], "$(touch nope) %Y")
                self.assertEqual(os.environ["GIO_T_C"], "environment")
            finally:
                for k in ("GIO_T_A", "GIO_T_B", "GIO_T_C"):
                    os.environ.pop(k, None)

    def test_daily_note_pattern(self):
        old = common.VAULT, common.DAILY_NOTE_PATTERN
        try:
            common.VAULT, common.DAILY_NOTE_PATTERN = Path("/vault"), "Daily/%Y/%B/%Y-%m-%d.md"
            self.assertEqual(common.daily_note_path(dt.date(2026, 3, 9)), Path("/vault/Daily/2026/March/2026-03-09.md"))
            common.DAILY_NOTE_PATTERN = "%Y-%m-%d.md"
            self.assertEqual(common.daily_note_path(dt.date(2026, 3, 9)), Path("/vault/2026-03-09.md"))
        finally:
            common.VAULT, common.DAILY_NOTE_PATTERN = old


class ExampleRules(unittest.TestCase):
    def setUp(self):
        self.old = activities.RULES_FILE
        activities.RULES_FILE = HERE.parent / "examples" / "Activities.md"
        self.rules = activities.load_config()["garmin_rules"]

    def tearDown(self):
        activities.RULES_FILE = self.old

    def act(self, type_, name="", start=dt.datetime(2026, 11, 10, 12, 0), minutes=30, description="", profile=""):
        return {"type": type_, "name": name, "description": description, "profile": profile, "start": start, "minutes": minutes}

    def test_first_matching_rule(self):
        r = lambda **kw: dms.route(self.act(**kw), self.rules)  # noqa: E731
        self.assertEqual(r(type_="Run", name="Morning Run"), ("exercise/run", "Morning Run"))
        self.assertEqual(r(type_="Walk", start=dt.datetime(2026, 11, 10, 8, 5)), ("commute", "Walk to work"))  # a Tuesday
        self.assertEqual(r(type_="Walk", start=dt.datetime(2026, 11, 14, 8, 5))[0], "exercise/walk")           # a Saturday
        self.assertEqual(r(type_="Walk", minutes=10)[0], "other")
        self.assertEqual(r(type_="Sleep", name="Nap")[0], "sleep/nap")
        self.assertEqual(r(type_="Other", name="Team stand-up")[0], "meeting")

    def test_hashtags_refine_the_tag(self):
        r = lambda **kw: dms.route(self.act(**kw), self.rules)  # noqa: E731
        self.assertEqual(r(type_="Other", profile="Study", name="Evening #reading"), ("study/reading", "Evening"))
        self.assertEqual(r(type_="Run", name="Track", description="#social/club")[0], "social/club")
        self.assertEqual(r(type_="Other", name="Laundry #chores")[0], "chores")

    def test_titles(self):
        cfg = activities.load_config()
        self.assertEqual(activities.title_for("exercise/run", cfg), "Exercise — Run")
        self.assertEqual(activities.title_for("exercise/weighttraining", cfg), "Exercise — Weights")


if __name__ == "__main__":
    unittest.main()
