"""Files and messages that can hold the session cookie."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from thinkiplex.utils.config import Config
from thinkiplex.utils.exceptions import ValidationError

ROOT = Path(__file__).resolve().parents[2]


def _ignored(path: str) -> bool:
    # --no-index judges the rules alone, whatever is tracked.
    done = subprocess.run(["git", "check-ignore", "-q", "--no-index", path], cwd=ROOT)
    assert done.returncode in (0, 1)
    return done.returncode == 0


def test_every_env_file_the_code_writes_is_ignored():
    written = set()
    for source in (ROOT / "thinkiplex").rglob("*.py"):
        written |= set(re.findall(r'Path\("([^"]+\.env)"\)', source.read_text(encoding="utf-8")))
    assert "config/php_downloader.env" in written
    assert [path for path in sorted(written) if not _ignored(path)] == []


def test_examples_stay_visible():
    assert not _ignored(".env.example")
    assert not _ignored("config/thinkiplex.yaml.sample")


def test_config_error_does_not_print_the_cookie(tmp_path, caplog):
    path = tmp_path / "thinkiplex.yaml"
    path.write_text(
        "global: {base_dir: /tmp}\n"
        "courses:\n"
        "  demo:\n"
        "    course_link: https://school.example/courses/take/demo\n"
        "    show_name: Demo\n"
        "    cookie_data: [_session=test-cookie]\n"
    )
    with pytest.raises(ValidationError) as caught:
        Config(str(path))
    assert "cookie_data" in str(caught.value)
    assert "test-cookie" not in str(caught.value) + caplog.text
