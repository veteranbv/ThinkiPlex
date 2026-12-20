"""Regression tests for TLA+-verified Plex media sync and atomic metadata rewrite."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from thinkiplex.organizer.audio import extract_audio, process_videos_for_plex
from thinkiplex.organizer.media import MediaProcessor
from thinkiplex.utils.exceptions import MediaProcessingError


def test_process_videos_updates_stale_target_not_skipped_by_count(tmp_path: Path) -> None:
    """Regression: updated source video (v1 -> v2) must be re-synced instead of skipped by file count."""
    course_dir = tmp_path / "downloads"
    ep_dir = course_dir / "01. Intro"
    ep_dir.mkdir(parents=True)
    src_video = ep_dir / "lesson.mp4"
    src_video.write_bytes(b"v1-video-bytes-0000")

    output_dir = tmp_path / "plex"
    output_dir.mkdir()

    def fake_ffmpeg(cmd, **kwargs):
        staged_out = Path(cmd[-1])
        staged_out.write_bytes(src_video.read_bytes() + b"-tagged")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    with patch("subprocess.run", side_effect=fake_ffmpeg):
        first = process_videos_for_plex(course_dir, output_dir, show_name="Demo", season="01")
        assert len(first) == 1
        target = Path(first[0])
        assert target.read_bytes() == b"v1-video-bytes-0000-tagged"

        # Update source video to v2 with a newer mtime and different size
        src_video.write_bytes(b"v2-updated-video-bytes-much-longer-payload-123456789")
        future_mtime = target.stat().st_mtime + 10
        os.utime(src_video, (future_mtime, future_mtime))

        second = process_videos_for_plex(course_dir, output_dir, show_name="Demo", season="01")
        assert len(second) == 1
        assert target.read_bytes().startswith(b"v2-updated-video-bytes")


def test_process_videos_preserves_valid_target_on_ffmpeg_failure_and_empty_output(
    tmp_path: Path,
) -> None:
    """Regression: failed or empty ffmpeg runs never corrupt existing Plex media or leave stray temps."""
    course_dir = tmp_path / "downloads"
    ep_dir = course_dir / "01. Intro"
    ep_dir.mkdir(parents=True)
    src_video = ep_dir / "lesson.mp4"
    src_video.write_bytes(b"v2-new-source-data-payload")

    output_dir = tmp_path / "plex"
    output_dir.mkdir()
    existing_target = output_dir / "Demo - s01e01 - Intro.mp4"
    existing_target.write_bytes(b"valid-v1-media")
    # Make existing target older so re-processing triggers
    old_mtime = src_video.stat().st_mtime - 20
    os.utime(existing_target, (old_mtime, old_mtime))

    # Case 1: ffmpeg writes partial bytes to staged output then crashes with CalledProcessError
    def failing_ffmpeg(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"partial-corrupt")
        raise subprocess.CalledProcessError(1, cmd, stderr=b"mux error")

    with patch("subprocess.run", side_effect=failing_ffmpeg):
        res = process_videos_for_plex(course_dir, output_dir, show_name="Demo", season="01")
        assert res == []

    assert existing_target.read_bytes() == b"valid-v1-media"
    assert not list(output_dir.glob(".*.tmp-*"))

    # Case 2: ffmpeg exits 0 but leaves an empty output file
    def empty_ffmpeg(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    with patch("subprocess.run", side_effect=empty_ffmpeg):
        res = process_videos_for_plex(course_dir, output_dir, show_name="Demo", season="01")
        assert res == []

    assert existing_target.read_bytes() == b"valid-v1-media"
    assert not list(output_dir.glob(".*.tmp-*"))


def test_stray_temp_file_does_not_skip_real_episode(tmp_path: Path) -> None:
    """Regression: leftover temp .mp4 file in output_dir must never satisfy freshness or skip sync."""
    course_dir = tmp_path / "downloads"
    ep_dir = course_dir / "01. Intro"
    ep_dir.mkdir(parents=True)
    src_video = ep_dir / "lesson.mp4"
    src_video.write_bytes(b"real-video-content")

    output_dir = tmp_path / "plex"
    output_dir.mkdir()
    (output_dir / ".stray.temp_12345.mp4").write_bytes(b"garbage")

    def fake_ffmpeg(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"synced-video-content")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    with patch("subprocess.run", side_effect=fake_ffmpeg):
        res = process_videos_for_plex(course_dir, output_dir, show_name="Demo", season="01")
        assert len(res) == 1
        assert Path(res[0]).read_bytes() == b"synced-video-content"


def test_media_processor_add_video_metadata_preserves_original_on_failure(tmp_path: Path) -> None:
    """Regression: add_video_metadata uses a unique sibling temp preserving suffix and cleans up on error."""
    video = tmp_path / "episode.mp4"
    video.write_bytes(b"original-video-bytes")
    processor = MediaProcessor({"extract_audio": False})

    seen_cmd: list[str] = []

    def failing_ffmpeg(cmd, **kwargs):
        seen_cmd.extend(cmd)
        Path(cmd[-1]).write_bytes(b"half-written")
        raise subprocess.CalledProcessError(1, cmd)

    with patch("subprocess.run", side_effect=failing_ffmpeg):
        with pytest.raises(MediaProcessingError):
            processor.add_video_metadata(str(video), {"title": "Episode 1"})

    assert seen_cmd[-1].endswith(".mp4")
    assert seen_cmd[-1] != str(video)
    assert video.read_bytes() == b"original-video-bytes"
    assert not list(tmp_path.glob(".*.tmp-*"))


def test_long_show_name_keeps_episodes_distinct_and_preserves_media_permissions(
    tmp_path: Path,
) -> None:
    """Regression: 250-char show names do not collide episodes and published media stays readable (not 0600)."""
    course_dir = tmp_path / "downloads"
    for ep, content in [("01. Intro", b"video-ep-1"), ("02. Next", b"video-ep-2")]:
        ep_dir = course_dir / ep
        ep_dir.mkdir(parents=True)
        vid = ep_dir / "lesson.mp4"
        vid.write_bytes(content)
        os.chmod(vid, 0o644)

    plex_video_dir = tmp_path / "plex-video"
    plex_audio_dir = tmp_path / "plex-audio"
    long_show = "A" * 250

    def fake_ffmpeg(cmd, **kwargs):
        Path(cmd[-1]).write_bytes(b"rendered-media-payload")
        return subprocess.CompletedProcess(cmd, 0, stdout=b"", stderr=b"")

    with patch("subprocess.run", side_effect=fake_ffmpeg):
        videos = process_videos_for_plex(course_dir, plex_video_dir, show_name=long_show, season="01")
        audios = extract_audio(course_dir, plex_audio_dir, show_name=long_show, season="01")

    assert len(videos) == 2
    assert len(set(videos)) == 2
    assert any("s01e01" in Path(p).name for p in videos)
    assert any("s01e02" in Path(p).name for p in videos)
    for path_str in videos + audios:
        assert stat.S_IMODE(Path(path_str).stat().st_mode) == 0o644

    # Refreshing an existing 0o640 target preserves its exact 0o640 permissions
    first_target = Path(videos[0])
    os.chmod(first_target, 0o640)
    processor = MediaProcessor({"extract_audio": False})
    with patch("subprocess.run", side_effect=fake_ffmpeg):
        assert processor.add_video_metadata(str(first_target), {"title": "Updated"}) is True
    assert stat.S_IMODE(first_target.stat().st_mode) == 0o640
