"""Every downloaded file gets a name that the next steps can open."""

from __future__ import annotations

import json
import subprocess

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from tests.php_platform import FILES, PHP_DIR, WISTIA, Platform


@pytest.fixture
def platform(php, tmp_path):
    running = Platform(tmp_path / "platform", php)
    yield running
    running.listener.close()


def video(platform: Platform, media: str, name: str = "talk.mp4", **asset: str) -> dict:
    """Publish one Wistia video and return its entry for a lesson."""
    asset = {"display_name": "720p", "url": f"https://{FILES}/{media}.bin", **asset}
    platform.routes[f"{WISTIA}/embed/medias/{media}.json"] = (
        200,
        {"media": {"name": name, "assets": [asset]}},
    )
    platform.routes[f"{FILES}/{media}.bin"] = (200, media.encode())
    return {"storage_location": "wistia", "identifier": media}


LONG_NAMES = {
    "letters": "a" * 250,
    "cyrillic": "ы" * 130,
    "dots": "Week 1. " + "What to do next " * 16,
    "emoji": "🎧" * 64,
}


@pytest.mark.parametrize("name", LONG_NAMES.values(), ids=LONG_NAMES)
@pytest.mark.parametrize("kind", ["Lesson", "Pdf", "Download", "Audio", "HtmlItem", "Quiz", "Multimedia"])
def test_item_with_a_long_name_is_saved(platform, kind, name):
    link = f"https://{FILES}/{'n' * 240}.bin"
    platform.routes[link[8:]] = (200, b"file")
    answer = {
        "Lesson": {
            "videos": [video(platform, "v1", f"{name}.mp4")],
            "lesson": {"html_text": "text"},
        },
        "Pdf": {"pdf": {"url": link}},
        "Download": {"download_files": [{"label": f"{name}.txt", "download_url": link}]},
        "Audio": {"audio": {"url": link}},
        "HtmlItem": {"html_item": {"html_text": "text"}},
        "Quiz": {"questions": [], "choices": []},
        "Multimedia": {"iframe": {"source_url": "embed code"}},
    }[kind]
    for number in (1, 2):
        platform.add(kind, number, answer)["name"] = name
    platform.contents[0]["slug"] = platform.contents[1]["slug"] = "s" * 250
    platform.chapter = name
    assert platform.run()["new_items"] == [name, name], platform.output
    assert "Warning" not in platform.output

    (chapter,) = [path for path in platform.course_dir.iterdir() if path.is_dir()]
    folders = sorted(chapter.iterdir())
    assert [folder.name[:2] for folder in folders] == ["1.", "2."]
    files = [sorted(path.name for path in folder.iterdir()) for folder in folders]
    assert files[0] == files[1] and len(files[0]) == (2 if kind in ("Lesson", "Quiz") else 1)
    # The transcript of a chapter is written as ".<chapter>_transcript.txt.tmp" first.
    assert len(f".{chapter.name}_transcript.txt.tmp".encode()) <= 255 + len("1. ")
    if kind == "Lesson":
        assert {name.rsplit(".", 1)[1] for name in files[0]} == {"html", "mp4"}


def test_long_names_of_one_item_stay_apart(platform):
    files = [{"label": "a" * 250 + end, "download_url": f"https://{FILES}/{number}"}
             for number, end in enumerate((".pdf", ".pdf", ".txt"))]  # fmt: skip
    platform.add("Download", 1, {"download_files": files})
    for number in range(3):
        platform.routes[f"{FILES}/{number}"] = (200, str(number).encode())
    platform.run()
    saved = platform.files()
    assert sorted(saved.values()) == [b"0", b"1", b"2"]
    assert sorted(name.rsplit(".", 1)[1] for name in saved) == ["pdf", "pdf", "txt"]


@pytest.mark.parametrize(
    "name, lesson, multimedia",
    [
        ("...", "page.html", "page.html"),
        ("?", "page.html", "page.html"),
        ("Введение", "введение.html", "введение.html"),
        ("Intro & more", "intro-more.html", "intro-more.html"),
        ("?" * 230 + "Introduction", "introduction.html", "introduction.html"),
        ("Café", "café.html", "caf.html"),  # The name since the first version, so an update finds it.
        ("Voilà/une idée", "voilà-une-idée.html", "voilune-ide.html"),
    ],
)
def test_page_of_a_lesson_is_an_html_file(platform, name, lesson, multimedia):
    platform.add("Lesson", 1, {"lesson": {"html_text": "text"}})["name"] = name
    platform.add("Multimedia", 2, {"iframe": {"source_url": "text"}})["name"] = name
    platform.run()
    files = {path.parent.name[0]: path.name for path in platform.course_dir.rglob("*.html")}
    assert files == {"1": lesson, "2": multimedia}


@pytest.mark.parametrize(
    "name, stem", [("Quiz 1.", "quiz-1."), ("?" * 230 + "Quiz", "quiz-"), ("...", "page-")]
)
def test_both_pages_of_a_quiz_are_saved(platform, name, stem):
    platform.add("Quiz", 1, {"questions": [], "choices": []})["name"] = name
    platform.run()
    assert sorted(platform.files()) == [f"{stem}answers.html", f"{stem}questions.html"]


