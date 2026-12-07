"""Export the messages from one stretch of time (e.g. a conversation) to HTML."""

import datetime
import os
import re
from types import SimpleNamespace

from src.actions.analysis import analysis
from src.utils import constants, conversation_html, helpers, highlights

EXPORT_DIR = "exports"
# reactions can land well after the last message; look this far past the end
REACTION_GRACE = datetime.timedelta(days=2)


def main(args):
    try:
        start = helpers.parse_date(args.start)
        end = helpers.parse_date(args.end) if args.end else None
    except ValueError as e:
        return helpers.make_error_message(f"Bad start/end: {e}")
    if end is None:
        # a bare date exports that whole day
        end = start.replace(hour=23, minute=59, second=59)
    if end < start:
        return helpers.make_error_message("End is before start")

    load = SimpleNamespace(
        name=args.name,
        group=args.group,
        csv=args.csv,
        csv_file_path=args.csv_file_path,
        from_date=start.strftime(highlights.TIME_FORMAT),
        to_date=(end + REACTION_GRACE).strftime(highlights.TIME_FORMAT),
    )
    try:
        df = analysis.build_df(load)
    except Exception as e:
        return helpers.make_error_message(e)
    if "message_type" in df:
        df["message_type"] = df["message_type"].map(constants.MESSAGE_TYPES).fillna("")
    else:
        df["message_type"] = ""

    messages = highlights.messages_between(df, start, end)
    if not len(messages):
        return helpers.make_error_message("No messages in that time range")

    title = args.title or f"{args.name or 'Messages'} · {start:%b %-d, %Y %-I:%M %p}"
    page = conversation_html.render(
        messages,
        title,
        conversation_html.default_subtitle(messages),
        max_file_mb=args.max_file_mb,
    )
    path = args.output or os.path.join(
        EXPORT_DIR, f"{_slug(args.name or 'messages')}_{start:%Y-%m-%d_%H%M}.html"
    )
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(page)
    return {
        "exportPath": "/" + EXPORT_DIR + "/" + os.path.basename(path),
        "filePath": os.path.abspath(path),
        "messages": int(len(messages)),
    }


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "messages"
