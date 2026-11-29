import glob
import math
import os
import textwrap
from datetime import datetime
from typing import Dict, Iterable, List, Optional, Tuple

import matplotlib
import numpy as np

# Use non-interactive backend suitable for servers/CLI
matplotlib.use("Agg")
import matplotlib.patheffects as path_effects  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

IMAGES_DIR = os.path.join("images")


def _ensure_images_dir() -> None:
    os.makedirs(IMAGES_DIR, exist_ok=True)


def _cleanup_previous_images() -> None:
    pattern = os.path.join(IMAGES_DIR, "*.png")
    for path in glob.glob(pattern):
        try:
            print("removing old image:", path)
            os.remove(path)
        except OSError:
            # Best effort cleanup
            pass


def _fit_regression(
    xs: np.ndarray, ys: np.ndarray
) -> Optional[Tuple[float, float, float]]:
    """
    Returns (slope, intercept, r_squared) if fit is possible, else None.
    """
    if xs.size < 2:
        return None
    try:
        slope, intercept = np.polyfit(xs, ys, 1)
        # Compute R^2
        y_pred = slope * xs + intercept
        ss_res = float(np.sum((ys - y_pred) ** 2))
        ss_tot = float(np.sum((ys - np.mean(ys)) ** 2))
        r2 = 0.0 if ss_tot == 0.0 else 1 - ss_res / ss_tot
        return slope, intercept, r2
    except Exception:
        return None


def _format_r2(r2: float) -> str:
    try:
        return f"R²={r2:.3f}"
    except Exception:
        return "R²=NA"


