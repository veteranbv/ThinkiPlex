"""Property-based tests for filename sanitization, URL parsing, and path containment."""

from __future__ import annotations

import tempfile
from pathlib import Path

import hypothesis
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from thinkiplex.utils.paths import (
    WINDOWS_RESERVED_NAMES,
    build_plex_episode_filename,
    extract_course_slug,
    is_valid_thinkific_course_url,
    resolve_within,
    sanitize_filename,
)

# Bounded Unicode strategy mixing full Unicode with dense path-edge characters
_ARBITRARY_TEXT = st.one_of(
    st.text(
        alphabet=st.characters(
            blacklist_categories=("Cs",),
            max_codepoint=0x1F64F,
        ),
        min_size=0,
        max_size=120,
    ),
    st.text(
        alphabet="a. -_/\\:<>|?*CON01\x00\n\u2028é🎉",
        min_size=0,
        max_size=60,
    ),
)

_SAFE_SEGMENT = st.text(
    alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-",
    min_size=1,
    max_size=24,
).filter(lambda s: not s.startswith((".", "-")) and s.lower() not in WINDOWS_RESERVED_NAMES)

_DNS_LABEL = st.from_regex(r"[a-z0-9](?:[a-z0-9-]{0,12}[a-z0-9])?", fullmatch=True)


@pytest.mark.property
@given(
    raw=_ARBITRARY_TEXT,
    max_bytes=st.integers(min_value=1, max_value=255),
)
@example(raw="", max_bytes=255)
@example(raw="../../etc/passwd", max_bytes=255)
@example(raw="CON.mp4", max_bytes=255)
@example(raw="CON" + "a" * 40 + ".mp4", max_bytes=7)
@example(raw="-leading-flag.mp4", max_bytes=255)
@example(raw="日本語テスト🎉" * 20 + ".mp4", max_bytes=32)
@example(raw="bad\x00name\nline\u2028sep.mkv", max_bytes=64)
def test_sanitize_filename_safety_and_utf8_cap(raw: str, max_bytes: int) -> None:
    """Sanitized filenames are always safe single components capped to max_bytes UTF-8 bytes."""
    result = sanitize_filename(raw, max_bytes=max_bytes)

    assert result != ""
    encoded = result.encode("utf-8")
    assert len(encoded) <= max_bytes
    assert encoded.decode("utf-8") == result

    assert "/" not in result
    assert "\\" not in result
    assert ".." not in result
    assert not result.startswith(".")
    assert not result.startswith("-")
    assert not any(ch in result for ch in '<>:"|?*\x00\r\n\u2028\u2029')
    assert not any(ord(ch) < 32 or ord(ch) == 127 for ch in result)
    assert result.split(".", 1)[0].lower() not in WINDOWS_RESERVED_NAMES


@pytest.mark.property
@given(
    raw=_ARBITRARY_TEXT,
    max_bytes=st.integers(min_value=1, max_value=255),
)
@example(raw="CON" + "x" * 20 + ".mp4", max_bytes=8)
@example(raw="...foo---.mp4", max_bytes=64)
@example(raw="a...b.mp4", max_bytes=64)
@example(raw="é" * 50 + ".mp4", max_bytes=10)
def test_sanitize_filename_idempotent(raw: str, max_bytes: int) -> None:
    """Sanitizing an already sanitized filename is strictly idempotent."""
    once = sanitize_filename(raw, max_bytes=max_bytes)
    twice = sanitize_filename(once, max_bytes=max_bytes)
    assert twice == once


@pytest.mark.property
@given(parts=st.lists(_SAFE_SEGMENT, min_size=1, max_size=4))
@example(parts=["course-1", "downloads", "lesson_01"])
def test_resolve_within_accepts_safe_relative_paths(parts: list[str]) -> None:
    """Safe relative segments always resolve inside the base directory."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        resolved = resolve_within(base, *parts)
        assert resolved.relative_to(base) == Path(*parts)


@pytest.mark.property
@given(
    prefix=st.lists(_SAFE_SEGMENT, min_size=0, max_size=2),
    bad_part=st.one_of(
        st.just(".."),
        st.just("."),
        st.just(""),
        st.just("../escape"),
        st.just("a/../../escape"),
        st.just("/etc/passwd"),
        st.just("C:\\windows\\system32"),
        st.just("a\\b"),
        st.just("bad\x00name"),
        st.just("bad\nname"),
    ),
)
@example(prefix=[], bad_part="..")
@example(prefix=["course"], bad_part="../other")
@example(prefix=[], bad_part="/etc/passwd")
@example(prefix=[], bad_part="a\\b")
def test_resolve_within_rejects_traversal_and_absolute_escapes(
    prefix: list[str],
    bad_part: str,
) -> None:
    """Any traversal, absolute path, backslash, drive prefix, or control char is rejected."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        with pytest.raises(ValueError):
            resolve_within(base, *prefix, bad_part)


