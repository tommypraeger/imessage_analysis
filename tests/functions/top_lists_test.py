from src.functions.definitions.top_conversations import TopConversations
from src.functions.definitions.top_messages import TopMessages
from tests.testutils import get_chat_members, load_csv, parse_fn_args


def _run(fn, name, *args):
    df = load_csv("set_ups", "basic")
    result, _ = fn.run(df, parse_fn_args(name, "table", *args), get_chat_members(df))
    return result["highlightData"]


def test_top_messages_rank_by_reactions_then_time():
    data = _run(TopMessages(), "top_messages")
    assert data["kind"] == "messages"
    # g2 and g6 both have 2 reactions; the earlier one wins the tie
    assert [m["guid"] for m in data["items"]] == ["g2", "g6", "g4"]
    assert data["items"][0]["reactions"] == [
        {"type": "laugh", "emoji": "😂", "count": 2}
    ]


def test_top_messages_variety_and_limit():
    data = _run(TopMessages(), "top_messages", "--rank-by", "variety", "--top-n", "1")
    # g6 got two kinds of reaction (‼️ ❓)
    assert [m["guid"] for m in data["items"]] == ["g6"]


def test_top_conversations_lists_best_first():
    data = _run(TopConversations(), "top_conversations", "--minutes-threshold", "30")
    items = data["items"]
    assert data["kind"] == "conversations"
    assert [c["rank"] for c in items] == list(range(1, len(items) + 1))
    assert items[0]["start"] == "2000-01-01 12:00:00"
    assert items[0]["opener"]["text"] == "why did the chicken"
    assert items[0]["bestMessage"]["guid"] == "g2"
