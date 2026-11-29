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
                CVA_PLUS_CATEGORY: [147.39, 111.38, 41.24],
                VOLUME_COMPONENT_CATEGORY: [107.72, 109.81, 82.47],
                EFFICIENCY_COMPONENT_CATEGORY: [187.06, 112.94, 0.0],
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
    # Alice: 2 series, best reaction a love (1.2) on one of them
    assert stats["Alice"]["message_series"] == 2
    assert stats["Alice"]["best_reactions_per_series"] == pytest.approx(0.6)
    assert stats["Alice"]["series_hit_rate"] == pytest.approx(0.5)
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
