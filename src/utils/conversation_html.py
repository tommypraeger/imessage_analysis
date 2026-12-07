"""Export messages to a single self-contained HTML page.

Attachments are embedded as data URIs, so the file works on its own (send it,
open it offline). Photos are converted to JPEG and downsized; videos and other
files are embedded as they are, up to `max_file_mb` each.
"""

import base64
import html
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
from typing import Dict, Iterable, Optional

import pandas as pd

from src.utils.highlights import reaction_summary

SENDER_COLORS = [
    "#2f6fde",
    "#d9480f",
    "#2b8a3e",
    "#9c36b5",
    "#c2255c",
    "#1098ad",
    "#e67700",
    "#5c7cfa",
]
URL_RE = re.compile(r"https?://[^\s<]+")

CSS = """
body { font: 15px/1.4 -apple-system, BlinkMacSystemFont, "Helvetica Neue", sans-serif;
  margin: 0; background: #f4f4f6; color: #1c1c1e; }
main { max-width: 720px; margin: 0 auto; padding: 24px 16px 64px; }
header h1 { font-size: 22px; margin: 0 0 4px; }
header p { margin: 0; color: #6e6e73; font-size: 13px; }
.day { text-align: center; color: #6e6e73; font-size: 12px; margin: 24px 0 8px; }
.msg { margin: 6px 0; }
.who { font-size: 12px; font-weight: 600; margin: 10px 0 2px 4px; }
.bubble { display: inline-block; max-width: 85%; background: #fff; border-radius: 16px;
  padding: 8px 12px; box-shadow: 0 1px 1px rgba(0,0,0,.06); white-space: pre-wrap;
  overflow-wrap: anywhere; }
.bubble img, .bubble video { display: block; max-width: 100%; max-height: 480px;
  border-radius: 10px; margin: 2px 0; }
.bubble audio { display: block; margin: 4px 0; }
.time { color: #8e8e93; font-size: 11px; margin-left: 6px; }
.reply { color: #6e6e73; font-size: 12px; border-left: 3px solid #d1d1d6;
  padding-left: 6px; margin: 0 0 4px; }
.reacts { margin: 2px 0 0 8px; font-size: 13px; }
.reacts span { background: #fff; border-radius: 10px; padding: 1px 7px; margin-right: 4px;
  box-shadow: 0 1px 1px rgba(0,0,0,.06); }
.missing { color: #8e8e93; font-style: italic; }
a { color: #2f6fde; }
"""


def _data_uri(path: str, mime: str) -> str:
    with open(path, "rb") as fh:
        return f"data:{mime};base64,{base64.b64encode(fh.read()).decode('ascii')}"


def _photo_uri(row, max_px: int) -> Optional[str]:
    from src.report.data import attachment_image

    with tempfile.TemporaryDirectory() as tmp:
        path = attachment_image(row, tmp, max_px=max_px)
        if not path:
            return None
        mime = mimetypes.guess_type(path)[0] or "image/jpeg"
        return _data_uri(path, mime)


