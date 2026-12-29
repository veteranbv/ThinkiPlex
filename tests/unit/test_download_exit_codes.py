"""A download that failed, or is not complete, must not look like a success."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests.php_platform import API, FILES, PHP_DIR, Platform

REPO = Path(__file__).resolve().parents[2]
LINK = "https://school.example/courses/take/demo"


@pytest.fixture
def platform(php, tmp_path):
    running = Platform(tmp_path / "platform", php)
    for number in (1, 2, 3):
        running.add("Pdf", number, {"pdf": {"url": f"https://{FILES}/{number}.pdf"}})
        running.routes[f"{FILES}/{number}.pdf"] = (200, b"whole file")
    ids = [item["id"] for item in running.contents]
    running.course = {
        "course": {"slug": "demo"},
        "chapters": [{"name": "One", "content_ids": ids}],
        "contents": running.contents,
    }
    running.routes[f"{API}/courses/demo"] = (200, running.course)
    yield running
    running.listener.close()


def test_complete_download_ends_with_0(platform):
    assert platform.run_script(LINK) == 0, platform.output
    assert sorted(platform.files()) == ["1.pdf", "2.pdf", "3.pdf", "demo.json"]


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param((401, {"error": "not signed in"}), id="signed-out"),
        pytest.param((200, {"error": "not signed in"}), id="error-with-200"),
        pytest.param((200, b"<html>Sign in</html>"), id="login-page"),
        pytest.param((500, b""), id="empty"),
        pytest.param((200, {"message": "hello"}), id="no-course"),
        pytest.param((200, b"null"), id="null"),
    ],
)
def test_course_that_cannot_be_read_ends_with_1(platform, answer):
    assert platform.run_script(LINK) == 0, platform.output
    before = platform.files()
    platform.routes[f"{API}/courses/demo"] = answer
    assert platform.run_script(LINK) == 1, platform.output
    assert "Error: " in platform.output and "Download complete" not in platform.output
    assert platform.files() == before


def test_course_answer_with_an_error_status_is_not_used(platform):
    platform.routes[f"{API}/courses/demo"] = (503, platform.course)
    assert platform.run_script(LINK) == 1, platform.output
    assert platform.files() == {}


def test_failed_item_ends_with_1_after_the_others_are_there(platform):
    platform.routes[f"{FILES}/2.pdf"] = (404, b"gone")
    assert platform.run_script(LINK) == 1, platform.output
    assert sorted(platform.files()) == ["1.pdf", "3.pdf", "demo.json"]
    platform.routes[f"{FILES}/2.pdf"] = (200, b"whole file")
    assert platform.run_script(LINK) == 0, platform.output


def test_course_data_that_cannot_be_saved_ends_with_1(platform):
    (platform.course_dir / "demo.json").mkdir()
    assert platform.run_script(LINK) == 1, platform.output


@pytest.mark.parametrize("missing", ["CLIENT_DATE", "COOKIE_DATA"])
def test_missing_session_ends_with_1(platform, missing):
    assert platform.run_script(LINK, **{missing: ""}) == 1, platform.output
    assert platform.asked == []


@pytest.mark.parametrize(
    "args",
    [[], [""], ["demo"], ["/courses/demo"], ["https://school.example"], ["https://school.example/"]],
)
def test_no_usable_link_ends_with_1(platform, args):
    assert platform.run_script(*args) == 1, platform.output
    assert "Fetching course data" not in platform.output


@pytest.mark.parametrize(
    "link",
    [
        LINK + "?a=1&b=2",
        LINK + "/",
        LINK + "/lessons/1-welcome",
        LINK + "/lessons/1-welcome/?a=1",
        "https://school.example/courses/demo",
        "https://school.example/courses/demo/",
        "https://school.example/site/en/courses/demo",
    ],
)
def test_other_links_to_the_same_course(platform, link):
    assert platform.run_script(link) == 0, platform.output
    assert sorted(platform.files()) == ["1.pdf", "2.pdf", "3.pdf", "demo.json"]


def test_compressed_file_is_saved_as_the_original(platform):
    platform.routes[f"{FILES}/2.pdf"] = (200, b"whole file", "gzip")
    assert platform.run_script(LINK) == 0, platform.output
    assert platform.files()["2.pdf"] == b"whole file"


def test_compressed_file_that_was_cut_off_ends_with_1(platform):
    platform.routes[f"{FILES}/2.pdf"] = (200, b"whole file", "gzip", "cut")
    assert platform.run_script(LINK) == 1, platform.output
    assert "2.pdf" not in platform.files()


@pytest.mark.parametrize("content", [None, "{", '{"course": {}}'])
def test_unusable_course_file_ends_with_1(platform, content):
    file = platform.folder / "selected.json"
    if content is not None:
        file.write_text(content)
    assert platform.run_script("--json", str(file), COURSE_LINK=LINK) == 1, platform.output
    assert "has no course" in platform.output


def test_course_file_without_a_link_ends_with_1(platform):
    file = platform.folder / "selected.json"
    file.write_text(json.dumps(platform.course))
    assert platform.run_script("--json", str(file)) == 1, platform.output
    assert "the link of this course is not known" in platform.output


def test_failed_item_of_a_course_file_ends_with_1(platform):
    file = platform.folder / "selected.json"
    file.write_text(json.dumps(platform.course))
    platform.routes.clear()
    assert platform.run_script("--json", str(file), COURSE_LINK=LINK) == 1, platform.output
    assert "FAILED ITEMS (3)" in platform.output


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("compose.yaml", ["${COURSE_LINK}"]),
        ("compose.selective.yaml", ["--json", "/app/scripts/course.json"]),
    ],
)
def test_no_shell_reads_the_link_in_the_container(name, arguments):
    service = yaml.safe_load((PHP_DIR / name).read_text())["services"]["thinkidownloader"]
    assert service["command"] == ["php", "/app/scripts/thinkidownloader3.php", *arguments]


START = """
import sys, types
for name in ("inquirer", "markdown", "pypdf", "weasyprint"):
    sys.modules[name] = types.SimpleNamespace(HTML=None, errors=None)
