"""The options do what the documentation says."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest
import yaml

from tests.php_platform import API, FILES, WISTIA, Platform
from tests.unit.test_download_exit_codes import REPO, Program

# Starts PHP with only what compose.yaml hands to the container.
DOCKER = f"""#!{sys.executable}
import os, re, yaml
service = yaml.safe_load(open("compose.yaml"))["services"]["thinkidownloader"]
def fill(text):
    return re.sub(r"[$][{{](\\w+)(?::-([^}}]*))?[}}]", lambda m: os.environ.get(m[1]) or m[2] or "", text)
env = dict(fill(line).split("=", 1) for line in service["environment"])
script = os.path.abspath("thinkidownloader3.php")
os.chdir(fill(service["working_dir"]))
os.execvpe("php", ["php", script, env["COURSE_LINK"]], {{**env, "PATH": os.environ["PATH"]}})
"""


@pytest.fixture
def program(tmp_path):
    return Program(tmp_path / "home")


@pytest.fixture
def platform(php, tmp_path, program):
    """A course with a video in three qualities and a presentation."""
    running = Platform(tmp_path / "platform", php)
    running.add("Lesson", 1, {"videos": [{"storage_location": "wistia", "identifier": "v"}]})
    names = ["Original File", "1080p", "720p"]
    assets = [{"display_name": name, "url": f"https://{FILES}/{name[:5]}.bin"} for name in names]
    running.routes[f"{WISTIA}/embed/medias/v.json"] = (
        200,
        {"media": {"name": "v", "assets": assets}},
    )
    slide = {"position": 1, "image_file_url": f"//{FILES}/slide.png", "image_file_name": "slide.png",
             "audio_file_url": None, "audio_file_name": None}  # fmt: skip
    deck = {"source_file_url": f"https://{FILES}/deck.pdf", "source_file_name": "deck.pdf"}
    running.add("Presentation", 2, {"presentation": deck, "presentation_items": [slide]})
    for name in ("Origi.bin", "1080p.bin", "720p.bin", "deck.pdf", "slide.png"):
        running.routes[f"{FILES}/{name}"] = (200, b"file")
    course = {"course": {"slug": "demo"}, "chapters": [{"name": "One", "content_ids": [1, 2]}]}
    running.routes[f"{API}/courses/demo"] = (200, {**course, "contents": running.contents})
    program.use(running)
    program.tool("docker", DOCKER)
    yield running
    running.listener.close()


@pytest.mark.parametrize(
    "shared, course, quality",
    [
        ({}, {}, "720p"),
        ({"video_quality": "1080p"}, {}, "1080p"),
        ({}, {"video_quality": "1080p"}, "1080p"),
        ({"video_quality": "1080p"}, {"video_quality": "Original File"}, "Origi"),
        ({"video_quality": "1080p"}, {"video_download_quality": "720p"}, "720p"),
        ({}, {"video_quality": "720p", "video_download_quality": "1080p"}, "1080p"),
    ],
)
def test_video_is_downloaded_in_the_chosen_quality(program, platform, shared, course, quality):
    assert program.run(shared=shared, **course) == 0, program.output
    assert [url for url in platform.asked if url.endswith(".bin")] == [f"{FILES}/{quality}.bin"]


@pytest.mark.parametrize("option, merges", [({}, True), (True, True), (False, False)])
@pytest.mark.parametrize("way", [(), ("--run-php", "https://school.example/courses/take/demo")])
def test_slides_become_a_video_unless_switched_off(program, platform, option, merges, way):
    shared = {} if option == {} else {"ffmpeg_presentation_merge": option}
    session = ("--client-date", "date", "--cookie-data", "cookie") if way else ()
    assert program.run(*way, *session, shared=shared) == 0, program.output
    assert f"{FILES}/deck.pdf" in platform.asked
    assert (f"{FILES}/slide.png" in platform.asked) == merges


@pytest.mark.parametrize("name, folder", [("demo-", "demo"), ("What is AI?", "What is AI")])
def test_course_has_one_folder_when_its_name_cannot_be_one(program, platform, name, folder):
    """It was downloaded into one folder and looked for in another."""
    assert program.run("--course", name, name=name) == 0, program.output
    courses = program.base / "data/courses"
    assert {path.name for path in courses.iterdir()} == {"demo", folder}
    assert (courses / folder / "downloads/demo.json").exists()
    assert list((courses / folder).glob("plex/home-video/*/*/*.mp4"))


def test_download_goes_on_when_the_configuration_has_a_mistake(program, platform):
    assert program.run(season=1) == 0, program.output
    assert f"{FILES}/slide.png" in platform.asked and "season" in program.output


FIRST = {"pattern": r"(\d+)\.first-(\w+)", "template": "Talk {0}: {title}"}


@pytest.mark.parametrize(
    "shared, course, description",
    [
        ({"first": FIRST}, None, "Talk 1: One"),
        ({"first": FIRST}, {"other": {}}, "Talk 1: One"),
        ({"first": FIRST}, {"first": {"template": "Of this course"}}, "Of this course"),
        ({"first": FIRST}, {"lesson": {"template": "Of this course"}}, "Of this course"),
        (
            {"first": {**FIRST, "template": "{1} {session_num} {ep_num} of {show_name}"}},
            None,
            "lesson 1 01 of Demo",
        ),
        ({"first": {"pattern": "first", "template": "A talk"}}, None, "A talk"),
        ({"first": {"pattern": "second", "default_template": "Some talk"}}, None, "Some talk"),
        (
            {"first": {"pattern": "second", "default_template": "About {title}, part {ep_num} of {show_name}"}},
            None,
            "About One, part 01 of Demo",
        ),
        ({"first": {"template": "All about {title}"}}, None, "All about One"),
        ({"first": {"pattern": "second", "template": "Talk"}}, None, "First focusing on One. Part of the Demo course."),
        ({"first": {"pattern": "first", "default_template": "Some talk"}}, None, "Some talk"),
        ({}, None, "Episode 01 of the Demo course."),
    ],
)
def test_session_types_describe_the_episodes(program, shared, course, description):
    assert describe(program, shared, course) == description
    assert "session type" not in program.output  # Nothing in these is wrong.


@pytest.mark.parametrize(
    "wrong",
    [
        {"template": "{nope}"},
        {"template": "{2}"},
        {"template": "{"},
        {"pattern": "("},
        {"pattern": "second", "default_template": "Talk {0}"},
        {"pattern": 5},
    ],
)
def test_session_type_with_a_mistake_is_named_and_the_course_reaches_plex(program, wrong):
    text = describe(program, {"first": {**FIRST, **wrong}}, None)
    assert text == "First focusing on One. Part of the Demo course."
    assert "session type first" in program.output


def test_session_type_without_any_lines_does_not_stop_the_course(program):
    assert describe(program, {"first": None}, None) == "First focusing on One. Part of the Demo course."


def describe(program: Program, shared: dict, course: dict | None) -> str:
    """The description of the only episode."""
    program.tool("ffmpeg", '#!/bin/sh\nfor last; do :; done\nprintf "%s\\n" "$@" > "$last"\n')
    own = {} if course is None else {"session_types": course}
    done = program.run("--skip-downloader", shared={"session_types": shared}, **own)
    assert done == 0, program.output
    (video,) = program.course.glob("plex/home-video/*/*/*.mp4")
    lines = [x for x in video.read_text().splitlines() if x.startswith("description=")]
    return lines[0].removeprefix("description=")


# Answers every question of the wizard: with the given text, or like someone who only presses Enter.
WIZARD = """
import json, sys, types
answers = json.loads(sys.stdin.read())
class Question:
    def __init__(self, name, default="", **_):
        self.name, self.default = name, default
