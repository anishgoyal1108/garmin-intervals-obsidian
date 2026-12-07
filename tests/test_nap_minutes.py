import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("poll", Path(__file__).resolve().parents[1] / "garmin-activities-poll.py")
poll = importlib.util.module_from_spec(spec)
spec.loader.exec_module(poll)


def test_description_wins_then_name_then_default():
    n = poll.nap_minutes
    assert n({"activityName": "Nap", "description": "45"}) == 45
    assert n({"activityName": "Nap 20", "description": "1.5 h"}) == 90
    assert n({"activityName": "Nap", "description": "90 min"}) == 90
    assert n({"activityName": "Nap 20", "description": None}) == 20
    assert n({"activityName": "Nap", "description": ""}) is None  # no length given: the hook uses its own default
