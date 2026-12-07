#!/usr/bin/env python3
"""Watch activities straight from Garmin Connect into the vault, every 5 minutes.

Talks to Garmin through a garmin-connect MCP server (the launcher named by GARMIN_MCP,
default `~/.garmin-mcp/run.sh`, so it shares that server's pinned version and token
cache) as a plain stdio MCP client, read-only: one `get_activities_by_date` call for
the last --days days (one Garmin request). Each summary is archived as
`$GARMIN_POLL_DIR/activities/<start date>_<activity id>.json`; when anything is new,
renamed, re-described, re-typed, re-timed or deleted in that window, `daily-metrics-sync.py
--activities-only --no-aw --prune-watch` follows for those days: it routes the activities by
`garmin_rules` into the activity notes and drops the watch entries Garmin no longer lists
there (deleted, or moved to another time). Nothing is uploaded anywhere, so
the official Garmin→Intervals import and the bridge's upload mode can stay off.

Gated on `host.sh is-active`. A 401/403/429 or a login failure from Garmin backs
off for an hour (the MCP server already retries a 429 three times within seconds;
nothing loops on top of that).

    garmin-activities-poll.py                 # the timer's run (garmin-activities-poll.timer)
    garmin-activities-poll.py --days 14       # a longer look-back, once (default POLL_LOOKBACK_DAYS, 2)
    garmin-activities-poll.py --days 7 --end 2026-09-30   # backfill an older week
    garmin-activities-poll.py --dry-run       # show what Garmin returned; write nothing
"""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import os
import queue
import re
import shlex
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import path_setting, require_vault, setting  # noqa: E402

POLL_DIR = path_setting("GARMIN_POLL_DIR", "~/.local/share/garmin-connect-poll")
MCP = path_setting("GARMIN_MCP", "~/.garmin-mcp/run.sh")
LOOKBACK_DAYS = max(1, int(setting("POLL_LOOKBACK_DAYS", "2")))
BACKOFF = dt.timedelta(hours=1)
# Optional hooks: a command run when a new activity with a matching name shows up (unset = nothing happens)
WIND_DOWN_CMD = shlex.split(setting("WIND_DOWN_CMD"))
NAP_CMD = shlex.split(setting("NAP_CMD"))
WIND_DOWN = re.compile(r"wind.?down|lights.?out", re.I)  # the watch profile that means "going to bed"
NAP = re.compile(r"\bnap\b\D*(\d+)?", re.I)  # a custom "Nap" / "Nap 20" profile (Other) = napping now, for that many minutes
NAP_LEN = re.compile(r"(\d+(?:\.\d+)?)\s*(h|hr|hours?)?\b", re.I)  # the description, typed while lying down: "45", "90 min", "1.5 h"
KEEP = ("activityId", "activityName", "description", "startTimeLocal", "startTimeGMT", "activityType",
        "duration", "elapsedDuration", "movingDuration", "distance", "calories", "averageHR", "maxHR",
        "steps", "locationName", "deviceId", "manualActivity", "hasPolyline")


