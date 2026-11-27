import time

import pandas as pd
import pytest

from src.actions.analysis.analysis import apple_ns_to_local
from src.utils import constants


@pytest.fixture
def new_york(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize(
    "utc,expected_local",
    [
        ("2026-07-04 02:00", "2026-07-03 22:00"),  # summer: EDT, UTC-4
        ("2026-01-04 03:00", "2026-01-03 22:00"),  # winter: EST, UTC-5
    ],
)
def test_apple_time_follows_daylight_saving(new_york, utc, expected_local):
    utc_ns = pd.Timestamp(utc, tz="UTC").value
    apple_ns = pd.Series([utc_ns - constants.TIME_OFFSET])
    assert apple_ns_to_local(apple_ns).iloc[0] == pd.Timestamp(expected_local)