@pytest.mark.property
@given(
    scheme=st.sampled_from(["http", "https"]),
    sub=_DNS_LABEL,
    slug=_SAFE_SEGMENT,
    trailing_slashes=st.sampled_from(["", "/", "//"]),
    query=st.sampled_from(["", "?ref=abc", "?a=1&b=2"]),
    fragment=st.sampled_from(["", "#top", "#lesson-1"]),
)
@example(
    scheme="https",
    sub="academy",
    slug="my-course",
    trailing_slashes="/",
    query="?ref=1",
    fragment="#section",
)
def test_extract_course_slug_valid_urls(
    scheme: str,
    sub: str,
    slug: str,
    trailing_slashes: str,
    query: str,
    fragment: str,
) -> None:
    """Valid Thinkific course URLs extract the exact slug without slash/query/fragment noise."""
    url = f"{scheme}://{sub}.thinkific.com/courses/take/{slug}{trailing_slashes}{query}{fragment}"
    assert extract_course_slug(url) == slug
    assert is_valid_thinkific_course_url(url) is True


@pytest.mark.property
@given(
    bad_url=st.one_of(
        st.builds(
            lambda slug: f"https://evil.com/school.thinkific.com/courses/take/{slug}",
            _SAFE_SEGMENT,
        ),
        st.builds(
            lambda slug: f"https://school.thinkific.com@evil.com/courses/take/{slug}",
            _SAFE_SEGMENT,
        ),
        st.builds(
            lambda slug: f"https://school.thinkific.com/courses/take/{slug}\nINJECTED=1",
            _SAFE_SEGMENT,
        ),
        st.builds(
            lambda slug: f"javascript://school.thinkific.com/courses/take/{slug}",
            _SAFE_SEGMENT,
        ),
        st.just("https://school.thinkific.com/courses/take/.."),
        st.just("https://school.thinkific.com/courses/take/%2e%2e"),
        st.just("https://school.thinkific.com/courses/take/"),
        st.just("https://evilthinkific.com/courses/take/course"),
    )
)
@example(bad_url="https://evil.com/x.thinkific.com/courses/take/course")
@example(bad_url="https://a.thinkific.com@evil.com/courses/take/course")
@example(bad_url="https://a.thinkific.com/courses/take/course\nINJECTED=1")
@example(bad_url="https://a.thinkific.com/courses/take/..")
def test_is_valid_thinkific_course_url_rejects_spoofed_hosts_and_injection(bad_url: str) -> None:
    """Host spoofing, userinfo, newline injection, bad schemes, and traversal are rejected."""
    assert is_valid_thinkific_course_url(bad_url) is False


def test_hypothesis_imported_without_skip() -> None:
    """Ensure Hypothesis is actively installed and loaded."""
    assert hypothesis.__version__


def test_resolve_within_rejects_symlink_escape(tmp_path: Path) -> None:
    """Symlinks inside base_dir resolving outside base_dir must be rejected."""
    base = tmp_path / "base"
    outside = tmp_path / "outside"
    base.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("nope", encoding="utf-8")
    escape_link = base / "link"
    escape_link.symlink_to(outside)

    with pytest.raises(ValueError, match="escapes base directory"):
        resolve_within(base, "link", "secret.txt")


@pytest.mark.property
@given(
    show_name=st.one_of(
        _ARBITRARY_TEXT,
        st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ ", min_size=180, max_size=300),
    ),
    title=_ARBITRARY_TEXT,
    season=st.integers(min_value=1, max_value=99).map(lambda n: f"{n:02d}"),
    ep1=st.integers(min_value=1, max_value=98),
    ext=st.sampled_from([".mp4", ".mkv", ".mp3"]),
    max_bytes=st.integers(min_value=32, max_value=255),
)
@example(
    show_name="A" * 250,
    title="Introduction to Course Concepts",
    season="01",
    ep1=1,
    ext=".mp4",
    max_bytes=255,
)
@example(
    show_name="日本語コース" * 50,
    title="レッスン" * 40,
    season="02",
    ep1=9,
    ext=".mp4",
    max_bytes=64,
)
def test_build_plex_episode_filename_preserves_episode_identity_under_truncation(
    show_name: str,
    title: str,
    season: str,
    ep1: int,
    ext: str,
    max_bytes: int,
) -> None:
    """Long show names or titles never truncate away season/episode tags or collide episodes."""
    e1 = f"{ep1:02d}"
    e2 = f"{ep1 + 1:02d}"
    name1 = build_plex_episode_filename(show_name, season, e1, title, ext, max_bytes=max_bytes)
    name2 = build_plex_episode_filename(show_name, season, e2, title, ext, max_bytes=max_bytes)

    assert len(name1.encode("utf-8")) <= max_bytes
    assert len(name2.encode("utf-8")) <= max_bytes
    assert f"s{season}e{e1}" in name1
    assert f"s{season}e{e2}" in name2
    assert name1 != name2
    assert name1.endswith(ext)
    assert name2.endswith(ext)
    assert "/" not in name1 and "\\" not in name1 and ".." not in name1
