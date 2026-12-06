"""Turn a YAML report spec into a .pptx deck.

Every slide entry has a ``type`` plus optional common keys:
  title, subtitle, caption, notes, skip, from/to/all_time (date window override)

Captions are templates: {gold} {silver} {bronze} (and {eff_gold} ... for the
efficiency podium) are replaced with the current winners, so your jokes survive
re-running the data. See reports/example.yaml for every slide type.
"""

from __future__ import annotations

import datetime as dt
import math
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
from src.report.render import MARGIN, VIDEO_MIME, Deck, Theme, dot_plot_image
from src.utils import constants

# a message that already opens with a quote mark isn't wrapped in another
QUOTE_MARKS = ("“", '"')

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
        self._photos: Dict[str, Optional[str]] = {}
        self.context = {str(k): str(v) for k, v in (spec.get("context") or {}).items()}
        self.renderers: Dict[str, Callable] = {
            "title": self.slide_title,
            "agenda": self.slide_agenda,
            "section": self.slide_section,
            "text": self.slide_text,
            "image": self.slide_image,
            "video": self.slide_image,
            "award": self.slide_award,
            "table": self.slide_table,
            "line_chart": self.slide_line_chart,
            "scatter": self.slide_scatter,
            "dot_plot": self.slide_dot_plot,
            "text_reactions": self.slide_text_reactions,
            "questions": self.slide_questions,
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
            slide,
            box,
            [caption],
            size=int(entry.get("caption_size", 20)),
            color=self.theme.muted,
            name="Caption",
        )

    def _notes(self, slide, entry, window: Window, extra: str = "", values=None):
        parts = [fill_template(entry.get("notes"), values or {}) or "", extra]
        if entry.get("type") not in (
            "title",
            "agenda",
            "section",
            "text",
            "image",
            "video",
        ):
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
        is_video = path and os.path.splitext(path)[1].lower() in VIDEO_MIME
        if path and os.path.exists(self._path(path)):
            if is_video:
                full = self._path(path)
                self.deck.video(slide, full, box, self._poster_frame(full))
            else:
                self.deck.image(slide, self._path(path), box)
        else:
            kind = "video" if is_video or entry.get("type") == "video" else "image"
            label = entry.get("placeholder") or (
                f"Drop {kind} here{f' ({path})' if path else ''}"
            )
            self.deck.placeholder(slide, box, label)
        self._caption(slide, entry, {})
        self._notes(slide, entry, window)

    def _poster_frame(self, video: str) -> Optional[str]:
        """A still from the video via macOS Quick Look, or None elsewhere."""
        import shutil
        import subprocess

        if not shutil.which("qlmanage"):
            return None
        out = os.path.join(self.asset_dir, "posters")
        os.makedirs(out, exist_ok=True)
        try:
            subprocess.run(
                ["qlmanage", "-t", "-s", "1280", "-o", out, video],
                capture_output=True,
                timeout=60,
            )
        except subprocess.TimeoutExpired:
            return None
        poster = os.path.join(out, os.path.basename(video) + ".png")
        return poster if os.path.exists(poster) else None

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
        # leaders: bold the best value in each column (true = every column, or
        # a list of columns; lowest wins for columns in `lower_is_better`)
        lower = {resolve_column(table, c) for c in entry.get("lower_is_better", [])}
        lead = entry.get("leaders")
        lead_cols = (
            [resolve_column(table, c) for c in lead]
            if isinstance(lead, list)
            else (cols if lead else [])
        )
        leaders = set()
        if lead_cols:
            for col in lead_cols:
                series = pd.to_numeric(table[col], errors="coerce")
                if series.notna().sum() < 2:
                    continue
                best = series.min() if col in lower else series.max()
                leaders |= {(i, col) for i, v in enumerate(series) if v == best}
        # short headers: {column: label}
        headers = {
            resolve_column(table, k): str(v)
            for k, v in (entry.get("headers") or {}).items()
        }
        formats = {
            resolve_column(table, k): str(v)
            for k, v in (entry.get("formats") or {}).items()
        }
        # a format can name other columns, even ones not shown:
        # "{:,.0f} · {Join rate (%):.0f}%" → "850 · 62%"
        full = self.names.frame(
            self._members_table(entry["function"], window, entry.get("args"))
        ).loc[table.index]
        text_cols = []
        for col, fmt in list(formats.items()):
            if re.search(r"\{[^}:!]+", fmt):
                table[col] = [
                    fmt.format(v, **row)
                    for v, row in zip(table[col], full.to_dict("records"))
                ]
                text_cols.append(headers.get(col, col))
                del formats[col]
        formats = {headers.get(k, k): v for k, v in formats.items()}
        table = table.rename(columns=headers)
        leaders = {(i, headers.get(c, c)) for i, c in leaders}
        sort_label = headers.get(sort_by, sort_by)
        slide = self._base(entry, values)
        box = self.deck.content_box(Inches(1.9 if entry.get("subtitle") else 1.8))
        if entry.get("caption"):
            box = (box[0], box[1], box[2], box[3] - Inches(0.9))
        # key: a small glossary under the table, one line per entry
        key = entry.get("key") or []
        if isinstance(key, str):
            key = [key]
        key_h = Inches(0.24) * len(key)
        if key:
            box = (box[0], box[1], box[2], box[3] - key_h - Inches(0.1))
        shape = self.deck.table(
            slide,
            table,
            box,
            highlight=sort_label,
            font_size=entry.get("font_size"),
            widths=entry.get("widths"),
            formats=formats or None,
            right_align=text_cols,
            emphasis=leaders - {(i, sort_label) for i in range(len(table))},
        )
        if key:
            self.deck.text(
                slide,
                (box[0], shape.top + shape.height + Inches(0.1), box[2], key_h),
                [
                    {"text": str(line), "size": 11, "color": self.theme.muted}
                    for line in key
                ],
                name="Key",
            )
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

    def slide_dot_plot(self, entry, window):
        """One dot per person: any two stats, with a trend line and how far
        each person sits above or below it (e.g. reactions over expected).

        compare: {from, to, label} adds an earlier timeframe: a faded dot per
        person with an arrow to where they are now (no trend line by default).
        Each axis may pass function options as args (e.g. {phrase: lol}).
        """
        import numpy as np

        def axis(spec, win=window):
            table = self._members_table(spec["function"], win, spec.get("args"))
            # phrase-style functions name columns after the search text; let the
            # spec use their generic name ("... the entered phrase")
            table = table.rename(
                columns=lambda c: re.sub(r'"[^"]*"', "the entered phrase", str(c))
            )
            column = resolve_column(table, spec["column"])
            return table[column].astype(float), spec.get("label") or column

        def period(win):
            if win.start is None or win.end is None:
                return "all time"
            if win.start.year == win.end.year:
                return str(win.start.year)
            return f"{win.start:%Y}–{win.end:%Y}"

        compare = entry.get("compare")
        earlier, earlier_frame, compare_note = None, None, ""
        if compare:
            before = Window.from_spec(compare)
            ex, _ = axis(entry["x"], before)
            ey, _ = axis(entry["y"], before)
            earlier_frame = pd.DataFrame({"x": ex, "y": ey}).dropna()
            earlier_frame = earlier_frame[earlier_frame.index.isin(self.data.members)]
            then = compare.get("label") or period(before)
            now = entry.get("label") or period(window)
            compare_note = f"faded = {then}  →  solid = {now}"
            entry = {**entry, "fit": entry.get("fit", False)}

        trend, how, chart_note = None, "", ""
        if entry.get("preset") == "rroe":
            from src.utils.reactions_over_expected import reactions_over_expected

            roe = reactions_over_expected(
                self.data.window_df(window),
                self.data.members,
                volume=entry.get("volume", "messages"),
                audience=float(entry.get("audience", 1.0)),
                fit=entry.get("trend", "linear"),
            )
            frame = roe.table.rename(columns={"volume": "x", "adjusted": "y"})
            trend, x_label, y_label = roe.trend, roe.volume_label, roe.y_label
            chart_note = f"{roe.description} · R² = {roe.r2:.2f}"
            entry = {
                **entry,
                "x": {"format": "{:,.0f}", **(entry.get("x") or {})},
                "y": {"format": "{:.2f}", **(entry.get("y") or {})},
            }
            x_label = entry["x"].get("label", x_label)
            y_label = entry["y"].get("label", y_label)
            how = (
                f"Reactions Received Over Expected: {roe.description} (R² {roe.r2:.2f}). "
                "Each person's reactions per "
                f"{'message' if entry.get('volume', 'messages') == 'messages' else 'series'}"
                " is scaled for how generous their audience is (nobody reacts to "
                "their own messages, so heavy reactors face a stingier crowd), then "
                "compared with the trend for how much they text."
            )
        else:
            xs, x_label = axis(entry["x"])
            ys, y_label = axis(entry["y"])
            frame = pd.DataFrame({"x": xs, "y": ys}).dropna()
            frame = frame[frame.index.isin(self.data.members)]
            fits = len(frame) >= 3 and frame["x"].nunique() > 1
            if entry.get("fit", True) and fits:
                slope, intercept = np.polyfit(frame["x"], frame["y"], 1)

                def trend(v, slope=float(slope), intercept=float(intercept)):
                    return slope * np.asarray(v, dtype=float) + intercept

                frame["expected"] = trend(frame["x"])
                frame["over"] = frame["y"] - frame["expected"]
                y, e = frame["y"], frame["expected"]
                total = ((y - y.mean()) ** 2).sum()
                r2 = 1 - ((y - e) ** 2).sum() / total if total > 0 else 0.0
                chart_note = f"trend line · R² = {r2:.2f}"
                how = (
                    f"Trend line: y = {slope:.6g} × x + {intercept:.4g} (least "
                    "squares). Above the line = more than expected."
                )
            frame = frame[frame.index.isin(self.data.members)]
        if trend is not None:
            frame = frame.sort_values("over", ascending=False)
        if earlier_frame is not None:
            earlier = {
                self.names(m): (r["x"], r["y"]) for m, r in earlier_frame.iterrows()
            }
            chart_note = " · ".join(p for p in (compare_note, chart_note) if p)
        values = {"gold": self.names(frame.index[0])} if len(frame) else {}
        slide = self._base(entry, values, title_default="Dot plot")
        top_y = Inches(1.9 if entry.get("subtitle") else 1.6)
        left, top, width, height = self.deck.content_box(top_y)
        if entry.get("caption"):
            height -= Inches(0.8)
        slug = re.sub(r"[^a-z0-9]+", "_", str(entry.get("title", "dots")).lower())
        path = dot_plot_image(
            [(self.names(m), r["x"], r["y"]) for m, r in frame.iterrows()],
            os.path.join(self.asset_dir, f"dot_plot_{slug.strip('_')}.png"),
            self.deck.theme,
            (width / 914400, height / 914400),
            x_title=x_label,
            y_title=y_label,
            trend=trend,
            residuals=bool(entry.get("residuals", True)) and trend is not None,
            x_format=entry["x"].get("format", "{:,.0f}"),
            y_format=entry["y"].get("format", "{:.2f}"),
            residual_format=entry.get("residual_format", "{:+.2f}"),
            note=(chart_note if entry.get("show_fit", True) else compare_note),
            earlier=earlier,
            identity=bool(entry.get("identity", False)),
            identity_label=entry.get("identity_label", "y = x"),
        )
        self.deck.image(slide, path, (left, top, width, height))
        self._caption(slide, entry, values)
        lines = [f"x = {x_label}; y = {y_label}"]
        if earlier_frame is not None:
            lines.append(f"Arrows: {compare_note.replace('  ', ' ')}")
            for m, r in frame.iterrows():
                if m in earlier_frame.index:
                    e = earlier_frame.loc[m]
                    lines.append(
                        f"   • {self.names(m)}: ({e['x']:.3g}, {e['y']:.3g}) → "
                        f"({r['x']:.3g}, {r['y']:.3g})"
                    )
        if trend is not None:
            lines.append(how)
            for m, r in frame.iterrows():
                lines.append(
                    f"   • {self.names(m)}: {r['y']:.3f} vs {r['expected']:.3f} "
                    f"expected ({r['over']:+.3f})"
                )
        self._notes(slide, entry, window, "\n".join(lines), values)

    def slide_text_reactions(self, entry, window):
        """Who reacts by typing ("lmao", "facts", 🥹) instead of tapping a tapback.

        Shown on its own; typed reactions never count as reactions elsewhere.
        """
        from src.utils.text_reactions import find_text_reactions

        df = self.data.window_df(window)
        members = list(self.data.members)
        found = find_text_reactions(df, media=bool(entry.get("media", False)))
        found = found[found["sender"].isin(members)]
        mt = df["message_type"].astype(str)
        tapbacks = df[mt.isin(constants.REACTION_TYPES)].groupby("sender").size()

        def go_to(texts):
            if not len(texts):
                return ""
            # "lmaoooo" and "LMAO" are the same reaction
            norm = texts.str.lower().str.strip(" !.")
            norm = norm.str.replace(r"(.)\1{2,}", r"\1", regex=True)  # lmaooo
            norm = norm.str.replace(r"(.)\1+$", r"\1", regex=True)  # lmaoo, yess
            return norm.value_counts().index[0]

        by = found.groupby("sender")
        kinds = found.pivot_table(
            index="sender", columns="kind", values="text", aggfunc="count"
        )
        frame = pd.DataFrame(index=members)
        frame["Typed"] = by.size()
        for label, cols in (
            ("Laughs", ["laugh"]),
            ("Agrees", ["agree"]),
            ("Love", ["love"]),
            ("Other", ["hype", "shock", "emoji", "media"]),
        ):
            present = [c for c in cols if c in kinds.columns]
            frame[label] = kinds[present].sum(axis=1) if present else 0
        frame["Tapbacks"] = tapbacks
        frame = frame.fillna(0).astype(int)
        total = frame["Typed"] + frame["Tapbacks"]
        frame["Typed %"] = (frame["Typed"] / total.replace(0, 1)) * 100
        frame["Received"] = (
            found.groupby("target_sender").size().reindex(members).fillna(0).astype(int)
        )
        frame["Go-to"] = [
            go_to(by.get_group(m)["text"]) if m in by.groups else "" for m in members
        ]

        rank_by = resolve_column(frame, entry.get("rank_by", "Typed"))
        frame = frame.sort_values(rank_by, ascending=False)
        places = podium(frame[rank_by].astype(float))
        values = place_values(
            [Placing(p.rank, self.names(p.name), p.value) for p in places]
        )
        frame.index = [self.names(m) for m in frame.index]
        if entry.get("columns"):
            frame = frame[[resolve_column(frame, c) for c in entry["columns"]]]
        slide = self._base(entry, values, title_default="Typed Reactions")
        box = self.deck.content_box(Inches(1.9 if entry.get("subtitle") else 1.7))
        if entry.get("caption"):
            box = (box[0], box[1], box[2], box[3] - Inches(0.8))
        self.deck.table(
            slide,
            frame,
            box,
            highlight=rank_by,
            font_size=entry.get("font_size"),
            formats={
                "Typed %": "{:.0f}%",
                **(entry.get("formats") or {}),
            },
            widths=(
                None
                if entry.get("columns")
                else [0.16, 0.09, 0.09, 0.09, 0.08, 0.08, 0.11, 0.1, 0.1, 0.1]
            ),
        )
        self._caption(slide, entry, values)
        lines = [
            "Typed reactions: a short text (3 words or fewer) reacting to someone "
            "else's message. Laughs (lmao, lol, 😂, 💀), agreement (facts, ^, yes — "
            "not when answering a question) and love (🥹, aww) count when sent within "
            "3 minutes of the other person's message; hype/shock/other emoji (LFG, "
            "wow, scenes) only as an inline reply, since in live chats they're usually "
            "about the game. Shown on this slide only — they don't count as reactions "
            "anywhere else. Typed % = typed ÷ (typed + tapbacks sent). Received = typed "
            "reactions to their messages. Go-to = their most common typed reaction.",
            "",
        ]
        for m in frame.index[:8]:
            member = next((x for x in members if self.names(x) == m), m)
            if member in by.groups:
                sample = by.get_group(member)["text"].head(5).tolist()
                lines.append(f"   • {m}: " + " / ".join(sample))
        self._notes(slide, entry, window, "\n".join(lines), values)

    def slide_questions(self, entry, window):
        """Who asks questions and who answers them first: an asker × answerer
        grid with totals, plus the method and caveats."""
        from src.utils.questions import find_questions

        members = list(self.data.members)
        q = find_questions(
            self.data.window_df(window),
            members,
            max_ahead=int(entry.get("max_ahead", 3)),
            max_minutes=float(entry.get("max_minutes", 5)),
        )
        asked = q.groupby("asker").size().reindex(members).fillna(0).astype(int)
        answered = q.dropna(subset=["answered_by"])
        got = answered.groupby("asker").size().reindex(members).fillna(0)
        # rows (and columns, so the blank diagonal lines up) follow rank_by,
        # and the ▼ / bold mark that same column
        rank_by = "Total" if str(entry.get("rank_by", "Asked")) == "Total" else "Asked"
        order = (got if rank_by == "Total" else asked).sort_values(
            ascending=False, kind="stable"
        )
        order = order.index.tolist()
        grid = pd.crosstab(answered["asker"], answered["answered_by"]).reindex(
            index=order, columns=order, fill_value=0
        )
        grid = grid.astype(float)
        for m in order:
            grid.loc[m, m] = float("nan")  # nobody answers themselves
        grid["Total"] = grid.sum(axis=1)
        grid["Asked"] = asked.reindex(order).astype(float)
        total = grid.sum(axis=0)
        grid.loc["Total"] = total
        names = {m: self.names(m) for m in order}
        grid = grid.rename(index=names, columns=names)
        grid.index.name = entry.get("corner", "Answerer →\nAsker ↓")

        rate = len(answered) / len(q) if len(q) else 0.0
        values = {}
        if len(q):
            top_asker = asked.idxmax()
            top_answerer = answered["answered_by"].value_counts().idxmax()
            values = {
                "asker": self.names(top_asker),
                "answerer": self.names(top_answerer),
                "questions": f"{len(q):,}",
                "rate": f"{rate:.0%}",
            }
        slide = self._base(entry, values, title_default="Questions")
        top_y = Inches(1.9 if entry.get("subtitle") else 1.6)
        left, top, width, height = self.deck.content_box(top_y)
        if entry.get("caption"):
            height -= Inches(float(entry.get("caption_height", 0.8)))
        cols = len(grid.columns) + 1
        first = 0.15
        widths = [first] + [(1 - first) / (cols - 1)] * (cols - 1)
        self.deck.table(
            slide,
            grid,
            (left, top, width, height),
            highlight=rank_by,
            index_label=grid.index.name,
            font_size=entry.get("font_size", 13),
            widths=widths,
            formats={c: "{:,.0f}" for c in grid.columns},
            bold_last_row=True,
        )
        self._caption(slide, entry, values)
        unanswered = len(q) - len(answered)
        lines = [
            f"{len(q):,} questions; {len(answered):,} answered ({rate:.0%}), "
            f"{unanswered:,} with no answer. Rows = who asked, columns = who answered "
            "first. Total = answered questions; Asked = all questions, answered or not.",
            "",
            "How questions are found: at least 2 words and either a “?” ending a "
            "sentence, or a question-style start without one — a helper verb plus "
            "a subject (“did anyone…”, “are we…”, “can i…”), a question word plus a "
            "verb (“why does…”, “what happened…”), “when is/does…”, or “anyone / "
            "wanna / any…”.",
            f"Answer: the first inline reply from someone else; otherwise whoever "
            f"else talks first within the next {int(entry.get('max_ahead', 3))} "
            f"messages and {entry.get('max_minutes', 5):g} minutes.",
            "Caveats: rhetorical questions count (“why would we root for Miami”); "
            "the next person to talk gets credit even if they're replying to "
            "something else; questions without a “?” that start like a statement "
            "are missed; about 1 in 7 question-style starts isn't really a question.",
        ]
        self._notes(slide, entry, window, "\n".join(lines), values)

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
    def _photo(self, row) -> Optional[str]:
        key = row.get("guid")
        if key not in self._photos:
            self._photos[key] = attachment_image(row, self.asset_dir)
        return self._photos[key]

    THUMB_W = Inches(1.4)  # thumbnail column in message lists
    THUMB_GAP = Inches(0.25)
    PHOTO_MIN_H = Inches(0.95)

    def _message_parts(
        self,
        row,
        quote_size=22,
        meta_size=16,
        big=False,
        show_sender=True,
        limit=100_000,
        rank: Optional[int] = None,
        with_year: bool = False,
    ) -> dict:
        """Paragraphs for one message: quote, details line, optional context."""
        counts = Counter(t for _, t in (row["reactions_per_user"] or []))
        reacts = "  ".join(
            f"{REACTION_EMOJI.get(t, t)} {c}" for t, c in counts.most_common()
        )
        when = row["time"].strftime("%b %-d, %Y" if with_year else "%b %-d")
        photo = self._photo(row)
        quote = message_preview(row, limit, by_hand=not photo)
        link = None
        if quote.startswith("🔗"):
            link = self.data.link_preview(row) or {}
            url = link.get("url") or str(row.get("text") or "").strip()
            if link.get("summary"):
                who = link.get("title") or link.get("site") or quote[2:]
                quote = f"🔗 {who}: “{link['summary']}”"
            link["url"] = url
        elif not is_attachment(row) and not quote.startswith(QUOTE_MARKS):
            quote = f"“{quote}”"
        meta = f"{when}   ·   {reacts}"
        if show_sender:
            meta = f"— {self.names(row['sender'])}, {meta}"
        if rank is not None:
            meta = f"#{rank}  {meta}"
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
        if link and link.get("url"):
            short = re.sub(r"^https?://(www\.)?", "", link["url"])
            paras.insert(
                1,
                {
                    "text": short if len(short) <= 70 else short[:69] + "…",
                    "size": max(meta_size - 2, 10),
                    "color": self.theme.accent,
                    "link": link["url"],
                    "space_before": 2,
                },
            )
        context = self.context.get(key)
        if context:
            paras.append(
                {
                    "text": context,
                    "size": meta_size + (2 if big else 1),
                    "italic": True,
                    "color": self.theme.accent,
                    "space_before": 8 if big else 3,
                }
            )
        preview = message_preview(row, 50, by_hand=False)
        note = f"   {key}: {self.names(row['sender'])}: {preview}" + (
            f"  → {context}" if context else ""
        )
        if link and link.get("url"):
            note += f"\n      {link['url']}"
        return {"paras": paras, "photo": photo, "note": note}

    @staticmethod
    def _text_height(paras, width) -> int:
        """Rough height (EMU) of wrapped paragraphs in a box `width` wide."""
        total_pt = 0.0
        width_pt = max(width / 12700 - 8, 36)  # EMU -> pt, minus box margins
        for p in paras:
            size = p.get("size", 18)
            # avg glyph width for Helvetica-like fonts, measured from Keynote
            char_w = size * (0.5 if p.get("bold") else 0.46)
            per_line = max(int(width_pt / char_w * 0.94), 8)  # word-wrap slack
            lines = sum(
                max(1, -(-len(part) // per_line))
                for part in str(p.get("text", "")).split("\n")
            )
            total_pt += lines * size * 1.2 + p.get("space_before", 0)
        return int((total_pt + 8) * 12700)

    def _message_height(self, parts, width, thumb_col=False, big=False) -> int:
        text_w = width
        if (parts["photo"] or thumb_col) and not big:
            text_w -= self.THUMB_W + self.THUMB_GAP
        h = self._text_height(parts["paras"], text_w)
        if parts["photo"] and not big:
            h = max(h, self.PHOTO_MIN_H)
        return h

    def _draw_message(self, slide, parts, box, big=False, thumb_col=False, name=""):
        left, top, width, height = box
        photo = parts["photo"]
        if photo or (thumb_col and not big):
            img_w = int(width * 0.5) if big else self.THUMB_W
            if photo:
                img_h = height - Inches(0.1) if big else min(height, Inches(1.6))
                self.deck.image(
                    slide, photo, (left, top + Inches(0.05), img_w, img_h - Inches(0.1))
                )
            gap = Inches(0.4) if big else self.THUMB_GAP
            left, width = left + img_w + gap, width - img_w - gap
        self.deck.text(
            slide,
            (left, top, width, height),
            parts["paras"],
            anchor=MSO_ANCHOR.MIDDLE if big else MSO_ANCHOR.TOP,
            name=name,
        )

    def _fit_messages(self, rows, width, area_h, sizes, meta_size, thumb_col, **kw):
        """Fit whole messages into area_h, shrinking only the ones that need it.

        Every message starts at sizes[0]; while they don't fit, the tallest
        one steps down a size. Text is never trimmed. Returns (parts, heights).
        """
        gap = Inches(0.15)
        avail = area_h - gap * (len(rows) - 1)
        level = [0] * len(rows)

        ranks = kw.pop("ranks", None)

        def measure(i):
            extra = dict(kw)
            if ranks is not None:
                extra["rank"] = ranks[i]
            part = self._message_parts(
                rows[i],
                quote_size=sizes[level[i]],
                meta_size=meta_size,
                **extra,
            )
            return part, self._message_height(part, width, thumb_col)

        parts, heights = map(list, zip(*(measure(i) for i in range(len(rows)))))

        def shrinkable(i):
            # a photo sets a floor height; shrinking its caption saves nothing
            return level[i] < len(sizes) - 1 and not (
                parts[i]["photo"] and heights[i] <= self.PHOTO_MIN_H
            )

        while sum(heights) > avail:
            order = sorted(range(len(rows)), key=lambda i: -heights[i])
            i = next((i for i in order if shrinkable(i)), None)
            if i is None:  # everything at the smallest size: let it be
                break
            level[i] += 1
            parts[i], heights[i] = measure(i)
        return parts, heights

    def slide_top_messages(self, entry, window):
        n = int(entry.get("n", 3))
        start = int(entry.get("start", 1))
        rtype = entry.get("reaction_type")
        rank_by = entry.get("rank_by", "reactions")
        top = self.data.top_messages(window, n, rtype, rank_by=rank_by, start=start)
        values = {}
        if len(top):
            values = {"gold": self.names(top.iloc[0]["sender"])}
        how = {
            "variety": "Ranked by number of different reaction types "
            "(ties: total reactions)"
        }.get(rank_by, "Ranked by total reactions")
        how += (f" of type '{rtype}'" if rtype else "") + ".\n\n" + CONTEXT_HELP

        if n == 1 or len(top) <= 1:  # the big single-message slide
            slide = self._base(entry, values, title_default="Message of the Year")
            left, top_, width, height = self.deck.content_box(Inches(1.7))
            if entry.get("caption"):
                height -= Inches(0.9)
            notes = []
            for _, row in top.iterrows():
                parts = self._message_parts(row, quote_size=40, meta_size=22, big=True)
                if not parts["photo"]:
                    size = 40
                    while (
                        size > 24 and self._text_height(parts["paras"], width) > height
                    ):
                        size -= 4
                        parts = self._message_parts(
                            row, quote_size=size, meta_size=22, big=True
                        )
                self._draw_message(
                    slide,
                    parts,
                    (left, top_, width, height),
                    big=True,
                    name="Message 1",
                )
                notes.append(parts["note"])
            self._caption(slide, entry, values)
            self._notes(slide, entry, window, how + "\n".join(notes), values)
            return

        # lists: measure every message, then fill slides top to bottom and
        # continue on another slide instead of cutting text
        span_years = top["time"].dt.year.nunique() > 1
        numbered = entry.get("numbered", True)
        thumb_col = any(self._photo(r) for _, r in top.iterrows())
        quote_size = int(entry.get("font_size", 18))
        meta_size = 14
        top_y = Inches(1.9 if entry.get("subtitle") or len(top) > 1 else 1.7)
        left, top_, width, height = self.deck.content_box(top_y)
        if entry.get("caption"):
            height -= Inches(0.9)
        per_slide = int(entry.get("per_slide", 5))
        gap = Inches(0.12)
        kw = dict(rank=None, with_year=span_years)
        items = []
        for _, row in top.iterrows():
            kw["rank"] = int(row["rank"]) if numbered else None
            # one message may take at most ~half a slide: shrink, then trim
            parts, heights = self._fit_messages(
                [row],
                width,
                int(height * float(entry.get("max_share", 0.55))),
                [quote_size, 16, 14, 13, 12, 11, 10, 9],
                meta_size,
                thumb_col,
                **kw,
            )
            items.append((row, parts[0], heights[0]))
        pages = paginate(items, height, gap, per_slide)
        # now that each slide's messages are known, size them for the whole
        # slide (a long message may grow back if its slide has room)
        for p_i, page in enumerate(pages):
            rows = [row for row, _, _ in page]
            parts, heights = self._fit_messages(
                rows,
                width,
                height - (len(rows) - 1) * (gap - Inches(0.15)),
                [quote_size, 16, 14, 13, 12, 11, 10, 9],
                meta_size,
                thumb_col,
                rank=None,
                with_year=span_years,
                ranks=[int(r["rank"]) if numbered else None for r in rows],
            )
            pages[p_i] = list(zip(rows, parts, heights))

        for i, page in enumerate(pages):
            ranks = [int(r["rank"]) for r, _, _ in page]
            label = f"#{ranks[0]}–{ranks[-1]}" if len(ranks) > 1 else f"#{ranks[0]}"
            sub = entry.get("subtitle")
            page_entry = {
                **entry,
                "subtitle": (
                    (f"{sub} · {label}" if sub else label) if len(pages) > 1 else sub
                ),
            }
            slide = self._base(page_entry, values, title_default="Top Messages")
            # spread leftover space between messages so pages don't look top-heavy
            total = sum(h for _, _, h in page)
            spare = max(height - total, 0)
            step_gap = (
                min(spare / max(len(page) - 1, 1), Inches(0.6)) if len(page) > 1 else 0
            )
            y = top_
            for row, parts, h in page:
                self._draw_message(
                    slide,
                    parts,
                    (left, int(y), width, int(h)),
                    thumb_col=thumb_col,
                    name=f"Message {row['rank']}",
                )
                y += h + step_gap
            if i == 0:
                self._caption(slide, entry, values)
            self._notes(
                slide,
                page_entry,
                window,
                how + "\n".join(p["note"] for _, p, _ in page),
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

    # short column headers and table formats for the year-by-year card table
    # header, table format and relative width for the year-by-year card table
    CARD_COLUMNS = {
        "messages": ("Msgs", "{:,.0f}", 1.0),
        "days_active": ("Days", "{:,.0f}", 0.8),
        "reactions_sent": ("Reacts out", "{:,.0f}", 1.1),
        "reactions_received": ("Reacts in", "{:,.0f}", 1.0),
        "reactions_per_message": ("In/msg", "{:.2f}", 0.85),
        "participation_rate": ("Part.", "{:.0f}%", 0.75),
        "conversations_started": ("Started", "{:,.0f}", 0.95),
        "conversation_value": ("Convo value", "{:,.0f}", 1.2),
        "median_conversation": ("Median convo", "{:.1f}", 1.3),
        "peak_hour": ("Peak", None, 0.8),
        "busiest_day": ("Day", None, 0.7),
        "late_night": ("Late night", "{:.0f}%", 1.1),
        "cva": ("CVA+", "{:.1f}", 0.75),
    }

    # abbreviated headers explained under the table
    CARD_KEY = {
        "reactions_per_message": ("In/msg", "reactions in per message"),
        "participation_rate": ("Part.", "participation rate"),
        "conversations_started": ("Started", "conversations started"),
    }

    def _card_seasons(self, window, scoring):
        """[(label, stats)] per calendar year through the window, plus 'Career'.

        Every year is shown (so Career adds up); min_season only matters for
        leader marks, in _card_table.
        """
        first = int(self.data.df["time"].min().year)
        last = window.end if window.end is not None else self.data.df["time"].max()
        seasons = []
        for year in range(first, last.year + 1):
            end = min(pd.Timestamp(f"{year}-12-31 23:59:59.999999"), last)
            w = Window(pd.Timestamp(f"{year}-01-01"), end)
            seasons.append((str(year), self._player_stats(w, scoring)))
        career = Window(pd.Timestamp(f"{first}-01-01"), last)
        seasons.append(("Career", self._player_stats(career, scoring)))
        return seasons

    def _card_table(self, member, keys, seasons, min_season=1000):
        """Year-by-year frame for one member, plus the cells where they led.

        Years with fewer than min_season group messages (e.g. the chat's first
        few days) get no leader marks.
        """
        rows, leaders = [], set()
        for label, stats in seasons:
            msgs = stats["messages"][1]
            if label != "Career" and not msgs.get(member, 0):
                continue  # not in the chat that year
            row = {"Year": label}
            for key in keys:
                name, fmt, _ = self.CARD_COLUMNS.get(key, (key, "{}", 1.0))
                if key not in stats:
                    row[name] = ""
                    continue
                series = stats[key][1]
                value = series.get(member)
                if value is None or (isinstance(value, float) and math.isnan(value)):
                    row[name] = ""
                    continue
                row[name] = fmt.format(value) if fmt else str(value)
                if fmt and label != "Career" and msgs.sum() >= min_season:
                    active = series[msgs.reindex(series.index).fillna(0) > 0]
                    if len(active) > 1 and value >= active.max() and value > 0:
                        leaders.add((len(rows), name))
            rows.append(row)
        return pd.DataFrame(rows), leaders

    def slide_person_cards(self, entry, window):
        """One 'player card' per member, like the back of a baseball card: their
        stats year by year (bold where they led the chat), a career row, and
        their top messages from the report window."""
        scoring = self._scoring(entry)
        stats = self._player_stats(window, scoring)
        keys = [k for k in entry.get("stats", self.DEFAULT_STATS) if k in stats]
        min_season = int(entry.get("min_season", 1000))
        seasons = self._card_seasons(window, scoring)
        n_moments = int(entry.get("moments", 3))
        originals = self.data.originals_with_reactions(window)
        per_person = entry.get("people", {}) or {}
        same_year = (
            window.start is not None
            and window.end is not None
            and window.start.year == window.end.year
        )
        year_label = str(window.end.year) if same_year else "this period"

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
            box = self.deck.content_box()
            left, top, width, height = box

            # ------------------------------------------------ stats by year
            frame, leaders = self._card_table(member, keys, seasons, min_season)
            n_rows = len(frame) + 1
            row_h = Inches(0.3)
            # Keynote draws 12pt rows a little taller than asked; plan for it
            table_h = Inches(0.33) * n_rows
            text_cols = [c for c in frame.columns if c != "Year"]
            self.deck.table(
                slide,
                frame,
                (left, top, width, table_h),
                index_label=None,
                font_size=12,
                widths=[0.75]
                + [self.CARD_COLUMNS.get(k, (k, "", 1.0))[2] for k in keys],
                max_row_height=row_h,
                right_align=text_cols,
                emphasis=leaders,
                bold_rows={len(frame) - 1},
            )
            legend = [
                f"{name} = {meaning}"
                for key, (name, meaning) in self.CARD_KEY.items()
                if key in keys
            ]
            if leaders:
                legend.append("Bold = led the chat that year")
            if legend:
                self.deck.text(
                    slide,
                    (
                        left + Inches(2.6),
                        top + table_h + Inches(0.1),
                        width - Inches(2.6),
                        Inches(0.3),
                    ),
                    [
                        {
                            "text": " · ".join(legend),
                            "size": 11,
                            "color": self.theme.muted,
                        }
                    ],
                    align=PP_ALIGN.RIGHT,
                    name="Leader legend",
                )

            # --------------------------------------- top moments, side by side
            blurb = fill_template(override.get("caption", entry.get("caption")), values)
            blurb_h = Inches(0.5) if blurb else 0
            label_top = top + table_h + Inches(0.1)
            label_h = Inches(0.35)
            self.deck.text(
                slide,
                (left, label_top, width // 2, label_h),
                [
                    {
                        "text": f"Top messages of {year_label}",
                        "size": 14,
                        "color": self.theme.muted,
                    }
                ],
                name="Top moments label",
            )
            mine = originals[originals["sender"] == member]
            best = mine[mine["reaction_count"] > 0].sort_values(
                ["reaction_count", "time"], ascending=[False, True]
            )
            rows = [r for _, r in best.head(n_moments).iterrows()]
            area_top = label_top + label_h
            area_h = top + height - area_top - blurb_h
            gap = Inches(0.3)
            n_cols = max(len(rows), 1) if n_moments else 1
            n_cols = max(n_cols, min(n_moments, 3))
            col_w = int((width - gap * (n_cols - 1)) / n_cols)
            moment_keys = []
            for i, row in enumerate(rows):
                thumb = bool(self._photo(row))
                parts, heights = self._fit_messages(
                    [row],
                    col_w,
                    area_h,
                    [16, 15, 14, 13, 12, 11, 10, 9],
                    11,
                    thumb,
                    show_sender=False,
                )
                self._draw_message(
                    slide,
                    parts[0],
                    (
                        left + i * (col_w + gap),
                        int(area_top),
                        col_w,
                        int(min(heights[0], area_h)),
                    ),
                    thumb_col=thumb,
                    name=f"Moment {i + 1}",
                )
                moment_keys.append(parts[0]["note"])
            if blurb:
                self.deck.text(
                    slide,
                    (left, top + height - blurb_h, width, blurb_h),
                    [blurb],
                    size=18,
                    anchor=MSO_ANCHOR.BOTTOM,
                    name="Blurb",
                )
            self._notes(
                slide,
                {**override, "title": fill_template(title, values)},
                window,
                "Year-by-year stats; bold accent = most in the chat that year. "
                "The last row is the whole span.\n"
                + (CONTEXT_HELP + "\n".join(moment_keys) if moment_keys else ""),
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
            "minutes": int(
                cfg.get(
                    "minutes", constants.DEFAULT_CONVERSATION_STARTER_THRESHOLD_MINUTES
                )
            ),
            "reply_hours": float(cfg.get("reply_hours", 24)),
            "size_power": float(cfg.get("size_power", 1.0)),
            "spread_power": float(cfg.get("spread_power", 1.0)),
            "heat_power": float(cfg.get("heat_power", 0.25)),
            "reaction_weights": {
                str(k): float(v) for k, v in (cfg.get("reaction_weights") or {}).items()
            },
        }

    def _score_note(self, scoring) -> str:
        def term(name, power):
            if power == 1:
                return name
            return f"√{name}" if power == 0.5 else f"{name}^{power:g}"

        formula = " × ".join(
            term(n, scoring[f"{n}_power"])
            for n in ("size", "spread", "heat")
            if scoring[f"{n}_power"]
        )
        return (
            "Conversation = messages with no gap longer than "
            f"{scoring['minutes']} min; an inline reply within "
            f"{scoring['reply_hours']:g}h counts toward the conversation it answers. "
            f"Score = {formula}. Size = messages + reactions (a reaction counts "
            "as one message at that year's reaction rate). Spread = effective "
            f"number of people involved ÷ {len(self.data.members)} (talking, plus "
            "half credit for reacting; equals the head count when everyone joins "
            "in equally, shrinks toward 1 when one or two people dominate). "
            "Heat = reactions per message vs. that year's norm, pulled toward "
            "average for short conversations." + self._weights_note(scoring)
        )

    @staticmethod
    def _weights_note(scoring) -> str:
        from src.report.data import DEFAULT_REACTION_WEIGHTS

        weights = {**DEFAULT_REACTION_WEIGHTS, **scoring.get("reaction_weights", {})}
        odd = {k: v for k, v in weights.items() if v != 1}
        if not odd:
            return ""
        parts = ", ".join(f"{k} reacts count {v:g}×" for k, v in odd.items())
        return f" In the score, {parts} (the table shows raw reaction counts)."

    def slide_top_conversations(self, entry, window):
        scoring = self._scoring(entry)
        n = int(entry.get("n", 5))
        convs = self.data.conversations(window, **scoring).head(n)
        values = {}
        if len(convs):
            values = {"gold": self.names(convs.iloc[0]["starter"])}
        summaries = {str(k): v for k, v in (entry.get("summaries") or {}).items()}
        rows, links = [], {}
        when_fmt = (
            "%b %-d, %Y"
            if len(convs) and convs["start"].dt.year.nunique() > 1
            else "%b %-d, %-I:%M%p"
        )
        for _, c in convs.iterrows():
            summary = summaries.get(
                c["start"].strftime("%Y-%m-%d %H:%M")
            ) or summaries.get(c["start"].strftime("%Y-%m-%d"))
            limit = entry.get("opener_length", 44)
            opener = message_preview(
                {"text": c["opener_text"], "type": c["opener_type"]},
                limit,
                by_hand=False,
            )
            if opener.startswith("🔗"):
                # a link opener: show the tweet / page it points to, and link it
                head = {"guid": c.get("opener_guid"), "text": c["opener_text"]}
                preview = self.data.link_preview(head) or {}
                url = preview.get("url") or str(c["opener_text"] or "").strip()
                if url.startswith("http"):
                    links[(len(rows), "What happened")] = url
                said = preview.get("summary") or preview.get("title")
                if said:
                    who = preview.get("title") if preview.get("summary") else None
                    who = re.sub(r"\s*\(@[^)]*\)$", "", who or "") or None
                    said = " ".join(str(said).split())
                    room = limit + 16 - len(who or "")
                    said = said if len(said) <= room else said[: room - 1] + "…"
                    opener = f"🔗 {who}: “{said}”" if who else f"🔗 “{said}”"
                elif url.startswith("http"):
                    short = re.sub(r"^https?://(www\.)?", "", url)
                    opener = "🔗 " + (
                        short if len(short) <= limit else short[: limit - 1] + "…"
                    )
            rows.append(
                {
                    "When": c["start"]
                    .strftime(when_fmt)
                    .replace("AM", "am")
                    .replace("PM", "pm"),
                    "Started by": self.names(c["starter"]),
                    "What happened": summary
                    or (
                        opener
                        if opener.startswith(
                            ("📷", "🎥", "🎙", "📎", "🔗", *QUOTE_MARKS)
                        )
                        else f"“{opener}”"
                    ),
                    "Messages": int(c["messages"]),
                    "People": int(c["participants"]),
                    "Reactions": int(c["reactions"]),
                    "Score": float(c["score"]),
                }
            )
        transcript_dir = self._write_transcripts(convs)
        jog = []
        for i, (_, c) in enumerate(convs.iterrows()):
            length = c["end"] - c["start"]
            hours, mins = divmod(int(length.total_seconds() // 60), 60)
            msgs = self.data.conversation_messages(c["start"], c["end"])
            lines = "\n".join(
                f"   • {self.names(r['sender'])}: {' '.join(message_preview(r, 110).split())} "
                f"({r['reaction_count']} reacts)"
                for _, r in msgs.iterrows()
            )
            jog.append(
                f"#{i + 1}  {c['start'].strftime('%Y-%m-%d %H:%M')} "
                f"({c['start'].strftime('%-I:%M%p').lower()}) – lasted {hours}h {mins}m, "
                f"{c['effective_participants']:.1f} effective people:\n"
                + (
                    f"   opened with {links[(i, 'What happened')]}\n"
                    if (i, "What happened") in links
                    else ""
                )
                + lines
            )

        # 5 per slide leaves room to write a sentence or two per conversation
        per_slide = int(entry.get("per_slide", len(rows) or 1))
        pages = [
            list(range(k, min(k + per_slide, len(rows))))
            for k in range(0, len(rows), per_slide)
        ] or [[]]
        sub = entry.get("subtitle")
        for page_no, idx in enumerate(pages):
            label = f"#{idx[0] + 1}–{idx[-1] + 1}" if len(pages) > 1 and idx else ""
            page_entry = {
                **entry,
                "subtitle": (f"{sub} · {label}" if sub else label) if label else sub,
            }
            slide = self._base(
                page_entry, values, title_default="Conversations of the Year"
            )
            box = self.deck.content_box(
                Inches(1.9 if page_entry.get("subtitle") else 1.7)
            )
            if entry.get("caption") and page_no == 0:
                box = (box[0], box[1], box[2], box[3] - Inches(0.8))
            if idx:
                frame = pd.DataFrame([rows[k] for k in idx]).set_index("When")
                page_links = {
                    (r - idx[0], col): url
                    for (r, col), url in links.items()
                    if r in idx
                }
                self.deck.table(
                    slide,
                    frame,
                    box,
                    highlight="Score",
                    index_label="When",
                    widths=entry.get(
                        "widths", [0.14, 0.1, 0.42, 0.09, 0.07, 0.095, 0.085]
                    ),
                    font_size=entry.get("font_size", 14),
                    links=page_links,
                    # few rows per slide: let them grow for multi-line summaries
                    max_row_height=Inches(1.0),
                )
            if page_no == 0:
                self._caption(slide, entry, values)
            head = (
                f"Full transcripts: {transcript_dir}\n"
                "Add a line per conversation under `summaries:` in the spec, keyed by "
                "date + start time, e.g. 2026-03-14 18:30: game 7 meltdown\n"
            )
            self._notes(
                slide,
                page_entry,
                window,
                self._score_note(scoring)
                + "\n\nWhat happened:\n"
                + head
                + "\n".join(jog[k] for k in idx),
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


def paginate(items, height, gap, per_slide):
    """Split (row, parts, height) items into the fewest slides, balanced.

    First finds the minimum number of slides (filling greedily), then picks
    the split into that many slides whose fullest slide is as empty as
    possible, so the last slide isn't left with one straggler.
    """

    def fits(chunk):
        return len(chunk) <= per_slide and (
            sum(h for _, _, h in chunk) + gap * (len(chunk) - 1) <= height
            or len(chunk) == 1
        )

    def load(chunk):
        return sum(h for _, _, h in chunk) + gap * (len(chunk) - 1)

    count, used, n_in = 1, 0, 0
    for _, _, h in items:
        if n_in and (used + gap + h > height or n_in >= per_slide):
            count, used, n_in = count + 1, 0, 0
        used += (gap if n_in else 0) + h
        n_in += 1

    # best[k][i]: (max load, split) for the first i items in k slides
    n = len(items)
    best = {(0, 0): (0, [])}
    for k in range(1, count + 1):
        for i in range(1, n + 1):
            for j in range(k - 1, i):
                if (k - 1, j) not in best or not fits(items[j:i]):
                    continue
                prev_load, prev_split = best[(k - 1, j)]
                cand = (max(prev_load, load(items[j:i])), prev_split + [(j, i)])
                if (k, i) not in best or cand[0] < best[(k, i)][0]:
                    best[(k, i)] = cand
    if (count, n) not in best:  # shouldn't happen; fall back to one per slide
        return [[it] for it in items]
    return [items[j:i] for j, i in best[(count, n)][1]]


def build_report(spec_path: str, output: Optional[str] = None, **kwargs) -> str:
    return ReportBuilder.from_file(spec_path, **kwargs).build(output)
