import copy
import os
import re
import shutil
import subprocess

import pandas as pd
import pytest
import yaml
from pptx import Presentation

from src.report.builder import ReportBuilder, fill_template, podium
from src.report.data import ChatData, Window
from src.utils import constants
from tests.report.fake_chat import make_chat

EXAMPLE = os.path.join("reports", "example.yaml")


@pytest.fixture(scope="module")
def chat_data(tmp_path_factory):
    path = tmp_path_factory.mktemp("chat") / "fake_chat.csv"
    make_chat(start="2025-06-01", end="2026-03-31").to_csv(path, index=False)
    return ChatData.load({"csv": str(path)})


def test_podium_shares_medals_on_ties():
    places = podium(pd.Series({"A": 5, "B": 9, "C": 9, "D": 1}))
    assert [(p.rank, p.name) for p in places] == [(1, "B"), (1, "C"), (3, "A")]


def test_podium_ascending():
    places = podium(pd.Series({"A": 0.1, "B": 0.0, "C": 0.3}), ascending=True)
    assert [p.name for p in places] == ["B", "A", "C"]


def test_fill_template_leaves_unknown_keys():
    assert fill_template(
        "{gold} beat {silver} {nope}", {"gold": "Avery", "silver": "Blake"}
    ) == ("Avery beat Blake {nope}")


def test_csv_load_normalizes_reactions(chat_data):
    assert "love" in set(chat_data.df["message_type"])
    assert chat_data.df["reaction_to"].isna().any()
    assert len(chat_data.members) == 6


def test_example_spec_builds_every_slide(chat_data, tmp_path):
    with open(EXAMPLE, encoding="utf-8") as fh:
        spec = yaml.safe_load(fh)
    spec["window"] = {"from": "2026-01-01", "to": "2026-03-31"}
    out = tmp_path / "deck.pptx"
    builder = ReportBuilder(copy.deepcopy(spec), base_dir=str(tmp_path), data=chat_data)
    builder.build(str(out))

    prs = Presentation(str(out))
    titles = [
        s.shapes[0].text_frame.text
        for s in prs.slides
        if s.shapes and s.shapes[0].has_text_frame
    ]
    assert not any(t.startswith("⚠️") for t in titles), titles
    # person_cards expands to one slide per member; long message lists may
    # continue onto extra slides (subtitled "#6–10" etc.)
    expected = len(spec["slides"]) - 1 + len(chat_data.members)
    continued = sum(
        1
        for s in prs.slides
        if s.shapes[0].has_text_frame
        and "\n#" in s.shapes[0].text_frame.text
        and not s.shapes[0].text_frame.text.split("\n#")[1].startswith("1–")
    )
    assert len(prs.slides) == expected + continued
    # Keynote can't import python-pptx notes: they must live in the sidecar file
    assert not any(s.has_notes_slide for s in prs.slides)
    assert (tmp_path / "deck_notes.md").exists()


def test_award_caption_uses_current_winner(chat_data, tmp_path):
    spec = {
        "window": {"from": "2026-01-01", "to": "2026-03-31"},
        "slides": [
            {
                "type": "award",
                "title": "Messages",
                "function": "messages_sent",
                "rank_by": "Total messages (excluding reactions)",
                "caption": "{gold} wins",
            }
        ],
    }
    out = tmp_path / "one.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    texts = [
        sh.text_frame.text
        for sh in Presentation(str(out)).slides[0].shapes
        if sh.has_text_frame
    ]
    assert "Avery wins" in texts  # Avery is the chattiest fake member


