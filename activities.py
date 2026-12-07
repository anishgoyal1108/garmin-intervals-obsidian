#!/usr/bin/env python3
"""Activity notes: one note per category in the activities folder (ACTIVITIES_DIR).

A watch activity becomes a closed clock entry in a note's frontmatter
(`planner: {log: [{start, end}]}`), the shape the Day Planner plugin writes when you clock
a file by hand, so manual and watch-recorded time read the same way. Notes created here are
marked `source: garmin` and are owned by the sync; a note you made yourself (any other
`source`) is never rewritten.

The rules file (RULES_FILE, a note whose frontmatter is the config) holds:
  garmin_rules     how a watch activity maps to a category (see examples/Activities.md)
  categories       the top-level categories a `#hashtag` in a Garmin name may replace
  activity_names   category -> note title overrides

    activities.py --list     # category, note, source, entries, open clock
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
from pathlib import Path

from common import read_frontmatter, vault_path

ACT_DIR = vault_path("ACTIVITIES_DIR", "Activities")
RULES_FILE = vault_path("RULES_FILE", "Activities.md")
CLOCK_FMT = "%Y-%m-%d %H:%M:%S"  # Day Planner's `planner.log` timestamps (local time, no zone)
SCHEDULE_SRC = "schedule"  # entries another tool copied in from a timetable; never counted as clocked here


def load_config() -> dict:
    return read_frontmatter(RULES_FILE)[0] if RULES_FILE.exists() else {}


def norm_tag(tag: str) -> str:
    """'#act/study/math' / 'act/study/math' / 'study/math' -> 'study/math'."""
    t = str(tag).strip().lstrip("#")
    return t[4:] if t.startswith("act/") else t


def categories(cfg: dict | None = None) -> list[str]:
    cfg = load_config() if cfg is None else cfg
    return [norm_tag(k) for k in cfg.get("categories") or []]


def title_for(tag: str, cfg: dict | None = None) -> str:
    """Display/file name of a category: `activity_names` override (whole tag, or its top
    segment), title case otherwise: `exercise/run` -> "Exercise — Run"."""
    cfg = load_config() if cfg is None else cfg
    names = {norm_tag(k): str(v) for k, v in (cfg.get("activity_names") or {}).items()}
    tag = norm_tag(tag)
    if tag in names:
        return names[tag]
    top, *rest = tag.split("/")
    parts = [names.get(top) or top.replace("-", " ").title()]
    parts += [s.replace("-", " ").replace("_", " ").title() for s in rest]
    return " — ".join(parts)


def safe_name(title: str) -> str:
    return re.sub(r'[\\/:*?"<>|#^\[\]]', "-", title).strip()


def note_text(tag: str, title: str, source: str = "manual") -> str:
    return f"---\ntype: activity\nact: {tag}\ntitle: {title}\nsource: {source}\nplanner:\n  log: []\n---\n# {title}\n"


def parse_clock(v) -> dt.datetime | None:
    """A `planner.log` timestamp: PyYAML gives a datetime for the unquoted form Day Planner
    writes and a str for the quoted one."""
    if isinstance(v, dt.datetime):
        return v.replace(tzinfo=None)
    if isinstance(v, dt.date):
        return dt.datetime.combine(v, dt.time())
    if isinstance(v, str):
        for fmt in (CLOCK_FMT, "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M"):
            try:
                return dt.datetime.strptime(v.strip(), fmt)
            except ValueError:
                pass
    return None


def read_notes() -> list[dict]:
    """Activity notes: [{path, name, act, source, fm, log: [(start, end | None)], pauses: [(start, end)]}].
    `pauses` are the ones made on the watch (watch-owned notes, daily-metrics-sync)."""
    out = []
    for p in sorted(ACT_DIR.glob("*.md")) if ACT_DIR.exists() else []:
        fm, _ = read_frontmatter(p)
        if fm.get("type") != "activity" or not fm.get("act"):
            continue
        log = []
        for e in ((fm.get("planner") or {}).get("log") or []):
            s = parse_clock(e.get("start")) if isinstance(e, dict) and e.get("src") != SCHEDULE_SRC else None
            if s:
                log.append((s, parse_clock(e.get("end"))))
        pauses = [(parse_clock(e.get("start")), parse_clock(e.get("end"))) for e in fm.get("pauses") or [] if isinstance(e, dict)]
        out.append({"path": p, "name": p.stem, "act": norm_tag(fm["act"]), "fm": fm,
                    "source": str(fm.get("source") or "manual"), "log": log, "pauses": [x for x in pauses if all(x)]})
    return out


def ensure_note(tag: str, title: str | None = None, source: str = "manual", dry: bool = False) -> tuple[Path, bool]:
    """Create `<ACTIVITIES_DIR>/<title>.md` unless it exists. Returns (path, created)."""
    tag = norm_tag(tag)
    title = title or title_for(tag)
    p = ACT_DIR / f"{safe_name(title)}.md"
    if p.exists():
        return p, False
    if not dry:
        ACT_DIR.mkdir(parents=True, exist_ok=True)
        p.write_text(note_text(tag, title, source), encoding="utf-8")
    return p, True


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--list", action="store_true", help="list the activity notes (the default)")
    ap.parse_args()
    for n in read_notes():
        open_ = next((s for s, e in n["log"] if e is None), None)
        print(f"{n['act']:22} {n['name']:24} {n['source']:7} {len(n['log']):4} entries"
              + (f"  open since {open_:%a %H:%M}" if open_ else ""))


if __name__ == "__main__":
    main()
