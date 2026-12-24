"""What the downloader does when the commit of a finished course goes wrong."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from thinkiplex.downloader import php_wrapper


@pytest.fixture
def php_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "thinkiplex" / "downloader" / "php"
    folder.mkdir(parents=True)
    (folder / "thinkidownloader3.php").write_text("<?php // stub\n", encoding="utf-8")
    return folder


def test_failed_manifest_write_keeps_the_old_one_and_leaves_no_temp(tmp_path: Path) -> None:
    manifest = tmp_path / ".download_tracking"
    manifest.write_text('{"L1": 1}', encoding="utf-8")
    with patch.object(php_wrapper.os, "replace", side_effect=OSError("disk full")):
        with pytest.raises(OSError, match="disk full"):
            php_wrapper.atomic_write_json(manifest, {"L2": 2})
    assert list(tmp_path.iterdir()) == [manifest]
    assert manifest.read_text(encoding="utf-8") == '{"L1": 1}'


def test_course_link_back_to_the_php_folder_is_refused(tmp_path: Path, php_dir: Path) -> None:
    (php_dir / "course").symlink_to(php_dir, target_is_directory=True)
    with pytest.raises(ValueError, match="PHP root"):
        php_wrapper.PHPDownloader(tmp_path)._move_downloaded_course("course")
    assert (php_dir / "thinkidownloader3.php").exists()


@pytest.mark.parametrize("committed", [True, False])
def test_download_reports_whether_the_files_were_committed(
    tmp_path: Path, php_dir: Path, committed: bool
) -> None:
    downloader = php_wrapper.PHPDownloader(tmp_path)
    finished = subprocess.CompletedProcess([], 0)
    with patch.object(downloader, "_move_downloaded_course", return_value=committed):
        with patch("subprocess.run", return_value=finished):
            result = downloader.download_course("https://example.thinkific.com/courses/take/demo")
    assert result is committed
    assert not (php_dir / ".env").exists()
