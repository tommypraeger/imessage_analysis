"""Set-up man: credit for the message that teed up a reacted one.

When a message gets reactions, the person who set it up gets credit: the
message it's an inline reply to, or else the message right before it. The
set-up has to come from someone else and land within a few minutes of the
punchline (inline replies can be up to a day apart).

When the message right before is from the punchliner themself (a run of their
own texts), `--set-up-self` decides: "nobody" gives no credit, "last_other"
walks back to the last message from someone else.
"""

import pandas as pd

from src.functions import Function
from src.utils import helpers

SET_UPS_CATEGORY = "Set-ups"
SET_UP_VALUE_CATEGORY = "Set-up value"
SET_UP_LAUGHS_CATEGORY = "Laughs set up"
MESSAGES_CATEGORY = "Messages sent"
SET_UP_RATE_CATEGORY = "Set-up value per 100 messages"

# 😂 is the purest payoff of a set-up; ❤️ and 👍 rarely mean "nice set-up"
SET_UP_REACTION_WEIGHTS = {
    "laugh": 1.0,
    "emphasize": 0.5,
    "custom emoji": 0.5,
    "love": 0.25,
    "like": 0.25,
}
DEFAULT_SET_UP_MINUTES = 10
REPLY_HOURS = 24
SELF_SET_UP_RULES = ["nobody", "last_other"]


class SetUps(Function):
    @staticmethod
    def get_function_name():
        return "set_ups"

    @staticmethod
    def get_categories():
        return [
            SET_UPS_CATEGORY,
            SET_UP_VALUE_CATEGORY,
            SET_UP_LAUGHS_CATEGORY,
            MESSAGES_CATEGORY,
            SET_UP_RATE_CATEGORY,
        ]

    @staticmethod
    def get_categories_allowing_graph_total():
        return [SET_UPS_CATEGORY, SET_UP_VALUE_CATEGORY, SET_UP_LAUGHS_CATEGORY]

    @staticmethod
    def process_messages_df(df, args):
        rule = getattr(args, "set_up_self", None) or "nobody"
        minutes = getattr(args, "set_up_minutes", None)
        if minutes is None:
            minutes = DEFAULT_SET_UP_MINUTES
        originals = helpers.add_reactions_for_each_message(df)
        originals = originals[originals["sender"].notna()]
        return credit_set_ups(originals, rule=rule, minutes=minutes)

    @staticmethod
    def get_results(output_dict, df, args, member_name=None, time_period=None):
        if time_period is not None:
            df = df[df["time_period"] == time_period]
        if member_name is not None:
            df = df[df["sender"] == member_name]
        set_ups = int(df["set_ups"].sum())
        value = float(df["set_up_value"].sum())
        messages = len(df)
        output_dict[SET_UPS_CATEGORY].append(set_ups)
        output_dict[SET_UP_VALUE_CATEGORY].append(round(value, 2))
        output_dict[SET_UP_LAUGHS_CATEGORY].append(int(df["set_up_laughs"].sum()))
        output_dict[MESSAGES_CATEGORY].append(messages)
        output_dict[SET_UP_RATE_CATEGORY].append(
            round(100 * helpers.safe_divide(value, messages), 1)
        )


def credit_set_ups(
    originals: pd.DataFrame, rule: str = "nobody", minutes: float = 10
) -> pd.DataFrame:
    """originals (one row per real message, with reactions_per_user) plus
    set_ups / set_up_value / set_up_laughs on each set-up message, and
    set_up_by (row label of the set-up) on each reacted message."""
    if rule not in SELF_SET_UP_RULES:
        raise ValueError(f"set-up rule must be one of {SELF_SET_UP_RULES}")
    o = originals.sort_values("time", kind="stable").copy()
    labels = list(o.index)
    senders = o["sender"].tolist()
    times = o["time"].tolist()
    reactions = o["reactions_per_user"].tolist()
    value = [
        sum(SET_UP_REACTION_WEIGHTS.get(str(t), 0.0) for _, t in (rs or []))
        for rs in reactions
    ]
    laughs = [sum(1 for _, t in (rs or []) if t == "laugh") for rs in reactions]
    window = pd.Timedelta(minutes=minutes)
    reply_window = pd.Timedelta(hours=REPLY_HOURS)

    position = {}
    if "guid" in o:
        for i, g in enumerate(o["guid"].astype("string").tolist()):
            if g is not pd.NA and g not in position:
                position[g] = i
    replied = (
        o["replied_to"].astype("string").tolist()
        if "replied_to" in o
        else [pd.NA] * len(o)
    )

    def set_up_for(i):
        # an inline reply is set up by the message it answers
        parent = position.get(replied[i]) if replied[i] is not pd.NA else None
        if parent is not None and parent < i:
            if times[i] - times[parent] <= reply_window:
                return parent if senders[parent] != senders[i] else None
        j = i - 1
        while j >= 0 and times[i] - times[j] <= window:
            if senders[j] != senders[i]:
                return j
            if rule == "nobody":
                return None
            j -= 1
        return None

    count = [0] * len(o)
    credit = [0.0] * len(o)
    laughs_up = [0] * len(o)
    set_up_by = [None] * len(o)
    for i in range(len(o)):
        if value[i] <= 0:
            continue
        j = set_up_for(i)
        if j is None:
            continue
        count[j] += 1
        credit[j] += value[i]
        laughs_up[j] += laughs[i]
        set_up_by[i] = labels[j]
    o["set_ups"] = count
    o["set_up_value"] = credit
    o["set_up_laughs"] = laughs_up
    o["set_up_by"] = set_up_by
    return o