def test_long_quiz_name_keeps_its_letters(platform):
    platform.add("Quiz", 1, {"questions": [], "choices": []})["name"] = "?" * 230 + "q" * 250
    platform.run()
    assert set(platform.files()) == {"q" * 222 + "-answers.html", "q" * 220 + "-questions.html"}


def test_run_stops_when_a_folder_cannot_be_opened(platform):
    """It wrote the files of the chapter into the folder above, and called them done."""
    platform.add("Pdf", 1, {"pdf": {"url": f"https://{FILES}/notes.pdf"}})
    platform.routes[f"{FILES}/notes.pdf"] = (200, b"pdf")
    (platform.course_dir / "1. one").write_bytes(b"a file")
    process = platform.start()
    output, _ = process.communicate(timeout=30)
    assert process.returncode != 0 and "could not open the folder 1. one" in output
    assert platform.files() == {"1. one": b"a file"} and platform.tracked() == []


SIGNED = f"https://{FILES}/talk.mp3?token=a&amp;expires=9"


@pytest.mark.parametrize(
    "html, names",
    [
        pytest.param(f'<audio src="{SIGNED}"></audio>', ["talk.mp3"], id="signed"),
        pytest.param(f"<audio src='{SIGNED}'></audio>", ["talk.mp3"], id="single-quotes"),
        pytest.param(f"<a href={SIGNED}>Listen</a>", ["talk.mp3"], id="no-quotes"),
        pytest.param(f'<p>{SIGNED}</p><audio src="{SIGNED}">', ["talk.mp3"], id="twice"),
        pytest.param(f'<div data-x="{{&quot;url&quot;:&quot;{SIGNED}&quot;}}">', ["talk.mp3"], id="in-json"),
        pytest.param(f'<audio src="https://{FILES}/plain.mp3">', ["plain.mp3"], id="plain"),
        pytest.param(
            f'<audio src="https://{FILES}/Bob\'s talk.mp3">',
            ["bob-s-talk.mp3"],
            id="quote-and-space",
        ),
        pytest.param(f'<a href="https://{FILES}/page">x</a> <i title="a.mp3">', [], id="only-a-title"),
        pytest.param(
            f"<a href='https://{FILES}/page'>x</a> <audio src='{SIGNED}'>",
            ["talk.mp3"],
            id="page-before",
        ),
        pytest.param(f"<audio src='https://{FILES}/My talk.mp3'>", ["my-talk.mp3"], id="space"),
    ],
)
def test_sound_files_of_a_page_are_saved(platform, html, names):
    platform.add("HtmlItem", 1, {"html_item": {"html_text": html}})
    platform.routes[f"{FILES}/talk.mp3"] = (403, b"no token")
    platform.routes[f"{FILES}/talk.mp3?token=a&expires=9"] = (200, b"sound")
    platform.routes[f"{FILES}/My%20talk.mp3"] = (200, b"sound")
    platform.routes[f"{FILES}/plain.mp3"] = platform.routes[f"{FILES}/Bob's%20talk.mp3"] = (
        200,
        b"sound",
    )
    assert platform.run()["failed_items"] == [], platform.output
    saved = platform.files()
    assert saved.pop("item-1.html") == html.encode()
    assert saved == dict.fromkeys(names, b"sound")
    assert len(platform.asked) == 1 + len(names)  # The page, and each file once.


@pytest.mark.parametrize(
    "name, asset, saved",
    [
        ("talk.webm", {"ext": "mp4"}, "talk.mp4"),
        ("Talk.WEBM", {"ext": "mov"}, "talk.mp4"),
        ("talk.webm", {"ext": "webm"}, "talk.webm"),
        ("talk.webm", {}, "talk.webm"),
        ("talk.mov", {"ext": "mp4"}, "talk.mov"),
    ],
)
def test_converted_video_is_not_called_webm(platform, name, asset, saved):
    """Wistia keeps the name of the upload. ffmpeg refuses to write H.264 into a .webm."""
    platform.add("Lesson", 1, {"videos": [video(platform, "v1", name, **asset)]})
    platform.run()
    assert list(platform.files()) == [saved]


NAMES = """<?php
require $argv[1] . '/include/file.functions.php';
echo json_encode(array_map('filter_filename', json_decode(stream_get_contents(STDIN))));
"""


@settings(max_examples=30)
@given(st.lists(st.text(st.characters(exclude_categories=["Cs"]), max_size=300), min_size=1, max_size=60))
@example(
    [
        "b" * 250,
        "a" * 234 + "-" + "b" * 50,
        "a" * 250 + ".pdf",
        "1. " + "ы" * 130,
        "x." + "y" * 300,
        "...",
        "v1.pdf",
        "Così/università",
        "País/uso",
        "中/ui",
    ]
)
def test_any_name_becomes_one_that_every_step_can_use(php, tmp_path_factory, names):
    script = tmp_path_factory.getbasetemp() / "names.php"
    script.write_text(NAMES)
    done = subprocess.run(
        [php, str(script), str(PHP_DIR)], input=json.dumps(names), capture_output=True, text=True
    )
    for before, after in zip(names, json.loads(done.stdout), strict=True):
        assert len(after.encode()) <= 235, before
        assert not after.startswith((".", "-")) and not after.endswith((".", "-")) and "/" not in after
        assert "?" not in after, before  # PHP puts one where a character was cut.
        if len(before) > 100 and before.isalnum() and before.isascii():
            assert after == before.lower()[:235]