@pytest.mark.skipif(shutil.which("sips") is None, reason="needs macOS sips")
def test_photo_messages_are_embedded(chat_data, tmp_path):
    from PIL import Image
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    png = tmp_path / "photo.png"
    Image.new("RGB", (400, 300), "orange").save(png)
    heic = tmp_path / "IMG_0001.HEIC"
    subprocess.run(
        ["sips", "-s", "format", "heic", str(png), "--out", str(heic)],
        check=True,
        capture_output=True,
    )

    window = {"from": "2026-01-01", "to": "2026-03-31"}
    data = ChatData(df=chat_data.df.copy(), members=list(chat_data.members))
    data.df["attachment_path"] = None
    top = data.top_messages(Window.from_spec(window), n=1).iloc[0]
    winner = data.df["guid"] == top["guid"]
    data.df.loc[winner, ["text", "type", "attachment_path"]] = [
        "￼",
        "image/heic",
        str(heic),
    ]
    data._cache.clear()

    spec = {
        "window": window,
        "slides": [
            {"type": "top_messages", "n": 1},
            {"type": "top_messages", "n": 3},
            {"type": "person_cards"},
        ],
    }
    out = tmp_path / "photos.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=data).build(str(out))

    slides = list(Presentation(str(out)).slides)
    has_pic = [
        any(sh.shape_type == MSO_SHAPE_TYPE.PICTURE for sh in s.shapes) for s in slides
    ]
    assert has_pic[0] and has_pic[1]
    assert sum(has_pic[2:]) == 1  # only the winner's person card
    texts = " ".join(sh.text_frame.text for sh in slides[0].shapes if sh.has_text_frame)
    assert "add it by hand" not in texts


def test_conversation_spread_rewards_balance(chat_data):
    convs = chat_data.conversations(Window.from_spec({}))
    assert (convs["effective_participants"] <= convs["participants"] + 1e-9).all()
    assert (convs["spread"] <= 1 + 1e-9).all()
    solo = convs[convs["participants"] == 1]
    assert (solo["effective_participants"].round(9) == 1).all()
    # ranked best first
    assert convs["score"].is_monotonic_decreasing


def test_by_year_group_totals_match_messages(chat_data, tmp_path):
    spec = {
        "slides": [
            {
                "type": "by_year",
                "title": "Messages",
                "function": "messages_sent",
                "column": "Total messages (excluding reactions)",
                "mode": "group",
                "years": [2025, 2026],
            }
        ]
    }
    out = tmp_path / "years.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    chart = next(
        sh.chart for sh in Presentation(str(out)).slides[0].shapes if sh.has_chart
    )
    values = list(chart.plots[0].series[0].values)
    df = chat_data.df
    originals = df[~df["message_type"].isin(constants.REACTION_TYPES)]
    expected = [float((originals["time"].dt.year == y).sum()) for y in (2025, 2026)]
    assert values == expected


def test_top_conversations_use_written_summaries(chat_data, tmp_path):
    window = Window.from_spec({"from": "2026-01-01", "to": "2026-03-31"})
    best = chat_data.conversations(window).iloc[0]["start"]
    spec = {
        "window": {"from": "2026-01-01", "to": "2026-03-31"},
        "slides": [
            {
                "type": "top_conversations",
                "n": 3,
                "summaries": {best.strftime("%Y-%m-%d %H:%M"): "The big one"},
            }
        ],
    }
    out = tmp_path / "convs.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    table = next(
        sh.table for sh in Presentation(str(out)).slides[0].shapes if sh.has_table
    )
    assert table.cell(0, 2).text == "What happened"
    assert table.cell(1, 2).text == "The big one"
    assert len(list((tmp_path / "build" / "conversations").glob("*.txt"))) == 3


def test_context_line_appears_under_message(chat_data, tmp_path):
    window = Window.from_spec({"from": "2026-01-01", "to": "2026-03-31"})
    top = chat_data.top_messages(window, n=1).iloc[0]
    key = top["time"].strftime("%Y-%m-%d %H:%M")
    spec = {
        "window": {"from": "2026-01-01", "to": "2026-03-31"},
        "context": {key: "the backstory"},
        "slides": [{"type": "top_messages", "n": 1}],
    }
    out = tmp_path / "ctx.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    texts = [
        sh.text_frame.text
        for sh in Presentation(str(out)).slides[0].shapes
        if sh.has_text_frame
    ]
    assert any(t.endswith("the backstory") for t in texts)
    assert key in (tmp_path / "ctx_notes.md").read_text()


def test_photo_orientation_is_baked_in(tmp_path):
    from PIL import Image

    from src.report.data import attachment_image

    src = tmp_path / "IMG_1.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6  # stored sideways, "rotate 90° clockwise to view"
    Image.new("RGB", (400, 300), "red").save(src, exif=exif)
    row = {"type": "image/jpeg", "attachment_path": str(src), "guid": "g1"}
    out = attachment_image(row, str(tmp_path / "assets"))
    with Image.open(out) as im:
        assert im.size == (300, 400)
        assert im.getexif().get(0x0112) in (None, 1)


