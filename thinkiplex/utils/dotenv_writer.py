"""Safe .env writer for the PHP downloader configuration."""

from __future__ import annotations

import os
from pathlib import Path


def format_dotenv_value(value: str) -> str:
    """Validate and escape a value for a double-quoted .env assignment.

    Rejects CR, LF, and NUL characters so untrusted values (such as browser
    cookies) cannot inject extra environment variables into the file.
    """
    text = str(value)
    if any(ch in text for ch in ("\r", "\n", "\x00")):
        raise ValueError("dotenv values must not contain newline or NUL characters")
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
    prefix = f"# {header_comment}\n" if header_comment else ""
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
    """Write a PHP downloader .env file safely with 0600 permissions."""
    content = render_php_env(
        course_link=course_link,
        course_data_file=course_data_file,
        client_date=client_date,
        cookie_data=cookie_data,
        video_quality=video_quality,
        header_comment=header_comment,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        raise
    os.chmod(path, 0o600)
