"""Every video of a course reaches Plex, under a number that stays."""

from __future__ import annotations

import json
import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from thinkiplex.organizer.audio import extract_course_audio

REPO = Path(__file__).resolve().parents[2]
FFMPEG = """#!/bin/sh
for out; do :; done
case "$*" in *silent*" -vn "*) echo "[out#0/mp3 @ 0x6] Output file does not contain any stream" >&2; exit 234;; esac
while [ "$1" != -i ]; do shift; done
case "$2" in *broken*) exit 1;; esac
cat "$2" > "$out"
"""


class Course:
    """A downloaded course. ffmpeg only copies, so a file shows which video it came from."""

    def __init__(self, base: Path) -> None:
        self.base, self.folder = base, base / "data/courses/demo"
        self.downloads = self.folder / "downloads"
        self.downloads.mkdir(parents=True)
        self.ffmpeg = base / "bin/ffmpeg"
        self.ffmpeg.parent.mkdir()
        self.ffmpeg.write_text(FFMPEG)
        self.ffmpeg.chmod(0o755)

    def video(self, path: str, content: str | None = None) -> Path:
        file = self.downloads / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content or path)
        os.utime(file, (time.time() - 60, time.time() - 60))
        return file

    def organize(self, **options) -> bool:
        return extract_course_audio("demo", self.base, show_name="Demo", **options)

    def plex(self, kind: str = "home-video") -> dict[str, str]:
        files = sorted((self.folder / "plex" / kind / "Demo/Season 01").iterdir())
        return {f.name[len("Demo - ") :]: f.read_text() for f in files}


@pytest.fixture
def course(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "bin"), prepend=os.pathsep)
    return Course(tmp_path)


def test_every_lesson_is_an_episode_in_course_order(course):
    for path in ("2. module-two/1.end-lesson/e.mp4", "10. extra/1.more-lesson/m.mp4", "1. module-one/10.last-lesson/l.mp4",
                 "1. module-one/2.next-lesson/n.webm", "1. module-one/1.first-lesson/f.mp4"):  # fmt: skip
        course.video(path)
    assert course.organize()
    assert course.plex() == {
        "s01e01 - Module One - First Lesson.mp4": "1. module-one/1.first-lesson/f.mp4",
        "s01e02 - Module One - Next Lesson.webm": "1. module-one/2.next-lesson/n.webm",
        "s01e03 - Module One - Last Lesson.mp4": "1. module-one/10.last-lesson/l.mp4",
        "s01e04 - Module Two.mp4": "2. module-two/1.end-lesson/e.mp4",
        "s01e05 - Extra.mp4": "10. extra/1.more-lesson/m.mp4",
    }
    sound = {Path(n).stem: c for n, c in course.plex("audiobooks").items()}
    assert sound == {Path(n).stem: c for n, c in course.plex().items()}


def test_two_videos_in_one_lesson_are_two_episodes(course):
    course.video("1. module-one/1.first-lesson/part-a.mp4")
    course.video("1. module-one/1.first-lesson/part-b.mp4")
    assert course.organize()
    assert list(course.plex()) == [
        "s01e01 - Module One - Part A.mp4",
        "s01e02 - Module One - Part B.mp4",
    ]


def test_course_with_one_video_per_chapter_keeps_its_names(course):
    """These were complete before. Another name would put each of them in Plex twice."""
    course.video("1. module-one/3.first-lesson/f.mp4")
    course.video("2. only-text/1.words-text/w.html")
    course.video("3. module-three/1.third-lesson/t.mp4")
    assert course.organize()
    assert list(course.plex()) == ["s01e01 - Module One.mp4", "s01e02 - Module Three.mp4"]


def test_lesson_added_later_moves_nothing(course):
    course.video("1. module-one/1.first-lesson/f.mp4")
    course.video("2. module-two/1.end-lesson/e.mp4")
    assert course.organize()
    before = course.plex()
    course.video("1. module-one/2.new-lesson/n.mp4")
    assert course.organize()
    after = course.plex()
    assert after.pop("s01e03 - Module One - New Lesson.mp4") == "1. module-one/2.new-lesson/n.mp4"
    assert after == before


def test_number_of_a_removed_video_is_not_given_to_another(course):
    gone = course.video("1. module-one/1.first-lesson/f.mp4")
    assert course.organize()
    gone.unlink()
    course.video("2. module-two/1.end-lesson/e.mp4")
    assert course.organize()
    assert list(course.plex()) == ["s01e01 - Module One.mp4", "s01e02 - Module Two.mp4"]