def test_habits_shares_are_percentages(chat_data, tmp_path):
    spec = {"slides": [{"type": "habits"}]}
    builder = ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data)
    habits = builder._habits(Window())
    assert set(habits.index) == set(chat_data.members)
    for col in ("Late night", "Mornings", "Work hours", "Weekends"):
        assert habits[col].between(0, 100).all()
    builder.build(str(tmp_path / "habits.pptx"))
    titles = [
        s.shapes[0].text_frame.text
        for s in Presentation(str(tmp_path / "habits.pptx")).slides
    ]
    assert not any(t.startswith("⚠️") for t in titles)


def test_top_messages_start_and_variety(chat_data):
    window = Window.from_spec({})
    top5 = chat_data.top_messages(window, n=5)
    rest = chat_data.top_messages(window, n=4, start=2)
    assert list(rest["guid"]) == list(top5["guid"].iloc[1:])
    assert list(rest["rank"]) == [2, 3, 4, 5]

    varied = chat_data.top_messages(window, n=10, rank_by="variety")
    kinds = varied["reactions_per_user"].apply(lambda rs: len({t for _, t in rs}))
    assert kinds.is_monotonic_decreasing


def test_long_lists_continue_instead_of_cutting(chat_data, tmp_path):
    window = Window.from_spec({})
    spec = {
        "slides": [{"type": "top_messages", "title": "Top", "n": 10, "per_slide": 4}]
    }
    out = tmp_path / "list.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    slides = list(Presentation(str(out)).slides)
    assert len(slides) == 3  # 4 + 4 + 2
    shown = [
        sh.text_frame.text
        for s in slides
        for sh in s.shapes
        if sh.name.startswith("Message")
    ]
    assert len(shown) == 10
    # full text, never "…"-trimmed, when it fits
    top = chat_data.top_messages(window, n=10)
    for text, (_, row) in zip(shown, top.iterrows()):
        if not row["text"].startswith("http"):  # links show as "🔗 … link"
            assert row["text"].strip() in text


def test_paginate_balances_slides():
    from src.report.builder import paginate

    items = [(i, None, h) for i, h in enumerate([2, 2, 3, 2, 2, 2, 1])]
    pages = paginate(items, height=6, gap=0, per_slide=5)
    loads = [sum(h for _, _, h in p) for p in pages]
    assert len(pages) == 3  # minimum possible
    assert [i for p in pages for i, _, _ in p] == list(range(7))  # order kept
    assert min(len(p) for p in pages) > 1  # no single straggler
    assert max(loads) <= 6


def _tiny_chat(rows, members=("A", "B", "C", "D")):
    df = pd.DataFrame(
        rows, columns=["time", "sender", "guid", "replied_to", "reaction_to", "type_"]
    )
    df["time"] = pd.to_datetime(df["time"])
    df["message_type"] = df.pop("type_")
    df["text"] = "hi"
    df["type"] = "text/plain"
    return ChatData(df=df, members=list(members))


def test_late_reply_counts_toward_the_conversation_it_answers():
    rows = [
        ("2026-05-01 20:00", "A", "g1", None, None, 0),
        ("2026-05-01 20:01", "B", "g2", None, None, 0),
        # 3 hours later: an inline reply to g1, then its own reaction
        ("2026-05-01 23:00", "C", "g3", "g1", None, 0),
        ("2026-05-01 23:01", "D", "r1", None, "p:0/g3", "love"),
        # two days later: a reply that's too old to count back
        ("2026-05-03 20:00", "D", "g4", "g1", None, 0),
    ]
    convs = _tiny_chat(rows).conversations(Window.from_spec({}))
    assert len(convs) == 2  # the 23:00 reply joined the 20:00 conversation
    first = convs[convs["start"] == pd.Timestamp("2026-05-01 20:00")].iloc[0]
    assert first["messages"] == 3
    assert first["late_replies"] == 1
    assert first["reactions"] == 1
    assert first["end"] == pd.Timestamp("2026-05-01 20:01")
    assert (convs["starter"] == "D").sum() == 1  # the stale reply starts its own


