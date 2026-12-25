"""An item counts as downloaded only when every part of it arrived whole."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.php_platform import API, FILES, PLAYER, WISTIA, Platform
from thinkiplex.organizer.audio import find_video_files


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


PAGE = "text " * 40_000
PAGES = {
    "HtmlItem": {"html_item": {"html_text": PAGE}},
    "Lesson": {"lesson": {"html_text": PAGE}},
    "Multimedia": {"iframe": {"source_url": PAGE}},
    "Quiz": {"questions": [{"id": 1, "position": 0, "prompt": PAGE, "text_explanation": ""}], "choices": []},
}  # fmt: skip


@pytest.mark.parametrize("kind", PAGES)
def test_page_that_does_not_fit_on_the_disk_is_fetched_next_time(platform, tmp_path, kind):
    """The cut page counted as saved, so no later run fetched the rest."""
    php, full = platform.php, tmp_path / "php"
    # No file can grow past 64 KB here, and the write says so, like on a full disk.
    full.write_text(f"#!/bin/bash\ntrap '' XFSZ\nulimit -f 64\nexec '{php}' \"$@\"\n")
    full.chmod(0o755)
    platform.php = str(full)
    platform.add(kind, 1, PAGES[kind])
    assert platform.run()["failed_items"] == [f"{kind} 1"], platform.output
    assert platform.files() == {} and platform.tracked() == []

    platform.php = php
    assert platform.run()["new_items"] == [f"{kind} 1"]
    saved = platform.files().values()
    assert len(saved) == (2 if kind == "Quiz" else 1) and all(PAGE.encode() in page for page in saved)


def test_stopped_run_leaves_no_half_file_under_the_real_name(platform):
    platform.add("Pdf", 1, pdf())
    platform.routes[f"{FILES}/notes.pdf"] = (200, b"whole file", "slow")
    proc = platform.start()
    assert platform.half_sent.wait(15)
    proc.terminate()
    proc.communicate(timeout=10)
    # Only the folder for unfinished items has it.
    chapter = platform.course_dir / "1. one"
    assert [path.name for path in chapter.iterdir()] == [".partial"]
    assert platform.tracked() == []

    # The course can change before the next run, so what is left may not be wanted.
    platform.routes[f"{API}/pdfs/1"] = (200, pdf("new.pdf"))
    platform.routes[f"{FILES}/new.pdf"] = (200, b"new file")
    platform.run()
    assert platform.files() == {"new.pdf": b"new file"}
    assert [path.name for path in chapter.iterdir()] == ["1.pdf-1"]


def test_half_file_from_an_older_version_is_replaced(platform):
    """Older versions wrote straight to the final name, then trusted what was there."""
    platform.add("Pdf", 1, pdf())
    folder = platform.course_dir / "1. one" / "1.pdf-1"
    folder.mkdir(parents=True)
    (folder / "notes.pdf").write_bytes(b"whole")
    platform.routes[f"{FILES}/notes.pdf"] = (200, b"whole file")
    platform.run()
    assert platform.files() == {"notes.pdf": b"whole file"}


def test_wistia_video_always_has_a_video_ending(platform):
    """Without one, neither Plex nor the transcription sees the file."""
    names = ["Welcome", "Week 1.2", "talk.mp4", "Intro.MOV"]
    videos = [wistia(platform, f"v{number}", name, name.encode()) for number, name in enumerate(names)]
    platform.add("Lesson", 1, {"videos": videos})
    assert platform.run()["new_items"] == ["Lesson 1"], platform.output
    assert {body.decode(): Path(name).suffix.lower() for name, body in platform.files().items()} == {
        "Welcome": ".mp4", "Week 1.2": ".mp4", "talk.mp4": ".mp4", "Intro.MOV": ".mov",
    }  # fmt: skip
    found = {video.read_bytes().decode() for video in find_video_files(platform.course_dir)}
    assert found == set(names)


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


def test_item_of_an_unsupported_type_is_not_called_done(platform):
    platform.contents.append({"id": 1, "name": "Homework", "contentable_type": "Assignment",
                              "default_lesson_type_label": "Assignment"})  # fmt: skip
    stats = platform.run()
    assert stats["new_items"] == stats["failed_items"] == [] and platform.tracked() == []


def test_two_items_can_link_to_one_file(platform):
    platform.add("Pdf", 1, pdf())
    platform.add("Pdf", 2, pdf())
    platform.routes[f"{FILES}/notes.pdf"] = (200, b"pdf")
    platform.run()
    assert len(list(platform.course_dir.rglob("notes.pdf"))) == 2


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


def test_failed_update_does_not_mix_up_videos_with_one_name(platform):
    """The second video must not take the name, and the place, of the first."""
    videos = [wistia(platform, "v1", "talk.mp4", b"first"), wistia(platform, "v2", "talk.mp4", b"second")]
    item = platform.add("Lesson", 1, {"videos": videos})
    platform.run()
    item["updated_at"] = "day 2"
    lookup = platform.routes.pop(f"{WISTIA}/embed/medias/v1.json")
    assert platform.run()["failed_items"] == ["Lesson 1"]
    assert platform.files() == {"talk.mp4": b"first", "talk-2.mp4": b"second"}
    platform.routes[f"{WISTIA}/embed/medias/v1.json"] = lookup
    assert platform.run()["updated_items"] == ["Lesson 1"]
    assert platform.files() == {"talk.mp4": b"first", "talk-2.mp4": b"second"}


def test_failed_retry_of_a_new_lesson_adds_files_but_replaces_none(platform):
    """What a video is called can depend on which others failed before it."""
    videos = [wistia(platform, "v1", "talk.mp4", b"first"), wistia(platform, "v2", "talk.mp4", b"second"),
              wistia(platform, "v3", "extra.mp4", b"extra")]  # fmt: skip
    platform.add("Lesson", 1, {"videos": videos})
    lookups = {media: platform.routes.pop(f"{WISTIA}/embed/medias/{media}.json") for media in ("v1", "v2", "v3")}

    platform.routes[f"{WISTIA}/embed/medias/v1.json"] = lookups["v1"]
    assert platform.run()["failed_items"] == ["Lesson 1"]
    assert platform.files() == {"talk.mp4": b"first"}

    del platform.routes[f"{WISTIA}/embed/medias/v1.json"]
    for media in ("v2", "v3"):
        platform.routes[f"{WISTIA}/embed/medias/{media}.json"] = lookups[media]
    assert platform.run()["failed_items"] == ["Lesson 1"]
    assert platform.files() == {"talk.mp4": b"first", "extra.mp4": b"extra"}

    platform.routes[f"{WISTIA}/embed/medias/v1.json"] = lookups["v1"]
    assert platform.run()["new_items"] == ["Lesson 1"]
    assert platform.files() == {"talk.mp4": b"first", "talk-2.mp4": b"second", "extra.mp4": b"extra"}


def test_failed_update_leaves_nothing_to_copy_over_the_old_files(platform):
    """PHPDownloader empties the course folder and copies the next run over the library."""
    videos = [wistia(platform, "v1", "talk.mp4", b"first"), wistia(platform, "v2", "talk.mp4", b"second")]
    item = platform.add("Lesson", 1, {"videos": videos, "lesson": {"html_text": "text"}})
    platform.run()
    shutil.rmtree(platform.course_dir / "1. one")
    item["updated_at"] = "day 2"
    del platform.routes[f"{WISTIA}/embed/medias/v1.json"]
    assert platform.run()["failed_items"] == ["Lesson 1"]
    assert platform.files() == {}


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
def slides(platform, ffmpeg, tmp_path):
    """A presentation with one slide, and the bytes of two real pictures."""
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
    assert platform.files() == first | {"ffmpeg.log": platform.files()["ffmpeg.log"]}

    platform.routes[f"{FILES}/slide.png"] = (200, pictures[1])
    assert platform.run(MERGE="1")["updated_items"] == ["Presentation 1"]
    assert platform.files()[video] not in (b"", first[video])


def seconds_with_sound(video: bytes, path: Path) -> str:
    """One mark for each second of the video's clock: "#" with sound, "." without."""
    path.write_bytes(video)
    sound = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-af", "aresample=async=1:first_pts=0",
         "-ac", "1", "-ar", "8000", "-f", "u8", "-"],
        check=True, capture_output=True,
    )  # fmt: skip
    parts = (sound.stdout[at : at + 8000] for at in range(0, len(sound.stdout) - 4000, 8000))
    return "".join("#" if max(part) - min(part) > 8 else "." for part in parts)


