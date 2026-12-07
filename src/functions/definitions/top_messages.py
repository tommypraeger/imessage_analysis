"""Top Messages: the most-reacted messages, by total reactions or variety."""

import base64
import os
import tempfile

from src.functions import Function
from src.utils import highlights

DEFAULT_TOP_N = 10
THUMBNAIL_PX = 480


class TopMessages(Function):
    @staticmethod
    def get_function_name():
        return "top_messages"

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
            raise ValueError("Top Messages is available as a table only")
        n = getattr(args, "top_n", None) or DEFAULT_TOP_N
        rank_by = getattr(args, "rank_by", None) or "reactions"
        items = highlights.top_messages(df, n=n, rank_by=rank_by)
        rows = df.drop_duplicates("guid").set_index("guid") if "guid" in df else None
        for item in items:
            if (
                item["hasAttachment"]
                and rows is not None
                and item["guid"] in rows.index
            ):
                item["thumbnail"] = thumbnail(rows.loc[item["guid"]])
        return {"highlightData": {"kind": "messages", "items": items}}, df


def thumbnail(row):
    """A small embedded JPEG of the message's photo, or None."""
    from src.report.data import attachment_image

    with tempfile.TemporaryDirectory() as tmp:
        path = attachment_image(row, tmp, max_px=THUMBNAIL_PX)
        if not path:
            return None
        ext = os.path.splitext(path)[1].lstrip(".").lower()
        mime = "jpeg" if ext in ("jpg", "jpeg") else ext
        with open(path, "rb") as fh:
            data = base64.b64encode(fh.read()).decode("ascii")
        return f"data:image/{mime};base64,{data}"
