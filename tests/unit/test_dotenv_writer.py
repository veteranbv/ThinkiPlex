"""Tests for safe PHP downloader .env writing."""

from __future__ import annotations

import stat

import pytest

from thinkiplex.utils.dotenv_writer import format_dotenv_value, write_php_env_file


def test_format_dotenv_value_escapes_quotes_and_expansions():
    raw = 'session="abc"; $HOME `id` \\path'
    formatted = format_dotenv_value(raw)
    assert formatted == r'"session=\"abc\"; \$HOME \`id\` \\path"'


@pytest.mark.parametrize("bad", ["a\nINJECTED=1", "a\rINJECTED=1", "a\x00b"])
def test_format_dotenv_value_rejects_control_injection(bad: str):
    with pytest.raises(ValueError, match="newline or NUL"):
        format_dotenv_value(bad)


def test_write_php_env_file_sets_0600_and_quotes_values(tmp_path):
    target = tmp_path / ".env"
    write_php_env_file(
        target,
        course_link="https://example.com/course",
        client_date="2026-01-01",
        cookie_data='sid="123"; $SECRET',
        video_quality="1080p",
    )
    mode = stat.S_IMODE(target.stat().st_mode)
    assert mode == 0o600
    text = target.read_text(encoding="utf-8")
    assert r'COOKIE_DATA="sid=\"123\"; \$SECRET"' in text
    assert "\nINJECTED=" not in text
