"""`--cleanup` moves the old data layout into data/courses and must not lose a file."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from thinkiplex.cli import cleanup


def write(data: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = data / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def read(data: Path) -> dict[str, str]:
    found = (path for path in data.rglob("*") if path.is_file())
    return {path.relative_to(data).as_posix(): path.read_text() for path in found}


def run(base: Path, monkeypatch: pytest.MonkeyPatch, answer: str = "y") -> bool:
    monkeypatch.chdir(base)
    monkeypatch.setattr("builtins.input", lambda _="": answer)
    return cleanup.consolidate_data_structure()


OLD = {
    "downloads/demo/1. basics/intro.mp4": "video",
    "downloads/demo/.download_tracking": "{}",
    "plex/demo/home-video/s01e01.mp4": "plex video",
    "courses/demo.json": "course",
}
NEW = {
    "courses/demo/downloads/1. basics/intro.mp4": "video",
    "courses/demo/downloads/.download_tracking": "{}",
    "courses/demo/plex/home-video/s01e01.mp4": "plex video",
    "courses/demo/demo.json": "course",
}


def test_moves_everything_and_removes_the_old_folders(tmp_path, monkeypatch, capsys):
    write(tmp_path / "data", OLD)
    assert run(tmp_path, monkeypatch) is True
    assert read(tmp_path / "data") == NEW
    assert [path.name for path in (tmp_path / "data").iterdir()] == ["courses"]
    assert "stay where they are" not in capsys.readouterr().out


def test_keeps_the_old_files_without_a_yes(tmp_path, monkeypatch):
    write(tmp_path / "data", OLD)
    assert run(tmp_path, monkeypatch, answer="") is True
    assert read(tmp_path / "data") == {**OLD, **NEW}


def test_second_run_removes_what_the_first_one_copied(tmp_path, monkeypatch):
    write(tmp_path / "data", OLD)
    run(tmp_path, monkeypatch, answer="")
    assert run(tmp_path, monkeypatch) is True
    assert read(tmp_path / "data") == NEW


def test_file_without_a_course_stays_and_is_named(tmp_path, monkeypatch, capsys):
    write(tmp_path / "data", {**OLD, "downloads/talk.mp4": "only copy", "plex/film.mp4": "film"})
    assert run(tmp_path, monkeypatch) is True
    assert read(tmp_path / "data") == {
        **NEW,
        "downloads/talk.mp4": "only copy",
        "plex/film.mp4": "film",
    }
    out = capsys.readouterr().out
    assert "data/downloads/talk.mp4" in out and "data/plex/film.mp4" in out


def test_other_file_in_the_new_place_is_not_replaced(tmp_path, monkeypatch, capsys):
    newer = {"courses/demo/downloads/1. basics/intro.mp4": "newer", "courses/demo/demo.json": "new"}
    write(tmp_path / "data", {**OLD, **newer})
    assert run(tmp_path, monkeypatch) is True
    kept = {name: OLD[name] for name in ("downloads/demo/1. basics/intro.mp4", "courses/demo.json")}
    assert read(tmp_path / "data") == {**NEW, **newer, **kept}
    assert "data/downloads/demo/1. basics/intro.mp4" in capsys.readouterr().out


def test_failed_copy_keeps_the_old_file_and_is_reported(tmp_path, monkeypatch, capsys):
    write(tmp_path / "data", OLD)
    copy = cleanup.shutil.copy2

    def full_disk(source, target, **options):
        if Path(source).name == "intro.mp4":
            Path(target).write_text("vi")
            raise OSError("No space left on device")
        return copy(source, target, **options)

    monkeypatch.setattr(cleanup.shutil, "copy2", full_disk)
    assert run(tmp_path, monkeypatch) is False
    expected = {**NEW, "downloads/demo/1. basics/intro.mp4": "video"}
    del expected["courses/demo/downloads/1. basics/intro.mp4"]
    assert read(tmp_path / "data") == expected
    assert "No space left on device" in capsys.readouterr().out


def test_link_to_a_folder_stays_and_its_target_is_untouched(tmp_path, monkeypatch, capsys):
    write(tmp_path / "data", OLD)
    write(tmp_path / "nas", {"big.mp4": "on the nas"})
    link = tmp_path / "data/downloads/demo/extra"
    link.symlink_to(tmp_path / "nas")
    assert run(tmp_path, monkeypatch) is True
    assert link.is_symlink() and read(tmp_path / "nas") == {"big.mp4": "on the nas"}
    assert "data/downloads/demo/extra" in capsys.readouterr().out


def test_old_folder_on_another_drive_is_emptied(tmp_path, monkeypatch):
    write(tmp_path / "drive", {"demo/a.mp4": "video"})
    (tmp_path / "data").mkdir()
    (tmp_path / "data/downloads").symlink_to(tmp_path / "drive")
    assert run(tmp_path, monkeypatch) is True
    assert read(tmp_path / "data") == {"courses/demo/downloads/a.mp4": "video"}
    assert list((tmp_path / "drive").iterdir()) == []


@pytest.mark.parametrize(
    "link, target",
    [
        ("courses/demo/downloads/a.mp4", "downloads/demo/a.mp4"),
        ("courses/demo/downloads/a.mp4", "downloads/demo/b.mp4"),
        ("courses/demo/downloads", "downloads/demo"),
        ("courses/demo", "downloads/demo"),
    ],
)
def test_link_to_an_old_file_is_not_a_copy(tmp_path, monkeypatch, capsys, link, target):
    data = tmp_path / "data"
    write(data, {"downloads/demo/a.mp4": "video", "downloads/demo/b.mp4": "video"})
    (data / link).parent.mkdir(parents=True, exist_ok=True)
    (data / link).symlink_to(data / target)
    assert run(tmp_path, monkeypatch) is True
    assert (data / "courses/demo/downloads/a.mp4").read_text() == "video"
    if link != "courses/demo":  # There the copy gets its own place behind the link.
        assert ": a link in data/courses leads to it" in capsys.readouterr().out


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="root reads all")
@pytest.mark.parametrize("folder", ["downloads", "downloads/demo", "courses"])
def test_folder_that_cannot_be_listed_is_reported(tmp_path, monkeypatch, capsys, folder):
    write(tmp_path / "data", OLD)
    locked = tmp_path / "data" / folder
    locked.chmod(0o300)
    try:
        assert run(tmp_path, monkeypatch) is False
    finally:
        locked.chmod(0o700)
    assert f"data/{folder}: could not be read" in capsys.readouterr().out
    assert "video" in read(tmp_path / "data").values()


def test_nothing_to_move_asks_nothing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("builtins.input", lambda _="": pytest.fail("asked"))
    assert cleanup.consolidate_data_structure() is True


PART = st.sampled_from(["demo", "Demo", "a", "b.mp4", "demo.json"])
OLD_PATHS = st.builds(
    lambda kind, parts: "/".join([kind, *parts]),
    st.sampled_from(["downloads", "plex", "courses", "courses/demo/downloads"]),
    st.lists(PART, min_size=1, max_size=3),
)


@pytest.mark.property
@given(
    files=st.dictionaries(OLD_PATHS, st.sampled_from(["1", "2", "3"]), max_size=8),
    answer=st.sampled_from(["y", "n"]),
)
@example(files={"downloads/a": "1"}, answer="y")
@example(files={"downloads/demo/a": "1", "courses/demo/downloads/a": "2"}, answer="y")
@example(files={"downloads/demo/a": "1", "courses/demo/downloads/a/b.mp4": "2"}, answer="y")
def test_no_content_is_lost(files, answer):
    """Each file is where it was, or its bytes are where it belongs. New files never change."""
    with tempfile.TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        base = Path(os.path.realpath(folder))
        for name, text in files.items():
            try:
                write(base / "data", {name: text})
            except OSError:  # The same name is a file and a folder.
                continue
        before = read(base / "data")
        run(base, patch, answer)
        patch.chdir("/")
        for name, text in before.items():
            kind, *rest = name.split("/")
            places = [name]
            if kind != "courses" and len(rest) > 1:
                places.append("/".join(["courses", rest[0], kind, *rest[1:]]))
            elif kind == "courses" and len(rest) == 1:
                places.append(f"courses/{Path(rest[0]).stem}/{rest[0]}")
            # Ask the disk: on a Mac, "Demo" and "demo" are the same folder.
            there = [base / "data" / place for place in places]
            assert text in [path.read_text() for path in there if path.is_file()], name
