"""Thin python-pptx layer: every element is a native, editable PowerPoint object."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import pandas as pd
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_MARKER_STYLE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.5)
MARGIN = Inches(0.6)

DEFAULT_CHART_COLORS = [
    "2F6FDE",
    "E8743B",
    "19A979",
    "D64550",
    "945ECF",
    "13A4B4",
    "C9A227",
    "6C8893",
    "EE6868",
    "525DF4",
]


def rgb(hex_str: str) -> RGBColor:
    return RGBColor.from_string(str(hex_str).lstrip("#").upper())


@dataclass
class Theme:
    font: str = "Helvetica Neue"
    title_size: int = 44
    subtitle_size: int = 24
    body_size: int = 26
    table_size: int = 16
    background: str = "FFFFFF"
    text: str = "111111"
    muted: str = "6B7280"
    accent: str = "2F6FDE"
    table_header: str = "F3F4F6"
    chart_colors: List[str] = field(default_factory=lambda: list(DEFAULT_CHART_COLORS))
    template: Optional[str] = None  # a .pptx/.potx exported from Keynote/PowerPoint
    layout: Optional[str] = None  # layout name inside the template to build on
    # Keynote can't import python-pptx speaker notes, so notes go to a sidecar
    # <deck>_notes.md by default. Set true to also embed them (PowerPoint/Google Slides).
    embed_notes: bool = False

    @classmethod
    def from_spec(cls, spec: dict | None, base_dir: str = ".") -> "Theme":
        spec = dict(spec or {})
        if spec.get("template"):
            spec["template"] = os.path.join(base_dir, spec["template"])
        known = {k: v for k, v in spec.items() if k in cls.__dataclass_fields__}
        return cls(**known)


Box = Tuple[Emu, Emu, Emu, Emu]  # left, top, width, height


class Deck:
    def __init__(self, theme: Theme):
        self.theme = theme
        self.prs = Presentation(theme.template) if theme.template else Presentation()
        if not theme.template:
            self.prs.slide_width, self.prs.slide_height = SLIDE_W, SLIDE_H
        self.width = self.prs.slide_width
        self.height = self.prs.slide_height
        self._layout = self._pick_layout()
        self.notes_log: List[Tuple[int, str, str]] = []  # (slide number, title, notes)

    # ------------------------------------------------------------------ slides
    def _pick_layout(self):
        layouts = list(self.prs.slide_layouts)
        if self.theme.layout:
            for layout in layouts:
                if layout.name.lower() == self.theme.layout.lower():
                    return layout
            raise ValueError(f"Layout '{self.theme.layout}' not found in template")
        for layout in layouts:
            if layout.name.lower() == "blank":
                return layout
        return layouts[min(6, len(layouts) - 1)]

    def new_slide(self):
        slide = self.prs.slides.add_slide(self._layout)
        # drop placeholders so every element is ours (and stays editable)
        for ph in list(slide.placeholders):
            ph._element.getparent().remove(ph._element)
        if not self.theme.template:
            fill = slide.background.fill
            fill.solid()
            fill.fore_color.rgb = rgb(self.theme.background)
        return slide

    def save(self, path: str) -> Optional[str]:
        """Save the deck; returns the sidecar notes path if any notes were written."""
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.prs.save(path)
        if not self.notes_log:
            return None
        notes_path = os.path.splitext(path)[0] + "_notes.md"
        with open(notes_path, "w", encoding="utf-8") as fh:
            fh.write(f"# Speaker notes for {os.path.basename(path)}\n")
            for num, title, text in self.notes_log:
                fh.write(f"\n## Slide {num}: {title}\n\n{text}\n")
        return notes_path

    # ------------------------------------------------------------------ geometry
    def content_box(self, top: Emu = Inches(1.7)) -> Box:
        return (MARGIN, top, self.width - 2 * MARGIN, self.height - top - Inches(0.5))

    def split(self, left_ratio: float = 0.32, top: Emu = Inches(1.7), gap=Inches(0.4)):
        left, top_, width, height = self.content_box(top)
        lw = int(width * left_ratio)
        return (left, top_, lw, height), (
            left + lw + gap,
            top_,
            width - lw - gap,
            height,
        )

    # ------------------------------------------------------------------ text
    def text(
        self,
        slide,
        box: Box,
        paragraphs: Sequence,
        size: Optional[int] = None,
        color: Optional[str] = None,
        bold: bool = False,
        align=PP_ALIGN.LEFT,
        anchor=MSO_ANCHOR.TOP,
        name: Optional[str] = None,
    ):
        """paragraphs: list of str or dicts {text, size, bold, color, level, space_before}."""
        shape = slide.shapes.add_textbox(*box)
        if name:
            shape.name = name
        tf = shape.text_frame
        tf.word_wrap = True
        tf.vertical_anchor = anchor
        tf.margin_left = tf.margin_right = Inches(0.05)
        first = True
        for para in paragraphs:
            if isinstance(para, str):
                para = {"text": para}
            p = tf.paragraphs[0] if first else tf.add_paragraph()
            first = False
            p.alignment = align
            p.level = para.get("level", 0)
            if para.get("space_before") is not None:
                p.space_before = Pt(para["space_before"])
            run = p.add_run()
            run.text = str(para.get("text", ""))
            f = run.font
            f.name = self.theme.font
            f.size = Pt(para.get("size", size or self.theme.body_size))
            f.bold = para.get("bold", bold)
            f.italic = para.get("italic", False)
            f.color.rgb = rgb(para.get("color", color or self.theme.text))
            if para.get("link"):
                run.hyperlink.address = para["link"]
        return shape

    def title(
        self, slide, title: str, subtitle: Optional[str] = None, align=PP_ALIGN.LEFT
    ):
        paras = [{"text": title, "size": self.theme.title_size, "bold": True}]
        if subtitle:
            paras.append(
                {
                    "text": subtitle,
                    "size": self.theme.subtitle_size,
                    "bold": True,
                    "color": self.theme.text,
                }
            )
        return self.text(
            slide,
            (MARGIN, Inches(0.45), self.width - 2 * MARGIN, Inches(1.3)),
            paras,
            align=align,
            name="Title",
        )

    def notes(self, slide, text: str, title: str = ""):
        if not text:
            return
        num = list(self.prs.slides).index(slide) + 1
        self.notes_log.append((num, title, text))
        if self.theme.embed_notes:
            slide.notes_slide.notes_text_frame.text = text

    # ------------------------------------------------------------------ table
    def table(
        self,
        slide,
        df: pd.DataFrame,
        box: Box,
        highlight: Optional[str] = None,
        index_label: Optional[str] = "Names",
        font_size: Optional[int] = None,
        widths: Optional[List[float]] = None,
        formats: Optional[Dict[str, str]] = None,
        links: Optional[Dict[tuple, str]] = None,
    ):
        """links: {(row number from 0, column name): url} makes that cell a link."""
        data = df.reset_index() if index_label else df
        if index_label and data.columns[0] != index_label:
            data = data.rename(columns={data.columns[0]: index_label})
        rows, cols = len(data) + 1, len(data.columns)
        left, top, width, height = box
        row_h = min(Inches(0.5), int(height / rows))
        height = row_h * rows
        gshape = slide.shapes.add_table(rows, cols, left, top, width, height)
        gshape.name = "Data table"
        tbl = gshape.table
        size = Pt(font_size or self.theme.table_size)
        if widths and len(widths) == cols:
            total = sum(widths)
            for c, w in enumerate(widths):
                tbl.columns[c].width = int(width * w / total)
        else:
            first_w = int(width * (0.26 if cols > 2 else 0.5))
            tbl.columns[0].width = first_w
            for c in range(1, cols):
                tbl.columns[c].width = int((width - first_w) / (cols - 1))

        def style(
            cell, text, bold=False, fill=None, align=PP_ALIGN.LEFT, color=None, url=None
        ):
            cell.text = text
            cell.margin_left = cell.margin_right = Inches(0.08)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            if fill:
                cell.fill.solid()
                cell.fill.fore_color.rgb = rgb(fill)
            else:
                cell.fill.background()
            p = cell.text_frame.paragraphs[0]
            p.alignment = align
            for run in p.runs:
                run.font.size = size
                run.font.bold = bold
                run.font.name = self.theme.font
                run.font.color.rgb = rgb(color or self.theme.text)
                if url:
                    run.hyperlink.address = url

        aligns = [
            (
                PP_ALIGN.LEFT
                if c == 0 or not pd.api.types.is_numeric_dtype(data[col])
                else PP_ALIGN.RIGHT
            )
            for c, col in enumerate(data.columns)
        ]
        for c, col in enumerate(data.columns):
            label = f"{col} ▼" if col == highlight else str(col)
            style(
                tbl.cell(0, c),
                label,
                bold=True,
                fill=self.theme.table_header,
                align=aligns[c],
            )
        formatters = {col: column_formatter(data[col]) for col in data.columns}
        for col, fmt in (formats or {}).items():
            if col in formatters:
                formatters[col] = lambda v, fmt=fmt: (
                    ""
                    if v is None or (isinstance(v, float) and math.isnan(v))
                    else fmt.format(v)
                )
        for r, (_, row) in enumerate(data.iterrows(), start=1):
            for c, col in enumerate(data.columns):
                style(
                    tbl.cell(r, c),
                    formatters[col](row[col]),
                    bold=(col == highlight),
                    align=aligns[c],
                    url=(links or {}).get((r - 1, col)),
                )
        return gshape

    # ------------------------------------------------------------------ charts
    def line_chart(
        self,
        slide,
        labels: List[str],
        series: Dict[str, List[float]],
        box: Box,
        title: Optional[str] = None,
        legend: Optional[bool] = None,
        number_format: str = "General",
    ):
        cd = CategoryChartData()
        cd.categories = labels
        for name, values in series.items():
            cd.add_series(name, [None if v is None or _isnan(v) else v for v in values])
        gframe = slide.shapes.add_chart(XL_CHART_TYPE.LINE, *box, cd)
        chart = gframe.chart
        chart.font.name = self.theme.font
        chart.font.size = Pt(11)
        show_legend = legend if legend is not None else len(series) > 1
        chart.has_legend = show_legend
        if show_legend:
            chart.legend.position = XL_LEGEND_POSITION.BOTTOM
            chart.legend.include_in_layout = False
        if title:
            chart.has_title = True
            chart.chart_title.text_frame.text = title
            chart.chart_title.text_frame.paragraphs[0].runs[0].font.size = Pt(14)
        else:
            chart.has_title = False
        if number_format == "General":
            peak = max(
                (
                    abs(v)
                    for vals in series.values()
                    for v in vals
                    if v is not None and not _isnan(v)
                ),
                default=0,
            )
            number_format = "#,##0" if peak >= 100 else "General"
        chart.value_axis.tick_labels.number_format = number_format
        chart.value_axis.tick_labels.number_format_is_linked = False
        chart.value_axis.has_major_gridlines = True
        chart.value_axis.major_gridlines.format.line.color.rgb = rgb("E5E7EB")
        dense = len(labels) > 40
        if len(labels) > 14:  # show ~12 evenly spaced category labels
            skip = str(max(1, len(labels) // 12))
            cat_ax = chart.category_axis._element
            anchor = cat_ax.find(qn("c:noMultiLvlLbl"))  # schema order matters
            for tag in ("c:tickLblSkip", "c:tickMarkSkip"):
                el = cat_ax.makeelement(qn(tag), {"val": skip})
                if anchor is not None:
                    anchor.addprevious(el)
                else:
                    cat_ax.append(el)
        for i, plot_series in enumerate(chart.plots[0].series):
            plot_series.smooth = False
            line = plot_series.format.line
            line.color.rgb = rgb(
                self.theme.chart_colors[i % len(self.theme.chart_colors)]
            )
            line.width = Pt(1.25 if dense else 2.25)
            if dense:
                plot_series.marker.style = XL_MARKER_STYLE.NONE
        return gframe

    def bar_chart(
        self, slide, labels, values, box, horizontal=True, number_format="General"
    ):
        cd = CategoryChartData()
        cd.categories = labels
        cd.add_series("Value", values)
        kind = (
            XL_CHART_TYPE.BAR_CLUSTERED
            if horizontal
            else XL_CHART_TYPE.COLUMN_CLUSTERED
        )
        gframe = slide.shapes.add_chart(kind, *box, cd)
        chart = gframe.chart
        chart.has_legend = False
        chart.font.name = self.theme.font
        chart.font.size = Pt(12)
        plot = chart.plots[0]
        plot.gap_width = 60
        plot.has_data_labels = True
        plot.data_labels.number_format = number_format
        plot.data_labels.number_format_is_linked = False
        fill = plot.series[0].format.fill
        fill.solid()
        fill.fore_color.rgb = rgb(self.theme.accent)
        if horizontal:
            chart.category_axis.reverse_order = True
        chart.value_axis.tick_labels.number_format = number_format
        chart.value_axis.tick_labels.number_format_is_linked = False
        chart.value_axis.visible = False
        chart.value_axis.has_major_gridlines = False
        return gframe

    # ------------------------------------------------------------------ images
    def image(self, slide, path: str, box: Box):
        from PIL import Image

        left, top, width, height = box
        with Image.open(path) as im:
            iw, ih = im.size
        scale = min(width / iw, height / ih)
        w, h = int(iw * scale), int(ih * scale)
        return slide.shapes.add_picture(
            path, left + (width - w) // 2, top + (height - h) // 2, w, h
        )

    def placeholder(self, slide, box: Box, label: str):
        """Dashed box reminding you to drop something in by hand."""
        from pptx.enum.dml import MSO_LINE_DASH_STYLE
        from pptx.enum.shapes import MSO_SHAPE

        shape = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, *box)
        shape.fill.background()
        shape.line.color.rgb = rgb(self.theme.muted)
        shape.line.dash_style = MSO_LINE_DASH_STYLE.DASH
        tf = shape.text_frame
        tf.text = label
        run = tf.paragraphs[0].runs[0]
        run.font.color.rgb = rgb(self.theme.muted)
        run.font.size = Pt(18)
        run.font.name = self.theme.font
        tf.paragraphs[0].alignment = PP_ALIGN.CENTER
        return shape


def _isnan(v) -> bool:
    try:
        return math.isnan(float(v))
    except (TypeError, ValueError):
        return False


def column_formatter(col: pd.Series):
    """Same number of decimals for every float in a column."""
    values = [v.item() if hasattr(v, "item") else v for v in col]
    floats = [v for v in values if isinstance(v, float) and not math.isnan(v)]
    if not floats or all(f.is_integer() for f in floats):
        return fmt_value
    peak = max(abs(f) for f in floats)
    decimals = 1 if peak >= 100 else 2 if peak >= 10 else 3 if peak >= 1 else 4

    def fmt(v):
        v = v.item() if hasattr(v, "item") else v
        if isinstance(v, float) and not math.isnan(v):
            return f"{v:,.{decimals}f}"
        return fmt_value(v)

    return fmt


def fmt_value(v) -> str:
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):
        v = v.item()  # numpy scalar -> python
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, int):
        return f"{v:,}"
    if isinstance(v, float):
        if v.is_integer() and abs(v) >= 10:
            return f"{int(v):,}"
        if abs(v) >= 100:
            return f"{v:,.1f}"
        if abs(v) >= 1:
            return f"{v:.2f}"
        return f"{v:.4f}" if v else "0"
    return str(v)


def dot_plot_image(
    points: Sequence[Tuple[str, float, float]],
    path: str,
    theme: "Theme",
    size: Tuple[float, float],
    x_title: str = "",
    y_title: str = "",
    fit: Optional[Tuple[float, float]] = None,
    residuals: bool = False,
    x_format: str = "{:,.0f}",
    y_format: str = "{:.2f}",
    residual_format: str = "{:+.2f}",
) -> str:
    """Labeled dots, an optional trend line (slope, intercept) and dotted lines
    from each dot to it labeled with the gap. Drawn with matplotlib because
    Keynote drops custom chart labels; size is (width, height) in inches."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    from matplotlib.ticker import FuncFormatter

    names = {f.name for f in font_manager.fontManager.ttflist}
    family = theme.font if theme.font in names else "DejaVu Sans"
    hexc = lambda h: "#" + h  # noqa: E731
    accent, muted, text = hexc(theme.accent), hexc(theme.muted), hexc(theme.text)
    with plt.rc_context({"font.family": family, "font.size": 13}):
        fig, ax = plt.subplots(figsize=size, dpi=200)
        xs = [x for _, x, _ in points]
        ys = [y for _, _, y in points]
        span_x = (max(xs) - min(xs)) or 1.0
        span_y = (max(ys) - min(ys)) or 1.0
        ax.set_xlim(min(xs) - 0.08 * span_x, max(xs) + 0.08 * span_x)
        ax.set_ylim(min(ys) - 0.12 * span_y, max(ys) + 0.15 * span_y)
        expected = {}
        if fit is not None:
            slope, intercept = fit
            lo, hi = ax.get_xlim()
            ax.plot(
                [lo, hi],
                [slope * lo + intercept, slope * hi + intercept],
                color=muted,
                linewidth=2,
                zorder=1,
            )
            expected = {name: slope * x + intercept for name, x, _ in points}
            if residuals:
                for name, x, y in points:
                    ax.plot(
                        [x, x],
                        [expected[name], y],
                        color=muted,
                        linewidth=1.3,
                        linestyle=(0, (1, 2)),
                        zorder=1,
                    )
        ax.scatter(xs, ys, s=110, color=accent, zorder=3)

        # place labels without overlaps: try spots around each dot in order and
        # keep the first whose box (in pixels) clears everything placed so far
        fig.canvas.draw()
        to_px = ax.transData.transform
        px_per_pt = fig.dpi / 72
        dot_r = 7 * px_per_pt
        taken = [
            (px - dot_r, py - dot_r, px + dot_r, py + dot_r)
            for px, py in (to_px((x, y)) for _, x, y in points)
        ]
        frame = ax.get_window_extent()
        if expected:
            # keep labels off the trend line and the dotted gap lines too
            lo, hi = ax.get_xlim()
            for k in range(81):
                lx = lo + (hi - lo) * k / 80
                px, py = to_px((lx, slope * lx + intercept))
                taken.append((px - 3, py - 3, px + 3, py + 3))
            if residuals:
                for name, x, y in points:
                    (px, y0), (_, y1) = to_px((x, y)), to_px((x, expected[name]))
                    taken.append((px - 2, min(y0, y1), px + 2, max(y0, y1)))

        def place(text, anchor, size, weight, color, spots):
            w = len(text) * size * 0.6 * px_per_pt
            h = size * 1.3 * px_per_pt
            px, py = to_px(anchor)
            chosen = None
            for dx, dy, ha, va in spots:
                cx, cy = px + dx * px_per_pt, py + dy * px_per_pt
                x0 = cx - {"center": w / 2, "right": w, "left": 0}[ha]
                y0 = cy - {"center": h / 2, "top": h, "bottom": 0}[va]
                box = (x0, y0, x0 + w, y0 + h)
                inside = (
                    box[0] >= frame.x0
                    and box[2] <= frame.x1
                    and box[1] >= frame.y0
                    and box[3] <= frame.y1
                )
                clear = all(
                    box[2] <= t[0] or box[0] >= t[2] or box[3] <= t[1] or box[1] >= t[3]
                    for t in taken
                )
                if chosen is None or (clear and inside):
                    chosen = (dx, dy, ha, va, box)
                if clear and inside:
                    break
            dx, dy, ha, va, box = chosen
            taken.append(box)
            ax.annotate(
                text,
                anchor,
                xytext=(dx, dy),
                textcoords="offset points",
                ha=ha,
                va=va,
                fontsize=size,
                fontweight=weight,
                color=color,
            )

        around = [
            (0, 10, "center", "bottom"),
            (0, -10, "center", "top"),
            (9, 0, "left", "center"),
            (-9, 0, "right", "center"),
            (9, 10, "left", "bottom"),
            (-9, 10, "right", "bottom"),
            (9, -10, "left", "top"),
            (-9, -10, "right", "top"),
            (0, 24, "center", "bottom"),
            (0, -24, "center", "top"),
        ]
        for name, x, y in points:
            # put the name on the side away from the trend line when possible
            below = name in expected and y < expected[name]
            spots = [around[1], around[0]] + around[2:] if below else around
            place(name, (x, y), 13, "bold", text, spots)
        if residuals and expected:
            beside = [
                (6, 0, "left", "center"),
                (-6, 0, "right", "center"),
                (6, 12, "left", "center"),
                (-6, 12, "right", "center"),
                (6, -12, "left", "center"),
                (-6, -12, "right", "center"),
                (6, 24, "left", "center"),
                (-6, 24, "right", "center"),
                (6, -24, "left", "center"),
                (-6, -24, "right", "center"),
            ]
            for name, x, y in points:
                gap = y - expected[name]
                mid = (x, (y + expected[name]) / 2)
                place(residual_format.format(gap), mid, 11, "normal", muted, beside)
        ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: x_format.format(v)))
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: y_format.format(v)))
        ax.set_xlabel(x_title, color=muted, fontsize=14, labelpad=8)
        ax.set_ylabel(y_title, color=muted, fontsize=14, labelpad=8)
        ax.grid(axis="y", color="#E5E7EB", linewidth=1)
        ax.set_axisbelow(True)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color("#BFC5CD")
        ax.tick_params(colors=muted, labelsize=12)
        fig.tight_layout()
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        fig.savefig(path, transparent=False, facecolor="white")
        plt.close(fig)
    return path
