from types import SimpleNamespace
from typing import Dict, List, Tuple

import pandas as pd

from src import functions
from src.utils import constants, helpers
from src.utils.graph_utils import generate_scatter_image


def _copy_args(args, **overrides):
    d = vars(args).copy()
    d.update(overrides)
    return SimpleNamespace(**d)


def _axis_specific_overrides(args, axis: str, fn_name: str) -> Dict:
    if axis not in ("x", "y"):
        return {}
    prefix = f"{axis}_"
    overrides: Dict[str, object] = {}
    if fn_name == "phrase":
        phrase_val = getattr(args, f"{prefix}phrase", None)
        if phrase_val:
            overrides["phrase"] = phrase_val
            overrides["separate"] = bool(getattr(args, f"{prefix}separate", False))
            overrides["case_sensitive"] = bool(
                getattr(args, f"{prefix}case_sensitive", False)
            )
            overrides["regex"] = bool(getattr(args, f"{prefix}regex", False))
    elif fn_name == "mime_type":
        mime_type_val = getattr(args, f"{prefix}mime_type", None)
        if mime_type_val:
            overrides["mime_type"] = mime_type_val
    elif fn_name in (
        "message_series",
        "conversation_starter",
        "participation",
        "solo_conversations",
        "cva_plus",
    ):
        minutes_val = getattr(args, f"{prefix}minutes_threshold", None)
        if minutes_val is not None:
            overrides["minutes_threshold"] = minutes_val
    if fn_name == "cva_plus":
        vol = getattr(args, f"{prefix}cva_volume_weight", None)
        eff = getattr(args, f"{prefix}cva_efficiency_weight", None)
        if vol is not None:
            overrides["cva_volume_weight"] = vol
        if eff is not None:
            overrides["cva_efficiency_weight"] = eff
    return overrides


def _run_function_table(
    df: pd.DataFrame, args, chat_members: List[str], fn_name: str, axis: str = None
) -> Dict:
    override_kwargs = dict(function=fn_name, table=True, graph=False, scatter=False)
    override_kwargs.update(_axis_specific_overrides(args, axis, fn_name))
    fn = functions.get_function_class_by_name(fn_name)
    table_args = _copy_args(args, **override_kwargs)
    result_dict, _ = fn.run(df, table_args, chat_members)
    return result_dict


def _resolve_category_name(
    result_dict: Dict, requested_category: str, fn_name: str, axis: str, args
) -> str:
    """
    Phrase results replace 'the entered phrase' with the actual search term, so custom
    scatter categories using the placeholder need to resolve to the rewritten key.
    """
    if requested_category in result_dict:
        return requested_category
    if fn_name == "phrase":
        phrase_val = None
        if axis == "x":
            phrase_val = getattr(args, "x_phrase", None)
        elif axis == "y":
            phrase_val = getattr(args, "y_phrase", None)
        if not phrase_val:
            phrase_val = getattr(args, "phrase", None)
        if phrase_val:
            actual_key = requested_category.replace(
                "the entered phrase", f'"{phrase_val}"'
            )
            if actual_key in result_dict:
                return actual_key
    return requested_category


def _series_by_member(result_dict: Dict, category: str) -> Dict[str, float]:
    names = result_dict.get("Names", [])
    values = result_dict.get(category, [])
    return dict(zip(names, values))


def _compute_points_custom(
    df: pd.DataFrame, args, chat_members: List[str]
) -> Tuple[List[Tuple[str, float, float]], str, str, str, str, str]:
    # X metric
    x_results = _run_function_table(df, args, chat_members, args.x_function, axis="x")
    resolved_x_category = _resolve_category_name(
        x_results, args.x_category, args.x_function, "x", args
    )
    x_map = _series_by_member(x_results, resolved_x_category)
    # Y metric
    y_results = _run_function_table(df, args, chat_members, args.y_function, axis="y")
    resolved_y_category = _resolve_category_name(
        y_results, args.y_category, args.y_function, "y", args
    )
    y_map = _series_by_member(y_results, resolved_y_category)

    # Join by member name
    points = []
    for name in set(x_map.keys()).intersection(y_map.keys()):
        points.append((name, x_map[name], y_map[name]))

    title = f"{resolved_x_category} vs {resolved_y_category}"
    subtitle = ""
    slug = "custom"
    x_label = resolved_x_category
    y_label = resolved_y_category
    return points, title, subtitle, slug, x_label, y_label