def log(*a):
    print(dt.datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def mcp_call(tool: str, args: dict, timeout: float = 120) -> object:
    """Start the MCP server, initialize, call one tool, return its JSON result. Raises
    RuntimeError with the server's message when the tool reports an error."""
    proc = subprocess.Popen([str(MCP)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
    lines: queue.Queue = queue.Queue()
    threading.Thread(target=lambda: [lines.put(ln) for ln in proc.stdout] + [lines.put(None)], daemon=True).start()
    deadline = dt.datetime.now() + dt.timedelta(seconds=timeout)

    def send(msg: dict):
        proc.stdin.write(json.dumps({"jsonrpc": "2.0", **msg}) + "\n")
        proc.stdin.flush()

    def reply(want: int) -> dict:
        while True:
            left = (deadline - dt.datetime.now()).total_seconds()
            try:
                ln = lines.get(timeout=max(left, 0.1))
            except queue.Empty:
                raise TimeoutError(f"garmin MCP: no reply within {timeout:.0f} s") from None
            if ln is None:
                raise RuntimeError(f"garmin MCP exited (code {proc.poll()})")
            try:
                msg = json.loads(ln)
            except ValueError:
                continue  # not protocol output
            if msg.get("id") == want:
                if "error" in msg:
                    raise RuntimeError(f"garmin MCP: {msg['error'].get('message')}")
                return msg["result"]

    try:
        send({"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26", "capabilities": {},
                                                          "clientInfo": {"name": "garmin-activities-poll", "version": "1"}}})
        reply(1)
        send({"method": "notifications/initialized"})
        send({"id": 2, "method": "tools/call", "params": {"name": tool, "arguments": args}})
        res = reply(2)
    finally:
        try:
            proc.stdin.close()
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            proc.kill()
    text = "".join(c.get("text", "") for c in res.get("content") or [] if c.get("type") == "text")
    if res.get("isError"):
        raise RuntimeError(text.strip() or "tool error")
    return json.loads(text) if text.strip() else None


def fingerprint(a: dict) -> list:
    return [a.get("activityName"), a.get("description"), (a.get("activityType") or {}).get("typeKey"),
            a.get("startTimeLocal"), round(a.get("elapsedDuration") or a.get("duration") or 0)]


def lights_out(gid: str, x: dict) -> None:
    """A saved Wind-Down activity = going to bed: `WIND_DOWN_CMD --since <when it was saved> --id <activity id>`
    (I dim a lamp with it; the command decides what an old save is worth)."""
    if not WIND_DOWN_CMD:
        return
    end = dt.datetime.fromisoformat(x["startTimeLocal"]) + dt.timedelta(seconds=x.get("elapsedDuration") or x.get("duration") or 0)
    r = subprocess.run([*WIND_DOWN_CMD, "--since", end.isoformat(timespec="minutes"), "--id", gid], capture_output=True, text=True)
    log(f"  wind-down hook: {(r.stderr or r.stdout).strip()[-300:] or 'done'}")


def nap_minutes(x: dict) -> int | None:
    """The nap's length: a number in the description wins ("45", "1.5 h"), then "Nap 20" in the name, else None."""
    d = NAP_LEN.search(x.get("description") or "")
    if d:
        return round(float(d[1]) * (60 if d[2] else 1))
    m = NAP.search(x.get("activityName") or "")
    return int(m[1]) if m and m[1] else None


def nap(gid: str, x: dict) -> None:
    """A saved "Nap" activity (custom Other profile; minutes from the description or "Nap 20"): the nap starts when it
    was saved, so `NAP_CMD [minutes] --since <when it was saved> --id <id>` can set a wake-up that long after.
    A description typed after the save comes in as a change: `gid:minutes` is a new id, so that nap replaces the first."""
    if not NAP_CMD:
        return
    end = dt.datetime.fromisoformat(x["startTimeLocal"]) + dt.timedelta(seconds=x.get("elapsedDuration") or x.get("duration") or 0)
    n = nap_minutes(x)
    r = subprocess.run([*NAP_CMD, *([str(n)] if n else []), "--since", end.isoformat(timespec="minutes"),
                        "--id", f"{gid}:{n}" if n else gid], capture_output=True, text=True)
    log(f"  nap hook: {(r.stderr or r.stdout).strip()[-300:] or 'done'}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--days", type=int, default=LOOKBACK_DAYS, help=f"look-back in days, --end included (default {LOOKBACK_DAYS})")
    ap.add_argument("--end", help="last day YYYY-MM-DD (default today)")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="run even if not the elected host, ignore a back-off (passed on to the sync)")
    a = ap.parse_args()
    require_vault()
    if not a.force and subprocess.run([str(HERE / "host.sh"), "is-active"]).returncode != 0:
        log("not the active host (see host.sh status); nothing done")
        return 0
    arch = POLL_DIR / "activities"
    arch.mkdir(parents=True, exist_ok=True)
    lock = open(POLL_DIR / ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log("another poll is running")
        return 0
    state_f = POLL_DIR / "state.json"
    try:
        state = json.loads(state_f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    now = dt.datetime.now().replace(microsecond=0)
    blocked = state.get("blocked_until")
    if blocked and not a.force and dt.datetime.fromisoformat(blocked) > now:
        log(f"backing off until {blocked} ({state.get('blocked_reason', '')})")
        return 0

    today = dt.date.fromisoformat(a.end) if a.end else dt.date.today()
    oldest = today - dt.timedelta(days=max(a.days, 1) - 1)
    try:
        acts = mcp_call("get_activities_by_date", {"startDate": oldest.isoformat(),
                                                   "endDate": (today + dt.timedelta(days=1)).isoformat()})
    except Exception as e:
        msg = str(e)
        log(f"Garmin: {msg[:300]}")
        if any(k in msg.lower() for k in ("401", "403", "429", "authenticat", "login", "csrf", "oauth", "max retries")) and not a.dry_run:
            state.update(blocked_until=(now + BACKOFF).isoformat(), blocked_reason=msg[:200])
            state_f.write_text(json.dumps(state, indent=1), encoding="utf-8")
            log(f"backing off for {BACKOFF}")
        return 1
    if not isinstance(acts, list):
        log(f"Garmin: unexpected reply {str(acts)[:200]}")
        return 1
    state.pop("blocked_until", None)
    state.pop("blocked_reason", None)

    got = {}
    for x in acts:
        if isinstance(x, dict) and x.get("activityId") and x.get("startTimeLocal"):
            got[str(x["activityId"])] = {k: x[k] for k in KEEP if k in x}
    for i, x in sorted(got.items(), key=lambda kv: kv[1]["startTimeLocal"]):
        mins = (x.get("elapsedDuration") or x.get("duration") or 0) / 60
        log(f"  {x['startTimeLocal'][:16]}  {mins:5.1f} min  {(x.get('activityType') or {}).get('typeKey', '?'):16} {x.get('activityName')!r}  [{i}]")
    if a.dry_run:
        log(f"Garmin: {len(got)} activities since {oldest} (dry run, nothing written)")
        return 0

    # the archive for the polled window: write new/changed, drop what Garmin no longer lists
    window = {oldest + dt.timedelta(days=k) for k in range((today - oldest).days + 2)}
    have = {}
    for f in arch.glob("*_*.json"):
        day, _, gid = f.stem.partition("_")
        have.setdefault(gid, []).append((day, f))
    changed = []
    for gid, x in got.items():
        f = arch / f"{x['startTimeLocal'][:10]}_{gid}.json"
        old = None
        for _, g in have.get(gid, []):
            if g != f:
                g.unlink(missing_ok=True)  # re-timed onto another day
            else:
                try:
                    old = json.loads(g.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
        if old is None or fingerprint(old) != fingerprint(x):
            changed.append(f"{'new' if old is None else 'changed'} {x.get('activityName')!r}")
        if old is None and WIND_DOWN.search(x.get("activityName") or ""):
            lights_out(gid, x)
        elif (x.get("activityType") or {}).get("typeKey") == "other" and NAP.search(x.get("activityName") or "") \
                and (old is None or nap_minutes(old) != nap_minutes(x)):
            nap(gid, x)  # Other only: Garmin's own detected naps are sleep, never a request
        if old != x:
            f.write_text(json.dumps(x, indent=1, ensure_ascii=False), encoding="utf-8")
    for gid, files in have.items():
        for day, f in files:
            if gid not in got and dt.date.fromisoformat(day) in window:
                f.unlink(missing_ok=True)
                changed.append(f"gone {gid} (deleted in Garmin Connect)")
    state["last_ok"] = now.isoformat()
    state_f.write_text(json.dumps(state, indent=1), encoding="utf-8")
    log(f"Garmin: {len(got)} activities since {oldest}, {len(changed)} changed" + (": " + "; ".join(changed) if changed else ""))
    if not changed:
        return 0
    cmd = [str(HERE / "daily-metrics-sync.py"), "--activities-only", "--no-aw", "--prune-watch"]
    for k in range((today - oldest).days + 1):
        cmd += ["--date", (oldest + dt.timedelta(days=k)).isoformat()]
    if a.force:
        cmd.append("--force")
    log("→ " + " ".join(Path(c).name if i == 0 else c for i, c in enumerate(cmd)))
    return subprocess.run(cmd).returncode


if __name__ == "__main__":
    sys.exit(main())