@pytest.mark.parametrize("damage", ["", "{", "[]", '{"x": 1}'])
def test_damaged_numbers_are_made_again(course, damage):
    course.video("1. module-one/1.first-lesson/f.mp4")
    assert course.organize()
    before = course.plex()
    (course.downloads / ".episode_numbers").write_text(damage)
    assert course.organize()
    assert course.plex() == before
    assert json.loads((course.downloads / ".episode_numbers").read_text())


def test_unfinished_downloads_and_single_slides_are_not_episodes(course, caplog):
    course.video("1. module-one/1.talk/1-slide.mp4")
    course.video("1. module-one/1.talk/77-talk-merged.mp4")
    course.video("1. module-one/.partial/2.half-lesson/h.mp4")
    course.video("2. module-two/1.slides-only/1-slide.mp4")
    assert course.organize()
    assert course.plex() == {"s01e01 - Module One.mp4": "1. module-one/1.talk/77-talk-merged.mp4"}
    assert caplog.text.count("1.slides-only") == 1


def test_files_of_an_older_version_are_named_and_kept(course, caplog):
    course.video("1. module-one/1.first-lesson/f.mp4")
    course.video("1. module-one/2.next-lesson/n.mp4")
    season = course.folder / "plex/home-video/Demo/Season 01"
    season.mkdir(parents=True)
    for name in ("Demo - s01e01 - Module One.mp4", "Holiday.mp4"):
        (season / name).write_text("old")
    assert course.organize()
    assert course.plex()["s01e01 - Module One.mp4"] == "old"
    named = [r.getMessage() for r in caplog.records if "older version" in r.getMessage()]
    assert len(named) == 1 and "Demo - s01e01 - Module One.mp4" in named[0]
    assert "Holiday" not in named[0] and "First Lesson" not in named[0]


def test_failed_video_is_a_failure_but_does_not_stop_the_others(course, caplog):
    course.video("1. module-one/1.broken-lesson/broken.mp4")
    course.video("1. module-one/2.good-lesson/g.mp4")
    assert course.organize() is False
    assert list(course.plex()) == ["s01e02 - Module One - Good Lesson.mp4"]
    assert "older version" not in caplog.text


def test_videos_do_not_need_audio_and_the_other_way_round(course):
    course.video("1. module-one/1.first-lesson/f.mp4")
    assert course.organize(audio=False)
    assert len(course.plex()) == 1 and course.plex("audiobooks") == {}
    assert course.organize(videos=False)
    assert len(course.plex("audiobooks")) == 1


def test_video_without_sound_is_not_a_failure(course, caplog):
    course.video("1. module-one/1.silent-lesson/silent.mp4")
    course.video("1. module-one/2.next-lesson/n.mp4")
    assert course.organize()
    assert len(course.plex()) == 2
    assert list(course.plex("audiobooks")) == ["s01e02 - Module One - Next Lesson.mp3"]
    assert [f.name for f in (course.downloads / "1. module-one/audio").iterdir()] == ["n.mp3"]
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_sound_that_cannot_be_extracted_is_a_failure(course):
    course.video("1. module-one/1.broken-lesson/broken.mp4")
    assert course.organize(videos=False) is False


def test_sound_follows_a_replaced_video(course):
    video = course.video("1. module-one/1.first-lesson/f.mp4", "old")
    assert course.organize()
    video.write_text("new")
    os.utime(video, (time.time() + 5, time.time() + 5))
    assert course.organize()
    assert course.plex("audiobooks") == {"s01e01 - Module One.mp3": "new"}
    assert (course.downloads / "1. module-one/audio/f.mp3").read_text() == "new"


def test_second_run_makes_nothing_again(course):
    course.video("1. module-one/1.first-lesson/f.mp4")
    course.video("1. module-one/2.next-lesson/n.mp4")
    assert course.organize()
    course.ffmpeg.write_text("#!/bin/sh\nexit 1\n")
    assert course.organize()


def test_empty_sound_file_is_made_again(course):
    course.video("1. module-one/1.first-lesson/f.mp4")
    assert course.organize()
    files = [*course.folder.rglob("*.mp3")]
    for file in files:
        file.write_text("")
    assert course.organize()
    assert len(files) == 2 and all(file.read_text() for file in files)


def test_chapter_keeps_its_one_sound_file_for_the_transcription(course):
    course.video("1. module-one/2.second-lesson/s.mp4")
    course.video("1. module-one/3.third-lesson/t.mp4")
    assert course.organize()
    course.video("1. module-one/1.added-lesson/a.mp4")
    assert course.organize()
    assert [f.name for f in (course.downloads / "1. module-one/audio").iterdir()] == ["s.mp3"]


