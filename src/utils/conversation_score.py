"""Split a chat into conversations and score them.

Shared by the report (src/report) and CVA+ (src/functions/definitions/cva_plus.py)
so both judge conversations the same way.
"""

from typing import Dict, Iterable, Optional, Tuple

import numpy as np
import pandas as pd

from src.utils import constants, helpers

# likes/dislikes are often votes ("👍 if you can hang friday"), not applause
DEFAULT_REACTION_WEIGHTS = {"like": 0.5, "dislike": 0.5}


def score_conversations(
    df: pd.DataFrame,
    members: Iterable[str],
    minutes: Optional[int] = None,
    reply_hours: float = 24,
    size_power: float = 1.0,
    spread_power: float = 1.0,
    heat_power: float = 0.25,
    reaction_weights: Optional[Dict[str, float]] = None,
) -> Tuple[pd.DataFrame, pd.Series]:
    """One row per conversation in df, with a score; plus each member's share.

    A conversation is a run of messages with no gap longer than `minutes`
    (same rule as the conversation_starter / participation functions). An
    inline reply sent within `reply_hours` of the message it answers counts
    toward that message's conversation instead, along with its reactions.

    score = size^size_power × spread^spread_power × heat^heat_power
      size   = messages + reactions ÷ that year's reactions per message
               (a reaction is worth more in a year the chat reacted less)
      spread = effective people involved ÷ chat members: exp(entropy) of
               each person's messages + ½ × reactions they gave. Equals the
               head count when everyone joins in equally, shrinks toward 1
               when one or two people dominate.
      heat   = reactions per message ÷ that year's rate, pulled toward 1 for
               short conversations (as if every one had 10 typical messages
               more), so a 5-message burst can't win on luck.
    Reactions in size, spread and heat count by `reaction_weights` (default:
    likes and dislikes ½, since they're often votes on a plan rather than a
    reaction to something good); the `reactions` column is the raw count.

    Returns (conversations, shares): conversations is indexed by
    conversation number; shares is indexed by (conversation, sender) and
    holds each person's messages + ½ × weighted reactions they gave, over
    everyone's (each conversation's shares sum to 1).
    """
    members = list(members)
    if minutes is None:
        minutes = constants.DEFAULT_CONVERSATION_STARTER_THRESHOLD_MINUTES
    weights = dict(DEFAULT_REACTION_WEIGHTS)
    weights.update(reaction_weights or {})
    df = df.sort_values("time", kind="stable")
    mtype = df["message_type"].astype(str)
    is_reaction = mtype.isin(constants.REACTION_TYPES) | mtype.str.startswith("removed")
    msgs = df[~is_reaction & df["sender"].isin(members)]
    msgs = msgs.drop_duplicates("guid") if "guid" in msgs else msgs
    msgs = msgs.reset_index(drop=True)
    gap = msgs["time"].diff()
    msgs["conv"] = (gap.isna() | (gap > pd.Timedelta(minutes=minutes))).cumsum()
    guid = msgs["guid"].astype(str) if "guid" in msgs else None

    # a reply within reply_hours counts toward the conversation it answers
    msgs["credit"] = msgs["conv"]
    if guid is not None and "replied_to" in msgs:
        pos = pd.Series(msgs.index, index=guid)
        pos = pos[~pos.index.duplicated()]
        replied = msgs["replied_to"].astype("string")
        parent = replied.map(pos)
        ok = parent.notna()
        parent_i = parent[ok].astype(int)
        age = msgs.loc[ok, "time"] - msgs.loc[parent_i.to_numpy(), "time"].to_numpy()
        ok_age = (age >= pd.Timedelta(0)) & (age <= pd.Timedelta(hours=reply_hours))
        idx = parent_i[ok_age].index
        msgs.loc[idx, "credit"] = msgs.loc[
            parent_i[ok_age].to_numpy(), "conv"
        ].to_numpy()
    msgs["late_reply"] = msgs["credit"] != msgs["conv"]

    # reactions follow the message they react to
    reacts = df[mtype.isin(constants.REACTION_TYPES) & df["sender"].isin(members)]
    if guid is not None:
        to_conv = pd.Series(msgs["credit"].to_numpy(), index=guid)
        to_conv = to_conv[~to_conv.index.duplicated()]
        r_conv = helpers.normalize_reaction_guid(reacts["reaction_to"]).map(to_conv)
        reacts = reacts.assign(conv=r_conv).dropna(subset=["conv"])
        reacts["conv"] = reacts["conv"].astype(int)
        reacts["weight"] = reacts["message_type"].astype(str).map(weights).fillna(1.0)
    else:
        reacts = reacts.iloc[0:0].assign(
            conv=pd.Series(dtype=int), weight=pd.Series(dtype=float)
        )

    own = msgs[~msgs["late_reply"]]  # where each conversation starts / ends
    first = own.drop_duplicates("conv", keep="first").set_index("conv")
    credited = msgs.groupby("credit")
    out = pd.DataFrame(
        {
            "start": own.groupby("conv")["time"].min(),
            "end": own.groupby("conv")["time"].max(),
            "starter": first["sender"],
            "opener_text": first["text"],
            "opener_type": first["type"] if "type" in first else None,
            "opener_guid": first["guid"] if "guid" in first else None,
            "messages": credited.size(),
            "participants": credited["sender"].nunique(),
            "late_replies": credited["late_reply"].sum(),
        }
    ).dropna(subset=["start"])
    out["reactions"] = reacts.groupby("conv").size().reindex(out.index, fill_value=0)
    weighted = reacts.groupby("conv")["weight"].sum().reindex(out.index, fill_value=0)

    def effective(counts):
        share = counts / counts.groupby(level=0).transform("sum")
        return np.exp(-(share * np.log(share)).groupby(level=0).sum())

    talk = msgs.groupby(["credit", "sender"]).size()
    talk.index.names = ["conv", "sender"]
    out["effective_participants"] = effective(talk).reindex(out.index)
    given = reacts.groupby(["conv", "sender"])["weight"].sum()
    involved = talk.add(0.5 * given, fill_value=0)
    out["spread"] = effective(involved).reindex(out.index) / max(len(members), 1)

    year = out["start"].dt.year
    by_year = out.assign(weighted=weighted).groupby(year)
    by_year = by_year[["weighted", "messages"]].sum()
    rate = year.map(
        (by_year["weighted"] / by_year["messages"]).where(lambda r: r > 0)
    ).fillna(1.0)
    prior = 10
    out["size"] = out["messages"] + weighted / rate
    out["heat"] = (weighted + prior * rate) / (rate * (out["messages"] + prior))
    out["score"] = (
        out["size"] ** size_power
        * out["spread"] ** spread_power
        * out["heat"] ** heat_power
    )
    out = out.rename_axis("conversation")
    share = involved / involved.groupby(level=0).transform("sum")
    share = share[share.index.get_level_values(0).isin(out.index)]
    return out, share.rename("share")
