import pandas as pd
import pytest

from src.utils import helpers

G1 = "C28C31A2-7398-45DA-8AFE-B1ABDEA01A12"


def make_df(rows):
    df = pd.DataFrame(
        rows, columns=["id", "sender", "message_type", "reaction_to", "time"]
    )
    df["reaction_to"] = (
        df["reaction_to"].astype("object").where(df["reaction_to"].notna(), pd.NA)
    )
    df["time"] = pd.to_datetime(df["time"])
    return df


def kept_ids(df):
    return helpers.drop_superseded_reactions(df)["id"].tolist()


def test_removed_reaction_is_dropped_but_removal_row_kept():
    df = make_df(
        [
            (1, "Tommy", "text", None, "2026-11-26 21:30:00"),
            (2, "A", "love", f"p:0/{G1}", "2026-11-26 21:31:00"),
            (3, "A", "removed love", f"p:0/{G1}", "2026-11-26 21:32:00"),
        ]
    )
    assert kept_ids(df) == [1, 3]


def test_changed_reaction_keeps_only_latest():
    df = make_df(
        [
            (1, "Tommy", "text", None, "2026-11-26 21:30:00"),
            (2, "A", "like", f"bp:{G1}", "2026-11-26 21:31:00"),
            (3, "A", "emphasize", f"bp:{G1}", "2026-11-26 21:31:02"),
        ]
    )
    assert kept_ids(df) == [1, 3]


def test_change_then_remove_old_type_keeps_new_reaction():
    # A change can emit "removed <old>" alongside the new reaction. With equal
    # timestamps, source order breaks the tie: like, removed like, emphasize ->
    # emphasize is the latest event and stands.
    df = make_df(
        [
            (1, "A", "like", f"p:0/{G1}", "2026-11-26 21:31:00"),
            (2, "A", "removed like", f"p:0/{G1}", "2026-11-26 21:31:01"),
            (3, "A", "emphasize", f"p:0/{G1}", "2026-11-26 21:31:01"),
        ]
    )
    assert kept_ids(df) == [2, 3]


def test_re_added_after_removal_counts():
    df = make_df(
        [
            (1, "A", "love", f"p:0/{G1}", "2026-11-26 21:31:00"),
            (2, "A", "removed love", f"p:0/{G1}", "2026-11-26 21:32:00"),
            (3, "A", "love", f"p:0/{G1}", "2026-11-26 21:33:00"),
        ]
    )
    assert kept_ids(df) == [2, 3]


def test_different_parts_and_reactors_are_independent():
    df = make_df(
        [
            (1, "A", "love", f"p:0/{G1}", "2026-11-26 21:31:00"),
            (2, "A", "laugh", f"p:1/{G1}", "2026-11-26 21:32:00"),
            (3, "B", "laugh", f"p:1/{G1}", "2026-11-26 21:33:00"),
            (4, "B", "removed laugh", f"p:0/{G1}", "2026-11-26 21:34:00"),
        ]
    )
    assert kept_ids(df) == [1, 2, 3, 4]


def test_unknown_sender_is_grouped_not_dropped():
    df = make_df(
        [
            (1, None, "love", f"p:0/{G1}", "2026-11-26 21:31:00"),
            (2, None, "removed love", f"p:0/{G1}", "2026-11-26 21:32:00"),
        ]
    )
    assert kept_ids(df) == [2]


def test_out_of_order_rows_use_time():
    df = make_df(
        [
            (1, "A", "removed love", f"p:0/{G1}", "2026-11-26 21:32:00"),
            (2, "A", "love", f"p:0/{G1}", "2026-11-26 21:31:00"),
        ]
    )
    assert kept_ids(df) == [1]


@pytest.mark.parametrize("add,remove", [(2000, 3000), (2003, 3003)])
def test_raw_integer_message_types(add, remove):
    df = make_df(
        [
            (1, "Tommy", 0, None, "2026-11-26 21:30:00"),
            (2, "A", add, f"p:0/{G1}", "2026-11-26 21:31:00"),
            (3, "A", remove, f"p:0/{G1}", "2026-11-26 21:32:00"),
        ]
    )
    assert kept_ids(df) == [1, 3]


def test_missing_columns_returns_unchanged():
    df = pd.DataFrame({"text": ["hi"], "sender": ["A"]})
    assert helpers.drop_superseded_reactions(df) is df
