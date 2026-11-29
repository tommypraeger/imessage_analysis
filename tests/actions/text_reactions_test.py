import pandas as pd
import pytest

from src.utils.text_reactions import classify, find_text_reactions


@pytest.mark.parametrize(
    "text,kind",
    [
        ("lmaooo", "laugh"),
        ("LOL!!", "laugh"),
        ("😂😂", "laugh"),
        ("facts", "agree"),
        ("^", "agree"),
        ("🥹", "love"),
        ("LFG", "hype"),
        ("omg", "shock"),
        ("what time?", None),
        ("I think so", None),
    ],
)
def test_classify(text, kind):
    assert classify(text) == kind


def _chat(rows):
    t0 = pd.Timestamp("2026-01-01 12:00")
    df = pd.DataFrame(
        [
            {
                "time": t0 + pd.Timedelta(minutes=m),
                "sender": s,
                "text": text,
                "guid": g,
                "message_type": "text",
                "reaction_to": None,
                "replied_to": reply,
                "type": mime,
            }
            for m, s, text, g, reply, mime in rows
        ]
    )
    return df


def _added(df, **kw):
    return find_text_reactions(df, **kw)


def test_laugh_reacts_to_the_previous_persons_message():
    df = _chat(
        [
            (0, "A", "the dog ate my homework", "a1", None, "text/plain"),
            (1, "A", "again", "a2", None, "text/plain"),
            (2, "B", "lmao", "b1", None, "text/plain"),
        ]
    )
    found = _added(df)
    assert len(found) == 1
    row = found.iloc[0]
    assert (row["sender"], row["kind"], row["tapback"]) == ("B", "laugh", "laugh")
    assert (row["target_guid"], row["target_sender"], row["via"]) == (
        "a2",
        "A",
        "position",
    )


def test_too_late_or_own_message_is_not_a_reaction():
    df = _chat(
        [
            (0, "A", "big news", "a1", None, "text/plain"),
            (10, "B", "lol", "b1", None, "text/plain"),  # 10 min later
            (11, "B", "lol", "b2", None, "text/plain"),  # after their own message
        ]
    )
    assert _added(df).empty


def test_hype_counts_only_as_an_inline_reply():
    df = _chat(
        [
            (0, "A", "we won", "a1", None, "text/plain"),
            (1, "B", "scenes", "b1", None, "text/plain"),
            (2, "C", "insane", "c1", "a1", "text/plain"),
        ]
    )
    found = _added(df)
    assert list(found["sender"]) == ["C"]
    assert found.iloc[0]["tapback"] == "emphasize"
    assert found.iloc[0]["via"] == "reply"


def test_yes_answering_a_question_is_not_a_reaction():
    df = _chat(
        [
            (0, "A", "anyone around tonight?", "a1", None, "text/plain"),
            (1, "B", "yes", "b1", None, "text/plain"),
        ]
    )
    assert _added(df).empty


def test_media_replies_only_when_asked():
    df = _chat(
        [
            (0, "A", "look at this", "a1", None, "text/plain"),
            (1, "B", "￼", "b1", None, "image/gif"),
        ]
    )
    assert _added(df).empty
    found = _added(df, media=True, position_kinds=("media",))
    assert list(found["kind"]) == ["media"]
