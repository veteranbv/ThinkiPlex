"""Safe .env writer for the PHP downloader configuration."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

_FORBIDDEN_DOTENV_CHARS = (
    "\r",
    "\n",
    "\x00",
    "\x0b",
    "\x0c",
    "\x1c",
    "\x1d",
    "\x1e",
    "\u0085",
    "\u2028",
    "\u2029",
)


def _validate_single_line(text: str, *, field_name: str) -> None:
    if any(ch in text for ch in _FORBIDDEN_DOTENV_CHARS):
        raise ValueError(f"{field_name} must not contain newline or NUL characters")


def format_dotenv_value(value: str) -> str:
    """Validate and escape a value for a double-quoted .env assignment.

    Rejects CR, LF, Unicode line separators, and NUL characters so untrusted
    values (such as browser cookies) cannot inject extra environment variables
    into the file.
    """
    text = str(value)
    _validate_single_line(text, field_name="dotenv values")
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
    return f'"{escaped}"'


def render_php_env(
    *,
    course_link: str = "",
    course_data_file: str = "",
    client_date: str = "",
    cookie_data: str = "",
    video_quality: str = "720p",
    header_comment: str = "",
) -> str:
    """Render a safely quoted .env file for the PHP downloader."""
    prefix = ""
    if header_comment:
        comment_text = str(header_comment)
        _validate_single_line(comment_text, field_name="dotenv header_comment")
        prefix = f"# {comment_text}\n"
    return (
        f"{prefix}"
        "# For downloading all content, use the course link.\n"
        f"COURSE_LINK={format_dotenv_value(course_link)}\n\n"
        "# For selective content downloads, use the JSON file created from Thinki Parser.\n"
        f"COURSE_DATA_FILE={format_dotenv_value(course_data_file)}\n\n"
        f"CLIENT_DATE={format_dotenv_value(client_date)}\n"
        f"COOKIE_DATA={format_dotenv_value(cookie_data)}\n\n"
        '# Quality Available: "Original File", "1080p", "720p", "540p", "360p", "224p"\n'
        f"VIDEO_DOWNLOAD_QUALITY={format_dotenv_value(video_quality)}\n"
    )


def write_php_env_file(
    path: Path,
    *,
    course_link: str = "",
    course_data_file: str = "",
    client_date: str = "",
    cookie_data: str = "",
    video_quality: str = "720p",
    header_comment: str = "",
) -> None:
    """Atomically write a PHP downloader .env file with strict 0600 permissions.

    Writes to an exclusive 0600 sibling temporary file, fsyncs it, and swaps it
    into place with os.replace so secrets are never written to a pre-existing
    world-readable file and a crash cannot leave a truncated partial .env file.
    """
    content = render_php_env(
        course_link=course_link,
        course_data_file=course_data_file,
        client_date=client_date,
        cookie_data=cookie_data,
        video_quality=video_quality,
        header_comment=header_comment,
    )
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.parent / f".env.tmp-{os.getpid()}-{secrets.token_hex(8)}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW

    fd = os.open(tmp_path, flags, 0o600)
    try:
        try:
            os.fchmod(fd, 0o600)
            handle = os.fdopen(fd, "w", encoding="utf-8")
        except Exception:
            os.close(fd)
            raise

        with handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(tmp_path, target)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
