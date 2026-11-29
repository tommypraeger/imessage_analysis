"""Data access for report generation.

Loads a chat's messages once, then runs the existing analysis Function classes
in-process (no Flask round trip) for any date window a slide asks for.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import io
import os
import re
import shutil
import sqlite3
import subprocess
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import numpy as np
import pandas as pd

from src import functions
from src.actions.analysis import analysis
from src.actions.analysis.scatter import run_scatter
from src.utils import constants, helpers
from src.utils.parse_args import get_analysis_args

# likes/dislikes are often votes ("👍 if you can hang friday"), not applause
DEFAULT_REACTION_WEIGHTS = {"like": 0.5, "dislike": 0.5}


def to_timestamp(value, end_of_day: bool = False) -> Optional[pd.Timestamp]:
    """Accept a YAML date, datetime, or 'YYYY-MM-DD' string."""
    if value is None or value == "":
        return None
    ts = pd.Timestamp(value)
    if end_of_day and ts == ts.normalize():
        ts = ts + pd.Timedelta(days=1) - pd.Timedelta(microseconds=1)
    return ts


def _argdate(ts: Optional[pd.Timestamp]) -> Optional[str]:
    return ts.strftime("%Y-%m-%d") if ts is not None else None


@dataclass
class Window:
    start: Optional[pd.Timestamp] = None
    end: Optional[pd.Timestamp] = None

    @classmethod
    def from_spec(cls, spec: dict, default: "Window | None" = None) -> "Window":
        default = default or cls()
        start = spec.get("from", spec.get("from_date"))
        end = spec.get("to", spec.get("to_date"))
        # "all_time: true" clears the report-level window
        if spec.get("all_time"):
            return cls()
        return cls(
            to_timestamp(start) if start is not None else default.start,
            to_timestamp(end, end_of_day=True) if end is not None else default.end,
        )

    def label(self) -> str:
        fmt = "%b %-d, %Y"
        if self.start is None and self.end is None:
            return "All time"
        start = self.start.strftime(fmt) if self.start is not None else "the beginning"
        end = self.end.strftime(fmt) if self.end is not None else "now"
        return f"{start} – {end}"


@dataclass
class ChatData:
    """All messages for one chat plus helpers to run analyses over date windows."""

    df: pd.DataFrame
    members: List[str]
    source_args: List[str] = field(default_factory=list)
    _cache: Dict[tuple, object] = field(default_factory=dict)

    # ------------------------------------------------------------------ loading
    @classmethod
    def load(cls, source: dict) -> "ChatData":
        """source: {name: Group Chat, group: true} or {csv: path/to/messages.csv}."""
        if source.get("csv"):
            base = ["--csv", "--csv-file-path", str(source["csv"])]
        else:
            base = ["--name", str(source["name"])]
            if source.get("group", True):
                base.append("--group")
        args = get_analysis_args(["--function", "messages_sent", "--table"] + base)
        try:
            df = analysis.build_df(args)
        except sqlite3.OperationalError as exc:
            raise SystemExit(
                f"Couldn't open the Messages database ({exc}).\n"
                "The app running this command needs Full Disk Access: run it from a "
                "terminal that has it (System Settings › Privacy & Security › "
                "Full Disk Access), or pass --csv <export.csv>."
            ) from exc
        df = cls._normalize_message_types(df)
        if "reaction_to" in df.columns:
            # CSVs read with keep_default_na=False hold "" for "not a reaction"
            df["reaction_to"] = df["reaction_to"].replace("", pd.NA)
        members = analysis.get_chat_members(df, args)
        exclude = set(source.get("exclude_members", []) or [])
        members = sorted(m for m in members if m not in exclude)
        return cls(df=df.reset_index(drop=True), members=members, source_args=base)

    @staticmethod
    def _normalize_message_types(df: pd.DataFrame) -> pd.DataFrame:
        if "message_type" not in df.columns:
            df["message_type"] = "text"
            return df
        # SQL / exported CSVs hold ints (2000 == love); fixtures may already hold strings
        mapped = df["message_type"].map(constants.MESSAGE_TYPES)
        df["message_type"] = mapped.fillna(df["message_type"].astype("string"))
        df["message_type"] = df["message_type"].fillna("").astype(str)
        df.loc[df["message_type"].isin(["", "nan", "<NA>"]), "message_type"] = "text"
        return df

    # ------------------------------------------------------------------ windows
    def window_df(self, window: Window) -> pd.DataFrame:
        df = self.df
        if window.start is not None:
            df = df[df["time"] >= window.start]
        if window.end is not None:
            df = df[df["time"] <= window.end]
        return df.copy()

    def _args(self, function: str, output: List[str], window: Window, extra: dict):
        argv = ["--function", function] + output + list(self.source_args)
        if window.start is not None:
            argv += ["--from-date", _argdate(window.start)]
        if window.end is not None:
            argv += ["--to-date", _argdate(window.end)]
        for key, val in (extra or {}).items():
            flag = f"--{key.replace('_', '-')}"
            if val is True:
                argv.append(flag)
            elif val is False or val is None:
                continue
            else:
                argv += [flag, str(val)]
        return get_analysis_args(argv)

    # ------------------------------------------------------------------ runners
    def table(
        self, function: str, window: Window, args: dict | None = None
    ) -> pd.DataFrame:
        """Run a Function in table mode; returns one row per member, indexed by name."""
        key = (
            "table",
            function,
            window.start,
            window.end,
            tuple(sorted((args or {}).items())),
        )
        if key not in self._cache:
            fn = functions.get_function_class_by_name(function)
            parsed = self._args(function, ["--table"], window, args)
            result, _ = fn.run(self.window_df(window), parsed, self.members)
            if "tableData" in result:
                raise ValueError(f"{function} returns a matrix; use a 'matrix' slide")
            self._cache[key] = pd.DataFrame(result).set_index("Names")
        return self._cache[key].copy()

    def graph(
        self,
        function: str,
        category: str,
        window: Window,
        interval: str = "month",
        individual: bool = False,
        args: dict | None = None,
    ) -> dict:
        fn = functions.get_function_class_by_name(function)
        output = ["--graph", "--category", category, "--graph-time-interval", interval]
        if individual:
            output.append("--graph-individual")
        parsed = self._args(function, output, window, args)
        result, _ = fn.run(self.window_df(window), parsed, self.members)
        return result

    def matrix(self, function: str, window: Window, args: dict | None = None) -> dict:
        fn = functions.get_function_class_by_name(function)
        parsed = self._args(function, ["--table"], window, args)
        result, _ = fn.run(self.window_df(window), parsed, self.members)
        return result["tableData"]

    def scatter_image(
        self, window: Window, args: dict, out_dir: str, rename=None
    ) -> str:
        """Render a scatter via the existing matplotlib pipeline; returns a copied PNG path.

        rename: optional callable mapping member names to display names for point labels.
        """
        parsed = self._args("messages_sent", ["--scatter"], window, args)
        df, members = self.window_df(window), list(self.members)
        if rename is not None:
            df["sender"] = df["sender"].map(
                lambda n: rename(n) if isinstance(n, str) else n
            )
            members = [rename(m) for m in members]
        with contextlib.redirect_stdout(io.StringIO()):  # hush "removing old image"
            result = run_scatter(df, parsed, members)
        if "errorMessage" in result:
            raise ValueError(result["errorMessage"])
        src = result["imagePath"].lstrip("/")
        os.makedirs(out_dir, exist_ok=True)
        dest = os.path.join(out_dir, os.path.basename(src))
        shutil.copyfile(src, dest)
        return dest

    # ------------------------------------------------------- report-only metrics
    def originals_with_reactions(self, window: Window) -> pd.DataFrame:
        key = ("originals", window.start, window.end)
        if key not in self._cache:
            df = self.window_df(window)
            # reactions that land in the window should count even if the
            # original message is older, so enrich using the full history
            enriched = helpers.add_reactions_for_each_message(self.df.copy())
            enriched = enriched[enriched["guid"].isin(df["guid"])]
            enriched = enriched[~enriched["message_type"].isin(["sticker"])]
            self._cache[key] = enriched
        return self._cache[key].copy()

    def top_messages(
        self,
        window: Window,
        n: int = 5,
        reaction_type: str | None = None,
        rank_by: str = "reactions",
        start: int = 1,
    ) -> pd.DataFrame:
        """Most-reacted messages, ranked #start .. #start+n-1.

        rank_by: "reactions" (total), or "variety" (number of different
        reaction types, ties broken by total reactions).
        """
        df = self.originals_with_reactions(window)
        if reaction_type:
            df["score"] = df["reactions_per_user"].apply(
                lambda rs: sum(1 for _, t in (rs or []) if t == reaction_type)
            )
        elif rank_by == "variety":
            df["score"] = df["reactions_per_user"].apply(
                lambda rs: len({t for _, t in (rs or [])})
            )
        else:
            df["score"] = df["reaction_count"]
        df = df[df["score"] > 0]
        df = df.sort_values(
            ["score", "reaction_count", "time"], ascending=[False, False, True]
        )
        df["rank"] = range(1, len(df) + 1)
        return df.iloc[start - 1 : start - 1 + n]

    def daily_counts(self, window: Window, metric: str = "messages") -> pd.Series:
        df = self.window_df(window)
        is_reaction = df["message_type"].isin(constants.REACTION_TYPES)
        df = df[is_reaction] if metric == "reactions" else df[~is_reaction]
        counts = df.groupby(df["time"].dt.normalize()).size()
        if window.start is not None or window.end is not None or len(counts):
            start = (
                window.start.normalize()
                if window.start is not None
                else counts.index.min()
            )
            end = (
                window.end.normalize() if window.end is not None else counts.index.max()
            )
            end = min(end, self.df["time"].max().normalize())
            counts = counts.reindex(pd.date_range(start, end, freq="D"), fill_value=0)
        return counts

    def days_active(self, window: Window) -> pd.Series:
        """Distinct calendar days each member sent anything (reactions count)."""
        df = self.window_df(window)
        days = df.groupby("sender")["time"].apply(lambda t: t.dt.normalize().nunique())
        return days.reindex(self.members, fill_value=0)

    def conversations(
        self,
        window: Window,
        minutes: int = constants.DEFAULT_CONVERSATION_STARTER_THRESHOLD_MINUTES,
        reply_hours: float = 24,
        size_power: float = 1.0,
        spread_power: float = 1.0,
        heat_power: float = 0.5,
        reaction_weights: Optional[Dict[str, float]] = None,
    ) -> pd.DataFrame:
        """One row per conversation that starts inside the window, with a score.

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
        """
        weights = dict(DEFAULT_REACTION_WEIGHTS)
        weights.update(reaction_weights or {})
        key = (
            "conversations",
            window.start,
            window.end,
            minutes,
            reply_hours,
            size_power,
            spread_power,
            heat_power,
            tuple(sorted(weights.items())),
        )
        if key in self._cache:
            return self._cache[key].copy()
        df = self.df.sort_values("time", kind="stable")
        mtype = df["message_type"].astype(str)
        is_reaction = mtype.isin(constants.REACTION_TYPES) | mtype.str.startswith(
            "removed"
        )
        msgs = df[~is_reaction & df["sender"].isin(self.members)]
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
            age = (
                msgs.loc[ok, "time"] - msgs.loc[parent_i.to_numpy(), "time"].to_numpy()
            )
            ok_age = (age >= pd.Timedelta(0)) & (age <= pd.Timedelta(hours=reply_hours))
            idx = parent_i[ok_age].index
            msgs.loc[idx, "credit"] = msgs.loc[
                parent_i[ok_age].to_numpy(), "conv"
            ].to_numpy()
        msgs["late_reply"] = msgs["credit"] != msgs["conv"]

        # reactions follow the message they react to
        reacts = df[
            mtype.isin(constants.REACTION_TYPES) & df["sender"].isin(self.members)
        ]
        if guid is not None:
            to_conv = pd.Series(msgs["credit"].to_numpy(), index=guid)
            to_conv = to_conv[~to_conv.index.duplicated()]
            r_conv = helpers.normalize_reaction_guid(reacts["reaction_to"]).map(to_conv)
            reacts = reacts.assign(conv=r_conv).dropna(subset=["conv"])
            reacts["conv"] = reacts["conv"].astype(int)
            reacts["weight"] = (
                reacts["message_type"].astype(str).map(weights).fillna(1.0)
            )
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
        out["reactions"] = (
            reacts.groupby("conv").size().reindex(out.index, fill_value=0)
        )
        weighted = (
            reacts.groupby("conv")["weight"].sum().reindex(out.index, fill_value=0)
        )

        def effective(counts):
            share = counts / counts.groupby(level=0).transform("sum")
            return np.exp(-(share * np.log(share)).groupby(level=0).sum())

        talk = msgs.groupby(["credit", "sender"]).size()
        talk.index.names = ["conv", "sender"]
        out["effective_participants"] = effective(talk).reindex(out.index)
        given = reacts.groupby(["conv", "sender"])["weight"].sum()
        involved = talk.add(0.5 * given, fill_value=0)
        out["spread"] = effective(involved).reindex(out.index) / max(
            len(self.members), 1
        )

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
        if window.start is not None:
            out = out[out["start"] >= window.start]
        if window.end is not None:
            out = out[out["start"] <= window.end]
        out = out.sort_values(["score", "start"], ascending=[False, True])
        out.attrs["cache_key"] = key
        self._cache[key] = out
        share = involved / involved.groupby(level=0).transform("sum")
        share = share[share.index.get_level_values(0).isin(out.index)]
        self._cache[("shares",) + key] = share.rename("share")
        return out.copy()

    def conversation_shares(self, window: Window, **scoring) -> pd.DataFrame:
        """Each member's share of each conversation in the window.

        A person's share is their messages + ½ × (weighted) reactions they gave,
        over everyone's, so it credits whoever carried the conversation rather
        than whoever happened to send the first message. Takes the same scoring
        options as conversations(). Columns: conversation, sender, share,
        score, value (= share × score).
        """
        convs = self.conversations(window, **scoring)
        share = self._cache[("shares",) + convs.attrs["cache_key"]].reset_index()
        share.columns = ["conversation", "sender", "share"]
        share = share[share["conversation"].isin(convs.index)]
        share["score"] = share["conversation"].map(convs["score"])
        share["value"] = share["share"] * share["score"]
        return share.reset_index(drop=True)

    def link_preview(self, row) -> Optional[dict]:
        """iMessage's saved link preview for a message: title, summary, url.

        Read from chat.db's payload_data on demand (CSV sources have none).
        For a tweet, title is "Name (@handle)" and summary is the tweet text.
        """
        guid = row.get("guid")
        if not guid or self.source_args[:1] == ["--csv"]:
            return None
        if ("link", guid) not in self._cache:
            self._cache[("link", guid)] = _read_link_preview(guid)
        return self._cache[("link", guid)]

    def conversation_messages(self, conv_start, conv_end, n: int = 5) -> pd.DataFrame:
        """Most-reacted messages inside one conversation's time span."""
        window = Window(conv_start, conv_end)
        df = self.originals_with_reactions(window)
        return df.sort_values(["reaction_count", "time"], ascending=[False, True]).head(
            n
        )

    def messages_on(self, day: dt.date, window: Window, n: int = 5) -> pd.DataFrame:
        day_ts = pd.Timestamp(day).normalize()
        df = self.originals_with_reactions(window)
        df = df[df["time"].dt.normalize() == day_ts]
        return df.sort_values("reaction_count", ascending=False).head(n)


