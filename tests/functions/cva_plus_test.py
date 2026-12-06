import pytest

from src.functions.definitions.cva_plus import (
    CVA_PLUS_CATEGORY,
    EFFICIENCY_COMPONENT_CATEGORY,
    VOLUME_COMPONENT_CATEGORY,
    CVAPlus,
)
from tests.testutils import format_param, run_table_test


@pytest.mark.parametrize(
    "csv,fn_args,expected_result",
    [
        (
            "basic",
            [],
            {
                "Names": ["Alice", "Bob", "Carol"],
                CVA_PLUS_CATEGORY: [162.41, 98.87, 38.72],
                VOLUME_COMPONENT_CATEGORY: [109.81, 112.76, 77.44],
                EFFICIENCY_COMPONENT_CATEGORY: [215.02, 84.98, 0.0],
                # raw inputs; adjusted efficiency = raw × audience factor
                "Message series": [2, 2, 1],
                "Reactions sent": [1, 1, 1],
                "Conversations joined": [3, 3, 2],
                "Join rate (%)": [100.0, 100.0, 66.67],
                "Conversations started": [1, 1, 1],
                "Conversation value": [3.56, 3.87, 2.55],
                "Best reactions per series": [0.6, 0.25, 0.0],
                "Series hit rate (%)": [50.0, 50.0, 0.0],
                "Audience factor": [1.04, 0.67, 1.87],
            },
        ),
    ],
    ids=format_param,
)
def test_table(csv, fn_args, expected_result):
    run_table_test(CVAPlus(), "cva_plus", csv, fn_args, expected_result)


def test_series_stats_use_best_message_and_positive_hits():
    from tests.testutils import get_chat_members, load_csv, parse_fn_args

    df = load_csv("cva_plus", "basic")
    fn = CVAPlus()
    fn.run(df, parse_fn_args("cva_plus", "table"), get_chat_members(df))
    stats = fn._member_stats_cache["__all__"]
    # Alice: 2 series, best reaction a love (1.2) on one of them, scaled by
    # her audience factor (see test_audience_factor_offsets_who_can_react)
    fair = fn._audience_factors(
        fn._original_messages_df, fn._series_stats(fn._original_messages_df)
    )
    assert stats["Alice"]["message_series"] == 2
    assert stats["Alice"]["best_reactions_per_series"] == pytest.approx(
        0.6 * fair["Alice"]
    )
    assert stats["Alice"]["series_hit_rate"] == pytest.approx(0.5 * fair["Alice"])
    # Carol's only reaction is a "?" (weight 0): not a hit
    assert stats["Carol"]["series_hit_rate"] == 0
    # conversation value splits the one conversation's score by contribution
    value = sum(s["conversation_value"] for s in stats.values())
    assert value > 0 and stats["Bob"]["conversation_value"] == max(
        s["conversation_value"] for s in stats.values()
    )


def test_graph_mode_runs_per_period():
    from tests.testutils import get_chat_members, load_csv, parse_fn_args

    df = load_csv("cva_plus", "basic")
    args = parse_fn_args(
        "cva_plus",
        "graph",
        "--graph-time-interval",
        "hour_of_day",
        "--category",
        CVA_PLUS_CATEGORY,
    )
    result, _ = CVAPlus().run(df, args, get_chat_members(df))
    assert result["labels"] and result["datasets"]


def test_audience_factor_offsets_who_can_react():
    from tests.testutils import get_chat_members, load_csv, parse_fn_args

    df = load_csv("cva_plus", "basic")
    fn = CVAPlus()
    fn.run(df, parse_fn_args("cva_plus", "table"), get_chat_members(df))
    originals = fn._original_messages_df
    fair = fn._audience_factors(originals, fn._series_stats(originals))
    # series: Alice 2, Bob 2, Carol 1. Weighted reactions given to others:
    # Carol 1.2 (love), Alice 0.5 (like), Bob 0 (question). Rates per series
    # others sent: Alice 0.5/3, Bob 0, Carol 1.2/4.
    rate = {"Alice": 0.5 / 3, "Bob": 0.0, "Carol": 0.3}
    expected = {m: sum(r for g, r in rate.items() if g != m) for m in rate}
    average = sum(expected.values()) / 3
    for member in rate:
        assert fair[member] == pytest.approx(average / expected[member])
    # Carol's audience (Alice, Bob) is the stingiest, so she's scaled up most
    assert fair["Carol"] > fair["Alice"] > fair["Bob"]
