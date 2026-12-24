"""An item counts as downloaded only when every part of it arrived whole."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from tests.php_platform import API, FILES, PLAYER, WISTIA, Platform


@pytest.fixture
def platform(php, tmp_path):
    running = Platform(tmp_path / "platform", php)
    yield running
    running.listener.close()


def pdf(name: str = "notes.pdf") -> dict:
    return {"pdf": {"url": f"https://{FILES}/{name}"}}


def wistia(platform: Platform, media: str, name: str, body: bytes) -> dict:
    """Publish one Wistia video and return its entry for a lesson."""
    platform.routes[f"{WISTIA}/embed/medias/{media}.json"] = (
        200,
        {"media": {"name": name, "assets": [{"display_name": "720p", "url": f"https://{FILES}/{media}.bin"}]}},
    )  # fmt: skip
    platform.routes[f"{FILES}/{media}.bin"] = (200, body)
    return {"storage_location": "wistia", "identifier": media}


@pytest.mark.parametrize(
    "broken",
    [
        pytest.param((403, b"<Error>AccessDenied</Error>"), id="refused"),
        pytest.param((500, b""), id="server-error"),
        pytest.param((200, b"whole file", "cut"), id="cut-off"),
    ],
)
def test_failed_file_is_not_kept_and_is_fetched_next_time(platform, broken):
    platform.add("Pdf", 1, pdf())
    platform.routes[f"{FILES}/notes.pdf"] = broken
    assert platform.run()["failed_items"] == ["Pdf 1"]
    assert platform.files() == {} and platform.tracked() == []

    platform.routes[f"{FILES}/notes.pdf"] = (200, b"whole file")
    assert platform.run()["new_items"] == ["Pdf 1"]
    assert platform.files() == {"notes.pdf": b"whole file"}
    assert platform.tracked() == ["Pdf 1"]


def test_stopped_run_leaves_no_half_file_under_the_real_name(platform):
    platform.add("Pdf", 1, pdf())
    platform.routes[f"{FILES}/notes.pdf"] = (200, b"whole file", "slow")
    proc = platform.start()
    assert platform.half_sent.wait(15)
    proc.terminate()
    proc.communicate(timeout=10)
    assert "notes.pdf" not in platform.files() and platform.tracked() == []

    platform.routes[f"{FILES}/notes.pdf"] = (200, b"whole file")
    platform.run()
    assert platform.files() == {"notes.pdf": b"whole file"}


def test_half_file_from_an_older_version_is_replaced(platform):
    """Older versions wrote straight to the final name, then trusted what was there."""
    platform.add("Pdf", 1, pdf())
    folder = platform.course_dir / "1. one" / "1.pdf-1"
    folder.mkdir(parents=True)
    (folder / "notes.pdf").write_bytes(b"whole")
    platform.routes[f"{FILES}/notes.pdf"] = (200, b"whole file")
    platform.run()
    assert platform.files() == {"notes.pdf": b"whole file"}


def test_updated_lesson_is_fetched_again(platform):
    item = platform.add("Lesson", 1, {"videos": [wistia(platform, "v1", "talk.mp4", b"first cut")]})
    platform.run()
    item["updated_at"] = "day 2"
    platform.routes[f"{FILES}/v1.bin"] = (200, b"second cut")
    assert platform.run()["updated_items"] == ["Lesson 1"]
    assert platform.files()["talk.mp4"] == b"second cut"
    assert platform.run()["skipped_items"] == ["Lesson 1"]


def test_failed_update_keeps_the_old_file_and_tries_again(platform):
    item = platform.add("Lesson", 1, {"videos": [wistia(platform, "v1", "talk.mp4", b"first cut")]})
    platform.run()
    item["updated_at"] = "day 2"
    platform.routes[f"{FILES}/v1.bin"] = (200, b"second cut", "cut")
    assert platform.run()["failed_items"] == ["Lesson 1"]
    assert platform.files() == {"talk.mp4": b"first cut"}
    platform.routes[f"{FILES}/v1.bin"] = (200, b"second cut")
    assert platform.run()["updated_items"] == ["Lesson 1"]
    assert platform.files() == {"talk.mp4": b"second cut"}


def test_unchanged_course_downloads_nothing(platform):
    platform.add("Lesson", 1, {"videos": [wistia(platform, "v1", "talk.mp4", b"video")]})
    platform.add("Pdf", 2, pdf())
    platform.routes[f"{FILES}/notes.pdf"] = (200, b"pdf")
    platform.run()
    platform.asked.clear()
    assert platform.run()["skipped_items"] == ["Lesson 1", "Pdf 2"]
    assert platform.asked == []


@pytest.mark.parametrize(
    "refusal", [(401, {"error": "not signed in"}), (200, b"<html>Sign in</html>")], ids=["401", "page"]
)
@pytest.mark.parametrize("kind", ["Lesson", "Pdf", "Download", "Audio", "HtmlItem", "Quiz", "Presentation"])
def test_item_is_not_done_when_the_course_site_refuses_it(platform, kind, refusal):
    """A login that expires halfway must not mark the rest of the course as done."""
    item = platform.add(kind, 1, {})
    path = next(url for url in platform.routes if url.startswith(API))
    platform.routes[path] = refusal
    platform.add("Pdf", 2, pdf())
    platform.routes[f"{FILES}/notes.pdf"] = (200, b"pdf")
    stats = platform.run()
    assert stats["failed_items"] == [item["name"]]
    assert (platform.course_dir / "1. one" / "2.pdf-2" / "notes.pdf").read_bytes() == b"pdf"
    assert platform.files() == {"notes.pdf": b"pdf"}
    assert platform.tracked() == ["Pdf 2"]


def test_item_without_a_date_is_downloaded_once(platform):
    item = platform.add("Pdf", 1, pdf())
    del item["updated_at"]
    platform.routes[f"{FILES}/notes.pdf"] = (200, b"pdf")
    assert platform.run()["new_items"] == ["Pdf 1"]
    # Older versions saved the time of the run as the item's date.
    tracking = platform.course_dir / ".download_tracking"
    saved = json.loads(tracking.read_text())
    next(iter(saved.values()))["last_modified"] = "2025-01-01 00:00:00"
    tracking.write_text(json.dumps(saved))
    assert platform.run()["skipped_items"] == ["Pdf 1"]


def test_one_dead_video_does_not_stop_the_course(platform):
    dead = {"storage_location": "wistia", "identifier": "gone"}
    platform.add("Lesson", 1, {"videos": [dead, wistia(platform, "v1", "one.mp4", b"1")]})
    platform.add("Lesson", 2, {"videos": [wistia(platform, "v2", "two.mp4", b"2")]})
    stats = platform.run()
    assert stats["failed_items"] == ["Lesson 1"] and stats["new_items"] == ["Lesson 2"]
    assert platform.files() == {"one.mp4": b"1", "two.mp4": b"2"}
    folders = sorted(path.name for path in (platform.course_dir / "1. one").iterdir())
    assert folders == ["1.lesson-1-lesson", "2.lesson-2-lesson"]


def test_two_videos_with_one_name_are_both_kept(platform):
    videos = [wistia(platform, "v1", "talk.mp4", b"first"), wistia(platform, "v2", "talk.mp4", b"second")]
    item = platform.add("Lesson", 1, {"videos": [*videos, videos[0]]})
    platform.run()
    assert platform.files() == {"talk.mp4": b"first", "talk-2.mp4": b"second"}
    item["updated_at"] = "day 2"
    platform.run()
    assert platform.files() == {"talk.mp4": b"first", "talk-2.mp4": b"second"}


def test_native_video_failure_is_reported(platform):
    platform.add("Lesson", 1, {"videos": [{"storage_location": "x", "url": "https://school.example/v"}]})
    platform.routes["school.example/v"] = (403, b"no")
    assert platform.run()["failed_items"] == ["Lesson 1"]
    platform.routes["school.example/v"] = (302, b"", f"to:https://{FILES}/v.mp4?filename=v.mp4")
    platform.routes[f"{FILES}/v.mp4"] = (200, b"video")
    platform.run()
    assert platform.files() == {"lesson-1.mp4": b"video"} and platform.tracked() == ["Lesson 1"]


def test_player_page_without_a_video_is_reported(platform):
    wistia(platform, "v1", "talk.mp4", b"video")
    platform.add("Lesson", 1, {"videos": [{"storage_location": "videoproxy", "identifier": "abc"}]})
    assert platform.run()["failed_items"] == ["Lesson 1"]
    platform.routes[f"{PLAYER}/videoproxy/v1/play/abc"] = (200, b'src="//x/medias/v1.jsonp"')
    platform.run()
    assert platform.files() == {"talk.mp4": b"video"} and platform.tracked() == ["Lesson 1"]


def test_damaged_tracking_file_is_reported(platform):
    platform.add("Pdf", 1, pdf())
    platform.routes[f"{FILES}/notes.pdf"] = (200, b"pdf")
    (platform.course_dir / ".download_tracking").write_text('{"abc": {"na')
    assert platform.run()["new_items"] == ["Pdf 1"]
    assert "tracking file is damaged" in platform.output
    assert platform.tracked() == ["Pdf 1"]


def test_tracking_file_that_cannot_be_saved_is_reported_and_left_alone(platform):
    platform.add("Pdf", 1, pdf())
    platform.routes[f"{FILES}/notes.pdf"] = (200, b"pdf")
    platform.run()
    before = (platform.course_dir / ".download_tracking").read_bytes()
    (platform.course_dir / ".download_tracking.tmp").symlink_to("missing/file")
    platform.add("Pdf", 2, pdf())
    stats = platform.run()
    assert stats["failed_items"] == ["Pdf 2"] and stats["new_items"] == []
    assert (platform.course_dir / ".download_tracking").read_bytes() == before


@pytest.fixture
def slides(platform, tmp_path):
    """A presentation with one slide, and the bytes of two real pictures."""
    if shutil.which("ffmpeg") is None:
        pytest.skip("needs ffmpeg")
    pictures = []
    for colour in ("red", "blue"):
        path = tmp_path / f"{colour}.png"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"color={colour}:s=64x64", "-frames:v", "1", str(path)],
            check=True,
        )  # fmt: skip
        pictures.append(path.read_bytes())
    item = platform.add("Presentation", 1, {
        "presentation": {"source_file_url": f"https://{FILES}/deck.pdf", "source_file_name": "deck.pdf"},
        "presentation_items": [{"position": 1, "audio_file_url": None, "audio_file_name": None,
                                "image_file_url": f"//{FILES}/slide.png", "image_file_name": "slide.png"}],
    })  # fmt: skip
    platform.routes[f"{FILES}/deck.pdf"] = (200, b"deck")
    platform.routes[f"{FILES}/slide.png"] = (200, pictures[0])
    return item, pictures


def test_presentation_is_done_once_and_rebuilt_when_updated(platform, slides):
    item, pictures = slides
    video = "1-presentation-1-merged.mp4"
    platform.run(MERGE="1")
    first = platform.files()
    assert sorted(first) == ["1-presentation-1-merged.mp4", "deck.pdf", "ffmpeg.log"]
    assert platform.run(MERGE="1")["skipped_items"] == ["Presentation 1"]

    item["updated_at"] = "day 2"
    platform.routes[f"{FILES}/slide.png"] = (500, b"")
    assert platform.run(MERGE="1")["failed_items"] == ["Presentation 1"]
    assert "ffmpeg could not run" not in platform.output
    assert platform.files()[video] == first[video]

    platform.routes[f"{FILES}/slide.png"] = (200, pictures[1])
    assert platform.run(MERGE="1")["updated_items"] == ["Presentation 1"]
    assert platform.files()[video] not in (b"", first[video])
