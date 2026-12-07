"""The shell side: the host election, the env-file reader, and the bridge sync's retry on lock contention."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class Shell(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.vault = self.dir / "My Vault"
        self.vault.mkdir()
        self.envf = self.dir / "env"
        self.count = self.dir / "calls"
        self.bridge = self.dir / "fake-bridge"
        self.envf.write_text(f'VAULT="{self.vault}"\nACTIVE_HOST_FILE=meta/active-host.md\nBRIDGE_BIN={self.bridge}\n', encoding="utf-8")
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.dir), "GIO_ENV": str(self.envf),
                    "GARMIN_NET_WAIT": "0", "BRIDGE_RETRY_WAIT": "0", "BRIDGE_RETRY_MAX": "3"}

    def tearDown(self):
        self.tmp.cleanup()

    def run_(self, script, *args, **env):
        return subprocess.run([str(ROOT / script), *args], env={**self.env, **env}, capture_output=True, text=True)

    def fake_bridge(self, body):
        self.bridge.write_text(f'#!/usr/bin/env bash\necho x >> "{self.count}"\nn=$(wc -l < "{self.count}")\n{body}\n', encoding="utf-8")
        self.bridge.chmod(0o755)

    def calls(self):
        return len(self.count.read_text().splitlines()) if self.count.exists() else 0


class Election(Shell):
    def test_takeover_release_and_the_gate(self):
        self.assertNotEqual(self.run_("host.sh", "is-active").returncode, 0)
        self.assertIn("no active host", self.run_("host.sh", "status").stdout)
        self.assertEqual(self.run_("host.sh", "takeover", "desk").returncode, 0)
        first = (self.vault / "meta" / "active-host.md").read_text().splitlines()[0]
        self.assertEqual(first, Path("/etc/machine-id").read_text().strip() + " desk")
        self.assertEqual(self.run_("host.sh", "is-active").returncode, 0)
        self.assertIn("IS the active host", self.run_("host.sh", "status").stdout)
        (self.vault / "meta" / "active-host.md").write_text("0123456789abcdef other\n")  # another machine took over
        self.assertNotEqual(self.run_("host.sh", "is-active").returncode, 0)
        self.assertEqual(self.run_("host.sh", "is-active", HOST_FORCE="1").returncode, 0)
        self.run_("host.sh", "release")
        self.assertIn("no active host", self.run_("host.sh", "status").stdout)

    def test_no_vault_is_an_error(self):
        self.envf.write_text("VAULT=\n")
        r = self.run_("host.sh", "status")
        self.assertEqual(r.returncode, 2)
        self.assertIn("VAULT", r.stderr)


class BridgeSync(Shell):
    def test_idle_host_never_starts_the_bridge(self):
        self.fake_bridge("exit 0")
        r = self.run_("garmin-bridge-sync.sh")
        self.assertEqual((r.returncode, self.calls()), (0, 0))
        self.assertIn("not the active host", r.stdout)

    def test_clean_run_is_one_call(self):
        self.fake_bridge('echo "synced: $*"')
        r = self.run_("garmin-bridge-sync.sh", "--days", "3", HOST_FORCE="1")
        self.assertEqual((r.returncode, self.calls()), (0, 1))
        self.assertIn("synced: sync --apply --days 3", r.stdout)

    def test_lock_contention_is_retried_until_it_clears(self):
        self.fake_bridge('[ "$n" -lt 2 ] && echo "Another bridge instance is running (activities); skipping" || echo done')
        r = self.run_("garmin-bridge-sync.sh", HOST_FORCE="1")
        self.assertEqual((r.returncode, self.calls()), (0, 2))

    def test_contention_that_never_clears_fails_after_the_last_attempt(self):
        self.fake_bridge('echo "Another bridge instance is running (wellness); skipping"')
        r = self.run_("garmin-bridge-sync.sh", HOST_FORCE="1")
        self.assertEqual((r.returncode, self.calls()), (1, 3))
        self.assertIn("still busy after 3 attempts", r.stderr)

    def test_a_failure_keeps_its_exit_status_and_is_not_retried(self):
        self.fake_bridge('echo "Another bridge instance is running"; exit 7')
        r = self.run_("garmin-bridge-sync.sh", HOST_FORCE="1")
        self.assertEqual((r.returncode, self.calls()), (7, 1))

    def test_a_garmin_block_next_to_contention_is_not_retried(self):
        self.fake_bridge('echo "Another bridge instance is running"; echo "GarminBlocked: backing off"')
        r = self.run_("garmin-bridge-sync.sh", HOST_FORCE="1")
        self.assertEqual((r.returncode, self.calls()), (1, 1))


if __name__ == "__main__":
    unittest.main()