def _compute_points_lfwt(
    df: pd.DataFrame, args, chat_members: List[str]
) -> Tuple[List[Tuple[str, float, float]], str, str, str, str, str]:
    # Ensure conversation columns according to new rules
    df = helpers.compute_conversation_columns(
        df, minutes_threshold=args.minutes_threshold
    )

    # Total conversations in the dataset
    total_conversations = (
        len(pd.unique(df["conversation number"])) if len(df) > 0 else 0
    )

    points = []
    for member in chat_members:
        msgs = helpers.get_messages(df, member_name=member)
        conv_started = int(msgs["is conversation starter?"].sum())
        conv_participated = (
            len(pd.unique(msgs["conversation number"])) if len(msgs) > 0 else 0
        )
        participation_rate = helpers.safe_divide_as_pct(
            conv_participated, total_conversations
        )
        # x as percentage: conversations started / conversations participated in
        x = helpers.safe_divide(conv_started, conv_participated) * 100
        y = participation_rate
        points.append((member, x, y))

    title = "Leader/Feeder vs Walker/Talker"
    # subtitle = "conversations started/conversations participated in vs conversations participation rate"
    subtitle = """Leader/Feeder: how often you start the conversations you take part in
    Walker/Talker: how often you participate in conversations"""
    slug = "lfwt"
    x_label = "Conversations started / Conversations participated in (%)"
    y_label = "Conversations participation in / Total conversations (%)"
    return points, title, subtitle, slug, x_label, y_label


def _run_rroe(
    df: pd.DataFrame, args, chat_members: List[str], footer_text: str = ""
) -> Dict[str, str]:
    """Reactions Received Over Expected: audience-adjusted reactions per message
    (or series) against volume, with a trend line and each member's gap to it.
    See src/utils/reactions_over_expected.py."""
    from src.utils.reactions_over_expected import reactions_over_expected

    audience = getattr(args, "rroe_audience", None)
    roe = reactions_over_expected(
        df,
        chat_members,
        volume=getattr(args, "rroe_volume", None) or "messages",
        audience=1.0 if audience is None else float(audience),
        fit=getattr(args, "rroe_fit", None) or "linear",
        minutes_threshold=getattr(args, "minutes_threshold", None),
    )
    points = [
        (name, row["volume"], row["adjusted"]) for name, row in roe.table.iterrows()
    ]
    return generate_scatter_image(
        points,
        x_label=roe.volume_label,
        y_label=roe.y_label,
        title="Reactions Received Over Expected (RROE)",
        subtitle=roe.description,
        slug="rroe",
        add_residuals=True,
        trend_fn=roe.trend,
        trend_r2=roe.r2,
        footer_text=footer_text or None,
    )


def run_scatter(df: pd.DataFrame, args, chat_members: List[str]) -> Dict[str, str]:
    # Compute date range text: prefer explicit args; fallback to df time bounds
    def _fmt_date(d):
        try:
            return d.strftime("%Y-%m-%d")
        except Exception:
            return str(d)

    try:
        start_dt = helpers.parse_date(args.from_date)
    except Exception:
        start_dt = pd.to_datetime(df["time"].min())
    try:
        end_dt = helpers.parse_date(args.to_date)
    except Exception:
        end_dt = pd.to_datetime(df["time"].max())
    date_range_text = f"Date range: {_fmt_date(start_dt)} — {_fmt_date(end_dt)}"

    # Determine mode: preset or custom
    preset_lower = (getattr(args, "scatter_preset", None) or "").lower()
    if preset_lower:
        if preset_lower == "lfwt":
            points, title, subtitle, slug, x_label, y_label = _compute_points_lfwt(
                df, args, chat_members
            )
        elif preset_lower == "rroe":
            return _run_rroe(df, args, chat_members, footer_text=date_range_text)
        else:
            raise ValueError(f"Unknown scatter preset: {preset_lower}")
    else:
        # Custom X/Y metrics from functions/categories
        if not (
            getattr(args, "x_function", None)
            and getattr(args, "x_category", None)
            and getattr(args, "y_function", None)
            and getattr(args, "y_category", None)
        ):
            raise ValueError(
                "Custom scatter requires x-function, x-category, y-function, and y-category"
            )
        points, title, subtitle, slug, x_label, y_label = _compute_points_custom(
            df, args, chat_members
        )

    # Generate image
    return generate_scatter_image(
        points,
        x_label=x_label,
        y_label=y_label,
        title=title,
        subtitle=subtitle or None,
        slug=slug,
        add_regression=getattr(args, "scatter_regression", False),
        add_residuals=(
            getattr(args, "scatter_regression", False)
            and getattr(args, "scatter_residuals", False)
        ),
        x_percent=(preset_lower == "lfwt"),
        y_percent=(preset_lower == "lfwt"),
        add_quadrant_axes=(preset_lower == "lfwt"),
        x_left_label=("← Feeder" if preset_lower == "lfwt" else None),
        x_right_label=("Leader →" if preset_lower == "lfwt" else None),
        y_bottom_label=("Walker ↓" if preset_lower == "lfwt" else None),
        y_top_label=("Talker ↑" if preset_lower == "lfwt" else None),
        footer_text=date_range_text,
        add_identity_line=getattr(args, "scatter_identity", False),
    )
