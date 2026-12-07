"""garmin-activities-poll end to end against a fake MCP server and a throwaway vault: the archive, the
follow-up sync into the activity notes, a deletion in Garmin Connect, and the back-off after a refusal."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN = {"activityId": 555001, "activityName": "Morning Run", "description": "easy", "startTimeLocal": "2026-11-10 07:30:00",
       "activityType": {"typeKey": "running"}, "elapsedDuration": 1800.0, "ownerFullName": "not kept"}
WALK = {"activityId": 555002, "activityName": "Lunch Walk", "startTimeLocal": "2026-11-10 12:10:00",
        "activityType": {"typeKey": "walking"}, "elapsedDuration": 1500.0}


class Poll(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.dir = Path(self.tmp.name)
        (d / "vault").mkdir()
        (d / "vault" / "Activities.md").write_text((ROOT / "examples" / "Activities.md").read_text(encoding="utf-8"), encoding="utf-8")
        (d / "vault" / "2026-11-10.md").write_text("---\ntags: [daily]\n---\nnote\n", encoding="utf-8")
        (d / "env").write_text(f"VAULT={d / 'vault'}\nGARMIN_POLL_DIR={d / 'poll'}\nBRIDGE_DATA_DIR={d / 'bridge'}\n"
                               f"GARMIN_MCP={ROOT / 'tests' / 'fake_mcp.py'}\nAW_URL=\n", encoding="utf-8")
        self.reply = d / "reply.json"
        self.env = {"PATH": os.environ["PATH"], "HOME": str(d), "GIO_ENV": str(d / "env"), "FAKE_MCP_REPLY": str(self.reply),
                    "PYTHONDONTWRITEBYTECODE": "1"}

    def tearDown(self):
        self.tmp.cleanup()

    def poll(self, acts, *args, **env):
        self.reply.write_text(json.dumps(acts), encoding="utf-8")
        return subprocess.run([sys.executable, str(ROOT / "garmin-activities-poll.py"), "--end", "2026-11-10", "--force", *args],
                              env={**self.env, **env}, capture_output=True, text=True)

    def notes(self):
        return {p.stem: p.read_text(encoding="utf-8") for p in (self.dir / "vault" / "Activities").glob("*.md")}

    def test_new_changed_and_deleted_activities_reach_the_notes(self):
        r = self.poll([RUN, WALK])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        arch = sorted(p.name for p in (self.dir / "poll" / "activities").iterdir())
        self.assertEqual(arch, ["2026-11-10_555001.json", "2026-11-10_555002.json"])
        self.assertNotIn("ownerFullName", (self.dir / "poll" / "activities" / arch[0]).read_text())
        n = self.notes()
        self.assertEqual(set(n), {"Exercise — Run", "Exercise — Walk"})
        self.assertIn("start: '2026-11-10 07:30:00', end: '2026-11-10 08:00:00', name: Morning Run", n["Exercise — Run"])
        r = self.poll([RUN, WALK])  # nothing new: no sync follows
        self.assertIn("0 changed", r.stdout)
        self.assertNotIn("daily-metrics-sync", r.stdout)
        r = self.poll([{**RUN, "activityName": "Track #social/club"}])  # renamed with a hashtag; the walk deleted in Garmin Connect
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        n = self.notes()
        self.assertIn("2026-11-10 07:30:00", n["Social — Club"])
        self.assertNotIn("2026-11-10 07:30:00", n["Exercise — Run"])   # moved, not duplicated
        self.assertNotIn("2026-11-10 12:10:00", n["Exercise — Walk"])  # dropped
        self.assertEqual([p.name for p in (self.dir / "poll" / "activities").iterdir()], ["2026-11-10_555001.json"])

    def test_dry_run_writes_nothing(self):
        r = self.poll([RUN], "--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(list((self.dir / "poll" / "activities").iterdir()), [])
        self.assertFalse((self.dir / "vault" / "Activities").exists())

    def test_a_refusal_backs_off(self):
        r = self.poll([], FAKE_MCP_ERROR="HTTP 429 Too Many Requests")
        self.assertEqual(r.returncode, 1)
        state = json.loads((self.dir / "poll" / "state.json").read_text())
        self.assertIn("429", state["blocked_reason"])
        args = [sys.executable, str(ROOT / "garmin-activities-poll.py"), "--end", "2026-11-10"]
        (self.dir / "vault" / "active-host.md").write_text(Path("/etc/machine-id").read_text().strip() + " test\n")
        r = subprocess.run(args, env=self.env, capture_output=True, text=True)  # without --force the back-off holds
        self.assertEqual(r.returncode, 0)
        self.assertIn("backing off until", r.stdout)


if __name__ == "__main__":
    unittest.main()