def test_only_old_temporary_files_are_removed(course):
    course.video("1. module-one/1.first-lesson/f.mp4")
    for folder in (
        "plex/home-video/Demo/Season 01",
        "plex/audiobooks/Demo/Season 01",
        "downloads/1. module-one/audio",
    ):
        (course.folder / folder).mkdir(parents=True)
        for name in ("old", "running"):
            (course.folder / folder / f".thinkiplex.tmp-{name}.mp4").write_text("half")
        old = course.folder / folder / ".thinkiplex.tmp-old.mp4"
        os.utime(old, (time.time() - 100_000, time.time() - 100_000))
    assert course.organize()
    left = [path.name for path in course.folder.rglob(".thinkiplex.tmp-*")]
    assert left == [".thinkiplex.tmp-running.mp4"] * 3


START = """
import sys, types
for name in ("inquirer", "markdown", "PyPDF2", "weasyprint"):
    sys.modules[name] = types.SimpleNamespace(HTML=None, errors=None)
import thinkiplex.cli.scripts as scripts, thinkiplex.main as main
scripts.run_php_downloader_docker = main.run_php_downloader_docker = lambda *a, **k: True
sys.exit(main.main())
"""


class Command(Course):
    """The same course, organized by the program itself."""

    def start(self, *options: str, extract_audio: bool = False) -> subprocess.Popen:
        (self.folder / "demo.json").write_text('{"chapters": [{"name": "Module one"}]}')
        config = self.base / "config/thinkiplex.yaml"
        config.parent.mkdir(exist_ok=True)
        course = {
            "course_link": "https://school.example/courses/take/demo",
            "show_name": "Demo",
            "extract_audio": extract_audio,
        }
        config.write_text(json.dumps({"global": {"base_dir": "."}, "courses": {"demo": course}}))
        return subprocess.Popen(
            [sys.executable, "-c", START, "--course", "demo", *options],
            cwd=self.base, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            env={"PATH": f"{self.ffmpeg.parent}{os.pathsep}{os.environ['PATH']}", "PYTHONPATH": str(REPO), "PYTHONDONTWRITEBYTECODE": "1"},
        )  # fmt: skip

    def run(self, *options: str, **config) -> tuple[int, str]:
        process = self.start(*options, **config)
        output = process.communicate(timeout=60)[0]
        return process.returncode, output


@pytest.mark.parametrize(
    "options, extract_audio, videos, audio",
    [
        ([], False, 1, 0),
        ([], True, 1, 1),
        (["--extract-audio"], False, 1, 1),
        (["--skip-audio"], True, 1, 0),
        (["--skip-organize"], True, 0, 1),
        (["--skip-organize"], False, None, None),
    ],
)
def test_command_does_what_its_options_say(tmp_path, options, extract_audio, videos, audio):
    course = Command(tmp_path)
    course.video("1. module-one/1.first-lesson/f.mp4")
    code, output = course.run(*options, extract_audio=extract_audio)
    assert code == 0, output
    if videos is None:
        assert not list(course.folder.glob("plex/*"))
    else:
        assert (len(course.plex()), len(course.plex("audiobooks"))) == (videos, audio)


def test_command_fails_when_a_video_did_not_reach_plex(tmp_path):
    course = Command(tmp_path)
    course.video("1. module-one/1.broken-lesson/broken.mp4")
    code, output = course.run()
    assert code == 1 and "broken.mp4" in output


def test_course_without_videos_is_fine_but_says_so(tmp_path):
    code, output = Command(tmp_path).run()
    assert code == 0 and "No videos" in output


def test_stopping_the_command_stops_ffmpeg_and_leaves_nothing(tmp_path):
    course = Command(tmp_path)
    course.video("1. module-one/1.first-lesson/f.mp4")
    course.ffmpeg.write_text(
        f'#!/bin/sh\nfor out; do :; done\necho half > "$out"\necho $$ > "{tmp_path}/pid.tmp"\n'
        f'mv "{tmp_path}/pid.tmp" "{tmp_path}/pid"\nexec sleep 30\n'
    )
    process = course.start()
    try:
        deadline = time.monotonic() + 30
        while not (tmp_path / "pid").exists():
            assert process.poll() is None and time.monotonic() < deadline
            time.sleep(0.02)
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=10) == 143
        with pytest.raises(ProcessLookupError):
            os.kill(int((tmp_path / "pid").read_text()), 0)
        assert course.plex() == {}
    finally:
        process.kill()
        process.communicate()
        if (tmp_path / "pid").exists():
            subprocess.run(
                ["kill", "-9", (tmp_path / "pid").read_text().strip()], capture_output=True
            )


@pytest.fixture(autouse=True)
def _log_everything(caplog):
    caplog.set_level(logging.INFO)