ATTACHMENT_LABELS = {
    "image": "📷 a photo",
    "video": "🎥 a video",
    "audio": "🎙 a voice memo",
}


def is_attachment(row) -> bool:
    text = row.get("text")
    return not isinstance(text, str) or not text.replace("\ufffc", "").strip()


def message_preview(row, limit: int = 220, by_hand: bool = True) -> str:
    if is_attachment(row):
        kind = str(row.get("type") or "")
        return ATTACHMENT_LABELS.get(kind.split("/")[0], "📎 an attachment") + (
            " (add it by hand)" if by_hand else ""
        )
    text = row.get("text").replace("\ufffc", "").strip()
    link = re.fullmatch(r"https?://(?:www\.)?([^/\s]+)\S*", text)
    if link:
        return f"🔗 {link.group(1)} link"
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


# Formats python-pptx/PIL place directly; everything else (HEIC, TIFF...) goes via sips
_PLACEABLE = {".jpg", ".jpeg", ".png", ".gif", ".bmp"}


# e.g. iPhone "MPO" files are named .jpg but python-pptx refuses them
_PLACEABLE_FORMATS = {"JPEG", "PNG", "GIF", "BMP"}


def _image_format(path: str) -> Optional[str]:
    from PIL import Image

    try:
        with Image.open(path) as im:
            return im.format
    except OSError:
        return None


