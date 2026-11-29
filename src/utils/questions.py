"""Find questions in a chat and who answers them first.

A message is a question when it has at least 2 words and either
- has a "?" ending a sentence ("who's the backup? Jameis?"), or
- starts like a question even without one: a helper verb plus a subject
  ("did anyone…", "are we…", "can i…"), a question word plus a verb ("why
  does…", "what happened…"), "when is/does…", or "anyone / wanna / any…".

Its answer is the first inline reply from someone else; failing that, the
first message from someone else within the next `max_ahead` messages and
`max_minutes` minutes.

Caveats: rhetorical questions count too, and in a busy chat the next person to
talk gets credit even if they're replying to something else.
"""

import re

import pandas as pd

from src.utils import constants

_SUBJ = (
    r"(?:i|you|u|we|they|he|she|it|anyone|anybody|someone|y'?all|ya|the|this|"
    r"that|these|those|there|ur|your|our|his|her|their)"
)
_AUX = r"(?:is|are|was|were|do|does|did|can|could|should|would|will|have|has)"
_WH = r"(?:who|what|where|why|which|how)(?:'s)?"
_STARTS = re.compile(
    "|".join(
        [
            rf"^{_AUX} {_SUBJ}\b",  # do we / are you / did u
            rf"^{_WH} (?:{_AUX}|r)\b",  # what is / why do / how does
            rf"^{_WH} {_SUBJ} {_AUX}\b",
            r"^when (?:is|are|does|do|did|will|was)\b",
            r"^(?:anyone|anybody|wanna|any)\b",
            r"^(?:who|what)(?:'s)? (?:up|happened|time)\b",
        ]
    )
)
_NOT = re.compile(
    r"^(?:what a|what an|how about that|who cares|how dare|what the (?:fuck|hell)|"
    r"why not\b)"
)
_HAS_Q = re.compile(r"\?(?:\s|$)")


def is_question(text) -> bool:
    t = str(text or "").replace("￼", "").strip()
    if len(t.split()) < 2 or "http" in t:
        return False
    if _HAS_Q.search(t):
        return True
    low = t.lower().replace("’", "'")
    return bool(_STARTS.search(low)) and not _NOT.search(low)


def find_questions(
    df: pd.DataFrame, members=None, max_ahead: int = 3, max_minutes: float = 5
) -> pd.DataFrame:
    """One row per question: time, asker, text, guid, answered_by (or None),
    answer_minutes. Expects message_type mapped to names."""
    columns = ["time", "asker", "text", "guid", "answered_by", "answer_minutes"]
    if df.empty:
        return pd.DataFrame(columns=columns)
    mt = df["message_type"].astype(str)
    keep = ~mt.isin(constants.REACTION_TYPES) & ~mt.str.startswith("removed")
    if members is not None:
        keep &= df["sender"].isin(list(members))
    msgs = df[keep & df["sender"].notna()].sort_values("time", kind="stable")
    if "guid" in msgs:
        msgs = msgs.drop_duplicates("guid")
    msgs = msgs.reset_index(drop=True)
    senders, times = msgs["sender"].tolist(), msgs["time"].tolist()
    texts = msgs["text"].tolist()
    guids = msgs["guid"].astype(str).tolist() if "guid" in msgs else [""] * len(msgs)
    first_reply = {}
    if "replied_to" in msgs:
        for i, parent in enumerate(msgs["replied_to"].tolist()):
            if isinstance(parent, str) and parent not in first_reply:
                first_reply.setdefault(parent, [])
            if isinstance(parent, str):
                first_reply[parent].append(i)
    window = pd.Timedelta(minutes=max_minutes)

    rows = []
    for i, text in enumerate(texts):
        if not is_question(text):
            continue
        asker, answer = senders[i], None
        for j in first_reply.get(guids[i], []):
            if senders[j] != asker:
                answer = j
                break
        if answer is None:
            for j in range(i + 1, min(i + 1 + max_ahead, len(msgs))):
                if times[j] - times[i] > window:
                    break
                if senders[j] != asker:
                    answer = j
                    break
        rows.append(
            (
                times[i],
                asker,
                str(text).strip(),
                guids[i],
                senders[answer] if answer is not None else None,
                (
                    (times[answer] - times[i]).total_seconds() / 60
                    if answer is not None
                    else None
                ),
            )
        )
    return pd.DataFrame(rows, columns=columns)