def _audio_uri(src: str) -> Optional[str]:
    """Voice memos are .caf, which browsers can't play: convert to m4a."""
    if not src.lower().endswith(".caf"):
        return _data_uri(src, mimetypes.guess_type(src)[0] or "audio/mpeg")
    if not shutil.which("afconvert"):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "audio.m4a")
        try:
            subprocess.run(
                ["afconvert", "-f", "m4af", "-d", "aac", src, out],
                check=True,
                capture_output=True,
                timeout=120,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return _data_uri(out, "audio/mp4")


def attachment_html(row, max_px: int = 1200, max_file_mb: float = 100) -> str:
    """The message's attachment as embedded HTML, or a note if it's missing."""
    src = row.get("attachment_path")
    if not isinstance(src, str) or not src:
        return ""
    src = os.path.expanduser(src)
    name = html.escape(os.path.basename(src))
    if not os.path.isfile(src):
        return f'<div class="missing">📎 {name} (not on this Mac)</div>'
    kind = str(row.get("type") or mimetypes.guess_type(src)[0] or "")
    if os.path.getsize(src) > max_file_mb * 1024 * 1024 and not kind.startswith(
        "image/"
    ):
        return f'<div class="missing">📎 {name} (too large to embed)</div>'
    if kind.startswith("image/"):
        uri = _photo_uri(row, max_px)
        if uri:
            return f'<img src="{uri}" alt="{name}">'
    elif kind.startswith("video/"):
        mime = "video/mp4" if src.lower().endswith(".mov") else kind
        return (
            f'<video controls preload="metadata" src="{_data_uri(src, mime)}"></video>'
        )
    elif kind.startswith("audio/"):
        uri = _audio_uri(src)
        if uri:
            return f'<audio controls src="{uri}"></audio>'
    mime = kind or "application/octet-stream"
    return f'<a download="{name}" href="{_data_uri(src, mime)}">📎 {name}</a>'


def _text_html(text: str) -> str:
    escaped = html.escape(text)
    return URL_RE.sub(
        lambda m: f'<a href="{m.group(0)}" target="_blank" rel="noopener">'
        f"{m.group(0)}</a>",
        escaped,
    )


def render(
    messages: pd.DataFrame,
    title: str,
    subtitle: str = "",
    names: Optional[Dict[str, str]] = None,
    max_px: int = 1200,
    max_file_mb: float = 100,
) -> str:
    """messages: one row per real message with reactions_per_user (see
    highlights.originals), sorted by time."""
    names = names or {}
    show = lambda s: names.get(str(s), str(s))  # noqa: E731
    senders = list(dict.fromkeys(str(s) for s in messages["sender"]))
    color = {s: SENDER_COLORS[i % len(SENDER_COLORS)] for i, s in enumerate(senders)}
    by_guid = (
        {str(g): r for g, (_, r) in zip(messages["guid"], messages.iterrows())}
        if "guid" in messages
        else {}
    )

    parts = []
    last_day, last_sender = None, None
    for _, row in messages.iterrows():
        day = row["time"].strftime("%A, %B %-d, %Y")
        if day != last_day:
            parts.append(f'<div class="day">{day}</div>')
            last_day, last_sender = day, None
        sender = str(row["sender"])
        if sender != last_sender:
            parts.append(
                f'<div class="who" style="color:{color[sender]}">'
                f"{html.escape(show(sender))}</div>"
            )
            last_sender = sender
        body = []
        parent = by_guid.get(str(row.get("replied_to")))
        if parent is not None:
            quoted = str(parent.get("text") or "📎 attachment").replace("￼", "")
            quoted = quoted.strip()[:80] or "📎 attachment"
            body.append(
                f'<div class="reply">↪ {html.escape(show(parent["sender"]))}: '
                f"{html.escape(quoted)}</div>"
            )
        attachment = attachment_html(row, max_px=max_px, max_file_mb=max_file_mb)
        if attachment:
            body.append(attachment)
        text = row.get("text")
        text = text.replace("￼", "").strip() if isinstance(text, str) else ""
        if text:
            body.append(_text_html(text))
        if not body:
            body.append('<span class="missing">(empty message)</span>')
        reacts = reaction_summary(row.get("reactions_per_user"))
        reacts_html = (
            '<div class="reacts">'
            + "".join(
                f'<span title="{html.escape(r["type"])}">{r["emoji"]} {r["count"]}</span>'
                for r in reacts
            )
            + "</div>"
            if reacts
            else ""
        )
        parts.append(
            '<div class="msg"><div class="bubble">'
            + "".join(body)
            + f'</div><span class="time">{row["time"]:%-I:%M %p}</span>'
            + reacts_html
            + "</div>"
        )

    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{html.escape(title)}</title><style>{CSS}</style></head><body><main>"
        f"<header><h1>{html.escape(title)}</h1>"
        + (f"<p>{html.escape(subtitle)}</p>" if subtitle else "")
        + "</header>"
        + "\n".join(parts)
        + "</main></body></html>\n"
    )


def default_subtitle(messages: pd.DataFrame, extra: Iterable[str] = ()) -> str:
    people = ", ".join(dict.fromkeys(str(s) for s in messages["sender"]))
    reacts = (
        int(messages["reaction_count"].sum()) if "reaction_count" in messages else 0
    )
    bits = [f"{len(messages)} messages", f"{reacts} reactions", people, *extra]
    return " · ".join(b for b in bits if b)
