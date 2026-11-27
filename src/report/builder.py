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


CONTEXT_HELP = (
    "Add a line under a message with the spec's top-level `context:` map, "
    "keyed by the message's date and time:\n"
)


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
        self.context = {str(k): str(v) for k, v in (spec.get("context") or {}).items()}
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
            "player_cards": self.slide_person_cards,
            "by_year": self.slide_by_year,
            "habits": self.slide_habits,
            "top_conversations": self.slide_top_conversations,
            "conversation_starters": self.slide_conversation_starters,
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
        number_format = entry.get("number_format", "General")
        if entry.get("normalize"):  # each line as % of its own total
            series = {
                k: [100 * (x or 0) / (sum(v_ or 0 for v_ in v) or 1) for x in v]
                for k, v in series.items()
            }
            if number_format == "General":
                number_format = '0"%"'
        slide = self._base(entry)
        box = self.deck.content_box(Inches(1.9 if entry.get("subtitle") else 1.6))
        if entry.get("caption"):
            box = (box[0], box[1], box[2], box[3] - Inches(0.8))
        if entry.get("chart") == "column" and len(series) == 1:
            values = next(iter(series.values()))
            if number_format == "General":
                number_format = "#,##0" if max(values, default=0) >= 100 else "0.0"
            self.deck.bar_chart(
                slide,
                result["labels"],
                values,
                box,
                horizontal=False,
                number_format=number_format,
            )
        else:
            self.deck.line_chart(
                slide,
                result["labels"],
                series,
                box,
                title=entry.get("chart_title", entry["category"]),
                number_format=number_format,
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
    def _message_block(
        self,
        slide,
        row,
        box,
        quote_size=22,
        meta_size=16,
        big=False,
        name="Message",
        show_sender=True,
        limit=220,
    ):
        """One message: quote (or its photo) plus sender, date and reactions."""
        counts = Counter(t for _, t in (row["reactions_per_user"] or []))
        reacts = "  ".join(
            f"{REACTION_EMOJI.get(t, t)} {c}" for t, c in counts.most_common()
        )
        when = row["time"].strftime("%b %-d")
        left, top, width, height = box
        photo = attachment_image(row, self.asset_dir)
        if photo:
            # photo on the left (half the slide when big), text beside it
            img_w = int(width * 0.5) if big else int(height * 1.4)
            self.deck.image(
                slide,
                photo,
                (left, top + Inches(0.05), img_w, height - Inches(0.1)),
            )
            gap = Inches(0.3)
            left, width = left + img_w + gap, width - img_w - gap
            quote_size = min(quote_size, 32)
        if photo and not big:
            limit = min(limit, 60)  # caption sits beside a thumbnail
        quote = message_preview(row, limit, by_hand=not photo)
        if not is_attachment(row) and not quote.startswith("🔗"):
            quote = f"“{quote}”"
        meta = f"{when}   ·   {reacts}"
        if show_sender:
            meta = f"— {self.names(row['sender'])}, {meta}"
        key = row["time"].strftime("%Y-%m-%d %H:%M")
        paras = [
            {"text": quote, "size": quote_size, "bold": True},
            {
                "text": meta,
                "size": meta_size,
                "color": self.theme.muted,
                "space_before": 12 if big else 4,
            },
        ]
        context = self.context.get(key)
        if context:
            paras.append(
                {
                    "text": context,
                    "size": meta_size + (2 if big else 1),
                    "italic": True,
                    "color": self.theme.accent,
                    "space_before": 8 if big else 2,
                }
            )
        self.deck.text(
            slide,
            (left, top, width, height),
            paras,
            anchor=MSO_ANCHOR.MIDDLE if big else MSO_ANCHOR.TOP,
            name=name,
        )
        preview = message_preview(row, 50, by_hand=False)
        return f"   {key}: {self.names(row['sender'])}: {preview}" + (
            f"  → {context}" if context else ""
        )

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
        quote_size = 40 if n == 1 else 22 if n <= 3 else 18
        keys = []
        for i, (_, row) in enumerate(top.iterrows()):
            keys.append(
                self._message_block(
                    slide,
                    row,
                    (left, int(top_ + i * per), width, int(per)),
                    quote_size=quote_size,
                    meta_size=22 if n == 1 else 16,
                    big=n == 1,
                    name=f"Message {i + 1}",
                )
            )
        self._caption(slide, entry, values)
        self._notes(
            slide,
            entry,
            window,
            "Ranked by total reactions"
            + (f" of type '{rtype}'" if rtype else "")
            + ".\n\n"
            + CONTEXT_HELP
            + "\n".join(keys),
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

    # -------------------------------------------------------------- players
    DEFAULT_STATS = [
        "messages",
        "days_active",
        "reactions_sent",
        "reactions_received",
        "reactions_per_message",
        "participation_rate",
        "conversations_started",
        "conversation_value",
    ]

    def _player_stats(self, window, scoring) -> Dict[str, dict]:
        """name -> {stat key: (label, value, higher_is_better)} for every member."""
        totals = self._members_table("messages_sent", window)
        received = self._members_table("reactions_received", window)
        sent = self._members_table("reaction", window)
        part = self._members_table("participation", window)
        days = self.data.days_active(window)
        convs = self.data.conversations(window, **scoring)
        started = convs.groupby("starter")["score"].agg(["count", "sum", "median"])
        started = started.reindex(self.data.members).fillna(0)
        n_days = len(self.data.daily_counts(window))
        stats = {
            "messages": (
                "Messages",
                totals["Total messages (excluding reactions)"],
                "{:,.0f}",
            ),
            "days_active": ("Days active", days, "{:,.0f}" + f" of {n_days}"),
            "reactions_sent": (
                "Reactions sent",
                sent[resolve_column(sent, "Reactions sent")],
                "{:,.0f}",
            ),
            "reactions_received": (
                "Reactions received",
                received["Total reactions received"],
                "{:,.0f}",
            ),
            "reactions_per_message": (
                "Reactions / message",
                received["Reactions received per message"],
                "{:.2f}",
            ),
            "participation_rate": (
                "Participation rate",
                part["Participation rate"],
                "{:.1f}%",
            ),
            "conversations_started": (
                "Conversations started",
                started["count"],
                "{:,.0f}",
            ),
            "conversation_value": (
                "Conversation value started",
                started["sum"],
                "{:,.0f}",
            ),
            "median_conversation": (
                "Median conversation started",
                started["median"],
                "{:.1f}",
            ),
        }
        habits = self._habits(window)
        stats["peak_hour"] = ("Peak hour", habits["Peak hour"], None)
        stats["busiest_day"] = ("Busiest day", habits["Busiest day"], None)
        stats["late_night"] = (
            "Late-night share",
            habits["Late night"].astype(float),
            "{:.1f}%",
        )
        try:
            cva = self._members_table("cva_plus", window)
            stats["cva"] = ("CVA+", cva.iloc[:, 0], "{:.1f}")
        except Exception:
            pass
        return stats

    def slide_person_cards(self, entry, window):
        """One 'player card' per member: a stat grid with ranks, plus top moments."""
        scoring = self._scoring(entry)
        stats = self._player_stats(window, scoring)
        keys = [k for k in entry.get("stats", self.DEFAULT_STATS) if k in stats]
        n_moments = int(entry.get("moments", 3))
        originals = self.data.originals_with_reactions(window)
        per_person = entry.get("people", {}) or {}
        n_members = len(self.data.members)

        for member in self.data.members:
            display = self.names(member)
            override = per_person.get(display, per_person.get(member, {})) or {}
            if override.get("skip"):
                continue
            values = {"name": display}
            title = override.get("title", entry.get("title", "{name}"))
            slide = self._base(
                {"title": title, "subtitle": override.get("subtitle")}, values
            )
            left, right = self.deck.split(0.46)

            # stat grid: two columns, value big, "#rank" beside it
            cols, rows = 2, -(-len(keys) // 2)
            cell_w, cell_h = left[2] // cols, left[3] // max(rows, 1)
            for i, key in enumerate(keys):
                label, series, fmt = stats[key]
                value = series.get(member, 0)
                if fmt is None:  # descriptive stat (e.g. peak hour): no rank
                    value_text, rank_text = str(value), ""
                else:
                    rank = int(
                        series.rank(method="min", ascending=False).get(member, 0)
                    )
                    value_text = fmt.format(value)
                    rank_text = f"#{rank} of {n_members} {MEDALS.get(rank, '')}"
                self.deck.text(
                    slide,
                    (
                        left[0] + (i % cols) * cell_w,
                        left[1] + (i // cols) * cell_h,
                        cell_w - Inches(0.15),
                        cell_h,
                    ),
                    [
                        {"text": label, "size": 14, "color": self.theme.muted},
                        {
                            "text": value_text,
                            "size": 26,
                            "bold": True,
                            "space_before": 2,
                        },
                        {
                            "text": rank_text.rstrip(),
                            "size": 13,
                            "color": self.theme.accent,
                        },
                    ],
                    name=f"Stat: {label}",
                )

            # top moments on the right, blurb underneath
            blurb = override.get("caption", entry.get("caption"))
            blurb_h = Inches(1.2) if blurb else 0
            mine = originals[originals["sender"] == member]
            best = mine[mine["reaction_count"] > 0].sort_values(
                ["reaction_count", "time"], ascending=[False, True]
            )
            best = best.head(n_moments)
            label_h = Inches(0.45)
            self.deck.text(
                slide,
                (right[0], right[1], right[2], label_h),
                [{"text": "Top moments", "size": 14, "color": self.theme.muted}],
                name="Top moments label",
            )
            area_h = right[3] - label_h - blurb_h
            per = area_h // max(len(best), 1) if len(best) else area_h
            moment_keys = []
            for i, (_, row) in enumerate(best.iterrows()):
                moment_keys.append(
                    self._message_block(
                        slide,
                        row,
                        (right[0], right[1] + label_h + i * per, right[2], per),
                        quote_size=18 if n_moments > 1 else 24,
                        meta_size=13,
                        name=f"Moment {i + 1}",
                        show_sender=False,
                        limit=110 if n_moments > 1 else 200,
                    )
                )
            if blurb:
                self.deck.text(
                    slide,
                    (right[0], right[1] + right[3] - blurb_h, right[2], blurb_h),
                    [fill_template(blurb, values)],
                    size=20,
                    anchor=MSO_ANCHOR.BOTTOM,
                    name="Blurb",
                )
            self._notes(
                slide,
                {**override, "title": fill_template(title, values)},
                window,
                CONTEXT_HELP + "\n".join(moment_keys) if moment_keys else "",
            )

    # ---------------------------------------------------------------- habits
    def _habits(self, window) -> pd.DataFrame:
        """Per member: when they send messages (reactions excluded)."""
        from src.functions.function import DAY_OF_WEEK_LABELS, HOUR_OF_DAY_LABELS

        df = self.data.window_df(window)
        df = df[~df["message_type"].isin(constants.REACTION_TYPES)]
        df = df[df["sender"].isin(self.data.members)]
        hour, dow = df["time"].dt.hour, df["time"].dt.dayofweek
        g = df.groupby("sender")
        total = g.size()
        rows = pd.DataFrame(
            {
                "Peak hour": hour.groupby(df["sender"]).agg(
                    lambda h: HOUR_OF_DAY_LABELS[h.value_counts().idxmax()]
                ),
                "Busiest day": dow.groupby(df["sender"]).agg(
                    lambda d: DAY_OF_WEEK_LABELS[d.value_counts().idxmax()]
                ),
                "Late night": (hour < 5).groupby(df["sender"]).sum() / total * 100,
                "Mornings": ((hour >= 5) & (hour < 9)).groupby(df["sender"]).sum()
                / total
                * 100,
                "Work hours": ((dow < 5) & (hour >= 9) & (hour < 17))
                .groupby(df["sender"])
                .sum()
                / total
                * 100,
                "Weekends": (dow >= 5).groupby(df["sender"]).sum() / total * 100,
            }
        )
        return rows.reindex(self.data.members)

    def slide_habits(self, entry, window):
        """Night owls, early birds, slackers: when each person texts."""
        frame = self._habits(window)
        rank_by = resolve_column(frame, entry.get("rank_by", "Late night"))
        frame = frame.sort_values(rank_by, ascending=False)
        places = podium(frame[rank_by].astype(float))
        values = place_values(
            [Placing(p.rank, self.names(p.name), p.value) for p in places]
        )
        frame.index = [self.names(m) for m in frame.index]
        if entry.get("columns"):
            frame = frame[[resolve_column(frame, c) for c in entry["columns"]]]
        entry = {
            "subtitle": "Late night 12–5am · Mornings 5–9am · Work hours Mon–Fri 9–5",
            **entry,
        }
        slide = self._base(entry, values, title_default="Night Owls & Early Birds")
        box = self.deck.content_box(Inches(1.9 if entry.get("subtitle") else 1.7))
        if entry.get("caption"):
            box = (box[0], box[1], box[2], box[3] - Inches(0.8))
        pct = [c for c in frame.columns if c not in ("Peak hour", "Busiest day")]
        self.deck.table(
            slide,
            frame,
            box,
            highlight=rank_by,
            font_size=entry.get("font_size"),
            formats={c: "{:.1f}%" for c in pct},
        )
        self._caption(slide, entry, values)
        self._notes(
            slide,
            entry,
            window,
            "Share of each person's own messages (reactions excluded).",
            values,
        )

    # -------------------------------------------------------------- by year
    def slide_by_year(self, entry, window):
        """One stat across years: group total (columns), per person (lines) or table."""
        first, last = entry.get("years", [2019, dt.date.today().year])
        years = list(range(int(first), int(last) + 1))
        function, column = entry["function"], entry["column"]
        mode = entry.get("mode", "individual")
        chart = entry.get("chart", "column" if mode == "group" else "line")
        data_end = self.data.df["time"].max()

        labels, per_year = [], []
        for year in years:
            w = Window(
                pd.Timestamp(f"{year}-01-01"),
                pd.Timestamp(f"{year}-12-31 23:59:59.999999"),
            )
            table = self._members_table(function, w)
            col = resolve_column(table, column)
            active = self._members_table("messages_sent", w)[
                "Total messages (excluding reactions)"
            ]
            values = table[col].where(active > 0)  # blank when someone wasn't around
            per_year.append(values)
            partial = data_end < w.end
            labels.append(f"{year}*" if partial else str(year))

        slide = self._base(entry)
        box = self.deck.content_box(Inches(1.9 if entry.get("subtitle") else 1.6))
        if entry.get("caption"):
            box = (box[0], box[1], box[2], box[3] - Inches(0.8))
        fmt = entry.get("number_format", "General")
        note = ""
        if labels and labels[-1].endswith("*"):
            note = f"* {years[-1]} so far (through {data_end.strftime('%b %-d')})."

        if mode == "group":
            totals = [float(v.sum()) for v in per_year]
            if fmt == "General":
                fmt = "#,##0" if max(totals, default=0) >= 100 else "0.0"
            if chart == "line":
                self.deck.line_chart(
                    slide,
                    labels,
                    {"Total": totals},
                    box,
                    title=entry.get("chart_title"),
                    legend=False,
                    number_format=fmt,
                )
            else:
                self.deck.bar_chart(
                    slide, labels, totals, box, horizontal=False, number_format=fmt
                )
        else:
            frame = pd.DataFrame(per_year, index=labels).T
            frame = frame.reindex(self.data.members)
            # the same stat over the whole span (a true overall share / rate,
            # not a sum of yearly percentages)
            span = Window(
                pd.Timestamp(f"{years[0]}-01-01"),
                pd.Timestamp(f"{years[-1]}-12-31 23:59:59.999999"),
            )
            span_table = self._members_table(function, span)
            total_label = entry.get("total_label", "Total")
            overall = span_table[resolve_column(span_table, column)].reindex(
                frame.index
            )
            order = entry.get("sort", "overall")
            sort_col = {"overall": total_label, "latest": labels[-1]}.get(order)
            if order == "overall":  # best across all years first
                frame = frame.loc[overall.sort_values(ascending=False).index]
            elif order == "latest":
                frame = frame.sort_values(labels[-1], ascending=False)
            if chart == "table" and entry.get("total", True):
                frame[total_label] = overall.reindex(frame.index)
            frame.index = [self.names(m) for m in frame.index]
            if entry.get("only"):
                frame = frame.loc[[n for n in frame.index if n in entry["only"]]]
            if chart == "table":
                self.deck.table(
                    slide,
                    frame,
                    box,
                    highlight=sort_col if sort_col in frame.columns else None,
                    font_size=entry.get("font_size"),
                    formats=(
                        {c: entry["format"] for c in frame.columns}
                        if entry.get("format")
                        else None
                    ),
                )
            else:
                self.deck.line_chart(
                    slide,
                    labels,
                    {name: row.tolist() for name, row in frame.iterrows()},
                    box,
                    title=entry.get("chart_title", column),
                    number_format=fmt,
                )
        self._caption(slide, entry, {})
        self._notes(slide, entry, window, note)

    # -------------------------------------------------------- conversations
    def _scoring(self, entry) -> dict:
        cfg = {
            **(self.spec.get("conversation_score") or {}),
            **(entry.get("scoring") or {}),
        }
        return {
            "minutes": int(cfg.get("minutes", 60)),
            "reaction_weight": float(cfg.get("reaction_weight", 1.0)),
            "spread_power": float(cfg.get("spread_power", 1.0)),
        }

    def _score_note(self, scoring) -> str:
        return (
            "Conversation = messages with no gap longer than "
            f"{scoring['minutes']} min. Score = (messages + "
            f"{scoring['reaction_weight']:g} × reactions) × spread"
            + (f"^{scoring['spread_power']:g}" if scoring["spread_power"] != 1 else "")
            + ", where spread = effective number of people talking ÷ "
            f"{len(self.data.members)} (equals the head count when everyone talks "
            "equally, shrinks toward 1 when one or two people dominate)."
        )

    def slide_top_conversations(self, entry, window):
        scoring = self._scoring(entry)
        n = int(entry.get("n", 5))
        convs = self.data.conversations(window, **scoring).head(n)
        values = {}
        if len(convs):
            values = {"gold": self.names(convs.iloc[0]["starter"])}
        slide = self._base(entry, values, title_default="Conversations of the Year")
        summaries = {str(k): v for k, v in (entry.get("summaries") or {}).items()}
        rows = []
        for _, c in convs.iterrows():
            summary = summaries.get(
                c["start"].strftime("%Y-%m-%d %H:%M")
            ) or summaries.get(c["start"].strftime("%Y-%m-%d"))
            opener = message_preview(
                {"text": c["opener_text"], "type": c["opener_type"]},
                entry.get("opener_length", 44),
                by_hand=False,
            )
            rows.append(
                {
                    "When": c["start"]
                    .strftime("%b %-d, %-I:%M%p")
                    .replace("AM", "am")
                    .replace("PM", "pm"),
                    "Started by": self.names(c["starter"]),
                    "What happened": summary
                    or (
                        opener
                        if opener.startswith(("📷", "🎥", "🎙", "📎", "🔗"))
                        else f"“{opener}”"
                    ),
                    "Messages": int(c["messages"]),
                    "People": int(c["participants"]),
                    "Reactions": int(c["reactions"]),
                    "Score": float(c["score"]),
                }
            )
        frame = pd.DataFrame(rows).set_index("When") if rows else pd.DataFrame()
        box = self.deck.content_box(Inches(1.7))
        if entry.get("caption"):
            box = (box[0], box[1], box[2], box[3] - Inches(0.8))
        if len(frame):
            self.deck.table(
                slide,
                frame,
                box,
                highlight="Score",
                index_label="When",
                widths=[0.15, 0.11, 0.38, 0.1, 0.08, 0.1, 0.08],
                font_size=entry.get("font_size", 14),
            )
        self._caption(slide, entry, values)
        transcript_dir = self._write_transcripts(convs)
        jog = [
            f"Full transcripts: {transcript_dir}\n"
            "Add a line per conversation under `summaries:` in the spec, keyed by "
            "date + start time, e.g. 2026-03-14 18:30: game 7 meltdown\n"
        ]
        for _, c in convs.iterrows():
            length = c["end"] - c["start"]
            hours, mins = divmod(int(length.total_seconds() // 60), 60)
            msgs = self.data.conversation_messages(c["start"], c["end"])
            lines = "\n".join(
                f"   • {self.names(r['sender'])}: {message_preview(r, 110)} "
                f"({r['reaction_count']} reacts)"
                for _, r in msgs.iterrows()
            )
            jog.append(
                f"{c['start'].strftime('%Y-%m-%d %-I:%M%p')} – lasted {hours}h {mins}m, "
                f"{c['effective_participants']:.1f} effective people:\n{lines}"
            )
        self._notes(
            slide,
            entry,
            window,
            self._score_note(scoring) + "\n\nWhat happened:\n" + "\n".join(jog),
            values,
        )

    def _write_transcripts(self, convs) -> str:
        """Plain-text transcript per conversation, for writing summaries."""
        out_dir = os.path.join(self.base_dir, "build", "conversations")
        os.makedirs(out_dir, exist_ok=True)
        for _, c in convs.iterrows():
            df = self.data.originals_with_reactions(Window(c["start"], c["end"]))
            df = df.sort_values("time")
            lines = [
                f"Conversation starting {c['start']:%Y-%m-%d %H:%M} · "
                f"{int(c['messages'])} messages · {int(c['reactions'])} reactions · "
                f"score {c['score']:.1f}",
                f"summaries key: {c['start']:%Y-%m-%d %H:%M}",
                "",
            ]
            for _, r in df.iterrows():
                reacts = (
                    f"  [{r['reaction_count']} reacts]" if r["reaction_count"] else ""
                )
                lines.append(
                    f"{r['time']:%H:%M} {self.names(r['sender'])}: "
                    f"{message_preview(r, 10_000, by_hand=False)}{reacts}"
                )
            path = os.path.join(out_dir, f"{c['start']:%Y-%m-%d_%H%M}.txt")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines) + "\n")
        return os.path.normpath(out_dir)

    def slide_conversation_starters(self, entry, window):
        """Per person: how many conversations they started and how good they were."""
        scoring = self._scoring(entry)
        convs = self.data.conversations(window, **scoring)
        g = convs.groupby("starter")["score"]
        frame = pd.DataFrame(
            {
                "Started": g.size(),
                "Mean score": g.mean(),
                "Median score": g.median(),
                "Best": g.max(),
                "Total value": g.sum(),
            }
        ).reindex(self.data.members)
        frame["Share of value"] = (
            frame["Total value"] / frame["Total value"].sum() * 100
        )
        rank_by = resolve_column(frame, entry.get("rank_by", "Total value"))
        frame = frame.sort_values(rank_by, ascending=False)
        places = podium(frame[rank_by])
        values = place_values(
            [Placing(p.rank, self.names(p.name), p.value) for p in places]
        )
        frame.index = [self.names(m) for m in frame.index]
        if entry.get("columns"):
            frame = frame[[resolve_column(frame, c) for c in entry["columns"]]]
        slide = self._base(entry, values, title_default="Conversation Starters")
        box = self.deck.content_box(Inches(1.7))
        if entry.get("caption"):
            box = (box[0], box[1], box[2], box[3] - Inches(0.8))
        self.deck.table(
            slide,
            frame,
            box,
            highlight=rank_by,
            font_size=entry.get("font_size"),
            formats={
                "Started": "{:,.0f}",
                "Mean score": "{:.1f}",
                "Median score": "{:.1f}",
                "Best": "{:.1f}",
                "Total value": "{:,.0f}",
                "Share of value": "{:.1f}%",
                **(entry.get("formats") or {}),
            },
        )
        self._caption(slide, entry, values)
        self._notes(slide, entry, window, self._score_note(scoring), values)


def build_report(spec_path: str, output: Optional[str] = None, **kwargs) -> str:
    return ReportBuilder.from_file(spec_path, **kwargs).build(output)