def generate_scatter_image(
    points: Iterable[Tuple[str, float, float]],
    *,
    x_label: str,
    y_label: str,
    title: str,
    subtitle: Optional[str] = None,
    slug: str,
    add_regression: bool = False,
    add_residuals: bool = False,
    x_percent: bool = False,
    y_percent: bool = False,
    add_quadrant_axes: bool = False,
    x_left_label: Optional[str] = None,
    x_right_label: Optional[str] = None,
    y_bottom_label: Optional[str] = None,
    y_top_label: Optional[str] = None,
    footer_text: Optional[str] = None,
    add_identity_line: bool = False,
    residuals_to_identity: bool = False,
    trend_fn=None,
    trend_r2: Optional[float] = None,
) -> Dict[str, str]:
    """
    Generate a scatter image under ui/public/analysis and return {imagePath, title, subtitle}.

    - points: iterable of (label, x, y) for each member/entity
    - slug: filename/stem for cleanup and saving (e.g., "lfwt")
    - add_regression: overlay best-fit line and append R² to subtitle
    - add_residuals: include residuals subplot below the main chart
    - trend_fn: a precomputed trend (vectorized x -> y) to draw instead of a
      fitted straight line; residuals (if add_residuals) are measured to it
    """
    _ensure_images_dir()
    _cleanup_previous_images()

    labels: List[str] = []
    xs_list: List[float] = []
    ys_list: List[float] = []
    for name, x, y in points:
        if x is None or y is None:
            continue
        if isinstance(x, float) and (math.isinf(x) or math.isnan(x)):
            continue
        if isinstance(y, float) and (math.isinf(y) or math.isnan(y)):
            continue
        labels.append(str(name))
        xs_list.append(float(x))
        ys_list.append(float(y))

    xs = np.array(xs_list, dtype=float)
    ys = np.array(ys_list, dtype=float)

    # Same look as the report deck's dot plots (see draw_dots / DOT_STYLE)
    # fall back to DejaVu for glyphs Helvetica lacks (the ← ↑ → ↓ quadrant arrows)
    plt.rcParams["font.family"] = [dot_font(), "DejaVu Sans"]
    muted = DOT_STYLE["muted"]
    fig, ax_main = plt.subplots(1, 1, figsize=(10, 6.5), layout="constrained")
    pts = list(zip(labels, xs_list, ys_list))

    subtitle_text = subtitle
    trend = trend_fn
    r2 = trend_r2
    if trend is None and add_regression and xs.size >= 2:
        fit = _fit_regression(xs, ys)
        if fit is not None:
            slope, intercept, r2 = fit

            def trend(v, slope=slope, intercept=intercept):
                return slope * np.asarray(v, dtype=float) + intercept

    if trend is not None and r2 is not None:
        r2_text = _format_r2(r2)
        subtitle_text = f"{subtitle_text} · {r2_text}" if subtitle_text else r2_text

    def quadrants(ax):
        """Midlines with directional labels (lfwt)."""
        texts = []
        # After initial draw, use current limits to place midlines
        x_min, x_max = ax.get_xlim()
        y_min, y_max = ax.get_ylim()
        x_mid = (x_min + x_max) / 2.0
        y_mid = (y_min + y_max) / 2.0
        ax.axvline(x_mid, color="#9ca3af", linestyle="--", linewidth=1.0, alpha=0.8)
        ax.axhline(y_mid, color="#9ca3af", linestyle="--", linewidth=1.0, alpha=0.8)
        # Use axes-fraction coords for labels so they hug the edges
        if x_left_label:
            texts.append(
                ax.annotate(
                    x_left_label,
                    xy=(0.02, 0.52),
                    xycoords="axes fraction",
                    ha="left",
                    va="center",
                    fontsize=10,
                    color="#374151",
                )
            )
        if x_right_label:
            texts.append(
                ax.annotate(
                    x_right_label,
                    xy=(0.98, 0.52),
                    xycoords="axes fraction",
                    ha="right",
                    va="center",
                    fontsize=10,
                    color="#374151",
                )
            )
        if y_top_label:
            texts.append(
                ax.annotate(
                    y_top_label,
                    xy=(0.5, 0.98),
                    xycoords="axes fraction",
                    ha="center",
                    va="top",
                    fontsize=10,
                    color="#374151",
                )
            )
        if y_bottom_label:
            texts.append(
                ax.annotate(
                    y_bottom_label,
                    xy=(0.5, 0.02),
                    xycoords="axes fraction",
                    ha="center",
                    va="bottom",
                    fontsize=10,
                    color="#374151",
                )
            )

        return texts

    draw_dots(
        fig,
        ax_main,
        pts,
        trend=trend,
        residuals=bool(add_residuals and trend is not None),
        decorate=quadrants if add_quadrant_axes else None,
    )
    note = "\n".join(line.strip() for line in (subtitle_text or "").splitlines())
    style_dot_axes(ax_main, x_label, y_label, muted, note)
    fig.suptitle(
        textwrap.fill(title, width=60),
        x=0.01,
        ha="left",
        fontsize=18,
        fontweight="bold",
        color=DOT_STYLE["text"],
    )

    # Optional percentage tick formatting
    if x_percent or y_percent:
        from matplotlib.ticker import FuncFormatter

        if x_percent:
            ax_main.xaxis.set_major_formatter(FuncFormatter(lambda v, pos: f"{v:.0f}%"))
        if y_percent:
            ax_main.yaxis.set_major_formatter(FuncFormatter(lambda v, pos: f"{v:.0f}%"))

    # Optional y = x identity line (useful when both axes share units)
    if add_identity_line and xs.size >= 1:
        x_min, x_max = ax_main.get_xlim()
        y_min, y_max = ax_main.get_ylim()
        lo, hi = max(x_min, y_min), min(x_max, y_max)
        if lo < hi:
            ax_main.plot(
                [lo, hi], [lo, hi], color=muted, linestyle="--", linewidth=1.2, zorder=1
            )
            ax_main.set_xlim(x_min, x_max)
            ax_main.set_ylim(y_min, y_max)
        if residuals_to_identity:
            for xi, yi in zip(xs, ys):
                ax_main.plot(
                    [xi, xi],
                    [xi, yi],
                    color=muted,
                    linestyle=(0, (1, 2)),
                    linewidth=1.3,
                )

    # Optional footer text (e.g., date range): top-right, level with the title,
    # where the constrained layout leaves room (the bottom holds the x label)
    if footer_text:
        fig.text(
            0.995,
            0.995,
            footer_text,
            ha="right",
            va="top",
            fontsize=10,
            color=DOT_STYLE["muted"],
        )

    # Save image
    ts = datetime.now().strftime("%Y%m%d-%H%M%S")
    filename = f"{slug}-{ts}.png"
    filepath = os.path.join(IMAGES_DIR, filename)
    fig.savefig(filepath, dpi=160, facecolor="white")
    plt.close(fig)

    return {
        "imagePath": f"/images/{filename}",
        "title": title,
        "subtitle": subtitle_text or "",
    }


