import argparse
import sys

from src.functions import get_functions
from src.utils import constants


def get_analysis_args(args):
    parser = argparse.ArgumentParser(description="run analysis on text messages")

    parser.add_argument("--name", type=str, help="name of person or group chat")
    parser.add_argument("--export", action="store_true", help="export data to csv")
    parser.add_argument(
        "--from-date", type=str, help="date to start from. format mmddyy"
    )
    parser.add_argument("--to-date", type=str, help="date to end at. format mmddyy")
    parser.add_argument(
        "--group", action="store_true", help="desired chat is a group chat"
    )
    parser.add_argument(
        "--csv", action="store_true", help="messages are uploaded as a csv"
    )
    parser.add_argument(
        "--csv-file-path",
        type=str,
        help="path to messages csv file",
        required="--csv" in sys.argv,
    )

    # phrase args
    parser.add_argument("--phrase", type=str, help="phrase to search for")
    parser.add_argument(
        "--separate", action="store_true", help="separate phrase into words"
    )
    parser.add_argument(
        "--case-sensitive", action="store_true", help="make search case sensitive"
    )
    parser.add_argument("--regex", action="store_true", help="use RegEx")

    parser.add_argument(
        "--print-messages", action="store_true", help="print found messages"
    )  # not currently implemented
    parser.add_argument(
        "--graph-individual",
        action="store_true",
        help="graph lines for each person in group",
    )
    parser.add_argument(
        "--mime-type", type=str, help="MIME type of message to search for"
    )
    parser.add_argument(
        "--reaction-type",
        type=str,
        choices=["all", "total"] + constants.REACTION_TYPES,
        help="Filter for reaction type in reaction-based functions",
        required=False,
    )
    parser.add_argument(
        "--minutes-threshold",
        type=int,
        help="Threshold in minutes from last messages for a message to be considered a conversation starter",
    )
    parser.add_argument(
        "--top-n", type=int, help="Top Conversations / Messages: how many to show"
    )
    parser.add_argument(
        "--rank-by",
        type=str,
        choices=["reactions", "variety"],
        help="Top Messages: rank by total reactions or by kinds of reaction",
    )
    parser.add_argument(
        "--set-up-self",
        type=str,
        choices=["nobody", "last_other"],
        help="Set-ups: who gets credit when the punchliner texted right before "
        "(nobody, or the last other person)",
    )
    parser.add_argument(
        "--set-up-minutes",
        type=float,
        help="Set-ups: how close (minutes) the set-up must be to the punchline",
    )
    parser.add_argument(
        "--exclude-reactions",
        action="store_true",
        help="Exclude reactions when computing applicable metrics",
    )
    parser.add_argument(
        "--cva-volume-weight",
        type=float,
        help="Weight (0-100) assigned to volume stats for CVA+",
    )
    parser.add_argument(
        "--cva-efficiency-weight",
        type=float,
        help="Weight (0-100) assigned to efficiency stats for CVA+",
    )

    parser.add_argument(
        "--function",
        type=str,
        required=("--scatter" not in sys.argv),
        choices=get_functions(),
        help="name of function to call",
    )

    output_group = parser.add_mutually_exclusive_group()
    output_group.add_argument(
        "--table", action="store_true", help="output results to view in a table"
    )
    output_group.add_argument(
        "--graph", action="store_true", help="output results to view in a line graph"
    )
    output_group.add_argument(
        "--scatter",
        action="store_true",
        help="output results to view in a scatter plot image",
    )
    parser.add_argument(
        "--category",
        type=str,
        required="--graph" in sys.argv,
        help="which category to return graph data for",
    )
    parser.add_argument(
        "--graph-time-interval",
        type=str,
        required="--graph" in sys.argv,
        choices=["day", "week", "month", "year", "day_of_week", "hour_of_day"],
        help="which time interval to group the data by",
    )

    # Scatter-specific options
    parser.add_argument(
        "--scatter-preset",
        type=str,
        help="use a predefined scatter preset (e.g., lfwt)",
        required=False,
    )
    parser.add_argument(
        "--rroe-volume",
        type=str,
        choices=["messages", "series"],
        help="RROE preset: volume on the x axis (messages or message series)",
        required=False,
    )
    parser.add_argument(
        "--rroe-audience",
        type=float,
        help="RROE preset: how much to correct for who can react to you (0 to 1)",
        required=False,
    )
    parser.add_argument(
        "--rroe-fit",
        type=str,
        choices=["linear", "log"],
        help="RROE preset: trend shape (linear, or log to flatten at high volume)",
        required=False,
    )
    # Custom axis overrides
    parser.add_argument(
        "--x-phrase",
        type=str,
        help="phrase to search for on the X-axis function",
        required=False,
    )
    parser.add_argument(
        "--x-separate",
        action="store_true",
        help="search whole words for X-axis phrase",
    )
    parser.add_argument(
        "--x-case-sensitive",
        action="store_true",
        help="make the X-axis phrase search case sensitive",
    )
    parser.add_argument(
        "--x-regex", action="store_true", help="treat the X-axis phrase as a regex"
    )
    parser.add_argument(
        "--x-mime-type",
        type=str,
        help="MIME type filter for X-axis function",
        required=False,
    )
    parser.add_argument(
        "--x-minutes-threshold",
        type=int,
        help="Minutes threshold override for X-axis conversation-based functions",
    )
    parser.add_argument(
        "--x-function",
        type=str,
        choices=get_functions(),
        help="function to compute X-axis metric",
        required=("--scatter" in sys.argv and "--scatter-preset" not in sys.argv),
    )
    parser.add_argument(
        "--x-category",
        type=str,
        help="category from X function to use",
        required=("--scatter" in sys.argv and "--scatter-preset" not in sys.argv),
    )
    parser.add_argument(
        "--y-function",
        type=str,
        choices=get_functions(),
        help="function to compute Y-axis metric",
        required=("--scatter" in sys.argv and "--scatter-preset" not in sys.argv),
    )
    parser.add_argument(
        "--y-category",
        type=str,
        help="category from Y function to use",
        required=("--scatter" in sys.argv and "--scatter-preset" not in sys.argv),
    )
    parser.add_argument(
        "--y-phrase",
        type=str,
        help="phrase to search for on the Y-axis function",
        required=False,
    )
    parser.add_argument(
        "--y-separate",
        action="store_true",
        help="search whole words for Y-axis phrase",
    )
    parser.add_argument(
        "--y-case-sensitive",
        action="store_true",
        help="make the Y-axis phrase search case sensitive",
    )
    parser.add_argument(
        "--y-regex", action="store_true", help="treat the Y-axis phrase as a regex"
    )
    parser.add_argument(
        "--y-mime-type",
        type=str,
        help="MIME type filter for Y-axis function",
        required=False,
    )
    parser.add_argument(
        "--y-minutes-threshold",
        type=int,
        help="Minutes threshold override for Y-axis conversation-based functions",
    )
    parser.add_argument(
        "--x-cva-volume-weight",
        type=float,
        help="Weight (0-100) assigned to volume stats on X-axis CVA+",
    )
    parser.add_argument(
        "--x-cva-efficiency-weight",
        type=float,
        help="Weight (0-100) assigned to efficiency stats on X-axis CVA+",
    )
    parser.add_argument(
        "--y-cva-volume-weight",
        type=float,
        help="Weight (0-100) assigned to volume stats on Y-axis CVA+",
    )
    parser.add_argument(
        "--y-cva-efficiency-weight",
        type=float,
        help="Weight (0-100) assigned to efficiency stats on Y-axis CVA+",
    )
    parser.add_argument(
        "--scatter-regression",
        action="store_true",
        help="overlay a best-fit regression line on the scatter",
    )
    parser.add_argument(
        "--scatter-residuals",
        action="store_true",
        help="include a residuals subplot below the scatter",
    )
    parser.add_argument(
        "--scatter-identity",
        action="store_true",
        help="draw the y = x identity line on the scatter",
    )
    return parser.parse_args(args)