import thinkiplex.main as main
sys.exit(main.main())
"""
# Like Docker: without the option, the exit code of the container is lost.
DOCKER = """#!/bin/sh
echo "$COURSE_LINK $@" >> "$CALLS"
case "$*" in *"--exit-code-from thinkidownloader"*) exit "$CONTAINER_EXIT";; esac
"""


class Program:
    def __init__(self, base: Path) -> None:
        self.base, self.course = base, base / "data/courses/demo"
        video = self.course / "downloads/1. one/1.first-lesson/first.mp4"
        video.parent.mkdir(parents=True)
        video.write_text("video")
        (self.course / "demo.json").write_text('{"chapters": [{"name": "One"}]}')
        (base / "thinkiplex/downloader").mkdir(parents=True)
        (base / "thinkiplex/downloader/php").symlink_to(PHP_DIR)
        (base / "bin").mkdir()
        self.tool("ffmpeg", '#!/bin/sh\nfor last; do :; done\necho video > "$last"\n')
        self.tool("docker", DOCKER)

    def tool(self, name: str, text: str) -> None:
        (self.base / "bin" / name).write_text(text)
        (self.base / "bin" / name).chmod(0o755)

    def use(self, platform: Platform) -> None:
        """Have PHP outside a container, with settings that leave $_ENV empty."""
        options = f"-d curl.cainfo={platform.cert} -d variables_order=GPCS"
        proxy = f"http://127.0.0.1:{platform.listener.getsockname()[1]}"
        self.tool("php", f'#!/bin/sh\nhttps_proxy={proxy} exec "{platform.php}" {options} "$@"\n')

    def downloaded(self) -> list[str]:
        return sorted(path.name for path in self.course.glob("downloads/*/*/*.pdf"))

    def run(
        self, *options: str, container_exit=0, others=None, name="demo", typed="", shared=None, **config
    ) -> int:
        """Run the program. `typed` answers the questions of its menu, `shared` is for all courses."""
        file = self.base / "config/thinkiplex.yaml"
        file.parent.mkdir(exist_ok=True)
        course = {
            "course_link": LINK,
            "show_name": "Demo",
            "client_date": "date",
            "cookie_data": "cookie",
            **config,
        }
        file.write_text(
            json.dumps(
                {"global": {"base_dir": ".", **(shared or {})}, "courses": {name: course, **(others or {})}}
            )
        )
        done = subprocess.run(
            [sys.executable, "-c", START, *(options if typed or "--cookie-data" in options else ("--course", "demo", *options))],
            cwd=self.base, input=typed, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60,
            env={"PATH": f"{self.base / 'bin'}:/usr/bin:/bin", "PYTHONPATH": str(REPO), "PYTHONDONTWRITEBYTECODE": "1",
                 "CALLS": str(self.base / "calls"), "CONTAINER_EXIT": str(container_exit)},
        )  # fmt: skip
        self.output = done.stdout
        return done.returncode

    def downloads(self) -> int:
        calls = self.base / "calls"
        return len(calls.read_text().splitlines()) if calls.exists() else 0

    def in_plex(self) -> int:
        return len(list(self.course.glob("plex/home-video/*/*/*.mp4")))


@pytest.fixture
def program(tmp_path):
    return Program(tmp_path)


@pytest.mark.parametrize("config", [{}, {"run_downloader": True}])
def test_failed_download_ends_with_1_and_the_rest_reaches_plex(program, config):
    assert program.run(container_exit=1, **config) == 1, program.output
    assert program.in_plex() == 1
    assert "Docker download completed successfully" not in program.output
    assert program.run(container_exit=0, **config) == 0, program.output


def test_missing_docker_ends_with_1(program):
    (program.base / "bin/docker").unlink()
    assert program.run() == 1, program.output
    assert program.in_plex() == 1


@pytest.mark.parametrize(
    "options, config, downloads",
    [
        ([], {}, 1),
        ([], {"run_downloader": True}, 1),
        ([], {"run_downloader": False}, 0),
        (["--run-downloader"], {"run_downloader": False}, 1),
        (["--skip-downloader"], {"run_downloader": True}, 0),
        (["--skip-downloader"], {}, 0),
        (["--run-downloader", "--skip-downloader"], {}, 0),
    ],
)
def test_download_runs_only_when_asked(program, options, config, downloads):
    assert program.run(*options, **config) == 0, program.output
    assert (program.downloads(), program.in_plex()) == (downloads, 1)


SESSION = ("--client-date", "date", "--cookie-data", 'a=$HOME; b="c"')


def test_menu_puts_a_lesson_link_into_the_folder_of_its_course(program):
    answers = ["4", "date", "cookie", LINK + "/lessons/1-welcome", ""]
    assert program.run(typed="\n".join(answers) + "\n") == 0, program.output
    assert program.downloads() == 1
    assert [path.name for path in program.course.parent.iterdir()] == ["demo"]


def test_php_without_a_container_downloads_the_course(program, platform):
    program.use(platform)
    before = sorted(PHP_DIR.rglob("*"))
    assert program.run("--run-php", LINK, *SESSION) == 0, program.output
    assert program.downloaded() == ["1.pdf", "2.pdf", "3.pdf"]
    assert (program.course / "downloads/demo.json").exists()
    assert platform.cookies == {SESSION[3]}
    assert "Warning" not in program.output
    assert sorted(PHP_DIR.rglob("*")) == before

    platform.course["contents"][1]["updated_at"] = "day 2"
    platform.routes[f"{FILES}/2.pdf"] = (404, b"gone")
    assert program.run("--run-php", LINK, *SESSION) == 1, program.output


@pytest.mark.parametrize("link", ["https://school.example/", "https://school.example/.."])
def test_php_without_a_container_needs_a_course_link(program, platform, link):
    program.use(platform)
    assert program.run("--run-php", link, *SESSION) == 1, program.output
    assert platform.asked == [] and program.downloaded() == []


def test_php_without_a_container_downloads_a_course_file(program, platform):
    program.use(platform)
    platform.course["chapters"][0]["content_ids"] = [1, 3]
    (program.base / "selected.json").write_text(json.dumps(platform.course))
    assert program.run("--run-php-json", "selected.json", *SESSION) == 0, program.output
    assert program.downloaded() == ["1.pdf", "3.pdf"]


@pytest.mark.parametrize(
    "content", [None, "{", '{"course": {"slug": "other"}, "chapters": [], "contents": []}']
)
def test_course_file_of_an_unknown_course_ends_with_1(program, platform, content):
    program.use(platform)
    if content is not None:
        (program.base / "selected.json").write_text(content)
    assert program.run("--run-php-json", "selected.json", *SESSION) == 1, program.output
    assert platform.asked == [] and "Traceback" not in program.output


def other_course(link: str) -> dict:
    return {"other": {"course_link": link, "show_name": "Other"}}


def test_course_file_is_matched_by_the_link_not_by_the_name(program, platform):
    program.use(platform)
    (program.base / "selected.json").write_text(json.dumps(platform.course))
    others = other_course("not a link")
    options = ("--run-php-json", "selected.json", *SESSION)
    assert program.run(*options, name="training", others=others) == 0, program.output
    # Where a normal run of this course puts them.
    folder = program.base / "data/courses/training/downloads"
    assert sorted(path.name for path in folder.glob("*/*/*.pdf")) == ["1.pdf", "2.pdf", "3.pdf"]
    assert program.downloaded() == []


def test_cookie_is_not_sent_when_two_sites_have_the_course(program, platform):
    program.use(platform)
    (program.base / "selected.json").write_text(json.dumps(platform.course))
    others = other_course("https://another.example/courses/take/demo")
    assert program.run("--run-php-json", "selected.json", *SESSION, others=others) == 1
    assert platform.asked == [] and "2 courses" in program.output


def test_run_docker_uses_docker(program, platform):
    program.use(platform)
    assert program.run("--run-docker", "--run-php", LINK, *SESSION) == 0, program.output
    assert platform.asked == []
    assert (program.base / "calls").read_text().startswith(LINK + " compose ")


@pytest.mark.parametrize("slug", ["a/b", "a\\b", "a..b", "", "."])
def test_php_rejects_unsafe_course_slug(platform, slug):
    platform.course["course"]["slug"] = slug
    assert platform.run_script(LINK) == 1
    assert "invalid course slug" in platform.output
    assert not platform.files()


def test_multimedia_keeps_non_http_source_as_text(platform):
    page = platform.folder / "example.html"
    page.write_text("fixture")
    item = platform.add("Multimedia", 4, {"iframe": {"source_url": page.as_uri()}})
    platform.course["chapters"][0]["content_ids"] = [item["id"]]
    assert platform.run_script(LINK) == 0, platform.output
    (saved,) = platform.course_dir.rglob("*.html")
    assert saved.read_text() == page.as_uri()
