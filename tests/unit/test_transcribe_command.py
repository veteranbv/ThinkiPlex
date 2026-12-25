"""`--transcribe`, run as a program with stand-ins for the two paid services."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from thinkiplex.organizer.audio import extract_course_audio

REPO = Path(__file__).resolve().parents[2]
SAMPLE = (REPO / "config" / "thinkiplex.yaml.sample").read_text(encoding="utf-8")
SPOKEN = "The secret ingredient is cardamom"


class Course:
    """One course with one chapter that has audio, as the organizer leaves it."""

    def __init__(self, folder: Path) -> None:
        self.folder, self.fake = folder, folder / "fake"
        self.slug = "demo"
        self.fake.mkdir()
        self.answers(text=SPOKEN)
        self.config = yaml.safe_load(SAMPLE)
        self.config["courses"] = {"demo": {
            "course_link": "https://school.example/courses/take/demo", "show_name": "Demo", "extract_audio": False,
        }}  # fmt: skip
        self.claude = self.config["claude"]
        self.chapter = folder / "data/courses/demo/downloads/1. Module One"
        (self.chapter / "audio").mkdir(parents=True)
        (self.chapter / "audio" / "talk.mp3").write_bytes(b"sound")
        # The command line needs these to start, but not to transcribe.
        for name in ("inquirer", "markdown", "pypdf", "weasyprint"):
            (self.fake / f"{name}.py").write_text("HTML = errors = None\n")
        (self.fake / "tiktoken.py").write_text("raise ImportError\n")  # It would download a file.

    def answers(self, **transcript: str | int) -> None:
        (self.fake / "transcript.json").write_text(json.dumps(transcript))

    def rename(self, slug: str, show: str) -> None:
        courses = self.folder / "data/courses"
        (courses / self.slug).rename(courses / slug)
        self.config["courses"] = {slug: {**self.config["courses"][self.slug], "show_name": show}}
        self.chapter = courses / slug / "downloads" / self.chapter.name
        self.slug = slug

    def run(self, *options: str) -> subprocess.CompletedProcess:
        (self.folder / "config").mkdir(exist_ok=True)
        (self.folder / "config" / "thinkiplex.yaml").write_text(yaml.safe_dump(self.config))
        start = (
            "import sys, thinkiplex.cli.scripts as scripts, thinkiplex.main as main\n"
            "scripts.run_php_downloader_docker = lambda *a, **k: True\n"
            "sys.exit(main.main())"
        )
        paths = [self.fake, REPO / "tests" / "fake_sdks", REPO]
        return subprocess.run(
            [sys.executable, "-c", start, "--course", self.slug, "--skip-organize", "--transcribe", *options],
            cwd=self.folder, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
            env={"PATH": os.environ["PATH"], "PYTHONPATH": os.pathsep.join(map(str, paths)),
                 "PYTHONDONTWRITEBYTECODE": "1", "FAKE": str(self.fake),
                 "ASSEMBLYAI_API_KEY": "k", "ANTHROPIC_API_KEY": "k"},
        )  # fmt: skip

    def log(self, name: str) -> list[str]:
        path = self.fake / name
        return path.read_text().splitlines() if path.exists() else []

    def requests(self) -> list[dict]:
        return [json.loads(line) for line in self.log("requests")]

    @property
    def transcript(self) -> Path:
        return self.chapter / "transcripts" / "module-one_transcript.txt"

    @property
    def summary(self) -> Path:
        return self.chapter / "summaries" / "module-one_summary.md"


@pytest.fixture
def course(tmp_path):
    return Course(tmp_path)


def test_command_transcribes_and_summarizes_what_was_said(course):
    done = course.run()
    assert done.returncode == 0, done.stderr
    assert SPOKEN in course.transcript.read_text()
    assert course.summary.read_text() == "The summary"
    (request,) = course.requests()
    assert SPOKEN in request["prompt"]


@pytest.mark.parametrize("audio_format", ["mp3", "aac", "flac", "ogg"])
def test_every_audio_format_of_the_settings_is_transcribed(course, audio_format):
    audio = course.chapter / "audio"
    (audio / "talk.mp3").rename(audio / f"talk.{audio_format}")
    done = course.run()
    assert done.returncode == 0, done.stderr
    assert SPOKEN in course.transcript.read_text()


def test_notes_are_summarized_too(course):
    (course.chapter / "notes").mkdir()
    (course.chapter / "notes" / "recipe.txt").write_text("Bake for one hour")
    course.run()
    (request,) = course.requests()
    assert SPOKEN in request["prompt"] and "Bake for one hour" in request["prompt"]


def test_command_works_without_speaker_names(course):
    done = course.run("--no-diarization")
    assert done.returncode == 0, done.stderr
    assert course.log("jobs") == ["talk.mp3 speakers=False"]
    assert course.transcript.read_text() == SPOKEN


@pytest.mark.parametrize("slug, show", [("demo-2024", "Demo"), ("demo", "What is Python?")])
def test_course_is_transcribed_after_the_organizer_named_its_plex_folder(course, slug, show):
    """The organizer adds the year and drops characters that a folder cannot have."""
    course.rename(slug, show)
    extract_course_audio(slug, course.folder, show_name=show, audio=False)
    (folder,) = (course.folder / f"data/courses/{slug}/plex/home-video").iterdir()
    assert folder.name != show
    done = course.run()
    assert done.returncode == 0, done.stderr
    assert SPOKEN in course.transcript.read_text()


def test_course_is_transcribed_when_its_name_cannot_be_a_folder(course):
    course.config["courses"] = {"demo-": course.config["courses"]["demo"]}
    course.slug = "demo-"
    done = course.run()
    assert done.returncode == 0, done.stderr
    assert SPOKEN in course.transcript.read_text()


@pytest.mark.parametrize("start, end, shown", [
    (0, 900, "0:00:00.000 - 0:00:00.900"),
    (5_000, 65_000, "0:00:05.000 - 0:01:05.000"),
    (65_120, 3_605_000, "0:01:05.120 - 1:00:05.000"),
])  # fmt: skip
def test_transcript_says_when_it_was_said(course, start, end, shown):
    course.answers(text=SPOKEN, start=start, end=end)
    course.run()
    assert course.transcript.read_text() == f"Speaker A {shown}: {SPOKEN}\n\n"


def test_unfinished_sound_is_not_transcribed(course):
    """ffmpeg writes to a hidden file first. A stopped run leaves it, cut, next to the others."""
    talk = course.chapter / "audio" / "talk.mp3"
    unfinished = talk.with_name(".thinkiplex.tmp-abc.mp3")
    talk.rename(unfinished)
    assert course.run().returncode == 1
    assert course.log("jobs") == [] and not course.transcript.exists()
    talk.write_bytes(b"sound")
    assert course.run().returncode == 0
    assert course.log("jobs") == ["talk.mp3 speakers=True"]


def test_second_run_pays_for_nothing(course):
    course.run()
    assert course.run().returncode == 0
    assert len(course.log("jobs")) == len(course.requests()) == 1


def test_summaries_are_redone_on_request_without_a_new_transcript(course):
    course.run()
    course.summary.write_text("Old summary")
    assert course.run("--reprocess-summaries").returncode == 0
    assert course.summary.read_text() == "The summary"
    assert len(course.log("jobs")) == 1


def test_empty_files_from_a_stopped_run_are_made_again(course):
    for path in (course.transcript, course.summary):
        path.parent.mkdir()
        path.write_text("")
    assert course.run().returncode == 0
    assert SPOKEN in course.transcript.read_text()
    assert course.summary.read_text() == "The summary"


def test_audio_without_speech_is_transcribed_once(course):
    course.answers(text="")
    assert course.run().returncode == 0
    course.run()
    assert len(course.log("jobs")) == 1


@pytest.mark.parametrize("answer", [{"error": "Audio file is corrupt"}, {"raise": "Audio file is corrupt"}])
def test_failed_transcription_says_why_and_is_not_a_success(course, answer):
    course.answers(**answer)
    done = course.run()
    assert done.returncode == 1
    assert "Audio file is corrupt" in done.stderr
    assert not course.transcript.exists() and course.requests() == []


@pytest.mark.parametrize("reason", ["max_tokens", "refusal"])
def test_unfinished_summary_is_not_kept(course, reason):
    course.summary.parent.mkdir()
    course.summary.write_text("Old summary")
    (course.fake / "stop_reason").write_text(reason)
    done = course.run("--reprocess-summaries")
    assert done.returncode == 1 and reason in done.stderr
    assert course.summary.read_text() == "Old summary"
    # The transcript was paid for, so it stays.
    assert SPOKEN in course.transcript.read_text()


def test_transcript_that_cannot_be_saved_whole_is_not_there(course):
    """The next run trusts what it finds, so a full disk must not leave half a file."""
    (course.fake / "sitecustomize.py").write_text(
        "import pathlib\n"
        "real = pathlib.Path.write_text\n"
        "def full(self, text, *a, **k):\n"
        "    real(self, text[:5], *a, **k)\n"
        "    raise OSError('No space left on device')\n"
        "pathlib.Path.write_text = full\n"
    )
    done = course.run()
    assert done.returncode == 1 and "No space left" in done.stderr
    assert not course.transcript.exists()
    (course.fake / "sitecustomize.py").unlink()
    assert course.run().returncode == 0
    assert SPOKEN in course.transcript.read_text()


def test_one_bad_chapter_does_not_stop_the_others(course):
    other = course.chapter.parent / "2. Module Two" / "audio"
    other.mkdir(parents=True)
    (other / "talk.mp3").write_bytes(b"sound")
    (course.chapter / "transcripts").write_text("a file where the folder should be")
    assert course.run().returncode == 1
    assert (other.parent / "summaries" / "module-two_summary.md").exists()


def test_course_without_audio_is_not_a_success(course):
    (course.chapter / "audio" / "talk.mp3").unlink()
    done = course.run()
    assert done.returncode == 1 and "--extract-audio" in done.stderr


def test_chosen_model_is_used(course):
    course.run("--claude-model", "claude-haiku-5-5")
    assert course.requests()[0]["model"] == "claude-haiku-5-5"


def test_unknown_model_stops_before_anything_is_paid_for(course):
    done = course.run("--claude-model", "claude-typo")
    assert done.returncode == 1 and "claude-typo" in done.stderr
    assert course.log("jobs") == []


def test_retired_model_in_the_config_is_named(course):
    course.claude["models"] = {"claude-3-7-sonnet-latest": {"is_default": True}}
    done = course.run()
    assert done.returncode == 1
    assert "no model claude-3-7-sonnet-latest" in done.stderr
    assert "claude.models in config/thinkiplex.yaml" in done.stderr
    assert course.transcript.exists() and not course.summary.exists()


def test_default_model_is_the_same_with_and_without_models_in_the_config(course):
    course.run()
    del course.claude["models"]
    course.run("--reprocess-summaries")
    assert {request["model"] for request in course.requests()} == {"claude-sonnet-5-6"}