def _apply_orientation(path: str) -> None:
    """Rotate pixels to match the camera's EXIF orientation tag.

    Phones save photos unrotated plus a tag saying how to turn them; slide
    apps ignore the tag on embedded pictures, so bake the rotation in.
    """
    from PIL import Image, ImageOps

    try:
        with Image.open(path) as im:
            if im.getexif().get(0x0112, 1) in (None, 1) or im.format == "GIF":
                return
            fixed = ImageOps.exif_transpose(im)
            fmt = im.format
        fixed.save(path, format=fmt)
    except OSError:
        pass


def attachment_image(row, out_dir: str, max_px: int = 1600) -> Optional[str]:
    """Copy a message's photo into out_dir as a deck-friendly image.

    Returns None when the message has no image, the file isn't on this Mac
    (e.g. offloaded to iCloud), or it can't be converted.
    """
    kind = str(row.get("type") or "")
    src = row.get("attachment_path")
    if not kind.startswith("image/") or not isinstance(src, str) or not src:
        return None
    src = os.path.expanduser(src)
    if not os.path.isfile(src):
        return None
    os.makedirs(out_dir, exist_ok=True)
    stem = f"msg_{row.get('guid') or os.path.splitext(os.path.basename(src))[0]}"
    ext = os.path.splitext(src)[1].lower()
    try:
        if ext in _PLACEABLE and _image_format(src) in _PLACEABLE_FORMATS:
            dest = os.path.join(out_dir, stem + ext)
            shutil.copyfile(src, dest)
        else:
            dest = os.path.join(out_dir, stem + ".jpg")
            subprocess.run(
                ["sips", "-s", "format", "jpeg", "-Z", str(max_px), src, "--out", dest],
                check=True,
                capture_output=True,
            )
        _apply_orientation(dest)
        return dest
    except (OSError, subprocess.CalledProcessError):
        return None


