import copy
import os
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
    expected = len(spec["slides"]) - 1 + len(chat_data.members)  # person_cards expands
    assert len(prs.slides) == expected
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