# --------------------------------------------------------------- dot plots
# One look for every scatter: the report deck's slides and the website.
DOT_STYLE = {
    "font": "Helvetica Neue",
    "accent": "#2F6FDE",
    "muted": "#6B7280",
    "text": "#111111",
    "grid": "#E5E7EB",
    "spine": "#BFC5CD",
}


def dot_font(preferred: str = DOT_STYLE["font"]) -> str:
    """The preferred font if matplotlib can find it, else its default."""
    from matplotlib import font_manager

    names = {f.name for f in font_manager.fontManager.ttflist}
    return preferred if preferred in names else "DejaVu Sans"


def draw_dots(
    fig,
    ax,
    points,
    *,
    trend=None,
    residuals: bool = False,
    residual_format: str = "{:+.2f}",
    accent: str = DOT_STYLE["accent"],
    muted: str = DOT_STYLE["muted"],
    text: str = DOT_STYLE["text"],
    decorate=None,
    earlier=None,
    identity: bool = False,
    identity_label: str = "y = x",
) -> None:
    """Labeled dots, an optional trend (vectorized x -> y) and dotted lines from
    each dot to it labeled with the gap. Labels are placed so they don't
    overlap dots, lines or each other.

    earlier: optional {name: (x, y)} for an earlier timeframe; each shows as a
    faded dot with an arrow to that person's current dot.

    identity: draw a dashed y = x line (labeled identity_label at its top end).

    decorate: optional callable(ax) -> list of matplotlib Text artists, run once
    the axis limits are set; name labels steer clear of the text it returns.
    """
    points = list(points)
    if not points:
        return
    earlier = {k: v for k, v in (earlier or {}).items() if v is not None}
    xs = [x for _, x, _ in points] + [x for x, _ in earlier.values()]
    ys = [y for _, _, y in points] + [y for _, y in earlier.values()]
    span_x = (max(xs) - min(xs)) or 1.0
    span_y = (max(ys) - min(ys)) or 1.0
    x_lo, y_lo = min(xs) - 0.08 * span_x, min(ys) - 0.12 * span_y
    # counts and rates can't be negative: don't pad an axis below zero
    if min(xs) >= 0:
        x_lo = max(x_lo, 0)
    if min(ys) >= 0:
        y_lo = max(y_lo, 0)
    ax.set_xlim(x_lo, max(xs) + 0.08 * span_x)
    ax.set_ylim(y_lo, max(ys) + 0.15 * span_y)
    expected = {}
    if trend is not None:
        lo, hi = ax.get_xlim()
        line_x = [lo + (hi - lo) * k / 120 for k in range(121)]
        if min(xs) > 0:  # curves like log can't extend left of the data
            line_x = [v for v in line_x if v > 0]
        ax.plot(
            line_x,
            [float(v) for v in trend(line_x)],
            color=muted,
            linewidth=2,
            zorder=1,
        )
        expected = {name: float(trend([x])[0]) for name, x, _ in points}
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
    identity_line = None
    if identity:
        (x0, x1), (y0, y1) = ax.get_xlim(), ax.get_ylim()
        lo, hi = max(x0, y0), min(x1, y1)
        if lo < hi:
            ax.plot(
                [lo, hi],
                [lo, hi],
                color=muted,
                linestyle=(0, (5, 4)),
                linewidth=1.4,
                zorder=1,
            )
            identity_line = (lo, hi)
    arrows = []
    for name, x, y in points:
        if name not in earlier:
            continue
        x0, y0 = earlier[name]
        ax.scatter([x0], [y0], s=70, color=accent, alpha=0.3, zorder=2, clip_on=False)
        ax.annotate(
            "",
            xy=(x, y),
            xytext=(x0, y0),
            arrowprops=dict(
                arrowstyle="-|>",
                color=muted,
                lw=1.6,
                shrinkA=5,
                shrinkB=7,
                mutation_scale=14,
            ),
            zorder=2,
        )
        arrows.append(((x0, y0), (x, y)))
    # clip_on=False so a dot sitting on a zero axis isn't cut in half
    ax.scatter(
        [x for _, x, _ in points],
        [y for _, _, y in points],
        s=110,
        color=accent,
        zorder=3,
        clip_on=False,
    )

    # place labels without overlaps: try spots around each dot in order and
    # keep the first whose box (in pixels) clears everything placed so far
    extra_text = list(decorate(ax) or []) if decorate else []
    fig.canvas.draw()
    to_px = ax.transData.transform
    px_per_pt = fig.dpi / 72
    dot_r = 7 * px_per_pt
    taken = [
        (px - dot_r, py - dot_r, px + dot_r, py + dot_r)
        for px, py in (to_px((x, y)) for _, x, y in points)
    ]
    frame = ax.get_window_extent()
    if identity_line is not None:
        lo, hi = identity_line
        for k in range(41):
            v = lo + (hi - lo) * k / 40
            px, py = to_px((v, v))
            taken.append((px - 3, py - 3, px + 3, py + 3))
        if identity_label:
            label = ax.annotate(
                identity_label,
                (hi, hi),
                xytext=(-4, 4),
                textcoords="offset points",
                ha="right",
                va="bottom",
                fontsize=11,
                color=muted,
                rotation=0,
            )
            bb = label.get_window_extent(fig.canvas.get_renderer())
            taken.append((bb.x0, bb.y0, bb.x1, bb.y1))
    for (x0, y0), (x1, y1) in arrows:
        # keep labels off the faded dots and the arrows
        px, py = to_px((x0, y0))
        taken.append((px - dot_r, py - dot_r, px + dot_r, py + dot_r))
        for k in range(1, 20):
            ax_, ay_ = to_px((x0 + (x1 - x0) * k / 20, y0 + (y1 - y0) * k / 20))
            taken.append((ax_ - 3, ay_ - 3, ax_ + 3, ay_ + 3))
    renderer = fig.canvas.get_renderer()
    for artist in extra_text:
        bb = artist.get_window_extent(renderer)
        taken.append((bb.x0, bb.y0, bb.x1, bb.y1))
    if expected:
        # keep labels off the trend line and the dotted gap lines too
        for lx, ly in zip(line_x, trend(line_x)):
            px, py = to_px((lx, float(ly)))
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


def style_dot_axes(
    ax,
    x_title: str = "",
    y_title: str = "",
    muted: str = DOT_STYLE["muted"],
    note: str = "",
):
    ax.set_xlabel(x_title, color=muted, fontsize=14, labelpad=8)
    ax.set_ylabel(y_title, color=muted, fontsize=14, labelpad=8)
    ax.grid(axis="y", color=DOT_STYLE["grid"], linewidth=1)
    ax.grid(axis="x", visible=False)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(DOT_STYLE["spine"])
    ax.tick_params(colors=muted, labelsize=12)
    if note:  # e.g. how the trend was fit and its R²
        ax.set_title(note, loc="left", fontsize=13, color=muted, pad=10)