def _read_link_preview(guid: str) -> Optional[dict]:
    import plistlib

    from src.utils import sql

    try:
        with sql._connect() as conn:
            found = conn.execute(
                "SELECT payload_data FROM message WHERE guid = ?", (guid,)
            ).fetchone()
    except sqlite3.Error:
        return None
    if not found or not found[0]:
        return None
    try:
        objs = plistlib.loads(found[0])["$objects"]
    except Exception:
        return None

    def resolve(v):
        v = objs[v.data] if isinstance(v, plistlib.UID) else v
        if isinstance(v, dict) and "NS.relative" in v:  # NSURL
            v = resolve(v["NS.relative"])
        return v if isinstance(v, str) else None

    for o in objs:
        if (
            isinstance(o, dict)
            and ("title" in o or "summary" in o)
            and ("URL" in o or "originalURL" in o)
        ):
            title = resolve(o.get("title")) or ""
            summary = resolve(o.get("summary")) or ""
            url = resolve(o.get("URL")) or resolve(o.get("originalURL"))
            # "Name (@handle)\n1.2K likes · 3 replies" -> "Name (@handle)"
            title = title.split("\n")[0].strip()
            title = re.sub(r" on (X|Twitter)$", "", title)
            summary = re.sub(r"\s*https://t\.co/\S+", "", summary).strip()
            if len(summary) > 1 and summary[0] in '“"' and summary[-1] in '”"':
                summary = summary[1:-1].strip()  # old tweets come pre-quoted
            return {
                "title": title,
                "summary": summary,
                "url": url,
                "site": resolve(o.get("siteName")),
            }
    return None
