"""Ranked highlights: the best conversations and the most-reacted messages.

Shared by the UI's Top Conversations / Top Messages analyses and the HTML
conversation export.
"""

from collections import Counter
from typing import Dict, Iterable, List, Optional

import pandas as pd

from src.utils import helpers
from src.utils.conversation_score import score_conversations

REACTION_EMOJI = {
    "love": "❤️",
    "like": "👍",
    "dislike": "👎",
    "laugh": "😂",
    "emphasize": "‼️",
    "question": "❓",
    "custom emoji": "✨",
}
TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def originals(df: pd.DataFrame) -> pd.DataFrame:
    """Real messages (no tapbacks or stickers), each with its reactions."""
    out = helpers.add_reactions_for_each_message(df)
    out = out[out["sender"].notna()]
    if "message_type" in out:
        out = out[out["message_type"].astype("string") != "sticker"]
    if "guid" in out:
        out = out.drop_duplicates("guid")
    return out.sort_values("time", kind="stable")


def reaction_summary(reactions) -> List[Dict]:
    counts = Counter(t for _, t in (reactions or []))
    return [
        {"type": t, "emoji": REACTION_EMOJI.get(t, t), "count": c}
        for t, c in counts.most_common()
    ]


def message_record(row) -> Dict:
    text = row.get("text")
    text = text.replace("￼", "").strip() if isinstance(text, str) else ""
    path = row.get("attachment_path")
    return {
        "guid": str(row.get("guid") or ""),
        "time": row["time"].strftime(TIME_FORMAT),
        "sender": str(row["sender"]),
        "text": text,
        "type": str(row.get("type") or "text/plain"),
        "hasAttachment": isinstance(path, str) and bool(path),
        "reactionCount": int(row.get("reaction_count") or 0),
        "reactions": reaction_summary(row.get("reactions_per_user")),
    }


def top_conversations(
    df: pd.DataFrame,
    members: Iterable[str],
    n: int = 10,
    minutes: Optional[int] = None,
) -> List[Dict]:
    """The n best conversations (size × spread × heat^¼), best first."""
    members = [str(m) for m in members]
    convs, _ = score_conversations(df, members, minutes=minutes)
    convs = convs.sort_values(["score", "start"], ascending=[False, True]).head(n)
    msgs = originals(df)
    out = []
    for rank, (_, c) in enumerate(convs.iterrows(), start=1):
        inside = msgs[(msgs["time"] >= c["start"]) & (msgs["time"] <= c["end"])]
        talkers = inside["sender"].value_counts()
        best = inside.sort_values("reaction_count", ascending=False, kind="stable")
        out.append(
            {
                "rank": rank,
                "start": c["start"].strftime(TIME_FORMAT),
                "end": c["end"].strftime(TIME_FORMAT),
                "starter": str(c["starter"]),
                "messages": int(c["messages"]),
                "reactions": int(c["reactions"]),
                "participants": [str(p) for p in talkers.index],
                "score": round(float(c["score"]), 1),
                "opener": message_record(inside.iloc[0]) if len(inside) else None,
                "bestMessage": (
                    message_record(best.iloc[0])
                    if len(best) and best.iloc[0]["reaction_count"] > 0
                    else None
                ),
            }
        )
    return out


def top_messages(
    df: pd.DataFrame, n: int = 10, rank_by: str = "reactions"
) -> List[Dict]:
    """The n most-reacted messages, best first.

    rank_by: "reactions" (total) or "variety" (different reaction kinds,
    ties broken by total). Ties keep the earlier message first.
    """
    msgs = originals(df)
    msgs = msgs[msgs["reaction_count"] > 0].copy()
    keys, ascending = ["reaction_count", "time"], [False, True]
    if rank_by == "variety":
        msgs["variety"] = msgs["reactions_per_user"].map(
            lambda rs: len({t for _, t in (rs or [])})
        )
        keys, ascending = ["variety"] + keys, [False] + ascending
    msgs = msgs.sort_values(keys, ascending=ascending, kind="stable").head(n)
    return [
        {"rank": rank, **message_record(row)}
        for rank, (_, row) in enumerate(msgs.iterrows(), start=1)
    ]


def messages_between(df: pd.DataFrame, start, end) -> pd.DataFrame:
    """Messages (with their reactions) sent from start through end."""
    msgs = originals(df)
    start, end = pd.Timestamp(start), pd.Timestamp(end)
    return msgs[(msgs["time"] >= start) & (msgs["time"] <= end)]
