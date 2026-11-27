"""Turn a YAML report spec into a .pptx deck.

Every slide entry has a ``type`` plus optional common keys:
  title, subtitle, caption, notes, skip, from/to/all_time (date window override)

Captions are templates: {gold} {silver} {bronze} (and {eff_gold} ... for the
efficiency podium) are replaced with the current winners, so your jokes survive
re-running the data. See reports/example.yaml for every slide type.
"""

from __future__ import annotations

import datetime as dt
import os
import re
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

import pandas as pd
import yaml
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

from src.report.data import (
    ChatData,
    Window,
    attachment_image,
    is_attachment,
    message_preview,
)
from src.report.render import MARGIN, Deck, Theme
from src.utils import constants

MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}
PLACE_KEYS = {1: "gold", 2: "silver", 3: "bronze"}
REACTION_EMOJI = {
    "love": "❤️",
    "like": "👍",
    "dislike": "👎",
    "laugh": "😂",
    "emphasize": "‼️",
    "question": "❓",
    "custom emoji": "✨",
}


# --------------------------------------------------------------------- helpers
class Names:
    """Display names: 'first' (default), 'full', or explicit overrides."""

    def __init__(self, mode="first", overrides: Optional[Dict[str, str]] = None):
        self.mode = mode
        self.overrides = overrides or {}

    def __call__(self, name: str) -> str:
        if name in self.overrides:
            return self.overrides[name]
        if self.mode == "first" and isinstance(name, str) and " " in name:
            return name.split(" ")[0]
        return name

    def frame(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        df.index = [self(n) for n in df.index]
        return df


def fill_template(text: Optional[str], values: Dict[str, str]) -> Optional[str]:
    """Replace {key} with values[key]; unknown keys are left untouched."""
    if not text:
        return text
    return re.sub(
        r"\{(\w+)\}", lambda m: str(values.get(m.group(1), m.group(0))), str(text)
    )


@dataclass
class Placing:
    rank: int
    name: str
    value: float


def podium(series: pd.Series, ascending=False, top=3) -> List[Placing]:
    """Competition ranking (1, 2, 2, 4) so ties share a medal."""
    series = series.dropna()
    ranks = series.rank(method="min", ascending=ascending)
    order = series.sort_values(ascending=ascending, kind="stable").index
    return [Placing(int(ranks[n]), n, series[n]) for n in order if ranks[n] <= top]


def placing_lines(places: List[Placing], size: int, value_fmt: Optional[str] = None):
    lines = []
    for p in places:
        medal = MEDALS.get(p.rank, "")
        value = f"  ({format(p.value, value_fmt)})" if value_fmt else ""
        lines.append(
            {
                "text": f"{p.rank}. {p.name}{medal}{value}",
                "size": size,
                "space_before": 6,
            }
        )
    return lines


def place_values(places: List[Placing], prefix="") -> Dict[str, str]:
    values = {}
    for i, p in enumerate(places[:3], start=1):
        values[f"{prefix}{PLACE_KEYS[i]}"] = p.name
        values[f"{prefix}{PLACE_KEYS[i]}_value"] = f"{p.value:,.4g}"
    return values


def resolve_column(df: pd.DataFrame, wanted: str) -> str:
    if wanted in df.columns:
        return wanted
    lowered = {c.lower(): c for c in df.columns}
    if wanted.lower() in lowered:
        return lowered[wanted.lower()]
    raise KeyError(
        f"Column '{wanted}' not found. Available: {', '.join(map(str, df.columns))}"
    )


# --------------------------------------------------------------------- builder
class ReportBuilder:
    def __init__(self, spec: dict, base_dir: str = ".", data: ChatData | None = None):
        self.spec = spec
        self.base_dir = base_dir
        self.report = spec.get("report", {})
        self.window = Window.from_spec(spec.get("window", {}) or {})
        names = spec.get("names", "first")
        if isinstance(names, dict):
            self.names = Names(names.get("mode", "first"), names.get("overrides"))
        else:
            self.names = Names(names)
        self.theme = Theme.from_spec(spec.get("theme"), base_dir)
        self.deck = Deck(self.theme)
        self.data = data or ChatData.load(self._resolve_source(spec.get("source", {})))
        self.asset_dir = os.path.join(base_dir, "build", "assets")
        self.renderers: Dict[str, Callable] = {
            "title": self.slide_title,
            "agenda": self.slide_agenda,
            "section": self.slide_section,
            "text": self.slide_text,
            "image": self.slide_image,
            "award": self.slide_award,
            "table": self.slide_table,
            "line_chart": self.slide_line_chart,
            "scatter": self.slide_scatter,
            "matrix": self.slide_matrix,
            "top_messages": self.slide_top_messages,
            "top_days": self.slide_top_days,
            "person_cards": self.slide_person_cards,
        }

    @classmethod
    def from_file(cls, path: str, **kwargs) -> "ReportBuilder":
        with open(path, encoding="utf-8") as fh:
            spec = yaml.safe_load(fh)
        return cls(spec, base_dir=os.path.dirname(os.path.abspath(path)), **kwargs)

    def _resolve_source(self, source: dict) -> dict:
        source = dict(source)
        if source.get("csv") and not os.path.isabs(source["csv"]):
            source["csv"] = os.path.join(self.base_dir, source["csv"])
        return source

    def _path(self, p: str) -> str:
        return os.path.normpath(
            p
            if os.path.isabs(p)
            else os.path.join(self.base_dir, os.path.expanduser(p))
        )

    # ------------------------------------------------------------------ build
    def build(self, output: Optional[str] = None) -> str:
        warnings = []
        for i, entry in enumerate(self.spec.get("slides", []), start=1):
            if entry.get("skip"):
                continue
            kind = entry.get("type")
            if kind not in self.renderers:
                raise ValueError(f"Slide {i}: unknown type '{kind}'")
            try:
                self.renderers[kind](entry, Window.from_spec(entry, self.window))
            except Exception as exc:  # keep going; leave a visible marker slide
                warnings.append(f"slide {i} ({kind}: {entry.get('title', '')}): {exc}")
                self._error_slide(entry, exc)
        out = output or self.report.get("output") or "build/report.pptx"
        out = self._path(out)
        notes_path = self.deck.save(out)
        if notes_path:
            print(f"📝 Speaker notes: {notes_path}")
        for w in warnings:
            print(f"⚠️  {w}")
        return out

    def _error_slide(self, entry, exc):
        slide = self.deck.new_slide()
        self.deck.title(slide, f"⚠️ {entry.get('title', entry.get('type'))}")
        self.deck.text(
            slide,
            self.deck.content_box(),
            [f"Could not build this slide: {exc}"],
            color="B91C1C",
        )

    # ------------------------------------------------------------------ common
    def _base(self, entry, values: Optional[Dict[str, str]] = None, title_default=""):
        values = values or {}
        slide = self.deck.new_slide()
        self.deck.title(
            slide,
            fill_template(entry.get("title", title_default), values),
            fill_template(entry.get("subtitle"), values),
        )
        return slide

    def _caption(self, slide, entry, values, box=None):
        caption = fill_template(entry.get("caption"), values)
        if not caption:
            return
        box = box or (
            MARGIN,
            self.deck.height - Inches(1.1),
            self.deck.width - 2 * MARGIN,
            Inches(0.8),
        )
        self.deck.text(
            slide, box, [caption], size=20, color=self.theme.muted, name="Caption"
        )

    def _notes(self, slide, entry, window: Window, extra: str = "", values=None):
        parts = [fill_template(entry.get("notes"), values or {}) or "", extra]
        if entry.get("type") not in ("title", "agenda", "section", "text", "image"):
            parts.append(f"Data window: {window.label()}")
        title = fill_template(entry.get("title", entry.get("type", "")), values or {})
        self.deck.notes(slide, "\n\n".join(p for p in parts if p), title)

    def _members_table(self, function, window, args=None) -> pd.DataFrame:
        return self.data.table(function, window, args)

    # ------------------------------------------------------------------ simple
    def slide_title(self, entry, window):
        slide = self.deck.new_slide()
        title = entry.get("title", self.report.get("title", "Wrapped"))
        subtitle = entry.get("subtitle", self.report.get("subtitle"))
        byline = entry.get("byline", self.report.get("byline"))
        paras = [{"text": title, "size": 60, "bold": True}]
        if subtitle:
            paras.append({"text": subtitle, "size": 30, "bold": True})
        self.deck.text(
            slide,
            (MARGIN, Inches(2.2), self.deck.width - 2 * MARGIN, Inches(2.6)),
            paras,
            anchor=MSO_ANCHOR.MIDDLE,
        )
        if byline:
            self.deck.text(
                slide,
                (MARGIN, Inches(6.3), Inches(8), Inches(0.6)),
                [byline],
                size=18,
                bold=True,
            )
        self._notes(slide, entry, window)

    def slide_agenda(self, entry, window):
        slide = self._base(entry, title_default="Program")
        items = entry.get("items")
        if not items:
            awards = [
                s.get("title", "")
                for s in self.spec.get("slides", [])
                if s.get("type") == "award" and not s.get("skip")
            ]
            items = [{"text": "Individual awards", "level": 0}]
            items += [{"text": a, "level": 1} for a in awards]
            items += [
                {"text": t, "level": 0}
                for t in entry.get("extra", ["Some other fun stuff"])
            ]
        # shrink text so long agendas still fit (~5.6in of usable height)
        base = max(14, min(24, int(5.6 * 72 / (len(items) * 1.25))))
        paras = []
        for item in items:
            if isinstance(item, str):
                item = {"text": item}
            level = item.get("level", 0)
            paras.append(
                {
                    "text": ("•  " if level == 0 else "◦  ") + item["text"],
                    "level": level,
                    "size": base - 2 if level else base,
                    "space_before": 0,
                }
            )
        self.deck.text(slide, self.deck.content_box(Inches(1.5)), paras)
        self._notes(slide, entry, window)

    def slide_section(self, entry, window):
        slide = self.deck.new_slide()
        paras = [{"text": entry.get("title", ""), "size": 54, "bold": True}]
        if entry.get("subtitle"):
            paras.append(
                {"text": entry["subtitle"], "size": 26, "color": self.theme.muted}
            )
        self.deck.text(
            slide,
            (MARGIN, Inches(2.4), self.deck.width - 2 * MARGIN, Inches(2.5)),
            paras,
            anchor=MSO_ANCHOR.MIDDLE,
        )
        self._notes(slide, entry, window)

    def slide_text(self, entry, window):
        slide = self._base(entry)
        paras = []
        for b in entry.get("bullets", []) or []:
            if isinstance(b, str):
                b = {"text": b}
            paras.append(
                {
                    "text": "•  " + b["text"],
                    "level": b.get("level", 0),
                    "size": b.get("size", 26),
                    "space_before": 8,
                }
            )
        if entry.get("body"):
            paras.append({"text": entry["body"], "size": 26})
        self.deck.text(slide, self.deck.content_box(Inches(1.8)), paras or [""])
        self._caption(slide, entry, {})
        self._notes(slide, entry, window)

    def slide_image(self, entry, window):
        slide = self._base(entry)
        box = self.deck.content_box(Inches(1.7))
        path = entry.get("path")
        if path and os.path.exists(self._path(path)):
            self.deck.image(slide, self._path(path), box)
        else:
            self.deck.placeholder(
                slide, box, f"Drop image here{f' ({path})' if path else ''}"
            )
        self._caption(slide, entry, {})
        self._notes(slide, entry, window)

    # ------------------------------------------------------------------ awards
    def slide_award(self, entry, window):
        fn = entry["function"]
        args = entry.get("args")
        table = self.names.frame(self._members_table(fn, window, args))
        volume_col = (
            resolve_column(table, entry.get("volume") or entry["rank_by"])
            if (entry.get("volume") or entry.get("rank_by"))
            else None
        )
        eff_col = (
            resolve_column(table, entry["efficiency"])
            if entry.get("efficiency")
            else None
        )
        ascending = bool(entry.get("ascending", False))
        top = int(entry.get("top", 3))

        eff_series = table[eff_col] if eff_col else None
        if eff_col and entry.get("min_messages"):
            totals = self.names.frame(self._members_table("messages_sent", window))
            count = totals[
                resolve_column(totals, "Total messages (excluding reactions)")
            ]
            eligible = count[count >= int(entry["min_messages"])].index
            eff_series = eff_series[eff_series.index.isin(eligible)]

        vol_places = podium(table[volume_col], ascending, top) if volume_col else []
        eff_places = (
            podium(eff_series, entry.get("efficiency_ascending", ascending), top)
            if eff_col
            else []
        )
        values = {**place_values(vol_places), **place_values(eff_places, "eff_")}
        if not vol_places and eff_places:
            values.update(place_values(eff_places))

        slide = self._base(entry, values)
        left, right = self.deck.split(entry.get("podium_width", 0.3))
        if entry.get("caption"):  # keep podium/table clear of the caption
            left = (*left[:3], left[3] - Inches(0.9))
            right = (*right[:3], right[3] - Inches(0.9))
        fmt = entry.get("show_values")
        paras = []
        if vol_places and eff_places:
            paras.append({"text": entry.get("volume_label", "Volume:"), "size": 22})
            paras += placing_lines(vol_places, 22, fmt)
            paras.append(
                {
                    "text": entry.get("efficiency_label", "Efficiency:"),
                    "size": 22,
                    "space_before": 18,
                }
            )
            paras += placing_lines(eff_places, 22, fmt)
        else:
            paras += placing_lines(vol_places or eff_places, 34, fmt)
        self.deck.text(slide, left, paras, anchor=MSO_ANCHOR.MIDDLE, name="Podium")

        if entry.get("table", True):
            cols = [resolve_column(table, c) for c in entry.get("columns", [])] or [
                c for c in [volume_col, eff_col] if c
            ]
            sort_col = volume_col or eff_col
            shown = table[cols].sort_values(sort_col, ascending=ascending)
            self.deck.table(slide, shown, right, highlight=sort_col)
        self._caption(slide, entry, values)
        extra = ""
        if entry.get("min_messages"):
            extra = f"Efficiency requires ≥ {entry['min_messages']} messages."
        self._notes(slide, entry, window, extra, values)

    # ------------------------------------------------------------------ tables
    def slide_table(self, entry, window):
        table = self.names.frame(
            self._members_table(entry["function"], window, entry.get("args"))
        )
        cols = [resolve_column(table, c) for c in entry.get("columns", [])] or list(
            table.columns
        )
        sort_by = (
            resolve_column(table, entry["sort_by"]) if entry.get("sort_by") else cols[0]
        )
        table = table[cols].sort_values(
            sort_by, ascending=bool(entry.get("ascending", False))
        )
        places = podium(table[sort_by], bool(entry.get("ascending", False)))
        values = place_values(places)
        slide = self._base(entry, values)
        box = self.deck.content_box(Inches(1.8))
        if entry.get("caption"):
            box = (box[0], box[1], box[2], box[3] - Inches(0.9))
        self.deck.table(slide, table, box, highlight=sort_by)
        self._caption(slide, entry, values)
        self._notes(slide, entry, window, values=values)

    def slide_matrix(self, entry, window):
        args = entry.get("args") or {
            "reaction_type": entry.get("reaction_type", "total")
        }
        data = self.data.matrix(entry.get("function", "reaction_flow"), window, args)
        headers = [self.names(h) for h in data["headers"]]
        df = pd.DataFrame(data["rows"], columns=headers).set_index(headers[0])
        df.index = [self.names(n) for n in df.index]
        slide = self._base(entry, title_default="Who Reacts to Whom")
        box = self.deck.content_box(Inches(1.8))
        self.deck.table(
            slide,
            df,
            box,
            index_label=entry.get("corner", "Reactor ↓ / Receiver →"),
            font_size=11,
        )
        self._caption(slide, entry, {})
        self._notes(slide, entry, window, "Rows = who reacted, columns = who received.")

    # ------------------------------------------------------------------ charts
    def slide_line_chart(self, entry, window):
        result = self.data.graph(
            entry["function"],
            entry["category"],
            window,
            interval=entry.get("interval", "month"),
            individual=bool(entry.get("individual", False)),
            args=entry.get("args"),
        )
        series = {}
        for ds in result["datasets"]:
            label = ds["label"]
            label = "Total" if label == constants.GRAPH_TOTAL_KEY else self.names(label)
            series[label] = ds["data"]
        only = entry.get("only")
        if only:
            series = {k: v for k, v in series.items() if k in only}
        slide = self._base(entry)
        box = self.deck.content_box(Inches(1.6))
        if entry.get("caption"):
            box = (box[0], box[1], box[2], box[3] - Inches(0.8))
        self.deck.line_chart(
            slide,
            result["labels"],
            series,
            box,
            title=entry.get("chart_title", entry["category"]),
            number_format=entry.get("number_format", "General"),
        )
        self._caption(slide, entry, {})
        self._notes(slide, entry, window)

    def slide_scatter(self, entry, window):
        args = dict(entry.get("args") or {})
        if entry.get("preset"):
            args["scatter_preset"] = entry["preset"]
        path = self.data.scatter_image(window, args, self.asset_dir, rename=self.names)
        slide = self._base(entry)
        left, top, width, height = self.deck.content_box(Inches(1.35))
        box = (left, top, width, height + Inches(0.35))
        if entry.get("caption"):
            box = (box[0], box[1], box[2], box[3] - Inches(0.8))
        self.deck.image(slide, path, box)
        self._caption(slide, entry, {})
        self._notes(slide, entry, window)

    # ------------------------------------------------------------- highlights
    def slide_top_messages(self, entry, window):
        n = int(entry.get("n", 3))
        rtype = entry.get("reaction_type")
        top = self.data.top_messages(window, n, rtype)
        values = {}
        if len(top):
            values = {"gold": self.names(top.iloc[0]["sender"])}
        slide = self._base(entry, values, title_default="Top Messages of the Year")
        left, top_, width, height = self.deck.content_box(Inches(1.7))
        if entry.get("caption"):
            height -= Inches(0.9)
        per = height / max(n, 1)
        for i, (_, row) in enumerate(top.iterrows()):
            counts = Counter(t for _, t in (row["reactions_per_user"] or []))
            reacts = "  ".join(
                f"{REACTION_EMOJI.get(t, t)} {c}" for t, c in counts.most_common()
            )
            when = row["time"].strftime("%b %-d")
            quote_size = 40 if n == 1 else 22 if n <= 3 else 18
            row_box = (left, int(top_ + i * per), width, int(per))
            photo = attachment_image(row, self.asset_dir)
            if photo:
                # photo on the left (whole slide for n == 1), text beside it
                img_w = int(width * 0.5) if n == 1 else int(per * 1.4)
                self.deck.image(
                    slide,
                    photo,
                    (
                        row_box[0],
                        row_box[1] + Inches(0.05),
                        img_w,
                        row_box[3] - Inches(0.1),
                    ),
                )
                gap = Inches(0.4)
                row_box = (
                    left + img_w + gap,
                    row_box[1],
                    width - img_w - gap,
                    row_box[3],
                )
                quote_size = min(quote_size, 32)
            self.deck.text(
                slide,
                row_box,
                [
                    {
                        "text": (
                            message_preview(row, by_hand=not photo)
                            if is_attachment(row)
                            else f"“{message_preview(row)}”"
                        ),
                        "size": quote_size,
                        "bold": True,
                    },
                    {
                        "text": f"— {self.names(row['sender'])}, {when}   ·   {reacts}",
                        "size": 22 if n == 1 else 16,
                        "color": self.theme.muted,
                        "space_before": 12 if n == 1 else 4,
                    },
                ],
                anchor=MSO_ANCHOR.MIDDLE if n == 1 or photo else MSO_ANCHOR.TOP,
                name=f"Message {i + 1}",
            )
        self._caption(slide, entry, values)
        self._notes(
            slide,
            entry,
            window,
            "Ranked by total reactions"
            + (f" of type '{rtype}'" if rtype else "")
            + ".",
            values,
        )

    def slide_top_days(self, entry, window):
        metric = entry.get("metric", "messages")
        n = int(entry.get("n", 3))
        labels = {str(k): v for k, v in (entry.get("labels") or {}).items()}
        counts = self.data.daily_counts(window, metric)
        top = counts.sort_values(ascending=False, kind="stable").head(n)

        slide = self._base(entry, title_default=f"Top Days ({metric})")
        left_box, right_box = self.deck.split(0.3)
        if entry.get("caption"):
            left_box = (*left_box[:3], left_box[3] - Inches(0.9))
            right_box = (*right_box[:3], right_box[3] - Inches(0.9))
        paras = []
        notes = []
        for i, (day, count) in enumerate(top.items(), start=1):
            key = day.strftime("%Y-%m-%d")
            label = labels.get(key, f"{count:,} {metric}  [what happened?]")
            paras.append(
                {
                    "text": f"{i}. {day.strftime('%b %-d')} – {label}",
                    "size": 20,
                    "space_before": 14,
                }
            )
            msgs = self.data.messages_on(day, window, n=entry.get("memory_joggers", 5))
            jog = "\n".join(
                f"   • {self.names(r['sender'])}: {message_preview(r, 120)} "
                f"({r['reaction_count']} reacts)"
                for _, r in msgs.iterrows()
            )
            notes.append(f"{key} ({count} {metric}):\n{jog}")
        self.deck.text(
            slide, left_box, paras, anchor=MSO_ANCHOR.MIDDLE, name="Top days"
        )
        self.deck.line_chart(
            slide,
            [d.strftime("%b %-d") for d in counts.index],
            {"Total": counts.tolist()},
            right_box,
            title=entry.get("chart_title", f"{metric.title()} per day"),
            legend=False,
        )
        self._caption(slide, entry, {})
        self._notes(
            slide,
            entry,
            window,
            "Most-reacted messages on each top day "
            "(to jog your memory):\n" + "\n".join(notes),
        )

    def slide_person_cards(self, entry, window):
        """One 'Wrapped' card per member, with optional personal notes."""
        totals = self._members_table("messages_sent", window)
        received = self._members_table("reactions_received", window)
        sent = self._members_table("reaction", window)
        originals = self.data.originals_with_reactions(window)
        cva = None
        if entry.get("include_cva", True):
            try:
                cva = self._members_table("cva_plus", window)
            except Exception:
                cva = None
        per_person = entry.get("people", {}) or {}
        msg_col = resolve_column(totals, "Total messages (excluding reactions)")
        rank = totals[msg_col].rank(method="min", ascending=False)
        rpm_col = resolve_column(received, "Reactions received per message")

        for member in self.data.members:
            display = self.names(member)
            override = per_person.get(display, per_person.get(member, {})) or {}
            if override.get("skip"):
                continue
            mine = originals[originals["sender"] == member]
            reactors = Counter(
                r
                for rs in mine["reactions_per_user"]
                for r, _ in (rs or [])
                if r != member
            )
            biggest_fan = self.names(reactors.most_common(1)[0][0]) if reactors else "—"
            reacts_given = self.data.window_df(window)
            reacts_given = reacts_given[
                (reacts_given["sender"] == member)
                & reacts_given["message_type"].isin(constants.REACTION_TYPES)
            ]
            fav = reacts_given["message_type"].value_counts()
            fav_react = (
                REACTION_EMOJI.get(fav.index[0], fav.index[0]) if len(fav) else "—"
            )
            best = mine.sort_values(
                ["reaction_count", "time"], ascending=[False, True]
            ).head(1)

            stats = [
                (
                    "Messages",
                    f"{int(totals.loc[member, msg_col]):,}  (#{int(rank[member])})",
                ),
                ("Reactions / message", f"{received.loc[member, rpm_col]:.2f}"),
                ("Reactions sent", f"{int(sent.loc[member, 'Reactions sent']):,}"),
                ("Go-to reaction", fav_react),
                ("Biggest fan", biggest_fan),
            ]
            if cva is not None and member in cva.index:
                stats.append(("CVA+", f"{cva.loc[member].iloc[0]:.1f}"))

            values = {"name": display}
            slide = self._base(
                {
                    "title": override.get("title", entry.get("title", "{name}")),
                    "subtitle": override.get("subtitle"),
                },
                values,
            )
            left, right = self.deck.split(0.42)
            paras = []
            for label, value in stats:
                paras.append(
                    {
                        "text": label,
                        "size": 16,
                        "color": self.theme.muted,
                        "space_before": 10,
                    }
                )
                paras.append({"text": value, "size": 28, "bold": True})
            self.deck.text(slide, left, paras, name="Stats")
            photo = (
                attachment_image(best.iloc[0], self.asset_dir) if len(best) else None
            )
            if photo:
                row = best.iloc[0]
                label_h, meta_h = Inches(0.5), Inches(0.5)
                blurb_h = (
                    Inches(1.7) if override.get("caption", entry.get("caption")) else 0
                )
                self.deck.text(
                    slide,
                    (right[0], right[1], right[2], label_h),
                    [{"text": "Top message", "size": 16, "color": self.theme.muted}],
                    name="Top message",
                )
                img_top = right[1] + label_h
                img_h = right[3] - label_h - meta_h - blurb_h
                pic = self.deck.image(
                    slide, photo, (right[0], img_top, right[2], img_h)
                )
                caption = (
                    "" if is_attachment(row) else f"“{message_preview(row, 60)}”  ·  "
                )
                self.deck.text(
                    slide,
                    (right[0], pic.top + pic.height + Inches(0.05), right[2], meta_h),
                    [
                        {
                            "text": f"{caption}{row['time'].strftime('%b %-d')} · "
                            f"{row['reaction_count']} reactions",
                            "size": 16,
                            "color": self.theme.muted,
                        }
                    ],
                    name="Top message details",
                )
            elif len(best):
                row = best.iloc[0]
                preview = message_preview(row, 150)
                self.deck.text(
                    slide,
                    (right[0], right[1], right[2], Inches(3.3)),
                    [
                        {"text": "Top message", "size": 16, "color": self.theme.muted},
                        {
                            "text": preview if is_attachment(row) else f"“{preview}”",
                            "size": 24 if len(preview) <= 90 else 20,
                            "bold": True,
                            "space_before": 6,
                        },
                        {
                            "text": f"{row['time'].strftime('%b %-d')} · {row['reaction_count']} reactions",
                            "size": 16,
                            "color": self.theme.muted,
                            "space_before": 6,
                        },
                    ],
                    name="Top message",
                )
            blurb = override.get("caption", entry.get("caption"))
            if blurb:
                self.deck.text(
                    slide,
                    (
                        right[0],
                        right[1] + right[3] - Inches(1.6),
                        right[2],
                        Inches(1.6),
                    ),
                    [fill_template(blurb, values)],
                    size=22,
                    anchor=MSO_ANCHOR.BOTTOM,
                    name="Blurb",
                )
            self._notes(
                slide,
                {
                    **override,
                    "title": fill_template(
                        override.get("title", entry.get("title", "{name}")), values
                    ),
                },
                window,
            )


def build_report(spec_path: str, output: Optional[str] = None, **kwargs) -> str:
    return ReportBuilder.from_file(spec_path, **kwargs).build(output)
