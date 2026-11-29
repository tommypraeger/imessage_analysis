"""Reactions Received Over Expected (RROE): who gets more reactions than they "should".

Two things predict how many reactions a message gets besides how good it is:

- Volume: the more someone texts, the fewer reactions each message tends to
  get. A trend line fit across the chat captures how steep that is.
- Audience: nobody reacts to their own messages, so a heavy reactor's audience
  is missing its most generous member while everyone else's includes them.

RROE adjusts each person's reactions per message for their audience, fits a
trend of that against volume, and reports how far each person sits above or
below it. Shared by the website's scatter ("rroe" preset) and the report deck.
"""

from dataclasses import dataclass
from typing import Callable, Iterable, List, Optional

import numpy as np
import pandas as pd

from src.functions.definitions.message_series import (
    add_message_series_columns,
    message_series_count_by_sender,
)
from src.utils import helpers

VOLUMES = ("messages", "series")
FITS = ("linear", "log")


@dataclass
class RoE:
    table: pd.DataFrame  # index: member; volume, received, actual, audience,
    # adjusted, expected, over
    trend: Callable[[np.ndarray], np.ndarray]
    r2: float
    volume_label: str
    y_label: str
    description: str


def reactions_over_expected(
    df: pd.DataFrame,
    members: Iterable[str],
    volume: str = "messages",
    audience: float = 1.0,
    fit: str = "linear",
    minutes_threshold: Optional[int] = None,
) -> RoE:
    """
    volume:   "messages" or "series" (runs of texts from one person) on the x axis;
              reactions are counted per that unit on the y axis.
    audience: how much to correct for who can react to you, 0 (off) to 1 (fully).
    fit:      "linear" trend, or "log" (flattens out at high volume).
    """
    if volume not in VOLUMES:
        raise ValueError(f"volume must be one of {VOLUMES}")
    if fit not in FITS:
        raise ValueError(f"fit must be one of {FITS}")
    members = [m for m in members if isinstance(m, str)]
    originals = helpers.add_reactions_for_each_message(df)
    originals = originals[originals["sender"].isin(members)]

    if volume == "series":
        annotated = add_message_series_columns(
            df.copy(), minutes_threshold=minutes_threshold
        )
        counts = message_series_count_by_sender(annotated)
        units = pd.Series({m: float(counts.get(m, 0)) for m in members})
    else:
        units = originals.groupby("sender").size().reindex(members).fillna(0.0)
    received = originals.groupby("sender")["reaction_count"].sum()
    received = received.reindex(members).fillna(0.0)

    # reactions each person gave to other people's messages
    given = pd.Series(0.0, index=members)
    for sender, reactions in zip(originals["sender"], originals["reactions_per_user"]):
        for giver, _ in reactions if isinstance(reactions, list) else []:
            if giver != sender and giver in given.index:
                given[giver] += 1
    total_units = units.sum()
    # each giver's rate per unit others sent; your audience is everyone else's
    rate = given / (total_units - units).replace(0, np.nan)
    rate = rate.fillna(0.0)
    audience_rate = pd.Series({m: rate.drop(m).sum() for m in members})

    table = pd.DataFrame({"volume": units, "received": received})
    table = table[table["volume"] > 0]
    table["actual"] = table["received"] / table["volume"]
    aud = audience_rate.reindex(table.index)
    factor = (aud.mean() / aud.replace(0, np.nan)).fillna(1.0) ** float(audience)
    table["audience"] = factor
    table["adjusted"] = table["actual"] * factor

    x = table["volume"].to_numpy(float)
    y = table["adjusted"].to_numpy(float)
    if fit == "log":
        basis = np.log
    else:
        basis = lambda v: np.asarray(v, dtype=float)  # noqa: E731
    if len(table) >= 2 and np.unique(x).size > 1:
        slope, intercept = np.polyfit(basis(x), y, 1)
    else:
        slope, intercept = 0.0, float(y.mean()) if len(y) else 0.0

    def trend(v):
        return slope * basis(np.asarray(v, dtype=float)) + intercept

    table["expected"] = trend(x)
    table["over"] = table["adjusted"] - table["expected"]
    resid = ((y - table["expected"].to_numpy()) ** 2).sum()
    total = ((y - y.mean()) ** 2).sum() if len(y) else 0.0
    r2 = float(1 - resid / total) if total > 0 else 0.0

    unit = "message" if volume == "messages" else "series"
    parts: List[str] = [f"{'log ' if fit == 'log' else ''}trend vs {volume}"]
    if audience:
        parts.append(
            "audience-adjusted" if audience == 1 else f"audience-adjusted ×{audience:g}"
        )
    return RoE(
        table=table.sort_values("over", ascending=False),
        trend=trend,
        r2=r2,
        volume_label="Messages sent" if volume == "messages" else "Message series",
        y_label=(
            f"Reactions received per {unit}"
            + (" (audience-adjusted)" if audience else "")
        ),
        description=", ".join(parts),
    )
