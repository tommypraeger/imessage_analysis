import datetime
import os

import pandas as pd

from src.utils import constants, helpers, sql


def _year_from_apple_ns(value):
    utc = pd.to_datetime(value + constants.TIME_OFFSET, unit="ns", utc=True)
    local_tz = datetime.datetime.now().astimezone().tzinfo
    return int(utc.tz_convert(local_tz).year)


def main(args):
    """Return the first and last year that a chat (or CSV) has messages in."""
    try:
        if args.csv:
            if not os.path.isfile(args.csv_file_path):
                raise Exception(f"File not found at {args.csv_file_path}")
            df = pd.read_csv(args.csv_file_path, usecols=lambda c: c == "time")
            if "time" not in df.columns:
                return {"firstYear": None, "lastYear": None}
            times = pd.to_datetime(df["time"], errors="coerce").dropna()
            if times.empty:
                return {"firstYear": None, "lastYear": None}
            return {
                "firstYear": int(times.min().year),
                "lastYear": int(times.max().year),
            }

        try:
            lo, hi = sql.get_time_range(args.name)
        except KeyError:
            kind = "group chat " if args.group else ""
            raise Exception(f"Please add {kind}{args.name} as a contact")
        if lo is None or hi is None:
            return {"firstYear": None, "lastYear": None}
        return {
            "firstYear": _year_from_apple_ns(lo),
            "lastYear": _year_from_apple_ns(hi),
        }
    except Exception as e:
        return helpers.make_error_message(e)
