"""`audio_quality` goes from 0 (best) to 9 (worst) for every format."""

from __future__ import annotations

import os
import shutil
import subprocess
import time

import pytest

from thinkiplex.organizer.audio import (
    _quality_options,
    extract_audio,
    extract_audio_to_original_directory,
)


@pytest.fixture(scope="session")
def lecture(ffmpeg, tmp_path_factory):
    """A short video with wide stereo sound, so that a better quality needs more bytes."""
    file = tmp_path_factory.mktemp("lecture") / "talk.mov"
    subprocess.run(
        [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64:d=6", "-f", "lavfi", "-i",
         "anoisesrc=d=6:c=pink:seed=1[a];anoisesrc=d=6:c=pink:seed=2[b];[a][b]amerge", "-c:a", "pcm_s16le", str(file)],
        check=True,
    )  # fmt: skip
    return file


def has_vorbis(ffmpeg: str) -> bool:
    return "libvorbis" in subprocess.run([ffmpeg, "-encoders"], capture_output=True, text=True).stdout


@pytest.mark.parametrize("audio_format", ["mp3", "aac", "ogg"])
def test_lower_quality_number_gives_the_better_sound(ffmpeg, lecture, tmp_path, audio_format):
    if audio_format == "ogg" and not has_vorbis(ffmpeg):
        assert not os.environ.get("CI"), "CI must have libvorbis, or this check never runs"
        pytest.skip("needs ffmpeg with libvorbis")
    video = tmp_path / "course" / "1. one" / "1. talk-lesson" / "talk.mov"
    video.parent.mkdir(parents=True)
    shutil.copy(lecture, video)

    sizes: dict[str, list[int]] = {"chapter": [], "plex": []}
    for quality in (0, 3, 6, 9):
        os.utime(video, (time.time() + 60, time.time() + 60))  # Newer than the last result.
        sound = extract_audio_to_original_directory(video, quality, audio_format)
        sizes["chapter"].append(sound.stat().st_size)
        (sound,) = extract_audio(tmp_path / "course", tmp_path / "plex", "Demo", "01", quality, audio_format)
        sizes["plex"].append(os.stat(sound).st_size)
    for name, found in sizes.items():
        assert found == sorted(set(found), reverse=True), (name, found)
        assert found[0] > 2 * found[-1]


def test_vorbis_counts_the_other_way():
    """Not every ffmpeg can write Vorbis, so the test above does not always cover it."""
    assert _quality_options("ogg", 0) == ["-q:a", "9"] and _quality_options("ogg", 9) == ["-q:a", "0"]


@pytest.mark.parametrize("audio_format", ["mp3", "aac", "ogg"])
def test_number_outside_the_scale_means_its_end(audio_format):
    assert _quality_options(audio_format, 12) == _quality_options(audio_format, 9)
    assert _quality_options(audio_format, -1) == _quality_options(audio_format, 0)
