import pandas as pd
import pytest

from src.functions.definitions.messages_sent import (
    MessagesSent,
    total_messages_category,
)
from src.functions.function import (
    DAY_OF_WEEK_LABELS,
    HOUR_OF_DAY_AXIS,
    HOUR_OF_DAY_LABELS,
)
from tests.testutils import *

# Sample data: 01/01/2000 is a Saturday, 01/02/2000 a Sunday, all at 12pm
ZEROS_WEEK = [0] * 7
ZEROS_DAY = [0] * 24


def _week(sat, sun):
    return ZEROS_WEEK[:5] + [sat, sun]


def _noon(count):
    # Axis starts at 5am, so 12pm is the 8th slot
    noon = HOUR_OF_DAY_AXIS.index("12pm")
    return ZEROS_DAY[:noon] + [count] + ZEROS_DAY[noon + 1 :]


@pytest.mark.parametrize(
    "csv,interval,graph_individual,expected_result",
    [
        (
            "group",
            "day_of_week",
            False,
            {"labels": DAY_OF_WEEK_LABELS, "datasets": {"Total": _week(4, 7)}},
        ),
        (
            "group",
            "day_of_week",
            True,
            {
                "labels": DAY_OF_WEEK_LABELS,
                "datasets": {"A": _week(2, 3), "B": _week(1, 2), "C": _week(1, 2)},
            },
        ),
        (
            "group",
            "hour_of_day",
            False,
            {"labels": HOUR_OF_DAY_AXIS, "datasets": {"Total": _noon(11)}},
        ),
        (
            "non_group",
            "hour_of_day",
            True,
            {
                "labels": HOUR_OF_DAY_AXIS,
                "datasets": {"A": _noon(4), "B": _noon(5)},
            },
        ),
    ],
    ids=format_param,
)
def test_cyclical_graph(csv, interval, graph_individual, expected_result):
    run_graph_test(
        MessagesSent(),
        "messages_sent",
        csv,
        [],
        total_messages_category,
        graph_individual,
        expected_result,
        interval=interval,
    )


def test_hour_labels():
    assert HOUR_OF_DAY_LABELS[:3] == ["12am", "1am", "2am"]
    assert HOUR_OF_DAY_LABELS[11:14] == ["11am", "12pm", "1pm"]
    assert HOUR_OF_DAY_LABELS[-1] == "11pm"


def test_hour_axis_starts_at_5am():
    assert len(HOUR_OF_DAY_AXIS) == 24
    assert set(HOUR_OF_DAY_AXIS) == set(HOUR_OF_DAY_LABELS)
    assert HOUR_OF_DAY_AXIS[0] == "5am"
    assert HOUR_OF_DAY_AXIS[-1] == "4am"
    assert MessagesSent().get_time_periods(None, "hour_of_day") == HOUR_OF_DAY_AXIS


@pytest.mark.parametrize(
    "interval,times,expected",
    [
        # 2024-01-01 is a Monday; 2024-01-07 a Sunday
        ("day_of_week", ["2024-01-01 09:00", "2024-01-07 23:59"], ["Mon", "Sun"]),
        ("hour_of_day", ["2024-01-01 00:30", "2024-01-01 23:59"], ["12am", "11pm"]),
    ],
)
def test_time_period_labels(interval, times, expected):
    df = pd.DataFrame({"time": pd.to_datetime(times)})
    MessagesSent().add_time_period_to_df(df, interval)
    assert list(df["time_period"]) == expected
