"""Top Conversations: the best conversations, ranked by size × spread × heat^¼."""

from src.functions import Function
from src.utils import highlights

DEFAULT_TOP_N = 10


class TopConversations(Function):
    @staticmethod
    def get_function_name():
        return "top_conversations"

    @staticmethod
    def get_categories():
        return []

    @staticmethod
    def get_categories_allowing_graph_total():
        return []

    @staticmethod
    def process_messages_df(df, args):
        return df

    @staticmethod
    def get_results(output_dict, df, args, time_period=None, member_name=None):
        pass

    def run(self, df, args, chat_members):
        if not args.table:
            raise ValueError("Top Conversations is available as a table only")
        n = getattr(args, "top_n", None) or DEFAULT_TOP_N
        items = highlights.top_conversations(
            df, chat_members, n=n, minutes=getattr(args, "minutes_threshold", None)
        )
        return {"highlightData": {"kind": "conversations", "items": items}}, df
