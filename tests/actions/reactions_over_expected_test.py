import numpy as np
import pandas as pd
import pytest

from src.utils.reactions_over_expected import reactions_over_expected


def _chat():
    """A texts a lot and reacts a lot; B and C text less and rarely react."""
    t0 = pd.Timestamp("2026-01-01 12:00")
    rows, i = [], 0

    def add(sender, mtype="text", to=None):
        nonlocal i
        i += 1
        rows.append(
            {
                "time": t0 + pd.Timedelta(minutes=i),
                "sender": sender,
                "message_type": mtype,
                "guid": f"g{i}",
                "reaction_to": to,
                "text": "x",
            }
        )
        return f"g{i}"

    for _ in range(6):
        a = add("A")
        add("B", "love", f"p:0/{a}")
    for _ in range(3):
        b = add("B")
        add("A", "laugh", f"p:0/{b}")
        add("C", "love", f"p:0/{b}")
    for _ in range(2):
        c = add("C")
        add("A", "like", f"p:0/{c}")
    df = pd.DataFrame(rows)
    df["reaction_to"] = df["reaction_to"].astype("object")
    return df


def test_without_audience_it_is_a_plain_trend_line():
    roe = reactions_over_expected(_chat(), ["A", "B", "C"], audience=0)
    t = roe.table
    assert (t["adjusted"] == t["actual"]).all()
    slope, intercept = np.polyfit(t["volume"], t["actual"], 1)
    assert t["expected"].to_numpy() == pytest.approx(
        slope * t["volume"].to_numpy() + intercept
    )


def test_audience_adjustment_lifts_the_heaviest_reactor():
    roe = reactions_over_expected(_chat(), ["A", "B", "C"], audience=1)
    t = roe.table
    # A gives the most reactions, so A's audience is the stingiest
    assert t.loc["A", "audience"] > 1 > t.loc["C", "audience"]
    assert t.loc["A", "adjusted"] > t.loc["A", "actual"]
    half = reactions_over_expected(_chat(), ["A", "B", "C"], audience=0.5).table
    assert half.loc["A", "audience"] == pytest.approx(t.loc["A", "audience"] ** 0.5)


def test_log_trend():
    roe = reactions_over_expected(_chat(), ["A", "B", "C"], fit="log")
    t = roe.table
    slope, intercept = np.polyfit(np.log(t["volume"]), t["adjusted"], 1)
    assert t["expected"].to_numpy() == pytest.approx(
        slope * np.log(t["volume"].to_numpy()) + intercept
    )
    assert roe.description.startswith("log trend")
    with pytest.raises(ValueError):
        reactions_over_expected(_chat(), ["A"], fit="cubic")


def test_series_volume_counts_runs_of_texts():
    # each person's texts come in one unbroken run (reactions don't split it)
    roe = reactions_over_expected(_chat(), ["A", "B", "C"], volume="series")
    assert roe.table["volume"].to_dict() == {"A": 1, "B": 1, "C": 1}
    assert roe.volume_label == "Message series"
    assert roe.y_label.startswith("Reactions received per series")