def prompt(questions):
    said = {}
    for question in questions:
        usual = question.default(said) if callable(question.default) else question.default
        said[question.name] = answers.get(question.name, usual)
    return said
sys.modules["inquirer"] = types.SimpleNamespace(
    List=Question, Text=Question, Confirm=Question, prompt=prompt, errors=None)
for name in ("markdown", "pypdf", "weasyprint"):
    sys.modules[name] = types.SimpleNamespace(HTML=None)
import thinkiplex.main as main
sys.exit(main.main())
"""


@pytest.mark.parametrize(
    "before, answers, after",
    [
        (None, {}, "1080p"),
        (None, {"video_quality": "540p"}, "540p"),
        ({}, {}, "1080p"),
        ({"video_quality": "360p"}, {}, "360p"),
        ({"video_quality": "360p", "video_download_quality": "224p"}, {}, "224p"),
        (
            {"video_quality": "360p", "video_download_quality": "224p"},
            {"video_quality": "540p"},
            "540p",
        ),
    ],
)
def test_setup_asks_for_the_quality_once(tmp_path, before, answers, after):
    file = tmp_path / "config/thinkiplex.yaml"
    file.parent.mkdir()
    link = "https://school.thinkific.com/courses/take/demo"
    courses = (
        {} if before is None else {"demo": {"course_link": link, "show_name": "Demo", **before}}
    )
    file.write_text(
        json.dumps({"global": {"base_dir": ".", "video_quality": "1080p"}, "courses": courses})
    )
    chosen = (
        {"action": "new", "course_link": link}
        if before is None
        else {"action": "edit", "course": "demo"}
    )
    done = subprocess.run(
        [sys.executable, "-c", WIZARD, "--setup"],
        cwd=tmp_path, input=json.dumps({**chosen, **answers}), capture_output=True, text=True, timeout=60,
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(REPO), "PYTHONDONTWRITEBYTECODE": "1"},
    )  # fmt: skip
    assert done.returncode == 0, done.stdout + done.stderr
    course = yaml.safe_load(file.read_text())["courses"]["demo"]
    assert course["video_quality"] == after and "video_download_quality" not in course
