#!/usr/bin/env python3
"""Daily metrics → Obsidian daily-note frontmatter, and watch activities → activity notes.

Sources
  • Intervals.icu wellness API (fed by garmin-intervals-bridge from Garmin Connect,
    incl. Connect+ nutrition): sleep, HRV, RHR, SpO2, readiness, steps, stress, body
    battery, kcal in/out, macros, weight, VO2max, CTL/ATL.
  • The watch's recorded activities, routed by `garmin_rules` in the rules file and
    mirrored as closed clock entries into watch-owned activity notes (`source: garmin`):
    from the archive that garmin-activities-poll.py keeps of Garmin Connect's own
    summaries (every 5 min, through the garmin-connect MCP server), plus any Intervals.icu
    activity that is not already there (the bridge's archive supplies the Garmin name of
    an uploaded FIT).
  • The bridge's raw Garmin archive (raw/<date>.json), for what Intervals lacks:
    bp_sys/dia/pulse_am and _pm (two readings a day, a finished day only), today's
    water_l, and the scale's muscle_mass, bone_mass (kg) and body_water (%).
  • The vault: `words` of the daily note, and `poms` (a count) when POMODORO_LOG names
    the Pomodoro Timer plugin's log file.
  • Optional ActivityWatch (aw-server): category hours → `aw:`.

Writes only keys whose value changed. Dry-run with --dry-run.

    daily-metrics-sync.py                 # the last LOOKBACK_DAYS days (default 7)
    daily-metrics-sync.py --date 2026-10-09 [--date ...]
    daily-metrics-sync.py --since 2026-08-31   # backfill
    daily-metrics-sync.py --activities-file fixture.json   # Intervals activity JSON instead of the API

Config: ~/.config/garmin-intervals-obsidian/env (see .env.example).
Deps: PyYAML. No venv needed.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from common import (VAULT, bp_keys, daily_note_path, path_setting, read_frontmatter, require_vault, setting,  # noqa: E402
                    upsert_frontmatter, vault_path, write_frontmatter)
import activities  # noqa: E402

API = "https://intervals.icu/api/v1"
KEY = setting("INTERVALS_API_KEY")
ATHLETE = setting("INTERVALS_ATHLETE_ID", "0")  # 0 = the athlete the key belongs to
AW_URL = setting("AW_URL", "http://localhost:5600")
LOOKBACK_DAYS = max(1, int(setting("LOOKBACK_DAYS", "7")))
CREATE_MISSING = setting("CREATE_MISSING_NOTES", "0") == "1"
LOCK = Path(tempfile.gettempdir()) / f"daily-metrics-sync-{os.getuid()}-{hashlib.sha1(str(VAULT).encode()).hexdigest()[:8]}.lock"  # one sync per vault
POMO_LOG = vault_path("POMODORO_LOG", "") if setting("POMODORO_LOG") else None
BRIDGE_DIR = path_setting("BRIDGE_DATA_DIR", "~/.local/share/garmin-intervals-bridge")
POLL_DIR = path_setting("GARMIN_POLL_DIR", "~/.local/share/garmin-connect-poll")
HOST_GATE = HERE / "host.sh"


def log(*a):
    print(dt.datetime.now().strftime("%H:%M:%S"), *a, flush=True)


def _plugin(name: str):
    """An optional module from PLUGIN_DIR (none ships here); None when the folder isn't set or has no such module.
      act_ledger.build(day, notes, now, garmin_meta, old=frontmatter) -> (frontmatter updates, keys to delete)
      act_ledger.mirror_schedule(days, dry=bool) -> [names of the notes it changed]
      render_daily.render(day) -> the text of a new daily note (your template, filled in)"""
    if not setting("PLUGIN_DIR"):
        return None
    folder = str(path_setting("PLUGIN_DIR", ""))
    if folder not in sys.path:
        sys.path.append(folder)
    try:
        return importlib.import_module(name)
    except ImportError as e:
        if getattr(e, "name", None) != name:
            log(f"plug-in {name} not loaded: {e}")
        return None


act_ledger, render_daily = _plugin("act_ledger"), _plugin("render_daily")


# ------------------------------------------------------------------ Intervals
def intervals_get(path: str):
    if not KEY:
        return None
    req = urllib.request.Request(API + path)
    req.add_header("Authorization", "Basic " + base64.b64encode(f"API_KEY:{KEY}".encode()).decode())
    # Cloudflare in front of intervals.icu answers 403 (error 1010) to Python's default User-Agent
    req.add_header("User-Agent", "daily-metrics-sync/1.0 (urllib)")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        log(f"intervals {path}: HTTP {e.code}")
    except Exception as e:  # network down etc.
        log(f"intervals {path}: {e}")
    return None


def round1(v, nd=1):
    return None if v is None else round(float(v), nd)


def wellness_to_keys(w: dict) -> dict:
    """Map an Intervals Wellness object (+ bridge's Garmin* custom fields) to flat keys."""
    g = lambda *ks: next((w[k] for k in ks if w.get(k) is not None), None)  # noqa: E731
    out = {
        "sleep": round1(g("sleepSecs") / 3600) if g("sleepSecs") else None,
        "sleep_score": g("sleepScore"),
        "sleeping_hr": g("avgSleepingHR"),
        "rhr": g("restingHR"),
        "hrv": round1(g("hrv")),
        "hrv_sdnn": round1(g("hrvSDNN")),
        "spo2": round1(g("spO2")),
        "respiration": round1(g("respiration")),
        "readiness": g("readiness"),
        "steps": g("steps"),
        "calories": g("kcalConsumed"),
        "carbs": round1(g("carbohydrates"), 0),
        "protein": round1(g("protein"), 0),
        "fat": round1(g("fatTotal"), 0),
        "water_l": round1(g("hydrationVolume"), 2),
        "weight": round1(g("weight")),
        "body_fat": round1(g("bodyFat")),
        "vo2max": round1(g("vo2max")),
        "ctl": round1(g("ctl")),
        "atl": round1(g("atl")),
        # bridge custom fields (names per docs/FIELD_MAPPING.md); tolerate absence
        "sleep_deep": g("GarminSleepDeepMinutes"),
        "sleep_light": g("GarminSleepLightMinutes"),
        "sleep_rem": g("GarminSleepREMMinutes"),
        "sleep_awake": g("GarminSleepAwakeMinutes"),
        "nap": round1(g("GarminNapMinutes") / 60) if g("GarminNapMinutes") else None,
        "hrv_7d": round1(g("GarminHRV7DayAvg")),
        "body_battery_max": g("GarminBodyBatteryMax", "BodyBatteryMax"),
        "body_battery_min": g("GarminBodyBatteryMin", "BodyBatteryMin"),
        "stress_avg": g("GarminStressAvg"),
        "kcal_burned": g("GarminTotalCalories"),
        "kcal_balance": g("GarminKcalBalance"),
        "intensity_min": (g("GarminIntensityModerateMinutes") or 0) + 2 * (g("GarminIntensityVigorousMinutes") or 0) or None,
        "fitness_age": g("GarminFitnessAge"),
    }
    return {k: v for k, v in out.items() if v is not None}


# ----------------------------------------------------------------- the vault
# a custom (Templater) line format:
POMO_RE = re.compile(r"\(pomodoro:: (WORK|BREAK)\).*?\(duration:: (\d+)m\).*?\(finished:: (true|false)\).*?\(begin:: ([^)]+)\).*?\(end:: ([^)]+)\)(?:.*?\(note:: ([^)]*)\))?")
# built-in VERBOSE format (plugin writes only finished sessions; no task name):
POMO_VERBOSE_RE = re.compile(r"\(pomodoro::\s?(WORK|BREAK)\)\s*\(duration:: (\d+)m\)\s*\(begin:: (\d{4}-\d\d-\d\d \d\d:\d\d)\)\s*-\s*\(end:: (\d{4}-\d\d-\d\d \d\d:\d\d)\)")


def pomodoros_for(day: dt.date) -> list[dict]:
    """WORK pomodoros that ended on `day`: [{begin, end, mins, finished, note}] (local datetimes)."""
    if not POMO_LOG or not POMO_LOG.exists():
        return []
    out = []
    for line in POMO_LOG.read_text(encoding="utf-8").splitlines():
        m = POMO_RE.search(line)
        if m:
            if m.group(1) != "WORK":
                continue
            try:
                b = dt.datetime.fromisoformat(m.group(4)).astimezone().replace(tzinfo=None)
                e = dt.datetime.fromisoformat(m.group(5)).astimezone().replace(tzinfo=None)
            except ValueError:
                continue
            mins, finished, note = int(m.group(2)), m.group(3) == "true", (m.group(6) or "").strip()
        else:
            m = POMO_VERBOSE_RE.search(line)
            if not m or m.group(1) != "WORK":
                continue
            b = dt.datetime.strptime(m.group(3), "%Y-%m-%d %H:%M")
            e = dt.datetime.strptime(m.group(4), "%Y-%m-%d %H:%M")
            mins, finished, note = int(m.group(2)), True, ""
        if e.date() != day:
            continue
        out.append({"begin": b, "end": e, "mins": mins, "finished": finished, "note": note})
    return out


def poms_for(day: dt.date) -> int:
    """Finished WORK pomodoros that ended on `day` — a plain count. The pomodoro is a
    stateless break timer; what you were doing comes from the activity clocks."""
    return sum(1 for pm in pomodoros_for(day) if pm["finished"])


def words_of(path: Path) -> int:
    _, body = read_frontmatter(path)
    body = re.sub(r"```.*?```", "", body, flags=re.S)
    return len(re.findall(r"\S+", body))


def ensure_note(day: dt.date, dry: bool) -> Path | None:
    p = daily_note_path(day)
    if p.exists():
        return p
    if not CREATE_MISSING:
        log(f"{day}: no daily note; skipped (CREATE_MISSING_NOTES=1 creates it)")
        return None
    if dry:
        log(f"{day}: no daily note (would create)")
        return None
    # This sync usually runs before you open the day's note, and Templater only fills an empty file: with a
    # render_daily plug-in the note is made from your own template, otherwise it starts with frontmatter alone.
    text = ""
    if render_daily:
        try:
            text = render_daily.render(day)
        except (Exception, SystemExit) as e:
            log(f"{day}: daily note not created, the template didn't render ({e!r}); the next run retries")
            return None
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(p, "x", encoding="utf-8") as f:  # Obsidian may have created it while the template rendered
            f.write(text)
    except FileExistsError:
        return p
    log(f"{day}: created {p.relative_to(VAULT)}" + (" from the daily-note template" if render_daily else ""))
    return p


# ------------------------------------------------------------ Garmin activities
# Garmin Connect typeKey → the Intervals type `garmin_rules` are written against (first match)
GARMIN_TYPES = [
    (r".*run(ning)?", "Run"), (r".*(cycling|biking|_ride)|e_bike.*|bmx|cyclocross", "Ride"),
    (r".*swimming", "Swim"), (r".*walking", "Walk"), (r"hiking|rucking", "Hike"),
    (r"strength_training", "WeightTraining"), (r"hiit", "HighIntensityIntervalTraining"),
    (r".*cardio.*", "Workout"), (r"yoga", "Yoga"), (r"pilates", "Pilates"), (r"breathwork", "Breathwork"),
    (r"meditation", "Meditation"), (r".*rowing", "Rowing"), (r"elliptical", "Elliptical"),
    (r"stair_climbing|floor_climbing", "StairStepper"), (r".*driving.*|motorcycling.*", "Drive"),
    (r"other|uncategorized|all", "Other"),
]


def garmin_type(key: str) -> str:
    key = str(key or "").lower()
    for pat, kind in GARMIN_TYPES:
        if re.fullmatch(pat, key):
            return kind
    return key.replace("_", " ").title().replace(" ", "") or "Other"


FIT_STOPS = {1, 4, 8, 9}  # timer event types stop, stop_all, stop_disable, stop_disable_all
MIN_PAUSE = 30  # s: a shorter pause, or a shorter stretch between two, is a fumble (stop → resume → save)


def fit_messages(gid):
    """The data messages of the original FIT the bridge archived (fits/<garmin id>.fit), as
    (global message number, {field number: raw bytes}, byte order): none until the bridge has
    the FIT, and only the whole ones of a file cut short (still being written?)."""
    try:
        data = (BRIDGE_DIR / "fits" / f"{gid}.fit").read_bytes()
    except OSError:
        return
    if len(data) < 12 or data[8:12] != b".FIT":
        return
    pos, end = data[0], min(len(data), data[0] + int.from_bytes(data[4:8], "little"))
    defs = {}  # local message type -> (global message number, [(field number, size)], developer bytes, byte order)
    try:
        while pos < end:
            head = data[pos]
            pos += 1
            if head & 0x40 and not head & 0x80:  # definition message
                order = "big" if data[pos + 1] else "little"
                gnum, n = int.from_bytes(data[pos + 2:pos + 4], order), data[pos + 4]
                fields = [(data[pos + 5 + 3 * i], data[pos + 6 + 3 * i]) for i in range(n)]
                pos += 5 + 3 * n
                dev = 0
                if head & 0x20:
                    dev = sum(data[pos + 2 + 3 * i] for i in range(data[pos]))
                    pos += 1 + 3 * data[pos]
                defs[head & 0x0F] = (gnum, fields, dev, order)
                continue
            local = (head >> 5) & 0x03 if head & 0x80 else head & 0x0F  # compressed-timestamp header, or normal
            if local not in defs:
                return
            gnum, fields, dev, order = defs[local]
            vals = {}
            for num, size in fields:
                vals[num] = data[pos:pos + size]
                pos += size
            pos += dev
            if pos > end:
                return
            yield gnum, vals, order
    except IndexError:
        return


def fit_profile(gid) -> str:
    """The watch profile an activity was recorded with ("Commute-Walk"), from the original FIT
    the bridge archived: the sport message's name, else the session's sport_profile_name.
    Garmin Connect names a profile copied from Walk "<city> Walking", so this is the only place
    its own name survives. "" until the bridge has the FIT (the name rules route it meanwhile)."""
    for gnum, vals, _ in fit_messages(gid):
        raw = vals.get({12: 3, 18: 110}.get(gnum))  # sport.name, session.sport_profile_name
        name = raw.split(b"\0")[0].decode("utf-8", "replace").strip() if raw else ""
        if name:
            return name
    return ""


def fit_runs(gid, start: dt.datetime) -> list[tuple[dt.datetime, dt.datetime]]:
    """The stretches the watch's timer ran, from the FIT's timer events, in local time anchored at
    the activity's `start`: split wherever you paused by hand (auto-pause never splits). A pause
    shorter than MIN_PAUSE, or a stretch that short, is a fumble and is merged away. [] when you
    never paused, until the bridge has the FIT, or when its timer events can't be placed."""
    runs, t0 = [], None
    for gnum, vals, order in fit_messages(gid):
        if gnum != 21 or vals.get(0) != b"\0":  # event messages of event 0, the timer
            continue
        ts, kind, trigger = (int.from_bytes(vals[k], order) if k in vals else None for k in (253, 1, 3))
        if ts is None:
            return []  # a compressed-timestamp record
        if kind == 0 and t0 is None:
            t0 = ts
        elif kind in FIT_STOPS and trigger != 1 and t0 is not None:  # data = timer_trigger, 1 = auto-pause
            runs.append((t0, ts))
            t0 = None
    if len(runs) < 2 or t0 is not None:
        return []
    merged = []
    for s, e in runs:
        if merged and s - merged[-1][1] < MIN_PAUSE:
            merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    kept = [r for r in merged if r[1] - r[0] >= MIN_PAUSE] or merged
    first = runs[0][0]
    if kept == [(first, runs[-1][1])]:
        return []  # only fumbles: Garmin's own span stands
    return [(start + dt.timedelta(seconds=s - first), start + dt.timedelta(seconds=e - first)) for s, e in kept]


def polled_activities(oldest: dt.date, newest: dt.date) -> list[dict]:
    """Garmin Connect's own activity summaries that garmin-activities-poll.py archived as
    POLL_DIR/activities/<start date>_<activity id>.json, for start days oldest..newest."""
    out = []
    d = oldest
    while d <= newest:
        for f in sorted((POLL_DIR / "activities").glob(f"{d.isoformat()}_*.json")):
            try:
                a = json.loads(f.read_text(encoding="utf-8"))
                start = dt.datetime.fromisoformat(str(a.get("startTimeLocal"))[:19])
            except (OSError, ValueError):
                continue
            secs = a.get("elapsedDuration") or a.get("duration")
            if not secs or not a.get("activityId"):
                continue
            out.append({"start": start, "end": start + dt.timedelta(seconds=round(secs)), "minutes": secs / 60,
                        "type": garmin_type((a.get("activityType") or {}).get("typeKey")),
                        "name": (a.get("activityName") or "").strip(), "description": (a.get("description") or "").strip(),
                        "profile": fit_profile(a["activityId"]), "runs": fit_runs(a["activityId"], start),
                        "garmin_id": int(a["activityId"])})
        d += dt.timedelta(days=1)
    return out


def garmin_activities(oldest: dt.date, newest: dt.date, fixture: str | None = None) -> list[dict]:
    """Watch activities between two days, as [{start, end, minutes, type, name, description,
    profile, runs, garmin_id}] in local time (`runs`: fit_runs, [] if never paused): the poll's archive of Garmin Connect summaries first (their
    names follow a rename in Garmin Connect), then Intervals activities (or a fixture file of
    the same JSON) that are not the same Garmin activity (id, or start to the minute). A FIT
    the bridge uploaded carries no Garmin Connect name, so that and the notes come from the
    bridge's archive of Garmin's own summary (raw/activities/<garmin id>.json)."""
    out = polled_activities(oldest, newest)
    ids, starts = {a["garmin_id"] for a in out}, {a["start"].replace(second=0) for a in out}
    if fixture:
        data = json.loads(Path(fixture).read_text(encoding="utf-8"))
    elif KEY:
        data = intervals_get(f"/athlete/{ATHLETE}/activities?oldest={oldest}&newest={newest}") or []
    else:
        return out
    for a in data:
        try:
            start = dt.datetime.fromisoformat(str(a.get("start_date_local"))[:19])
        except ValueError:
            continue
        secs = a.get("elapsed_time") or a.get("moving_time")
        if not secs:
            continue
        ext = str(a.get("external_id") or "")
        m = re.match(r"(?:garmin:)?(\d{6,})", ext)
        if (m and int(m[1]) in ids) or start.replace(second=0) in starts:
            continue
        archived = {}
        if m:
            try:
                archived = json.loads((BRIDGE_DIR / "raw" / "activities" / f"{m[1]}.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
        name, desc = a.get("name") or "", a.get("description") or ""
        if "garmin-intervals-bridge" in desc:  # the bridge's own marker, not your notes
            desc = ""
        g_name, g_desc = archived.get("activityName") or "", archived.get("description") or ""
        if ext.startswith("garmin:"):  # uploaded by the bridge: Intervals never saw the Garmin Connect name
            name, desc = g_name or name, g_desc or desc
        else:
            name, desc = name or g_name, desc or g_desc
        kind = garmin_type((archived.get("activityTypeDTO") or {}).get("typeKey")) if archived else ""
        out.append({"start": start, "end": start + dt.timedelta(seconds=int(secs)), "minutes": int(secs) / 60,
                    "type": a.get("type") or kind or "Other", "name": name.strip(), "description": desc.strip(),
                    "profile": fit_profile(m[1]) if m else "", "runs": fit_runs(m[1], start) if m else [],
                    "garmin_id": int(m[1]) if m else a.get("id")})
    return out


def _when_ok(rule: dict, start: dt.datetime) -> bool:
    wd = rule.get("weekday")
    if wd is not None:
        days = [str(x)[:3].lower() for x in wd] if isinstance(wd, list) else None
        if days is not None and start.strftime("%a").lower() not in days:
            return False
        if days is None and not re.fullmatch(str(wd), start.strftime("%a"), re.I):
            return False
    hr = rule.get("hour")
    if hr is not None:
        if isinstance(hr, list):
            return start.hour in [int(x) for x in hr]
        a, _, b = str(hr).partition("-")
        lo, hi = int(a), int(b) if b else int(a) + 1
        return lo <= start.hour < hi if lo <= hi else (start.hour >= lo or start.hour < hi)
    return True


HASHTAG = re.compile(r"(?<![\w#&/])#([a-z][\w-]*(?:/[\w-]+)*)", re.I)


def plain(s: str) -> str:
    """A Garmin name or description without its hashtags, whitespace collapsed."""
    return re.sub(r"\s+", " ", HASHTAG.sub("", s or "")).strip()


def route(act: dict, rules: list) -> tuple[str, str]:
    """(tag, text) for a watch activity: the first `garmin_rules` entry whose regexes
    (type/name/description/profile, case-insensitive), minutes, weekday and hour all match. A
    hashtag in the Garmin name or description (typed in Garmin Connect) then refines the
    tag: `#reading` adds a subcategory (Leisure → leisure/reading), a hashtag that starts
    with a top category replaces it (`#social/dinner`, `#act/study/math`, `#leisure`), and
    on an activity that fell to `other` (Misc) any hashtag is the whole tag."""
    tag, text = _rule(act, rules)
    m = HASHTAG.search(f"{act['name']} {act['description']}")
    if m and tag != "sleep":
        h = activities.norm_tag(m[1].lower())
        tops = {c.split("/")[0] for c in activities.categories()} | {tag.split("/")[0]}
        if tag.split("/")[0] == "other" or h.split("/")[0] in tops:
            tag = h
        elif not (tag == h or tag.endswith("/" + h)):
            tag = f"{tag}/{h}"
    return tag, plain(text) or act["type"]


def _rule(act: dict, rules: list) -> tuple[str, str]:
    fields = {"type": act["type"], "name": act["name"], "description": act["description"],
              "profile": act.get("profile") or ""}
    values = {**fields, "type_lower": act["type"].lower()}
    fill = lambda t: re.sub(r"\{(\w+)\}", lambda m: str(values.get(m[1], m[0])), str(t))  # noqa: E731
    for r in rules:
        if not isinstance(r, dict) or not r.get("tag"):
            continue
        if any(k in r and not re.search(str(r[k]), v, re.I) for k, v in fields.items()):
            continue
        if ("min" in r and act["minutes"] < float(r["min"])) or ("max" in r and act["minutes"] > float(r["max"])):
            continue
        if not _when_ok(r, act["start"]):
            continue
        return activities.norm_tag(fill(r["tag"])).lower(), fill(r.get("text") or "{name}").strip() or act["type"]
    return "other", act["name"] or act["type"]


def garmin_sleep(oldest: dt.date, newest: dt.date) -> list[dict]:
    """Garmin's nightly sleep windows from the bridge archive (raw/<date>.json →
    data.sleep.dailySleepDTO.sleep{Start,End}TimestampLocal, epoch ms in local clock
    time), as pseudo-activities of type "Sleep" so they route and mirror like watch
    activities (→ the Sleep note). Naps come along as "Nap" when Garmin lists them."""
    out = []
    d = oldest
    while d <= newest:
        f = BRIDGE_DIR / "raw" / f"{d.isoformat()}.json"
        d += dt.timedelta(days=1)
        try:
            raw = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        sleep = ((raw.get("data") or {}).get("sleep") or {})
        dto = sleep.get("dailySleepDTO") or {}
        s, e = dto.get("sleepStartTimestampLocal"), dto.get("sleepEndTimestampLocal")
        if s and e and e > s:
            start = dt.datetime.fromtimestamp(s / 1000, dt.timezone.utc).replace(tzinfo=None).replace(microsecond=0)
            end = dt.datetime.fromtimestamp(e / 1000, dt.timezone.utc).replace(tzinfo=None).replace(microsecond=0)
            out.append({"start": start, "end": end, "minutes": (end - start).total_seconds() / 60,
                        "type": "Sleep", "name": "Sleep", "description": "",
                        "garmin_id": f"sleep-{dto.get('calendarDate') or (d - dt.timedelta(days=1)).isoformat()}"})
        for nap in sleep.get("napList") or dto.get("napList") or []:
            ns, ne = nap.get("napStartTimestampLocal"), nap.get("napEndTimestampLocal")
            if ns and ne and ne > ns:
                start = dt.datetime.fromtimestamp(ns / 1000, dt.timezone.utc).replace(tzinfo=None).replace(microsecond=0)
                end = dt.datetime.fromtimestamp(ne / 1000, dt.timezone.utc).replace(tzinfo=None).replace(microsecond=0)
                out.append({"start": start, "end": end, "minutes": (end - start).total_seconds() / 60,
                            "type": "Sleep", "name": "Nap", "description": "", "garmin_id": f"nap-{start:%Y%m%d%H%M}"})
    return out


def mirror_garmin(acts: list[dict], dry: bool, prune: tuple | None = None) -> dict:
    """Each routed watch activity becomes a closed `planner.log` entry (with its Garmin `name` and `desc`)
    in its watch-owned activity note (`<ACTIVITIES_DIR>/<category>.md`, `source: garmin`, created on demand; when a
    manual note has the category's name it is "<category> — <type>", or "— Watch" for a
    generic type such as a custom profile's `Other`), deduped by start, the
    key Day Planner itself uses. An identical entry left in another watch-owned note by an
    earlier routing is moved. `prune` = (first day, last day) that garmin-activities-poll just
    fetched from Garmin: a watch entry (sleep excepted, it comes from the bridge) starting in
    those days that Garmin no longer lists, deleted or re-timed in Garmin Connect, is dropped.
    Only the poll passes it, so a run on a fresh archive never wipes older entries. An activity
    you paused by hand (`runs`, from its FIT) becomes one entry per stretch the timer ran, and
    its pauses go to the note's `pauses` ([{start, end}]).
    Returns {start: {name, garmin_id, desc}} for an act_ledger plug-in."""
    notes = activities.read_notes()
    manual = {n["name"] for n in notes if n["source"] != "garmin"}  # file names
    rules = activities.load_config().get("garmin_rules") or []
    fmt = activities.CLOCK_FMT
    want: dict[tuple, dict] = {}  # (note name, tag) -> {start: end}
    paused: dict[str, dict] = {}  # note name -> {pause start: resume}
    spans = []  # each activity's whole span: a stored pause inside one is rewritten from it
    meta = {}
    for a in acts:
        tag, text = route(a, rules)
        title = activities.title_for(tag)
        if activities.safe_name(title) in manual:
            kind = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", a["type"])
            title += " — " + ("Watch" if kind in ("Other", "Workout") else kind)
        note = activities.safe_name(title)
        runs = a.get("runs") or [(a["start"], a["end"])]
        for s, e in runs:
            want.setdefault((note, tag), {})[s.strftime(fmt)] = e.strftime(fmt)
            meta[s.strftime(fmt)] = {"name": text, "garmin_id": a["garmin_id"], "desc": plain(a["description"])[:120]}
        for (_, s), (e, _) in zip(runs, runs[1:]):
            paused.setdefault(note, {})[s.strftime(fmt)] = e.strftime(fmt)
        spans.append((min(a["start"], runs[0][0]), max(a["end"], runs[-1][1])))
        if tag.split("/")[0] == "other":
            log(f"unmapped Garmin activity {a['start']:%Y-%m-%d %H:%M} {a['name'] or a['type']!r} ({a['type']}) → #act/{tag}; add a garmin_rules entry")
    placed = {(s, e) for entries in want.values() for s, e in entries.items()}
    for (name, tag), entries in want.items():
        activities.ensure_note(tag, name, "garmin", dry)
    added = moved = pruned = 0
    for n in activities.read_notes() if not dry else notes:
        if n["source"] != "garmin":
            continue
        mine = {s: e for (nm, _), entries in want.items() if nm == n["name"] for s, e in entries.items()}
        have = {s.strftime(fmt): (e.strftime(fmt) if e else None) for s, e in n["log"]}
        gone = {s for s, e in have.items() if s not in mine and (s, e) not in placed and prune
                and n["act"].split("/")[0] != "sleep" and prune[0] <= dt.date.fromisoformat(s[:10]) <= prune[1]}
        keep = {s: e for s, e in have.items() if (s in mine or (s, e) not in placed) and s not in gone}
        new = {**keep, **mine}  # Garmin owns these notes: its end time wins over an edit here
        have_p = {s.strftime(fmt): e.strftime(fmt) for s, e in n["pauses"]}
        new_p = {s: e for s, e in have_p.items() if not any(lo <= dt.datetime.strptime(s, fmt) < hi for lo, hi in spans)
                 and not (prune and prune[0] <= dt.date.fromisoformat(s[:10]) <= prune[1])}
        new_p.update(paused.get(n["name"], {}))
        added += len(set(new) - set(have))
        pruned += len(gone)
        moved += len(set(have) - set(keep)) - len(gone)
        if dry:
            continue
        fm, body = read_frontmatter(n["path"])
        planner = fm.get("planner") if isinstance(fm.get("planner"), dict) else {}
        old = [x for x in planner.get("log") or [] if isinstance(x, dict)]
        named = {str(x.get("start")): x for x in old}

        def entry(s, e):
            # the Garmin name and description ride along (Day Planner's hover shows them; its parser ignores extra keys)
            x, m = {"start": s, **({"end": e} if e else {})}, meta.get(s) or named.get(s) or {}
            return {**x, **{k: m[k] for k in ("name", "desc") if m.get(k)}}

        log_ = [entry(s, e) for s, e in sorted(new.items())]
        if log_ != old or new_p != have_p:
            fm["planner"] = {**planner, "log": log_}
            if new_p:
                fm["pauses"] = [{"start": s, "end": e} for s, e in sorted(new_p.items())]
            else:
                fm.pop("pauses", None)
            write_frontmatter(n["path"], fm, body)
    if acts or pruned:
        log(f"garmin: {len(acts)} activities, {added} new watch entries" + (f", {moved} moved" if moved else "")
            + (f", {pruned} dropped (gone from Garmin)" if pruned else "") + (" (dry run)" if dry else ""))
    return meta


# ------------------------------------------------------------- ActivityWatch
def aw_hours(day: dt.date) -> dict | None:
    if not AW_URL:
        return None
    try:
        with urllib.request.urlopen(f"{AW_URL}/api/0/settings/classes", timeout=5) as r:
            classes = json.load(r)
        buckets = json.load(urllib.request.urlopen(f"{AW_URL}/api/0/buckets/", timeout=5))
    except Exception:
        return None
    win = next((b for b in buckets if b.startswith("aw-watcher-window_")), None)
    afk = next((b for b in buckets if b.startswith("aw-watcher-afk_")), None)
    if not win or not afk:
        return None
    cls = [[c["name"], c["rule"]] for c in classes if c.get("rule", {}).get("type") == "regex"]
    query = [
        f'events = flood(query_bucket("{win}"));',
        f'not_afk = flood(query_bucket("{afk}"));',
        'not_afk = filter_keyvals(not_afk, "status", ["not-afk"]);',
        "events = filter_period_intersect(events, not_afk);",
        f"events = categorize(events, {json.dumps(cls)});",
        'events = merge_events_by_keys(events, ["$category"]);',
        "RETURN = events;",
    ]
    start = dt.datetime.combine(day, dt.time(4)).astimezone()
    body = json.dumps({"timeperiods": [f"{start.isoformat()}/{(start + dt.timedelta(days=1)).isoformat()}"], "query": query}).encode()
    req = urllib.request.Request(f"{AW_URL}/api/0/query/", data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.load(r)[0]
    except Exception as e:
        log(f"aw query: {e}")
        return None
    out = {}
    for ev in res:
        cat = ">".join(ev["data"].get("$category", ["Uncategorized"]))
        out[cat] = round(out.get(cat, 0) + ev["duration"] / 3600, 2)
    return out or None


# ------------------------------------------------------------------- main
def raw_extras(day: dt.date) -> dict:
    """What Intervals doesn't carry (yet), from the bridge's raw Garmin archive (raw/<day>.json): the
    two blood-pressure slots (only in a finished day's final read), today's water (Intervals gets it after
    midnight) and the scale's extra body-composition values (masses in kg, body water in %)."""
    try:
        data = json.loads((BRIDGE_DIR / "raw" / f"{day}.json").read_text()).get("data") or {}
    except (OSError, ValueError):
        return {}
    out = dict(bp_keys(data.get("blood_pressure") or {}).get(day.isoformat()) or {})
    ml = (data.get("hydration") or {}).get("valueInML")
    if isinstance(ml, (int, float)) and ml > 0:
        out["water_l"] = round1(ml / 1000, 2)
    for e in (data.get("body_composition") or {}).get("dateWeightList") or []:
        if str(e.get("calendarDate")) == day.isoformat():
            for k, src, f in (("muscle_mass", "muscleMass", 1000), ("bone_mass", "boneMass", 1000), ("body_water", "bodyWater", 1)):
                if isinstance(e.get(src), (int, float)) and e[src] > 0:
                    out[k] = round1(e[src] / f)
            break
    return out


def sync_day(day: dt.date, wellness: dict | None, dry: bool, with_aw: bool,
             notes: list[dict], garmin_meta: dict, now: dt.datetime) -> None:
    p = ensure_note(day, dry)
    if not p:
        return
    fm, _ = read_frontmatter(p)
    upd, dels = {}, []
    upd.update(raw_extras(day))
    if wellness:
        upd.update(wellness_to_keys(wellness))  # Intervals wins where it has a value (water after midnight)
    if POMO_LOG:
        upd["poms"] = poms_for(day)
    upd["words"] = words_of(p)
    if act_ledger:
        try:
            ledger, dels = act_ledger.build(day, notes, now, garmin_meta, old=fm)
            upd.update(ledger)
        except Exception as e:
            log(f"{day}: ledger failed: {e!r}")
    if with_aw:
        aw = aw_hours(day)
        if aw:
            upd["aw"] = aw
    changed = upsert_frontmatter(p, upd, dry_run=dry, delete=dels)
    show = lambda k, v: f"{k}: {len(v)} rows" if k == "actual" and v else f"{k}={v}"  # noqa: E731
    if changed:
        log(f"{day}: {'would update' if dry else 'updated'} " + ", ".join(show(k, v[1]) for k, v in changed.items()))
    else:
        log(f"{day}: no change")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", action="append", help="YYYY-MM-DD (repeatable)")
    ap.add_argument("--since", help="backfill from YYYY-MM-DD to today")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-aw", action="store_true")
    ap.add_argument("--activities-file", help="Intervals activity JSON to use instead of the API (testing)")
    ap.add_argument("--activities-only", action="store_true", help="skip wellness + ActivityWatch; just Garmin activities/sleep (fast path after a bridge watch run)")
    ap.add_argument("--force", action="store_true", help="run even if this machine is not the elected host")
    ap.add_argument("--prune-watch", action="store_true", help="drop watch entries in the --date days that Garmin no longer lists "
                    "(garmin-activities-poll passes it for the days it just fetched)")
    a = ap.parse_args()
    require_vault()
    if not a.force and subprocess.run([str(HOST_GATE), "is-active"]).returncode != 0:
        log("not the active host (see host.sh status); nothing done")
        return
    if LOCK.exists() and (dt.datetime.now().timestamp() - LOCK.stat().st_mtime) < 1800:
        try:
            os.kill(int(LOCK.read_text() or 0), 0)
            sys.exit("another sync is running")
        except (ValueError, ProcessLookupError, PermissionError):
            pass  # stale lock
    LOCK.write_text(str(os.getpid()))
    try:
        today = dt.date.today()
        if a.since:
            d0 = dt.date.fromisoformat(a.since)
            days = [d0 + dt.timedelta(days=i) for i in range((today - d0).days + 1)]
        elif a.date:
            days = sorted(dt.date.fromisoformat(d) for d in a.date)
        elif a.activities_only:
            days = [today - dt.timedelta(days=1), today]
        else:
            days = [today - dt.timedelta(days=i) for i in range(LOOKBACK_DAYS - 1, -1, -1)]  # a missed run self-heals
        wellness = {}
        if a.activities_only:
            pass
        elif KEY:
            data = intervals_get(f"/athlete/{ATHLETE}/wellness?oldest={days[0]}&newest={days[-1]}")
            for w in data or []:
                wellness[w.get("id")] = w
        else:
            log("no INTERVALS_API_KEY; vault-only metrics")
        try:
            # a day earlier: an activity that started before midnight still reaches the first day
            acts = garmin_activities(days[0] - dt.timedelta(days=1), days[-1], a.activities_file)
            acts += garmin_sleep(days[0] - dt.timedelta(days=1), days[-1] + dt.timedelta(days=1))
            garmin_meta = mirror_garmin(acts, a.dry_run, (days[0], days[-1]) if a.prune_watch and a.date else None)
        except Exception as e:
            log(f"garmin activities failed: {e!r}")
            garmin_meta = {}
        if act_ledger and hasattr(act_ledger, "mirror_schedule"):
            try:
                changed = act_ledger.mirror_schedule(days, dry=a.dry_run)
                if changed:
                    log(f"schedule mirror: {'would update' if a.dry_run else 'updated'} {', '.join(changed)}")
            except Exception as e:
                log(f"schedule mirror failed: {e!r}")
        notes, now = activities.read_notes(), dt.datetime.now().replace(microsecond=0)
        for d in days:
            sync_day(d, wellness.get(d.isoformat()), a.dry_run, (not a.no_aw) and not a.activities_only, notes, garmin_meta, now)
    finally:
        LOCK.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
