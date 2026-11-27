"""Deterministic fake group chat for exercising the report generator.

Never uses real message data. Run directly to write a CSV you can feed to
`python -m src.report reports/example.yaml --csv <path>`.
"""

import sys

import numpy as np
import pandas as pd

MEMBERS = {
    # name: (relative chattiness, chance a message gets reacted to)
    "Avery Adams": (1.6, 0.20),
    "Blake Brown": (1.2, 0.15),
    "Casey Chen": (0.9, 0.30),
    "Drew Diaz": (0.6, 0.45),
    "Emery Evans": (0.5, 0.40),
    "Finley Fox": (0.8, 0.25),
}
WORDS = (
    "lol lmao bro no way that's crazy who is watching the game tonight dinner "
    "plans this weekend huge if true absolutely not respectfully disagree "
    "big W L take the boys are back sending a link check this out"
).split()
REACTIONS = [
    2000,
    2001,
    2002,
    2003,
    2004,
    2005,
]  # love like dislike laugh emphasize question
REACTION_P = [0.18, 0.30, 0.04, 0.33, 0.12, 0.03]


def make_chat(start="2025-01-01", end="2026-11-15", seed=7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    names = list(MEMBERS)
    weights = np.array([MEMBERS[n][0] for n in names])
    weights = weights / weights.sum()
    rows = []
    gid = 0
    for day in pd.date_range(start, end, freq="D"):
        burst = rng.random() < 0.03  # occasional huge day
        n_convos = rng.poisson(6 if burst else 1.4)
        for _ in range(n_convos):
            t = day + pd.Timedelta(minutes=int(rng.integers(8 * 60, 24 * 60 - 30)))
            for _ in range(int(rng.integers(2, 30 if burst else 14))):
                t += pd.Timedelta(seconds=int(rng.integers(5, 400)))
                sender = names[rng.choice(len(names), p=weights)]
                gid += 1
                guid = f"m{gid}"
                n_words = int(rng.integers(1, 18))
                text = " ".join(rng.choice(WORDS, n_words))
                is_link = rng.random() < 0.04
                if is_link:
                    text = f"https://example.com/{gid}"
                rows.append((t, sender, text, "text/plain", 0, guid, ""))
                if rng.random() < MEMBERS[sender][1] * (1.8 if burst else 1):
                    for reactor in rng.choice(
                        names, int(rng.integers(1, 4)), replace=False
                    ):
                        gid += 1
                        rt = int(rng.choice(REACTIONS, p=REACTION_P))
                        rows.append(
                            (
                                t + pd.Timedelta(seconds=30),
                                reactor,
                                f"Reacted to “{text[:20]}”",
                                "text/plain",
                                rt,
                                f"r{gid}",
                                f"p:0/{guid}",
                            )
                        )
    return pd.DataFrame(
        rows,
        columns=[
            "time",
            "sender",
            "text",
            "type",
            "message_type",
            "guid",
            "reaction_to",
        ],
    )


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "fake_chat.csv"
    make_chat().to_csv(out, index=False)
    print(f"wrote {out}")