def test_score_rewards_reactions_and_spread():
    def conv(t, senders, reacts):
        day = pd.Timestamp(t)
        rows = []
        for i, s in enumerate(senders):
            rows.append((day + pd.Timedelta(minutes=i), s, f"{t}{i}", None, None, 0))
        for j in range(reacts):
            rows.append(
                (day + pd.Timedelta(minutes=1), "B", f"{t}r{j}", None, f"{t}0", "love")
            )
        return rows

    rows = (
        conv("2026-01-01", "ABCD" * 3, 0)  # everyone, no reactions
        + conv("2026-01-02", "AB" * 6, 0)  # two-person show, same length
        + conv("2026-01-03", "ABCD" * 3, 6)  # everyone, reactions
    )
    convs = _tiny_chat(rows).conversations(Window.from_spec({}))
    order = list(convs["start"].dt.day)
    assert order == [3, 1, 2]
    assert convs["heat"].iloc[0] > 1 > convs["heat"].iloc[-1]


def test_likes_count_half_in_conversation_score():
    rows = []
    for day, kind in [("2026-02-01", "like"), ("2026-02-02", "love")]:
        t = pd.Timestamp(day)
        for i, s in enumerate("ABCD" * 2):
            rows.append((t + pd.Timedelta(minutes=i), s, f"{day}{i}", None, None, 0))
        for j in range(6):
            rows.append((t, "C", f"{day}r{j}", None, f"{day}0", kind))
    data = _tiny_chat(rows)
    convs = data.conversations(Window.from_spec({}))
    convs.index = convs["start"].dt.day
    assert (convs["reactions"] == 6).all()  # the table still shows raw counts
    assert convs.loc[2, "score"] > convs.loc[1, "score"]
    even = data.conversations(Window.from_spec({}), reaction_weights={"like": 1})
    assert even["score"].round(9).nunique() == 1


def test_conversation_shares_split_each_score(chat_data):
    window = Window.from_spec({"from": "2026-01-01", "to": "2026-03-31"})
    convs = chat_data.conversations(window)
    shares = chat_data.conversation_shares(window)
    assert set(shares["conversation"]) == set(convs.index)
    per_conv = shares.groupby("conversation")
    assert (per_conv["share"].sum().round(9) == 1).all()
    assert (
        per_conv["value"]
        .sum()
        .round(6)
        .equals(convs["score"].round(6).reindex(per_conv["value"].sum().index))
    )
    # options pass through to the same scoring
    heavy = chat_data.conversation_shares(window, heat_power=1.0)
    assert not heavy["score"].equals(shares["score"])


def test_dot_plot_draws_trend_and_notes_gaps(chat_data, tmp_path):
    spec = {
        "window": {"from": "2026-01-01", "to": "2026-03-31"},
        "slides": [
            {
                "type": "dot_plot",
                "title": "RoE",
                "x": {
                    "function": "messages_sent",
                    "column": "Total messages (excluding reactions)",
                },
                "y": {
                    "function": "reactions_received",
                    "column": "Reactions received per message",
                },
            }
        ],
    }
    out = tmp_path / "dots.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    slide = Presentation(str(out)).slides[0]
    assert any(sh.shape_type == 13 for sh in slide.shapes)  # the chart picture
    notes = (tmp_path / "dots_notes.md").read_text()
    assert "Trend line" in notes and "expected (" in notes


def test_dot_plot_rroe_preset_uses_shared_model(chat_data, tmp_path):
    spec = {
        "window": {"from": "2026-01-01", "to": "2026-03-31"},
        "slides": [
            {"type": "dot_plot", "title": "RROE", "preset": "rroe", "trend": "log"}
        ],
    }
    out = tmp_path / "rroe.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    notes = (tmp_path / "rroe_notes.md").read_text()
    assert "Reactions Received Over Expected: log trend vs messages" in notes
    assert "audience" in notes


def test_text_reactions_slide_leaves_data_alone(chat_data, tmp_path):
    before = len(chat_data.df)
    spec = {
        "window": {"from": "2026-01-01", "to": "2026-03-31"},
        "slides": [{"type": "text_reactions", "title": "Typed"}],
    }
    out = tmp_path / "typed.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    table = next(
        sh.table for sh in Presentation(str(out)).slides[0].shapes if sh.has_table
    )
    headers = [table.cell(0, c).text for c in range(len(table.columns))]
    assert headers[:2] == ["Names", "Typed ▼"] and "Go-to" in headers
    assert len(chat_data.df) == before


