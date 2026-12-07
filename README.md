# garmin-intervals-obsidian

My watch data lived in Garmin Connect and my days live in Obsidian, so anything I wanted to look back on meant opening two apps and copying numbers across. This does the copying. Garmin Connect goes to Intervals.icu through [futureweb/garmin-intervals-bridge](https://github.com/futureweb/garmin-intervals-bridge), and from there into the vault: sleep, HRV, resting heart rate, steps, calories, weight and the rest land in each daily note's frontmatter, and every activity the watch records becomes a clock entry in a note for its category.

It runs from systemd user timers. I keep the same vault on a desktop and a laptop, so there is a small election that decides which machine runs the timers; the other one stays idle until I tell it to take over.

<!-- screenshot: a daily note with the Properties panel open, showing one day's synced keys (sleep, hrv, rhr, steps, calories, weight) -->

## What it does

- Every 30 minutes the bridge syncs Garmin to Intervals.icu. When that succeeds, `daily-metrics-sync.py` reads the Intervals wellness API and the bridge's raw archive and writes the last 7 days into the daily notes. It only writes keys whose value changed, so a missed run heals itself and a note you are editing is not rewritten for nothing.
- Every 5 minutes `garmin-activities-poll.py` asks Garmin Connect for the last two days of activities (one request). New, renamed, re-timed and deleted activities are mirrored into the activity notes, so renaming a run in Garmin Connect renames it in the vault.
- Activities are routed to a category by rules you write in a note's frontmatter: by type, name, notes, watch profile, duration, weekday and hour. A `#hashtag` typed into the activity name on the phone overrides or refines the category.
- If you pause the watch by hand, the activity is split at the pause. The split comes from the timer events in the original FIT file, so auto-pause does not count.
- Sleep and naps come from the bridge's archive and get a note of their own.

The keys it writes: `sleep`, `sleep_score`, `sleep_deep`, `sleep_light`, `sleep_rem`, `sleep_awake`, `nap`, `sleeping_hr`, `rhr`, `hrv`, `hrv_sdnn`, `hrv_7d`, `spo2`, `respiration`, `readiness`, `steps`, `stress_avg`, `body_battery_max`, `body_battery_min`, `intensity_min`, `calories`, `carbs`, `protein`, `fat`, `kcal_burned`, `kcal_balance`, `water_l`, `weight`, `body_fat`, `muscle_mass`, `bone_mass`, `body_water`, `vo2max`, `fitness_age`, `ctl`, `atl`, blood pressure as `bp_sys_am` / `bp_dia_am` / `bp_pulse_am` and the `_pm` three, and `words` (the note's word count). Which of them you get depends on your watch, scale and Garmin subscription. Optional extras: `poms` from the Pomodoro Timer plugin's log and `aw` (hours per category) from a local ActivityWatch server.

Activity notes use the same `planner.log` frontmatter the Day Planner plugin writes when you clock a file, so watch time and hand-clocked time have one format. Notes this creates are marked `source: garmin`; a note you made yourself is never rewritten.

<!-- screenshot: an activity note such as "Exercise — Run" in source mode, showing the planner.log entries the watch produced -->

## What you need

- Linux with systemd user services, Python 3 with PyYAML (I run it on Python 3.14), and bash.
- A Garmin Connect account and an Intervals.icu account with an API key (Settings, Developer Settings).
- garmin-intervals-bridge. The installer puts it in `~/.venvs/gib` and runs its login once.
- For the 5-minute activity poll, a Garmin Connect MCP server and a launcher script for it. The poll speaks plain MCP over stdio and calls one tool, `get_activities_by_date`. I use `@nicolasvegam/garmin-connect-mcp` through `npx` with a pinned version; my launcher is `~/.garmin-mcp/run.sh`, which reads the Garmin login from a file beside it and starts the server. Write your own and keep that folder private. Without it the 30-minute path still works, the activities just arrive later.
- An Obsidian vault with daily notes. Day Planner, Pomodoro Timer and ActivityWatch are optional.

## Install

```sh
git clone https://github.com/anishgoyal1108/garmin-intervals-obsidian
cd garmin-intervals-obsidian
./install-host.sh --vault ~/Documents/MyVault --takeover
```

The installer creates the bridge's venv, writes `~/.config/garmin-intervals-obsidian/env` from `.env.example` (it asks for the Intervals key), runs the Garmin login, links the scripts into `~/.local/bin`, installs the units and enables four timers. Then:

1. Open the env file and set `DAILY_NOTE_PATTERN` to where your daily notes live. It is a strftime pattern relative to the vault; the default is `%Y-%m-%d.md`.
2. Copy `examples/Activities.md` into the vault and edit the rules. `RULES_FILE` points at it.
3. Try it: `daily-metrics-sync.py --dry-run --no-aw` prints what it would write.

Everything configurable is in `.env.example` with its default: vault path, note pattern, activities folder, rules file, time zone, look-back days, the bridge's data folder, the MCP launcher, the ActivityWatch URL, the Intervals key and athlete id. The same file feeds the shell wrappers, the Python scripts, the units and the bridge.

By default a day without a daily note is skipped until you create the note. Set `CREATE_MISSING_NOTES=1` if you want the sync to create it.

## Two machines, one vault

`host.sh` records the elected machine in `active-host.md` inside the vault, identified by `/etc/machine-id`, so the choice travels with whatever syncs the vault (Obsidian Sync, Syncthing, git). Every script checks it first and exits quietly on the other machine.

```sh
host.sh status
host.sh takeover laptop     # on the machine that should run things now
host.sh release             # nobody runs anything
```

To set up the second machine, copy the settings and Garmin tokens from the first over SSH instead of logging in again:

```sh
./install-host.sh --from me@desktop:22 --vault ~/Documents/MyVault
```

Add `--takeover` only when you want that machine to become the active one. The file takes as long to arrive as your sync does, so for a minute both machines can believe the old answer.

## Things to know

- Garmin rate-limits logins. The poll makes one request per run and backs off for an hour after a 401, 403 or 429; don't lower the 5-minute interval.
- The 1-minute bridge watch and the 30-minute sync share the bridge's locks. When they collide the bridge skips the busy part and still exits 0, so `garmin-bridge-sync.sh` retries that case (12 times, 11 seconds apart) and leaves every real failure alone.
- `daily-metrics-sync.py` can load two modules of your own from `PLUGIN_DIR`: `render_daily.render(day)` to create a missing daily note from your template, and `act_ledger.build(...)` to add computed keys. Neither is included; without them those steps are skipped.

## Tests

```sh
python3 -m pytest tests
```

They use a temporary vault, a fake bridge and a fake MCP server. Nothing contacts Garmin or Intervals.

MIT licence.
