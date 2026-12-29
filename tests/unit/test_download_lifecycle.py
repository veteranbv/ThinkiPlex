"""Regression tests for TLA+-verified download resume, manifest, and .env lifecycle."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from thinkiplex.downloader.php_wrapper import (
    PHPDownloader,
    sync_tracking_file,
)
from thinkiplex.utils.dotenv_writer import write_php_env_file


def _setup_downloader(tmp_path: Path) -> tuple[PHPDownloader, Path]:
    php_dir = tmp_path / "thinkiplex" / "downloader" / "php"
    php_dir.mkdir(parents=True, exist_ok=True)
    php_script = php_dir / "thinkidownloader3.php"
    php_script.write_text("<?php // stub\n", encoding="utf-8")
    return PHPDownloader(tmp_path), php_dir


def test_retry_preserves_partial_staging_tracking_progress(tmp_path: Path) -> None:
    """Regression: retrying after a failed PHP run must not clobber staging tracking with stale downloads tracking."""
    downloader, php_dir = _setup_downloader(tmp_path)
    course_slug = "demo-course"
    course_url = f"https://example.thinkific.com/courses/take/{course_slug}"

    downloads_dir = tmp_path / "data" / "courses" / course_slug / "downloads"
    downloads_dir.mkdir(parents=True, exist_ok=True)
    durable_tracking = downloads_dir / ".download_tracking"
    durable_tracking.write_text(json.dumps({"L1": {"id": 1}}), encoding="utf-8")

    php_course_dir = php_dir / course_slug
    php_course_dir.mkdir(parents=True, exist_ok=True)
    stage_tracking = php_course_dir / ".download_tracking"

    observed_before_retry: dict = {}
    calls = {"count": 0}

    def fake_run(cmd, **kwargs):
        if cmd[:2] == ["php", "--version"]:
            return subprocess.CompletedProcess(cmd, 0)
        calls["count"] += 1
        if calls["count"] == 1:
            # Run 1: PHP downloads L2 into staging and updates stage tracking, then fails on L3
            (php_course_dir / "lesson2.mp4").write_bytes(b"video-L2")
            stage_tracking.write_text(
                json.dumps({"L1": {"id": 1}, "L2": {"id": 2}}),
                encoding="utf-8",
            )
            raise subprocess.CalledProcessError(1, cmd)
        # Run 2 (retry): verify stage_tracking STILL has L2 before PHP proceeds!
        observed_before_retry.update(json.loads(stage_tracking.read_text(encoding="utf-8")))
        (php_course_dir / "lesson3.mp4").write_bytes(b"video-L3")
        observed_before_retry["L3"] = {"id": 3}
        stage_tracking.write_text(json.dumps(observed_before_retry), encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0)

    with patch("subprocess.run", side_effect=fake_run):
        assert downloader.download_course(course_url, client_date="d1", cookie_data="c1") is False
        # Ephemeral .env must be cleaned up even on failure
        assert not (php_dir / ".env").exists()

        assert downloader.download_course(course_url, client_date="d1", cookie_data="c1") is True
        assert not (php_dir / ".env").exists()

    assert "L1" in observed_before_retry and "L2" in observed_before_retry
    final_tracking = json.loads(durable_tracking.read_text(encoding="utf-8"))
    assert set(final_tracking.keys()) == {"L1", "L2", "L3"}
    assert (downloads_dir / "lesson2.mp4").read_bytes() == b"video-L2"
    assert (downloads_dir / "lesson3.mp4").read_bytes() == b"video-L3"


def test_corrupt_incoming_tracking_never_clobbers_valid_durable_manifest(tmp_path: Path) -> None:
    """Regression: corrupt or non-object incoming .download_tracking preserves valid durable tracking."""
    durable = tmp_path / "durable.download_tracking"
    corrupt = tmp_path / "corrupt.download_tracking"
    durable.write_text(json.dumps({"L1": {"id": 1}}), encoding="utf-8")
    corrupt.write_text("{truncated-json", encoding="utf-8")

    assert sync_tracking_file(corrupt, durable) is True
    assert json.loads(durable.read_text(encoding="utf-8")) == {"L1": {"id": 1}}

    # Also verify non-dict JSON (e.g. list) never clobbers durable manifest
    corrupt.write_text("[]", encoding="utf-8")
    assert sync_tracking_file(corrupt, durable) is True
    assert json.loads(durable.read_text(encoding="utf-8")) == {"L1": {"id": 1}}


def test_trailing_slash_url_cannot_delete_php_directory(tmp_path: Path) -> None:
    """Regression: trailing slash URL extracts the real slug and never targets php_dir for rmtree."""
    downloader, php_dir = _setup_downloader(tmp_path)
    course_url = "https://example.thinkific.com/courses/take/demo-course/"

    def fake_run(cmd, **kwargs):
        if cmd[:2] == ["php", "--version"]:
            return subprocess.CompletedProcess(cmd, 0)
        stage_dir = php_dir / "demo-course"
        stage_dir.mkdir(parents=True, exist_ok=True)
        (stage_dir / "clip.mp4").write_bytes(b"ok")
        return subprocess.CompletedProcess(cmd, 0)

    with patch("subprocess.run", side_effect=fake_run):
        assert downloader.download_course(course_url, client_date="d", cookie_data="c") is True

    assert (php_dir / "thinkidownloader3.php").exists()
    assert (tmp_path / "data" / "courses" / "demo-course" / "downloads" / "clip.mp4").exists()


def test_move_failure_preserves_staging_media(tmp_path: Path) -> None:
    """Regression: copy failure during _move_downloaded_course must NOT rmtree staging media."""
    downloader, php_dir = _setup_downloader(tmp_path)
    stage_dir = php_dir / "demo-course"
    stage_dir.mkdir(parents=True, exist_ok=True)
    staged_video = stage_dir / "lesson1.mp4"
    staged_video.write_bytes(b"precious-media")

    with patch("shutil.copy2", side_effect=OSError("disk full")):
        assert downloader._move_downloaded_course("demo-course") is False

    assert staged_video.exists()
    assert staged_video.read_bytes() == b"precious-media"


def test_write_php_env_file_replaces_world_readable_target_atomically_0600(tmp_path: Path) -> None:
    """Regression: pre-existing 0644 .env is atomically replaced with 0600 and cleans up temp on error."""
    target = tmp_path / ".env"
    target.write_text("OLD=1\n", encoding="utf-8")
    os.chmod(target, 0o644)

    write_php_env_file(target, cookie_data="secret_cookie", client_date="2026-01-01")
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert not list(tmp_path.glob(".*.tmp-*"))

    # If os.replace fails, original target stays intact and temp file is removed
    with patch("os.replace", side_effect=OSError("atomic swap failed")):
        with pytest.raises(OSError):
            write_php_env_file(target, cookie_data="new_secret", client_date="2026-01-02")

    assert "secret_cookie" in target.read_text(encoding="utf-8")
    assert not list(tmp_path.glob(".*.tmp-*"))


def test_sample_relative_base_dir_template_resolves_and_rejects_escape(tmp_path: Path) -> None:
    """Regression: config/thinkiplex.yaml.sample base_dir './data/courses/{course_name}/downloads' works while escapes fail."""
    from tests.yaml_files import write_yaml
    from thinkiplex.utils.config import Config

    cfg_path = tmp_path / "thinkiplex.yaml"
    write_yaml(
        cfg_path,
        {
            "global": {
                "base_dir": "./data/courses/{course_name}/downloads",
                "video_quality": "720p",
                "extract_audio": True,
                "audio_quality": 0,
                "audio_format": "mp3",
            },
            "courses": {},
        },
    )
    cfg = Config(str(cfg_path))
    downloader = PHPDownloader(tmp_path, config=cfg)

    resolved = downloader._downloads_dir_for("demo-course")
    assert resolved == (tmp_path / "data" / "courses" / "demo-course" / "downloads").resolve()

    # Traversal inside a configured template must still fail closed
    cfg.set("global.base_dir", "./../../escape/{course_name}")
    with pytest.raises(ValueError):
        downloader._downloads_dir_for("demo-course")


@pytest.mark.parametrize("update", [False, True])
def test_local_php_uses_staged_cwd_and_env(tmp_path, update):
    downloader, root = _setup_downloader(tmp_path)
    course = tmp_path / "data/courses/demo"
    course.mkdir()
    (course / "demo.json").write_text("{}")
    legacy = root / ".download_tracking"
    legacy.write_text("keep")
    link = "https://school.example/courses/take/demo"
    before = Path.cwd()

    def php(cmd, *, check, cwd, env):
        assert check and cmd == ["php", str(downloader.php_script), link]
        assert cwd == root / "demo" and Path.cwd() == before
        assert env["TARGET_DIR"] == str(cwd)
        assert env["COURSE_LINK"] == link
        assert env["VIDEO_DOWNLOAD_QUALITY"] == "540p"
        assert env["CLIENT_DATE"] == "fixture-date" and env["COOKIE_DATA"] == "fixture-cookie"
        assert not (root / ".env").exists()
        (cwd / "clip.mp4").write_bytes(b"clip")
        (cwd / ".download_tracking").write_text('{"L1":1}')

    args = (link, "fixture-date", "fixture-cookie", "540p")
    with patch("subprocess.run", side_effect=php) as run:
        if update:
            assert downloader.check_for_updates("demo", *args)
        else:
            assert downloader.download_course(*args)
    run.assert_called_once()
    assert legacy.read_text() == "keep"
    assert (course / "downloads/clip.mp4").read_bytes() == b"clip"
    assert json.loads((course / "downloads/.download_tracking").read_text()) == {"L1": 1}


@pytest.mark.parametrize("update", [False, True])
@pytest.mark.parametrize("fault", ["read", "write"])
def test_failed_staging_never_runs_php(tmp_path, update, fault):
    downloader, root = _setup_downloader(tmp_path)
    course = tmp_path / "data/courses/demo"
    (course / "downloads").mkdir(parents=True)
    (course / "demo.json").write_text("{}")
    manifest = course / "downloads/.download_tracking"
    manifest.write_text('{"L1":1}')
    stage = root / "demo"
    stage.mkdir()
    (stage / "clip.mp4").write_bytes(b"partial")
    link = "https://school.example/courses/take/demo"
    operation = "builtins.open" if fault == "read" else "thinkiplex.downloader.php_wrapper.atomic_write_json"
    with patch(operation, side_effect=OSError("disk error")), patch("subprocess.run") as run:
        if update:
            assert not downloader.check_for_updates("demo", link)
        else:
            assert not downloader.download_course(link)
    run.assert_not_called()
    assert (stage / "clip.mp4").read_bytes() == b"partial"
    assert manifest.read_text() == '{"L1":1}'


def test_update_uses_json_from_previous_download(tmp_path):
    downloader, _ = _setup_downloader(tmp_path)
    link = "https://school.example/courses/take/demo"

    def php(cmd, *, cwd, **kwargs):
        (cwd / "demo.json").write_text("{}")

    with patch("subprocess.run", side_effect=php) as run:
        assert downloader.download_course(link)
        assert downloader.check_for_updates("demo", link)
    assert run.call_count == 2