def test_narration_is_kept_when_other_slides_are_silent(platform, slides, tmp_path):
    item, _ = slides
    speech = tmp_path / "speech.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=4", str(speech)], check=True)
    platform.routes[f"{FILES}/speech.mp3"] = (200, speech.read_bytes())
    answer = platform.routes[f"{API}/presentations/1"][1]
    silent = answer["presentation_items"][0]
    spoken = {**silent, "position": 2, "audio_file_url": f"//{FILES}/speech.mp3", "audio_file_name": "speech.mp3"}
    answer["presentation_items"] = [silent, spoken, {**silent, "position": 3}]
    assert platform.run(MERGE="1")["new_items"] == ["Presentation 1"], platform.output
    video = platform.files()["1-presentation-1-merged.mp4"]
    # 5 seconds of silence, 4 of speech, 5 of silence. A cut can be off by a moment.
    assert re.fullmatch(r"\.{4,6}#{3,6}\.{3,6}", seconds_with_sound(video, tmp_path / "merged.mp4"))


def test_photo_with_an_odd_height_becomes_a_video(platform, slides, tmp_path):
    picture = tmp_path / "odd.jpg"
    # Without rgb24, ffmpeg 6.1 makes the picture 62 high.
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x63,format=rgb24", "-frames:v", "1",
         "-pix_fmt", "yuvj420p", str(picture)],
        check=True,
    )  # fmt: skip
    size = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=width,height,pix_fmt", "-of", "csv=p=0", str(picture)],
        check=True, capture_output=True, text=True,
    )  # fmt: skip
    assert size.stdout.strip() == "64,63,yuvj420p"
    platform.routes[f"{FILES}/slide.jpg"] = (200, picture.read_bytes())
    slide = platform.routes[f"{API}/presentations/1"][1]["presentation_items"][0]
    slide.update(image_file_url=f"//{FILES}/slide.jpg", image_file_name="slide.jpg")
    assert platform.run(MERGE="1")["new_items"] == ["Presentation 1"], platform.output


def test_new_presentation_without_a_slide_keeps_only_the_document(platform, slides):
    platform.routes[f"{FILES}/slide.png"] = (500, b"")
    assert platform.run(MERGE="1")["failed_items"] == ["Presentation 1"]
    assert sorted(platform.files()) == ["deck.pdf"]


def test_presentation_waits_for_ffmpeg_if_a_video_is_wanted(platform, slides, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert platform.run(MERGE="1", PATH=str(empty))["failed_items"] == ["Presentation 1"]
    assert sorted(platform.files()) == ["deck.pdf"]
    assert platform.run(MERGE="1")["new_items"] == ["Presentation 1"]
    assert "1-presentation-1-merged.mp4" in platform.files()


def test_presentation_without_a_video_does_not_need_ffmpeg(platform, slides, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert platform.run(PATH=str(empty))["new_items"] == ["Presentation 1"]