def get_add_contact_args(args):
    parser = argparse.ArgumentParser(description="add contact")

    parser.add_argument("--name", type=str, help="name of person or group chat")

    group = parser.add_mutually_exclusive_group()
    group.add_argument("--number", type=str, help="phone number of person")
    group.add_argument(
        "--group", action="store_true", help="desired contact is a group chat"
    )

    return parser.parse_args(args)


def get_delete_contact_args(args):
    parser = argparse.ArgumentParser(description="add contact")

    parser.add_argument("--name", type=str, help="name of person or group chat")
    parser.add_argument(
        "--group", action="store_true", help="desired contact is a group chat"
    )

    return parser.parse_args(args)


def get_edit_contact_args(args):
    parser = argparse.ArgumentParser(description="add contact")

    parser.add_argument("--name", type=str, help="name of person or group chat")
    parser.add_argument(
        "--old-name", type=str, help="previous name of person or group chat"
    )

    group = parser.add_mutually_exclusive_group()
    group.add_argument("--number", type=str, help="phone number of person")
    group.add_argument(
        "--group", action="store_true", help="desired contact is a group chat"
    )

    return parser.parse_args(args)


def get_get_categories_args(args):
    parser = argparse.ArgumentParser(description="get possible categories for function")

    parser.add_argument(
        "--function",
        type=str,
        required=True,
        choices=get_functions(),
        help="name of function to call",
    )
    parser.add_argument(
        "--graph-individual",
        action="store_true",
        help="graph lines for each person in group",
    )
    output_group = parser.add_mutually_exclusive_group()
    output_group.add_argument(
        "--table", action="store_true", help="output results to view in a table"
    )
    output_group.add_argument(
        "--graph", action="store_true", help="output results to view in a line graph"
    )

    return parser.parse_args(args)


def get_get_chat_years_args(args):
    parser = argparse.ArgumentParser(description="get year range of a chat")
    parser.add_argument("--name", type=str, help="name of person or group chat")
    parser.add_argument("--group", action="store_true", help="chat is a group chat")
    parser.add_argument("--csv", action="store_true", help="messages are in a csv")
    parser.add_argument("--csv-file-path", type=str, help="path to messages csv")
    return parser.parse_args(args)


def get_export_conversation_args(args):
    parser = argparse.ArgumentParser(
        description="export messages from a time range (e.g. one conversation) to "
        "a self-contained HTML file with attachments embedded"
    )
    parser.add_argument("--name", type=str, help="name of person or group chat")
    parser.add_argument("--group", action="store_true", help="chat is a group chat")
    parser.add_argument("--csv", action="store_true", help="messages are in a csv")
    parser.add_argument("--csv-file-path", type=str, help="path to messages csv")
    parser.add_argument(
        "--start",
        type=str,
        required=True,
        help='first message time, e.g. "2026-06-13 20:15" (a bare date = whole day)',
    )
    parser.add_argument("--end", type=str, help="last message time (inclusive)")
    parser.add_argument("--title", type=str, help="page title")
    parser.add_argument(
        "--output", type=str, help="where to write the file (default: exports/...)"
    )
    parser.add_argument(
        "--max-file-mb",
        type=float,
        default=100,
        help="skip embedding videos/files bigger than this (photos are downsized)",
    )
    return parser.parse_args(args)
