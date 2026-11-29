import pandas as pd
import pytest

from src.utils.questions import find_questions, is_question


@pytest.mark.parametrize(
    "text,expected",
    [
        ("who's the backup? Jameis?", True),
        ("Did you guys see the news?? insane", True),
        ("did anyone watch the game", True),
        ("are we doing this", True),
        ("why does he do that", True),
        ("what happened in the game", True),
        ("anyone around tonight", True),
        ("Why?", False),  # one word
        ("can't wait to see it", False),
        ("what a play", False),
        ("how I feel when this happens", False),
        ("will have to get to those", False),
        ("check this https://x.com/a?b=1", False),
    ],
)
def test_is_question(text, expected):
    assert is_question(text) is expected


def _chat(rows):
    t0 = pd.Timestamp("2026-01-01 12:00")
    return pd.DataFrame(
        [
            {
                "time": t0 + pd.Timedelta(minutes=m),
                "sender": s,
                "text": text,
                "guid": g,
                "message_type": "text",
                "replied_to": reply,
            }
            for m, s, text, g, reply in rows
        ]
    )


def test_inline_reply_wins_over_next_speaker():
    df = _chat(
        [
            (0, "A", "anyone around tonight?", "q1", None),
            (1, "B", "unrelated thing", "b1", None),
            (2, "C", "yeah me", "c1", "q1"),
        ]
    )
    q = find_questions(df)
    assert list(q["answered_by"]) == ["C"]


def test_next_speaker_within_window_answers():
    df = _chat(
        [
            (0, "A", "what time is it?", "q1", None),
            (1, "A", "like right now", "a2", None),
            (2, "B", "7", "b1", None),
            (20, "C", "did anyone eat?", "q2", None),
            (30, "D", "nope", "d1", None),  # 10 min later: too late
        ]
    )
    q = find_questions(df).set_index("guid")
    assert q.loc["q1", "answered_by"] == "B"
    assert pd.isna(q.loc["q2", "answered_by"])
