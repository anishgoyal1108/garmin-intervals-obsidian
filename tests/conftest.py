"""The tests never read your real settings: no env file, no vault, no key."""
import os

os.environ["GIO_ENV"] = os.devnull
for key in ("VAULT", "TIMEZONE", "INTERVALS_API_KEY", "PLUGIN_DIR", "POMODORO_LOG", "DAILY_NOTE_PATTERN",
            "ACTIVITIES_DIR", "RULES_FILE", "WIND_DOWN_CMD", "NAP_CMD"):
    os.environ.pop(key, None)
