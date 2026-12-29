"""A successful tool exit alone does not guarantee a complete output."""

from pathlib import Path
from unittest.mock import patch

import pytest
from pypdf import PdfReader, PdfWriter

from thinkiplex.organizer import main
from thinkiplex.organizer.media import MediaProcessor
from thinkiplex.pdf.converters import normalize_pdf_page_size
from thinkiplex.utils.exceptions import FileSystemError


@pytest.mark.parametrize("failure", ["exception", "short", "empty"])
def test_copy_preserves_video(tmp_path, failure):
    source, target = tmp_path / "clip.mp4", tmp_path / "plex/clip.mp4"
    source.write_bytes(b"complete")
    target.parent.mkdir()
    target.write_bytes(b"previous")

    def copy(src, dst):
        Path(dst).write_bytes(b"" if failure == "empty" else b"part")
        if failure == "exception":
            raise OSError("disk full")

    with patch("shutil.copy2", side_effect=copy), pytest.raises(FileSystemError):
        MediaProcessor({}).copy_to_plex(str(source), str(target))
    assert target.read_bytes() == b"previous"
    assert list(target.parent.iterdir()) == [target]


def test_video_lesson_uses_atomic_copy(tmp_path):
    video = tmp_path / "clip.mp4"
    with (
        patch.object(main, "find_video_file", return_value=video),
        patch.object(main, "copy_media", side_effect=OSError("disk full")) as copy,
        pytest.raises(OSError),
    ):
        main.process_video_lesson(tmp_path, tmp_path, None, {}, "Demo", "01", "01")
    copy.assert_called_once()


def test_empty_metadata_output_keeps_video(tmp_path):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"previous")
    with patch("subprocess.run"):
        main.add_video_metadata(video, "Title", "Course", "01", "01")
    assert video.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [video]


@pytest.mark.parametrize("failure", ["exception", "empty", "none"])
def test_pdf_in_place(tmp_path, failure):
    pdf = tmp_path / "notes.pdf"
    writer = PdfWriter()
    writer.add_blank_page(100, 200)
    writer.write(str(pdf))
    before = pdf.read_bytes()

    def broken(handle):
        if failure == "exception":
            handle.write(b"partial")
            raise OSError("disk full")

    if failure == "none":
        assert normalize_pdf_page_size(pdf, pdf) == pdf
        assert PdfReader(pdf).pages[0].mediabox.width == 612
    else:
        with patch.object(PdfWriter, "write", side_effect=broken):
            assert normalize_pdf_page_size(pdf, pdf) == pdf
        assert pdf.read_bytes() == before
    assert list(tmp_path.iterdir()) == [pdf]


@pytest.mark.parametrize(
    "fmt,encoder",
    [
        ("mp3", "libmp3lame"),
        ("aac", "aac"),
        ("flac", "flac"),
        ("ogg", "libvorbis"),
    ],
)
def test_audio_encoder(tmp_path, fmt, encoder):
    with patch("subprocess.run") as run:
        MediaProcessor({"audio_format": fmt}).extract_audio_from_video(
            "clip.mp4", str(tmp_path / f"sound.{fmt}"), {}
        )
    cmd = run.call_args.args[0]
    assert cmd[cmd.index("-c:a") + 1] == encoder