def test_dot_plot_compare_draws_arrows_from_earlier_timeframe(chat_data, tmp_path):
    spec = {
        "window": {"from": "2026-01-01", "to": "2026-03-31"},
        "slides": [
            {
                "type": "dot_plot",
                "title": "Then vs now",
                "x": {
                    "function": "messages_sent",
                    "column": "Total messages (excluding reactions)",
                },
                "y": {
                    "function": "reactions_received",
                    "column": "Reactions received per message",
                },
                "compare": {"from": "2025-06-01", "to": "2025-12-31", "label": "2025"},
            }
        ],
    }
    out = tmp_path / "compare.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    notes = (tmp_path / "compare_notes.md").read_text()
    assert "Arrows: faded = 2025 → solid = 2026" in notes
    assert "Trend line" not in notes  # no trend by default when comparing
    assert notes.count(") → (") == len(chat_data.members)


def test_dot_plot_axis_args_and_generic_phrase_column(chat_data, tmp_path):
    spec = {
        "window": {"from": "2026-01-01", "to": "2026-03-31"},
        "slides": [
            {
                "type": "dot_plot",
                "title": "Phrases",
                "fit": False,
                "x": {
                    "function": "phrase",
                    "column": "Messages that contain the entered phrase",
                    "args": {"phrase": "the"},
                },
                "y": {
                    "function": "phrase",
                    "column": "Percent of messages that contain the entered phrase",
                    "args": {"phrase": "and"},
                },
            }
        ],
    }
    out = tmp_path / "phrases.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    slide = Presentation(str(out)).slides[0]
    assert any(sh.shape_type == 13 for sh in slide.shapes)  # chart, not an error


def test_questions_slide_grid_totals_add_up(chat_data, tmp_path):
    from src.utils.questions import find_questions

    window = Window.from_spec({"from": "2026-01-01", "to": "2026-03-31"})
    q = find_questions(chat_data.window_df(window), chat_data.members)
    spec = {
        "window": {"from": "2026-01-01", "to": "2026-03-31"},
        "slides": [{"type": "questions", "title": "Ask"}],
    }
    out = tmp_path / "ask.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    table = next(
        sh.table for sh in Presentation(str(out)).slides[0].shapes if sh.has_table
    )
    headers = [table.cell(0, c).text for c in range(len(table.columns))]
    last = len(table.rows) - 1
    assert table.cell(last, 0).text == "Total"
    assert "Asked ▼" in headers and "Total" in headers  # marks the sort column
    total = table.cell(last, headers.index("Total")).text.replace(",", "")
    asked = table.cell(last, headers.index("Asked ▼")).text.replace(",", "")
    rows = [
        int(table.cell(r, headers.index("Asked ▼")).text.replace(",", ""))
        for r in range(1, last)
    ]
    assert rows == sorted(rows, reverse=True)
    assert int(total) == q["answered_by"].notna().sum()
    assert int(asked) == len(q)


def test_top_conversations_split_across_slides(chat_data, tmp_path):
    spec = {
        "window": {"from": "2026-01-01", "to": "2026-03-31"},
        "slides": [
            {
                "type": "top_conversations",
                "title": "Top",
                "subtitle": "Q1",
                "n": 7,
                "per_slide": 5,
            }
        ],
    }
    out = tmp_path / "convs.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    slides = list(Presentation(str(out)).slides)
    assert len(slides) == 2
    texts = [
        " ".join(sh.text_frame.text for sh in s.shapes if sh.has_text_frame)
        for s in slides
    ]
    assert "Q1 · #1–5" in texts[0] and "Q1 · #6–7" in texts[1]
    rows = [
        len(next(sh.table for sh in s.shapes if sh.has_table).rows) - 1 for s in slides
    ]
    assert rows == [5, 2]


def test_player_cards_show_stats_year_by_year(chat_data, tmp_path):
    spec = {
        "window": {"from": "2026-01-01", "to": "2026-03-31"},
        "slides": [{"type": "player_cards", "stats": ["messages", "peak_hour"]}],
    }
    out = tmp_path / "cards.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    slides = list(Presentation(str(out)).slides)
    assert len(slides) == len(chat_data.members)
    table = next(sh.table for sh in slides[0].shapes if sh.has_table)
    years = [table.cell(r, 0).text for r in range(len(table.rows))]
    assert years == ["Year", "2025", "2026", "Career"]
    assert [table.cell(0, c).text for c in range(3)] == ["Year", "Msgs", "Peak"]
    msgs = [int(table.cell(r, 1).text.replace(",", "")) for r in (1, 2, 3)]
    assert msgs[0] + msgs[1] == msgs[2]  # career = every season added up


