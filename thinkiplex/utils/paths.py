"""Safe filename sanitization, URL slug extraction, and path containment."""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Optional, Union
from urllib.parse import unquote, urlsplit

WINDOWS_RESERVED_NAMES = frozenset(
    {
        "con",
        "prn",
        "aux",
        "nul",
        *(f"com{i}" for i in range(1, 10)),
        *(f"lpt{i}" for i in range(1, 10)),
    }
)

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]")
_RESERVED_CHARS_RE = re.compile(r'[<>:"/\\|?*]')
_WHITESPACE_RE = re.compile(r"\s+")
_MULTI_DOT_RE = re.compile(r"\.{2,}")
_HOSTNAME_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")


def _truncate_utf8(text: str, max_bytes: int) -> str:
    """Truncate text to at most max_bytes UTF-8 bytes without splitting code points."""
    if max_bytes <= 0:
        return ""
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _clean_fallback(fallback: str, max_bytes: int) -> str:
    cleaned = _CONTROL_CHARS_RE.sub("", fallback)
    cleaned = _RESERVED_CHARS_RE.sub("", cleaned)
    cleaned = _MULTI_DOT_RE.sub(".", cleaned).strip(". -")
    if not cleaned or cleaned.split(".", 1)[0].lower() in WINDOWS_RESERVED_NAMES:
        cleaned = "untitled"
    truncated = _truncate_utf8(cleaned, max_bytes).strip(". -")
    if not truncated or truncated.split(".", 1)[0].lower() in WINDOWS_RESERVED_NAMES:
        return "_"
    return truncated


def _split_safe_extension(name: str, max_bytes: int) -> tuple[str, str]:
    """Split a plausible file extension only when it fits under max_bytes."""
    dot_idx = name.rfind(".")
    if dot_idx <= 0 or dot_idx == len(name) - 1:
        return name, ""
    ext = name[dot_idx:]
    if len(ext) > 16 or " " in ext or len(ext.encode("utf-8")) >= max_bytes:
        return name, ""
    return name[:dot_idx], ext


def sanitize_filename(
    name: str,
    *,
    max_bytes: int = 255,
    fallback: str = "untitled",
) -> str:
    """Return a safe, single-component filename capped to max_bytes UTF-8 bytes.

    Guarantees:
    - Non-empty, single path component (no '/', '\\', '..', leading '.', or leading '-').
    - Free of NUL, ASCII/C1 control characters, line separators, and '<>:"|?*'.
    - Avoids Windows reserved device names (CON, PRN, AUX, NUL, COM1-9, LPT1-9).
    - Valid UTF-8 encoded length is at most max_bytes bytes.
    - Idempotent for any fixed (max_bytes, fallback).
    """
    if max_bytes < 1:
        raise ValueError("max_bytes must be at least 1")

    safe_fallback = _clean_fallback(fallback, max_bytes)
    text = _CONTROL_CHARS_RE.sub(" ", str(name))
    text = _RESERVED_CHARS_RE.sub("-", text)
    text = _WHITESPACE_RE.sub(" ", text)
    text = _MULTI_DOT_RE.sub(".", text)
    text = text.strip(". -")

    if not text:
        return safe_fallback

    stem, ext = _split_safe_extension(text, max_bytes)
    stem = stem.strip(". -")
    if not stem:
        return safe_fallback

    ext_bytes = len(ext.encode("utf-8"))
    stem_budget = max_bytes - ext_bytes
    stem = _truncate_utf8(stem, stem_budget).strip(". -")
    if not stem:
        return safe_fallback

    if stem.split(".", 1)[0].lower() in WINDOWS_RESERVED_NAMES:
        prefixed = f"_{stem}"
        stem = _truncate_utf8(prefixed, stem_budget).strip(". -")
        if not stem or stem.split(".", 1)[0].lower() in WINDOWS_RESERVED_NAMES:
            return safe_fallback

    candidate = f"{stem}{ext}"
    if len(candidate.encode("utf-8")) > max_bytes:
        candidate = _truncate_utf8(candidate, max_bytes).strip(". -")
        if not candidate or candidate.split(".", 1)[0].lower() in WINDOWS_RESERVED_NAMES:
            return safe_fallback
    return candidate


def sanitize_path_component(
    segment: str,
    *,
    max_bytes: int = 255,
    fallback: str = "item",
) -> str:
    """Return a safe single directory or file path component."""
    return sanitize_filename(segment, max_bytes=max_bytes, fallback=fallback)


