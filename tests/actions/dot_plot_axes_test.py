import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from src.utils.graph_utils import draw_dots  # noqa: E402


def _limits(points):
    fig, ax = plt.subplots()
    draw_dots(fig, ax, points)
    limits = ax.get_xlim(), ax.get_ylim()
    plt.close(fig)
    return limits


def test_axes_never_pad_below_zero_for_non_negative_data():
    (x_lo, _), (y_lo, _) = _limits([("A", 0, 0), ("B", 5, 12), ("C", 2, 4)])
    assert x_lo == 0 and y_lo == 0


def test_axes_still_pad_when_data_starts_above_zero():
    (x_lo, _), (y_lo, _) = _limits([("A", 2, 3), ("B", 16, 12)])
    assert 0 < x_lo < 2 and 0 < y_lo < 3


def test_negative_data_keeps_its_padding():
    (_, _), (y_lo, _) = _limits([("A", 1, -0.2), ("B", 2, 0.3)])
    assert y_lo < -0.2


def test_identity_line_spans_the_shared_range():
    fig, ax = plt.subplots()
    draw_dots(fig, ax, [("A", 1, 2), ("B", 3, 1)], identity=True, identity_label="")
    lines = [
        ln for ln in ax.get_lines() if list(ln.get_xdata()) == list(ln.get_ydata())
    ]
    plt.close(fig)
    assert len(lines) == 1
    lo, hi = lines[0].get_xdata()
    assert lo < 1 and hi > 2  # covers where both axes overlap
