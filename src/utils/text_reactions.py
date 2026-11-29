"""Find short typed reactions ("lmao", "facts", 🥹) and who they answer.

Some people react by tapping a tapback, others by typing. find_text_reactions()
lists the typed ones, for showing on their own (the report's text_reactions
slide); it doesn't change any data, so tapback-based stats are unaffected.

A message counts as a text reaction when it is:
- short (at most `max_words` words) and matches one of the word lists below,
  or is only emoji, or (with media=True) a bare photo/GIF;
- not a question (and agreement like "yes" doesn't count when it answers one);
- an inline reply to a message (within a day), or sent within `minutes` of
  someone else's message, which is the one it reacts to.

Hype, shock and other-emoji texts ("scenes", "wow", "disaster") are often about
something happening outside the chat (a game on TV) rather than the message
before them, so by default they only count as an inline reply, where the
target is explicit. `position_kinds` lists the kinds trusted by position alone.
"""

# kinds that reliably react to the message right before them
POSITION_KINDS = ("laugh", "love", "agree")

import re
from typing import Optional

import pandas as pd

from src.utils import constants

# reaction kind -> tapback type it counts as
KINDS = {
    "laugh": "laugh",
    "hype": "emphasize",
    "shock": "emphasize",
    "agree": "like",
    "love": "love",
    "emoji": "custom emoji",
    "media": "custom emoji",
}

_WORDS = {
    "laugh": [
        r"l+o+l+(?:o+l+)*",
        r"l+m+f*a+o+",
        r"(?:ha){2,}h?",
        r"hah+",
        r"(?:he){2,}",
        r"rofl",
        r"dead",
        r"i'?m dead",
        r"crying",
        r"i'?m crying",
    ],
    "hype": [
        r"lf+g+",
        r"let'?s+ go+",
        r"let'?s+ f\w*ing go+",
        r"scenes",
        r"sick",
        r"insane",
        r"w",
        r"huge",
        r"massive",
        r"goat",
        r"legend(?:ary)?",
        r"unreal",
        r"electric",
        r"yo+",
        r"so good",
        r"amazing",
        r"incredible",
    ],
    "shock": [
        r"o+m+g+",
        r"wo+w+",
        r"w(?:o|h)o+a+h*",
        r"jesus",
        r"holy (?:moly|shit|cow|crap)",
        r"holy",
        r"wtf",
        r"no way",
        r"what",
        r"bro+",
        r"oh (?:boy|no|god|my god)",
        r"disaster",
        r"yikes",
        r"oof+",
    ],
    "agree": [
        r"y+e+s+",
        r"yeah",
        r"yep",
        r"yup",
        r"facts",
        r"real",
        r"so real",
        r"true",
        r"so true",
        r"exactly",
        r"this",
        r"\^+",
        r"agreed?",
        r"100",
        r"correct",
        r"same",
        r"fr",
        r"right",
    ],
    "love": [
        r"a+w+",
        r"love (?:this|that|it)",
        r"rip",
        r"so cute",
        r"cute",
    ],
}
_PATTERNS = {
    kind: re.compile(r"^(?:" + "|".join(words) + r")$", re.I)
    for kind, words in _WORDS.items()
}
_EMOJI_LAUGH = set("😂🤣💀😭")
_EMOJI_HYPE = set("🔥🐐💯🙌👏🚀😤")
_EMOJI_SHOCK = set("😮😲😳🤯😱🫢🫨")
_EMOJI_LOVE = set("❤🥹🥰😍🫶💕😢🥲")
_EMOJI_AGREE = set("👍✅☝🤝")
_STRIP = re.compile(r"[\s!.,~*]+")
_EMOJI_ONLY = re.compile(r"^[^\w\s?]+$")


def classify(text: str) -> Optional[str]:
    """The reaction kind a short text expresses, or None."""
    t = _STRIP.sub(" ", str(text or "")).strip().lower()
    t = t.replace("￼", "").strip()
    if not t or t.endswith("?"):
        return None
    for kind, pattern in _PATTERNS.items():
        if pattern.match(t):
            return kind
    if _EMOJI_ONLY.match(t.replace(" ", "")):
        chars = set(t.replace(" ", "").replace("️", ""))
        for kind, pool in (
            ("laugh", _EMOJI_LAUGH),
            ("hype", _EMOJI_HYPE),
            ("shock", _EMOJI_SHOCK),
            ("love", _EMOJI_LOVE),
            ("agree", _EMOJI_AGREE),
        ):
            if chars & pool:
                return kind
        return "emoji"
    return None


def find_text_reactions(
    df: pd.DataFrame,
    minutes: float = 3,
    max_words: int = 3,
    media: bool = False,
    reply_hours: float = 24,
    position_kinds=POSITION_KINDS,
) -> pd.DataFrame:
    """One row per typed reaction: time, sender, text, kind (laugh, agree, …),
    tapback (the tapback type it's like), target_guid, target_sender, via
    ("reply" or "position"). Expects message_type mapped to names."""
    columns = [
        "time",
        "sender",
        "text",
        "kind",
        "tapback",
        "target_guid",
        "target_sender",
        "via",
    ]
    if df.empty or "guid" not in df.columns:
        return pd.DataFrame(columns=columns)
    mt = df["message_type"].astype(str)
    is_tapback = mt.isin(constants.REACTION_TYPES) | mt.str.startswith("removed")
    msgs = df[~is_tapback & df["sender"].notna()].sort_values("time", kind="stable")
    guids = msgs["guid"].astype(str).tolist()
    senders = msgs["sender"].tolist()
    times = msgs["time"].tolist()
    texts = msgs["text"].tolist() if "text" in msgs else [""] * len(msgs)
    types = msgs["type"].astype(str).tolist() if "type" in msgs else [""] * len(msgs)
    replied = (
        msgs["replied_to"].tolist() if "replied_to" in msgs else [None] * len(msgs)
    )
    position = {g: i for i, g in enumerate(guids)}
    window = pd.Timedelta(minutes=minutes)
    reply_window = pd.Timedelta(hours=reply_hours)

    rows = []
    for i, text in enumerate(texts):
        raw = "" if not isinstance(text, str) else text
        words = len(raw.replace("￼", " ").split())
        is_media = (
            types[i].startswith(("image", "video")) and not raw.replace("￼", "").strip()
        )
        if is_media:
            kind = "media" if media else None
        elif 0 < words <= max_words:
            kind = classify(raw)
        else:
            kind = None
        if kind is None:
            continue
        target, via = None, "reply"
        parent = replied[i]
        if isinstance(parent, str) and parent in position:
            j = position[parent]
            age = times[i] - times[j]
            if senders[j] != senders[i] and pd.Timedelta(0) <= age <= reply_window:
                target = j
        if target is None and kind in position_kinds:
            via = "position"
            j = i - 1
            # skip the reactor's own earlier messages (a burst) to find who they answer
            while j >= 0 and senders[j] == senders[i] and times[i] - times[j] <= window:
                j -= 1
            if j >= 0 and senders[j] != senders[i] and times[i] - times[j] <= window:
                target = j
        if target is None:
            continue
        # "yes" right after a question is an answer, not a reaction
        if kind == "agree" and str(texts[target] or "").strip().endswith("?"):
            continue
        rows.append(
            (
                times[i],
                senders[i],
                raw.strip(),
                kind,
                KINDS[kind],
                guids[target],
                senders[target],
                via,
            )
        )

    return pd.DataFrame(rows, columns=columns)