def course_folder_name(course_name: str) -> str:
    """The folder of a course in data/courses. Its name can have characters that a folder cannot."""
    return sanitize_path_component(course_name, fallback="course")


def build_plex_episode_filename(
    show_name: str,
    season: str,
    episode: str,
    title: str,
    extension: str,
    *,
    max_bytes: int = 255,
) -> str:
    """Build a sanitized Plex episode filename that preserves season/episode identity.

    Reserves byte budget for ``s<season>e<episode>`` and the file extension
    before allocating remaining bytes to the show name and episode title so
    long show names can never truncate away episode identifiers and cause
    different episodes to collide on the same filename.
    """
    if max_bytes < 16:
        raise ValueError("max_bytes must be at least 16 for Plex episode filenames")

    safe_season = sanitize_path_component(str(season), max_bytes=16, fallback="01")
    safe_episode = sanitize_path_component(str(episode), max_bytes=16, fallback="01")
    marker = f"s{safe_season}e{safe_episode}"

    raw_ext = str(extension).strip()
    if raw_ext:
        ext_body = sanitize_path_component(raw_ext.lstrip("."), max_bytes=15, fallback="bin")
        safe_ext = f".{ext_body}"
    else:
        safe_ext = ""

    marker_ext = f"{marker}{safe_ext}"
    marker_ext_bytes = len(marker_ext.encode("utf-8"))
    if marker_ext_bytes > max_bytes:
        return sanitize_filename(marker_ext, max_bytes=max_bytes)

    remaining = max_bytes - marker_ext_bytes

    safe_show = sanitize_path_component(str(show_name), max_bytes=max_bytes, fallback="Show")
    safe_title = sanitize_path_component(str(title), max_bytes=max_bytes, fallback="")

    # Budget layout: "<show> - sXXeYY - <title><ext>" when both fit,
    # falling back to "<show> - sXXeYY<ext>" or "sXXeYY<ext>" under tiny caps.
    if remaining >= 7:
        # Reserve space for both " - " separators (6 bytes) when title is non-empty
        if safe_title and remaining >= 8:
            text_budget = remaining - 6
            show_bytes = len(safe_show.encode("utf-8"))
            title_bytes = len(safe_title.encode("utf-8"))
            if show_bytes + title_bytes <= text_budget:
                show_budget = show_bytes
                title_budget = title_bytes
            else:
                # Guarantee both show and title receive a bounded share without starving marker
                half = text_budget // 2
                if show_bytes <= half:
                    show_budget = show_bytes
                    title_budget = text_budget - show_budget
                elif title_bytes <= half:
                    title_budget = title_bytes
                    show_budget = text_budget - title_budget
                else:
                    show_budget = half
                    title_budget = text_budget - half

            trimmed_show = sanitize_path_component(safe_show, max_bytes=max(show_budget, 1), fallback="S")
            trimmed_title = sanitize_path_component(safe_title, max_bytes=max(title_budget, 1), fallback="E")
            candidate = f"{trimmed_show} - {marker} - {trimmed_title}{safe_ext}"
            if len(candidate.encode("utf-8")) <= max_bytes:
                return sanitize_filename(candidate, max_bytes=max_bytes)

        show_budget = remaining - 3
        trimmed_show = sanitize_path_component(safe_show, max_bytes=max(show_budget, 1), fallback="S")
        candidate = f"{trimmed_show} - {marker}{safe_ext}"
        if len(candidate.encode("utf-8")) <= max_bytes:
            return sanitize_filename(candidate, max_bytes=max_bytes)

    return sanitize_filename(marker_ext, max_bytes=max_bytes)


def apply_media_permissions(
    staged_path: Path,
    target_path: Path,
    source_path: Optional[Path] = None,
    *,
    default_mode: int = 0o644,
) -> None:
    """Restore readable media permissions on a mkstemp staged file before os.replace.

    Preserves the existing target file's permissions when refreshing in place;
    otherwise inherits non-executable permission bits from source_path (or
    default_mode when unavailable) so media servers running under another user
    can read newly published files.
    """
    mode = default_mode
    if target_path.exists():
        mode = stat.S_IMODE(target_path.stat().st_mode)
    elif source_path is not None and source_path.exists():
        inherited = stat.S_IMODE(source_path.stat().st_mode) & 0o666
        if inherited:
            mode = inherited
    os.chmod(staged_path, mode)


def _has_control_or_whitespace(value: str) -> bool:
    if _CONTROL_CHARS_RE.search(value):
        return True
    return any(ch.isspace() for ch in value)


