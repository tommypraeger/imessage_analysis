import pandas as pd
import pytest

from src.utils import helpers

G1 = "C28C31A2-7398-45DA-8AFE-B1ABDEA01A12"
G2 = "2C0D041F-8262-448E-A978-48C9429AEFAE"


def make_df(rows):
    df = pd.DataFrame(
        rows, columns=["guid", "sender", "message_type", "reaction_to", "time"]
    )
    df["reaction_to"] = (
        df["reaction_to"].astype("object").where(df["reaction_to"].notna(), pd.NA)
    )
    df["time"] = pd.to_datetime(df["time"])
    return df


@pytest.mark.parametrize(
    "raw,expected_guid,expected_part",
    [
        (f"p:0/{G1}", G1, "0"),
        (f"p:1/{G1}", G1, "1"),
        (f"p:14/{G1}", G1, "14"),
        (f"p:a/{G1}", G1, "a"),
        (f"p:-1/{G1}", G1, "-1"),
        (f"bp:{G1}", G1, "balloon"),
        (G1, G1, None),
    ],
)
def test_normalize_and_part(raw, expected_guid, expected_part):
    s = pd.Series([raw])
    assert helpers.normalize_reaction_guid(s).iloc[0] == expected_guid
    part = helpers.reaction_part(s).iloc[0]
    if expected_part is None:
        assert pd.isna(part)
    else:
        assert part == expected_part


def test_reactions_on_text_after_attachment_count_toward_message():
    # Image + caption: reactions on the caption reference part 1.
    df = make_df(
        [
            (G1, "Tommy", "text", None, "2026-11-26 21:30:00"),
            ("r1", "A", "laugh", f"p:1/{G1}", "2026-11-26 21:31:00"),
            ("r2", "B", "love", f"p:1/{G1}", "2026-11-26 21:32:00"),
            ("r3", "C", "laugh", f"p:1/{G1}", "2026-11-26 21:33:00"),
        ]
    )
    out = helpers.add_reactions_for_each_message(df)
    assert len(out) == 1
    row = out.iloc[0]
    assert row["reaction_count"] == 3
    assert row["reactions_per_user"] == [("A", "laugh"), ("B", "love"), ("C", "laugh")]
    assert row["reaction_count_by_part"] == {"1": 3}


def test_reactions_split_across_parts_count_once_per_message():
    # Same person reacting to both the image and the text counts both reactions,
    # but the message itself is still one message.
    df = make_df(
        [
            (G1, "Tommy", "text", None, "2026-11-26 21:30:00"),
            ("r1", "A", "love", f"p:0/{G1}", "2026-11-26 21:31:00"),
            ("r2", "A", "laugh", f"p:1/{G1}", "2026-11-26 21:32:00"),
            ("r3", "B", "like", f"p:2/{G1}", "2026-11-26 21:33:00"),
        ]
    )
    out = helpers.add_reactions_for_each_message(df)
    assert len(out) == 1
    assert out.iloc[0]["reaction_count"] == 3
    assert out.iloc[0]["reaction_count_by_part"] == {"0": 1, "1": 1, "2": 1}


def test_link_preview_reactions_use_bp_prefix():
    df = make_df(
        [
            (G1, "Tommy", "text", None, "2026-11-26 21:30:00"),
            (G2, "A", "text", None, "2026-11-26 21:30:30"),
            ("r1", "A", "emphasize", f"bp:{G1}", "2026-11-26 21:31:00"),
            ("r2", "Tommy", "like", f"p:0/{G2}", "2026-11-26 21:32:00"),
        ]
    )
    out = helpers.add_reactions_for_each_message(df).set_index("guid")
    assert out.loc[G1, "reaction_count"] == 1
    assert out.loc[G1, "reaction_count_by_part"] == {"balloon": 1}
    assert out.loc[G2, "reaction_count"] == 1
    assert out.loc[G2, "reaction_count_by_part"] == {"0": 1}


def test_unreacted_message_has_empty_part_counts():
    df = make_df([(G1, "Tommy", "text", None, "2026-11-26 21:30:00")])
    out = helpers.add_reactions_for_each_message(df)
    assert out.iloc[0]["reaction_count"] == 0
    assert out.iloc[0]["reaction_count_by_part"] == {}


@pytest.mark.parametrize("prefix", ["p:1/", "p:3/", "bp:"])
def test_late_reaction_joins_parent_conversation(prefix):
    # Reaction arrives hours later, after a new conversation started; it should
    # still be assigned to the parent's conversation via any part prefix.
    df = make_df(
        [
            (G1, "Tommy", "text", None, "2026-11-26 09:00:00"),
            (G2, "A", "text", None, "2026-11-26 18:00:00"),
            ("r1", "B", "laugh", f"{prefix}{G1}", "2026-11-26 18:05:00"),
        ]
    )
    out = helpers.compute_conversation_columns(df, minutes_threshold=60)
    assert out["conversation number"].tolist() == [1, 2, 1]


def test_linked_non_tapback_rows_still_count_as_originals():
    # iMessage sets associated_message_guid (reaction_to) on game moves and
    # polls too; those are messages, and reactions on them must count.
    game, poll, text = "GAME-1", "POLL-1", "TEXT-1"
    df = make_df(
        [
            (text, "A", "text", None, "2026-01-01 12:00"),
            (game, "B", "game", f"p:0/{text}", "2026-01-01 12:01"),
            (poll, "B", "4000", f"p:0/{text}", "2026-01-01 12:02"),
            ("R1", "A", "love", f"p:0/{game}", "2026-01-01 12:03"),
            ("R2", "C", "laugh", f"p:0/{poll}", "2026-01-01 12:04"),
            ("R3", "C", "removed love", f"p:0/{text}", "2026-01-01 12:05"),
        ]
    )
    originals = helpers.add_reactions_for_each_message(df).set_index("guid")
    assert set(originals.index) == {text, game, poll}  # tapbacks excluded
    assert originals.loc[game, "reaction_count"] == 1
    assert originals.loc[poll, "reaction_count"] == 1
    assert originals.loc[text, "reaction_count"] == 0
