"""The setup wizard and --update-auth keep the courses that are configured already."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
YOGA = {
    "course_link": "https://school.thinkific.com/courses/take/yoga", "show_name": "Yoga (2024)",
    "audio_format": "flac", "cookie_data": "old", "client_date": "old",
}  # fmt: skip
# Stands in for inquirer: takes the given answers, checks them, and presses Ctrl+C at one question.
PROGRAM = """
import builtins, json, sys, types
answers = json.loads(sys.stdin.read())
typed = iter(answers.get("typed", ()))
builtins.input = lambda text: next(typed)
class ValidationError(Exception):
    def __init__(self, value, reason):
        self.reason = reason
class Question:
    def __init__(self, name, default="", validate=None, **_):
        self.name, self.default, self.validate = name, default, validate
def prompt(questions):
    said = {}
    for question in questions:
        usual = question.default(said) if callable(question.default) else question.default
        said[question.name] = answers.get(question.name, usual)
        if said[question.name] == "Ctrl+C":
            return None
        try:
            assert not question.validate or question.validate(said, said[question.name])
        except ValidationError as e:
            print("REFUSED:", e.reason)
            return None
    return said
sys.modules["inquirer"] = types.SimpleNamespace(
    List=Question, Text=Question, Confirm=Question, prompt=prompt,
    errors=types.SimpleNamespace(ValidationError=ValidationError))
for name in ("markdown", "pypdf", "weasyprint"):
    sys.modules[name] = types.SimpleNamespace(HTML=None)
import thinkiplex.main as main
sys.exit(main.main())
"""


class Setup:
    def __init__(self, folder: Path) -> None:
        self.folder, self.file = folder, folder / "config/thinkiplex.yaml"
        self.file.parent.mkdir()
        self.write({"yoga": YOGA})

    def write(self, courses: dict, **shared: str) -> None:
        shared = {"base_dir": ".", **shared}
        self.file.write_text(yaml.safe_dump({"global": shared, "courses": courses}))

    def run(self, *options: str, **answers: str | list[str]) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-c", PROGRAM, *options],
            cwd=self.folder, input=json.dumps(answers), capture_output=True, text=True, timeout=60,
            env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(REPO), "PYTHONDONTWRITEBYTECODE": "1"},
        )  # fmt: skip

    @property
    def courses(self) -> dict:
        return yaml.safe_load(self.file.read_text())["courses"]


@pytest.fixture
def setup(tmp_path):
    return Setup(tmp_path)


def test_course_that_is_set_up_already_is_not_replaced(setup):
    link = "https://School.thinkific.com/courses/take/yoga/lessons/1"
    done = setup.run("--setup", action="new", course_link=link, cookie_data="new")
    assert "REFUSED: This course is set up as yoga" in done.stdout, done.stderr
    assert setup.courses == {"yoga": YOGA}


@pytest.mark.parametrize("taken, name", [(["yoga"], "yoga-2"), (["yoga", "yoga-2"], "yoga-3")])
def test_same_course_name_at_another_school_gets_its_own_entry(setup, taken, name):
    before = {key: {**YOGA, "course_link": f"https://{key}.thinkific.com/courses/take/yoga"} for key in taken}
    setup.write(before)
    link = "https://other.thinkific.com/courses/take/yoga"
    done = setup.run("--setup", action="new", course_link=link)
    assert done.returncode == 0, done.stderr
    assert setup.courses.pop(name)["course_link"] == link
    assert {key: setup.courses[key] for key in taken} == before
    assert done.stdout.count(f"--course {name}\n") == 2 and "--course yoga\n" not in done.stdout


def test_wizard_works_without_a_shared_quality(setup):
    link = "https://school.thinkific.com/courses/take/baking"
    done = setup.run("--setup", action="new", course_link=link)
    assert done.returncode == 0, done.stderr
    assert setup.courses["baking"]["video_quality"] == "720p"


@pytest.mark.parametrize("text", ["global:\n  base_dir: .\ncourses:\n", "global:\n  base_dir: .\n", "# empty\n", ""])
def test_wizard_adds_a_course_to_a_file_without_one(setup, text):
    """An empty `courses:` is what stays when the example course is deleted."""
    setup.file.write_text(text)
    link = "https://school.thinkific.com/courses/take/baking"
    done = setup.run("--setup", action="new", course_link=link)
    assert done.returncode == 0, done.stderr
    assert list(setup.courses) == ["baking"]
    assert setup.run("--update-auth", "--course", "baking", "--cookie-data", "new").returncode == 0


@pytest.mark.parametrize("options", [("--setup",), ("--update-auth", "--course", "yoga", "--cookie-data", "new")])
def test_saving_keeps_the_order_of_the_session_types(setup, options):
    """The first one that fits a lesson describes it."""
    kinds = {name: {"template": name} for name in ("workshop", "live-session", "practice", "call")}
    config = {"global": {"base_dir": ".", "session_types": kinds}, "courses": {"yoga": {**YOGA, "session_types": kinds}}}
    setup.file.write_text(yaml.safe_dump(config, sort_keys=False))
    done = setup.run(*options, action="global")
    assert done.returncode == 0, done.stderr
    saved = yaml.safe_load(setup.file.read_text())["global"]["session_types"], setup.courses["yoga"]["session_types"]
    assert [list(types) for types in saved] == [list(kinds), list(kinds)]


@pytest.mark.parametrize(
    "answers",
    [
        {"action": "Ctrl+C"},
        {"action": "global", "audio_format": "Ctrl+C"},
        {"action": "edit", "course": "Ctrl+C"},
        {"action": "edit", "course": "yoga", "season": "Ctrl+C"},
        {"action": "new", "course_link": "Ctrl+C"},
    ],
)
def test_ctrl_c_in_the_wizard_changes_nothing(setup, answers):
    before = setup.file.read_text()
    done = setup.run("--setup", **answers)
    assert done.returncode == 130 and "Traceback" not in done.stderr, done.stderr
    assert setup.file.read_text() == before


def test_ctrl_c_in_the_list_of_courses_selects_none(setup):
    done = setup.run("--update-auth", "--cookie-data", "new", course="Ctrl+C")
    assert done.returncode == 1 and "No course selected" in done.stderr
    assert setup.courses == {"yoga": YOGA}


@pytest.mark.parametrize("name", ["yoga", "python-3.12"])
@pytest.mark.parametrize("in_the_menu", [False, True])
def test_login_of_a_course_is_updated(setup, name, in_the_menu):
    setup.write({name: YOGA})
    if in_the_menu:
        done = setup.run(course=name, typed=["7", "today", "new"])
    else:
        done = setup.run("--update-auth", "--course", name, "--cookie-data", "new", "--client-date", "today")
    assert done.returncode == 0, done.stderr
    assert setup.courses == {name: {**YOGA, "cookie_data": "new", "client_date": "today"}}


def test_login_without_a_value_is_not_reported_as_updated(setup):
    done = setup.run("--update-auth", "--course", "yoga")
    assert done.returncode == 1
    assert "--cookie-data" in done.stderr and "updated" not in done.stderr