def _is_valid_thinkific_host(hostname: str) -> bool:
    host = hostname.lower()
    if host == "thinkific.com":
        return True
    if not host.endswith(".thinkific.com"):
        return False
    prefix = host[: -len(".thinkific.com")]
    if not prefix:
        return False
    labels = prefix.split(".")
    return all(bool(_HOSTNAME_LABEL_RE.fullmatch(label)) for label in labels)


def is_valid_thinkific_course_url(url: str) -> bool:
    """Validate that url is a safe Thinkific /courses/take/<slug> HTTP(S) URL."""
    if not isinstance(url, str) or not url or _has_control_or_whitespace(url):
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if not parsed.hostname or not _is_valid_thinkific_host(parsed.hostname):
        return False
    try:
        slug = extract_course_slug(url)
    except ValueError:
        return False
    raw_segments = [seg for seg in parsed.path.split("/") if seg]
    return len(raw_segments) >= 3 and raw_segments[0] == "courses" and raw_segments[1] == "take" and bool(slug)


def extract_course_slug(course_link: str) -> str:
    """Extract and validate a safe course folder slug from an HTTP(S) course URL.

    Raises:
        ValueError: If the URL is malformed, contains control characters,
            embedded credentials, path traversal segments, or an unsafe slug.
    """
    if not isinstance(course_link, str):
        raise ValueError("Course link must be a string")
    raw = course_link.strip()
    if not raw or _has_control_or_whitespace(raw):
        raise ValueError("Course link must be a non-empty URL without whitespace or control characters")

    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("Course link must use http or https")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("Course link must not contain embedded credentials")
    if not parsed.hostname:
        raise ValueError("Course link must include a hostname")

    raw_segments = [seg for seg in parsed.path.split("/") if seg]
    if not raw_segments:
        raise ValueError("Course link must include a course path")

    decoded_segments = []
    for seg in raw_segments:
        decoded = unquote(seg)
        if (
            not decoded
            or decoded in (".", "..")
            or "/" in decoded
            or "\\" in decoded
            or _CONTROL_CHARS_RE.search(decoded)
        ):
            raise ValueError(f"Unsafe path segment in course link: {seg!r}")
        decoded_segments.append(decoded)

    if (
        len(decoded_segments) >= 3
        and decoded_segments[0] == "courses"
        and decoded_segments[1] == "take"
    ):
        slug = decoded_segments[2]
    else:
        slug = decoded_segments[-1]

    if (
        not slug
        or slug in (".", "..")
        or slug.startswith((".", "-"))
        or _RESERVED_CHARS_RE.search(slug)
        or _CONTROL_CHARS_RE.search(slug)
        or ".." in slug
        or slug.split(".", 1)[0].lower() in WINDOWS_RESERVED_NAMES
        or len(slug.encode("utf-8")) > 255
    ):
        raise ValueError(f"Unsafe course slug extracted from URL: {slug!r}")

    return slug


def resolve_within(base_dir: Union[str, os.PathLike[str]], *parts: Union[str, os.PathLike[str]]) -> Path:
    """Join relative path parts under base_dir and verify strict containment.

    Rejects empty components, absolute paths, Windows drive prefixes, backslashes,
    control characters, '..' traversal, and symlinks resolving outside base_dir.

    Raises:
        ValueError: If any component is unsafe or resolves outside base_dir.
    """
    base = Path(os.fspath(base_dir)).resolve()
    current = base
    for raw_part in parts:
        part_str = os.fspath(raw_part)
        if not isinstance(part_str, str) or not part_str:
            raise ValueError("Path component must be a non-empty string")
        if _CONTROL_CHARS_RE.search(part_str):
            raise ValueError("Path component contains control characters")
        if "\\" in part_str or _WINDOWS_DRIVE_RE.match(part_str):
            raise ValueError(f"Unsafe path component: {part_str!r}")
        if part_str.startswith("/") or Path(part_str).is_absolute():
            raise ValueError(f"Absolute path component is not allowed: {part_str!r}")

        segments = part_str.split("/")
        for seg in segments:
            if not seg or seg in (".", ".."):
                raise ValueError(f"Traversal or empty segment not allowed: {part_str!r}")
            current = current / seg

    resolved = current.resolve()
    try:
        resolved.relative_to(base)
    except ValueError as exc:
        raise ValueError(f"Path escapes base directory {base}: {resolved}") from exc
    return resolved
