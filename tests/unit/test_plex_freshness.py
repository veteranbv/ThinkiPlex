"""When a Plex file is made again, and what a failed or running rewrite leaves."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from thinkiplex.organizer.audio import extract_audio, process_videos_for_plex
from thinkiplex.organizer.media import MediaProcessor
from thinkiplex.utils.exceptions import MediaProcessingError


@pytest.fixture
def source(tmp_path: Path) -> Path:
    video = tmp_path / "downloads" / "01. Intro" / "lesson.mp4"
    video.parent.mkdir(parents=True)
    video.write_bytes(b"s" * 100)
    return video


@pytest.mark.parametrize(
    ("source_age", "target_size", "made_again"),
    [
        pytest.param(-10, 100, False, id="fresh"),
        pytest.param(10, 100, True, id="newer source of the same size"),
        pytest.param(-10, 40, True, id="target of another size"),
    ],
)
def test_only_a_fresh_target_is_skipped(
    tmp_path: Path, source: Path, source_age: int, target_size: int, made_again: bool
) -> None:
    target = tmp_path / "plex" / "Demo - s01e01 - Intro.mp4"
    target.parent.mkdir()
    target.write_bytes(b"t" * target_size)
    changed = target.stat().st_mtime + source_age
    os.utime(source, (changed, changed))

    def fake_ffmpeg(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"n" * 100)
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    with patch("subprocess.run", side_effect=fake_ffmpeg):
        process_videos_for_plex(source.parents[1], target.parent, show_name="Demo", season="01")
    assert (target.read_bytes() == b"n" * 100) is made_again


def test_failed_audio_extraction_leaves_no_temp(tmp_path: Path, source: Path) -> None:
    output_dir = tmp_path / "audio"

    def failing_ffmpeg(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"half")
        raise subprocess.CalledProcessError(1, cmd, stderr=b"")

    with patch("subprocess.run", side_effect=failing_ffmpeg):
        assert extract_audio(source.parents[1], output_dir, show_name="Demo", season="01") == []
    assert list(output_dir.iterdir()) == []


def test_metadata_rewrite_swaps_the_file(tmp_path: Path) -> None:
    """Plex may be playing the file. A swap leaves it the old video, a copy would not."""
    video = tmp_path / "episode.mp4"
    video.write_bytes(b"old video")

    def fake_ffmpeg(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"new video")

    with video.open("rb") as playing, patch("subprocess.run", side_effect=fake_ffmpeg):
        MediaProcessor({"extract_audio": False}).add_video_metadata(str(video), {"title": "t"})
        assert playing.read() == b"old video"
    assert video.read_bytes() == b"new video"


def test_empty_metadata_rewrite_keeps_the_original(tmp_path: Path) -> None:
    video = tmp_path / "episode.mp4"
    video.write_bytes(b"old video")
    with patch("subprocess.run"):  # exits 0 and writes nothing
        with pytest.raises(MediaProcessingError, match="empty file"):
            MediaProcessor({"extract_audio": False}).add_video_metadata(str(video), {"title": "t"})
    assert video.read_bytes() == b"old video"
    assert list(tmp_path.iterdir()) == [video]
