from types import SimpleNamespace

import pandas as pd
import pytest

from src.actions.analysis import get_chat_years
from src.utils import constants


def _apple_ns(ts):
    return pd.Timestamp(ts).tz_localize("UTC").value - constants.TIME_OFFSET


def test_sql_years(monkeypatch):
    monkeypatch.setattr(
        get_chat_years.sql,
        "get_time_range",
        lambda name: (_apple_ns("2019-06-01"), _apple_ns("2024-06-01")),
    )
    args = SimpleNamespace(csv=False, name="x", group=False)
    assert get_chat_years.main(args) == {"firstYear": 2019, "lastYear": 2024}


def test_sql_empty_chat(monkeypatch):
    monkeypatch.setattr(get_chat_years.sql, "get_time_range", lambda name: (None, None))
    args = SimpleNamespace(csv=False, name="x", group=False)
    assert get_chat_years.main(args) == {"firstYear": None, "lastYear": None}


def test_unknown_contact(monkeypatch):
    def raise_key(name):
        raise KeyError(name)

    monkeypatch.setattr(get_chat_years.sql, "get_time_range", raise_key)
    args = SimpleNamespace(csv=False, name="nobody", group=False)
    assert "errorMessage" in get_chat_years.main(args)


@pytest.mark.parametrize(
    "rows,expected",
    [
        (
            "time,text\n2020-03-01,a\n2022-12-31,b\n",
            {"firstYear": 2020, "lastYear": 2022},
        ),
        ("text\na\n", {"firstYear": None, "lastYear": None}),
    ],
)
def test_csv_years(tmp_path, rows, expected):
    p = tmp_path / "m.csv"
    p.write_text(rows)
    args = SimpleNamespace(csv=True, csv_file_path=str(p))
    assert get_chat_years.main(args) == expected