def test_table_slide_short_headers_and_column_leaders(chat_data, tmp_path):
    spec = {
        "window": {"from": "2026-01-01", "to": "2026-03-31"},
        "slides": [
            {
                "type": "table",
                "function": "messages_sent",
                "columns": [
                    "Total messages (excluding reactions)",
                    "Percent of total messages",
                ],
                "headers": {"Total messages (excluding reactions)": "Msgs"},
                "formats": {"Percent of total messages": "{:.0f}%"},
                "leaders": True,
            }
        ],
    }
    out = tmp_path / "table.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    slide = Presentation(str(out)).slides[0]
    table = next(sh.table for sh in slide.shapes if sh.has_table)
    assert table.cell(0, 1).text == "Msgs ▼"
    assert table.cell(1, 2).text.endswith("%") and "." not in table.cell(1, 2).text
    # the top share is bold even though it's not the sort column
    top = table.cell(1, 2).text_frame.paragraphs[0].runs[0].font
    assert top.bold


def test_table_format_can_name_other_columns_and_key_goes_below(chat_data, tmp_path):
    spec = {
        "window": {"from": "2026-01-01", "to": "2026-03-31"},
        "slides": [
            {
                "type": "table",
                "function": "messages_sent",
                "columns": ["Total messages (excluding reactions)"],
                "headers": {"Total messages (excluding reactions)": "Msgs"},
                "formats": {
                    "Total messages (excluding reactions)": (
                        "{:,.0f} · {Percent of total messages:.0f}%"
                    )
                },
                "key": ["Msgs: messages, and % of all"],
            }
        ],
    }
    out = tmp_path / "table.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    slide = Presentation(str(out)).slides[0]
    grid = next(sh for sh in slide.shapes if sh.has_table)
    assert re.fullmatch(r"[\d,]+ · \d+%", grid.table.cell(1, 1).text)
    key = next(sh for sh in slide.shapes if sh.name == "Key")
    assert key.text_frame.text == "Msgs: messages, and % of all"
    assert key.top >= grid.top + grid.height


def test_cva_counts_conversations_like_the_conversation_slides():
    rows = [
        ("2026-05-01 20:00", "A", "g1", None, None, 0),
        ("2026-05-01 20:01", "B", "g2", None, None, 0),
        # 3 hours later: an inline reply to g1 (counts toward 20:00, starts nothing)
        ("2026-05-01 23:00", "C", "g3", "g1", None, 0),
        # two days later: a reply too old to count back starts its own
        ("2026-05-03 20:00", "D", "g4", "g1", None, 0),
    ]
    data = _tiny_chat(rows)
    window = Window.from_spec({})
    cva = data.table("cva_plus", window)
    convs = data.conversations(window)
    started = convs["starter"].value_counts()
    for member in "ABCD":
        assert cva.loc[member, "Conversations started"] == started.get(member, 0)
    assert cva.loc["C", "Conversations started"] == 0
    assert cva.loc["C", "Conversations joined"] == 1


def test_video_slide_embeds_a_local_movie(chat_data, tmp_path, monkeypatch):
    monkeypatch.setattr(ReportBuilder, "_poster_frame", lambda self, video: None)
    (tmp_path / "speech.mp4").write_bytes(b"\x00" * 64)
    spec = {
        "slides": [
            {"type": "video", "title": "Speech", "path": "speech.mp4"},
            {"type": "image", "title": "Missing", "path": "nope.mov"},
        ]
    }
    out = tmp_path / "video.pptx"
    ReportBuilder(spec, base_dir=str(tmp_path), data=chat_data).build(str(out))
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    shapes = [sh for slide in Presentation(str(out)).slides for sh in slide.shapes]
    assert any(sh.shape_type == MSO_SHAPE_TYPE.MEDIA for sh in shapes)
    assert any(
        sh.has_text_frame and sh.text_frame.text == "Drop video here (nope.mov)"
        for sh in shapes
    )
