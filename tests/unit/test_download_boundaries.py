"""Only use the site selected in the local course configuration."""

import json
import subprocess
from unittest.mock import Mock, patch

import pytest

from tests.php_platform import PHP_DIR
from thinkiplex.cli import scripts
from thinkiplex.downloader.php_wrapper import PHPDownloader

LINK = "https://school.example/courses/take/demo"


@pytest.mark.parametrize("cli", [True, False])
@pytest.mark.parametrize("matches", [0, 1, 2])
def test_selective_compose(tmp_path, monkeypatch, cli, matches):
    monkeypatch.chdir(tmp_path)
    config = Mock(config={})
    config.get_courses.return_value = {
        str(i): {"course_link": link}
        for i, link in enumerate([LINK, LINK.replace("school", "other")][:matches])
    }
    downloader = PHPDownloader(tmp_path, config)
    folder = downloader.php_script.parent
    folder.mkdir(parents=True)
    (folder / "compose.selective.yaml").touch()
    path = tmp_path / "selection.json"
    path.write_text(
        json.dumps({"course": {"slug": "demo", "course_link": "https://unused.example"}})
    )
    with patch.object(scripts, "Config", return_value=config), patch("subprocess.run") as run:
        if cli:
            run.side_effect = subprocess.CalledProcessError(1, ["docker"])
            assert not scripts.run_php_downloader_docker_selective(path.name, course_name="custom")
        else:
            run.return_value = subprocess.CompletedProcess([], 1)
            assert not downloader.download_selective(path)
    if matches != 1:
        run.assert_not_called()
        return
    run.assert_called_once()
    assert run.call_args.args[0][-3:] == ["up", "--exit-code-from", "thinkidownloader"]
    env = run.call_args.kwargs["env"]
    assert env["COURSE_LINK"] == LINK and env["JSON_FILE"] == str(path)
    if cli:
        assert run.call_args.kwargs["check"]


def test_full_compose_returns_service_status(tmp_path):
    downloader = PHPDownloader(tmp_path)
    with patch("subprocess.run", return_value=subprocess.CompletedProcess([], 7, "failed")) as run:
        assert downloader.run_php_script(LINK, "", client_date="fixture") == (7, "failed")
    assert run.call_args.args[0][-2:] == ["--exit-code-from", "thinkidownloader"]
    assert run.call_args.kwargs["env"]["CLIENT_DATE"] == "fixture"


def test_php_filename_removes_backslash(php):
    result = subprocess.run(
        [
            php,
            "-r",
            "require $argv[1]; echo filter_filename($argv[2]);",
            str(PHP_DIR / "include/file.functions.php"),
            r"one\two.pdf",
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert result.stdout == "one-two.pdf"


def test_cli_passes_local_settings(tmp_path, monkeypatch):
    from thinkiplex.cli import main

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "sys.argv", ["thinkiplex", "--course", "demo", "--run-downloader", "--skip-organize"]
    )
    with (
        patch("thinkiplex.cli.main.Config") as config,
        patch.object(PHPDownloader, "download_course") as run,
    ):
        config.return_value.get_course_config.return_value = {
            "course_link": LINK,
            "client_date": "fixture-date",
            "cookie_data": "fixture-cookie",
            "video_download_quality": "540p",
        }
        assert main() == 0
    run.assert_called_once_with(
        LINK, client_date="fixture-date", cookie_data="fixture-cookie", video_quality="540p"
    )
