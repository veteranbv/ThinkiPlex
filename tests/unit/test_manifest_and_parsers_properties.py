"""Property-based tests for tracking manifests, course data diffs, metadata parsers, and Config."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Dict

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from thinkiplex.downloader.php_wrapper import (
    PHPDownloader,
    load_tracking_manifest,
    merge_tracking_manifests,
)
from thinkiplex.organizer.audio import (
    extract_episode_number as audio_extract_episode_number,
)
from thinkiplex.organizer.audio import (
    extract_title as audio_extract_title,
)
from thinkiplex.organizer.metadata import MetadataExtractor
from thinkiplex.utils.config import Config
from thinkiplex.utils.exceptions import ConfigError

_KEY_STR = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_-", min_size=1, max_size=16)
_SCALAR = st.one_of(
    st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 -_:", min_size=0, max_size=24),
    st.integers(min_value=0, max_value=10000),
    st.booleans(),
)
_MANIFEST = st.dictionaries(keys=_KEY_STR, values=_SCALAR, min_size=0, max_size=10)

_LESSON_STRATEGY = st.fixed_dictionaries(
    {
        "id": st.integers(min_value=1, max_value=500),
        "updated_at": st.text(alphabet="0123456789-T:Z", min_size=1, max_size=20),
    },
    optional={
        "name": _KEY_STR,
        "title": _KEY_STR,
    },
)

_CHAPTER_STRATEGY = st.fixed_dictionaries(
    {
        "id": st.integers(min_value=1, max_value=100),
        "lessons": st.lists(_LESSON_STRATEGY, min_size=0, max_size=4, unique_by=lambda x: x["id"]),
    },
    optional={
        "name": _KEY_STR,
        "title": _KEY_STR,
    },
)

_COURSE_DATA_STRATEGY = st.fixed_dictionaries(
    {
        "chapters": st.lists(_CHAPTER_STRATEGY, min_size=0, max_size=4, unique_by=lambda x: x["id"]),
    }
)


@pytest.mark.property
@given(a=_MANIFEST, b=_MANIFEST, c=_MANIFEST)
@example(a={"l1": "v1"}, b={"l2": "v2"}, c={"l1": "v3"})
@example(a={}, b={"l1": "v1"}, c={})
def test_merge_tracking_manifests_monotonic_associative_and_idempotent(
    a: Dict[str, Any],
    b: Dict[str, Any],
    c: Dict[str, Any],
) -> None:
    """Tracking manifest merge is monotonic on keys, associative, idempotent, and corrupt-safe."""
    merged_ab = merge_tracking_manifests(a, b)
    assert merged_ab is not None
    assert set(a.keys()).issubset(merged_ab.keys())
    assert set(b.keys()).issubset(merged_ab.keys())
    for k, v in b.items():
        assert merged_ab[k] == v

    # Associativity
    left = merge_tracking_manifests(merge_tracking_manifests(a, b), c)
    right = merge_tracking_manifests(a, merge_tracking_manifests(b, c))
    assert left == right

    # Idempotency
    assert merge_tracking_manifests(a, a) == a

    # Corrupt/missing side never clobbers a valid manifest
    assert merge_tracking_manifests(a, None) == a
    assert merge_tracking_manifests(None, b) == b
    assert merge_tracking_manifests(None, None) is None


@pytest.mark.property
@given(
    raw=st.one_of(
        st.text(min_size=0, max_size=80),
        st.sampled_from(["[]", "123", "null", '"str"', "{bad json", '{"a": 1}']),
    )
)
@example(raw="")
@example(raw="[]")
@example(raw="{broken")
@example(raw='{"lesson_1": {"id": 1}}')
def test_load_tracking_manifest_crash_free_on_arbitrary_text(raw: str) -> None:
    """load_tracking_manifest never crashes and returns a dict only for JSON objects."""
    with tempfile.TemporaryDirectory() as tmp:
        manifest_path = Path(tmp) / ".download_tracking"
        manifest_path.write_text(raw, encoding="utf-8", errors="surrogatepass")
        result = load_tracking_manifest(manifest_path)
        assert result is None or isinstance(result, dict)
        if raw == '{"lesson_1": {"id": 1}}':
            assert result == {"lesson_1": {"id": 1}}
        if raw in ("[]", "123", "null", '"str"', "{bad json", ""):
            assert result is None


@pytest.mark.property
@given(course_data=_COURSE_DATA_STRATEGY)
@example(
    course_data={
        "chapters": [
            {
                "id": 1,
                "name": "Chapter Without Title Key",
                "lessons": [{"id": 10, "name": "Lesson Without Title", "updated_at": "2026-01-01"}],
            }
        ]
    }
)
def test_compare_course_data_reflexive_and_detects_additions(
    course_data: Dict[str, Any],
) -> None:
    """Course diff is reflexive and detects added chapters, lessons, and timestamp changes."""
    with tempfile.TemporaryDirectory() as tmp:
        downloader = PHPDownloader(Path(tmp))

        # Reflexivity: identical data never reports updates
        assert downloader._compare_course_data(course_data, course_data) is False

        # Adding a brand-new chapter ID always reports updates (even without a 'title' key)
        with_new_chapter = {
            "chapters": [*course_data["chapters"], {"id": 999999, "name": "Added Chapter", "lessons": []}]
        }
        assert downloader._compare_course_data(course_data, with_new_chapter) is True

        # If at least one chapter exists, adding a brand-new lesson ID always reports updates
        if course_data["chapters"]:
            first = course_data["chapters"][0]
            updated_first = {
                **first,
                "lessons": [
                    *first["lessons"],
                    {"id": 888888, "name": "Added Lesson", "updated_at": "2026-12-01"},
                ],
            }
            with_new_lesson = {"chapters": [updated_first, *course_data["chapters"][1:]]}
            assert downloader._compare_course_data(course_data, with_new_lesson) is True

            # Mutating updated_at on an existing lesson always reports updates
            if first["lessons"]:
                lesson0 = first["lessons"][0]
                bumped_lesson = {**lesson0, "updated_at": f"{lesson0['updated_at']}-updated"}
                bumped_first = {**first, "lessons": [bumped_lesson, *first["lessons"][1:]]}
                with_updated_lesson = {"chapters": [bumped_first, *course_data["chapters"][1:]]}
                assert downloader._compare_course_data(course_data, with_updated_lesson) is True


@pytest.mark.property
@given(
    dir_name=st.text(
        alphabet=st.characters(blacklist_categories=("Cs",), max_codepoint=0x04FF),
        min_size=0,
        max_size=60,
    ),
    corrupt_contents=st.one_of(
        st.none(),
        st.integers(),
        st.lists(st.one_of(st.none(), st.integers(), st.dictionaries(_KEY_STR, _SCALAR, max_size=3)), max_size=4),
    ),
)
@example(dir_name="01. live-workshop-2026-01-02", corrupt_contents=None)
@example(dir_name="", corrupt_contents=[None, 42, {"id": 1, "name": None}])
def test_metadata_and_audio_parsers_crash_free(dir_name: str, corrupt_contents: Any) -> None:
    """Episode number, title, and metadata extractors never crash on arbitrary inputs."""
    extractor = MetadataExtractor({"contents": corrupt_contents, "chapters": corrupt_contents})

    ep_num = extractor.extract_episode_number(dir_name)
    assert isinstance(ep_num, int) and ep_num >= 0

    title = extractor.get_episode_title(ep_num, dir_name)
    description = extractor.get_episode_description(ep_num, dir_name)
    assert isinstance(title, str)
    assert isinstance(description, str)

    audio_ep = audio_extract_episode_number(dir_name)
    assert isinstance(audio_ep, str) and len(audio_ep) >= 2 and audio_ep.isdigit()
    audio_title = audio_extract_title(dir_name)
    assert isinstance(audio_title, str)


@pytest.mark.property
@given(
    key_parts=st.lists(
        st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_", min_size=1, max_size=10),
        min_size=1,
        max_size=4,
    ),
    value=_SCALAR,
)
@example(key_parts=["custom", "nested", "flag"], value=True)
@example(key_parts=["extra_key"], value="hello")
def test_config_dot_notation_round_trip_and_invalid_path_guard(
    key_parts: list[str],
    value: Any,
) -> None:
    """Config.set and Config.get round-trip valid dot-paths and reject malformed paths."""
    with tempfile.TemporaryDirectory() as tmp:
        cfg_path = Path(tmp) / "thinkiplex.yaml"
        cfg = Config(str(cfg_path))
        dot_path = ".".join(["custom_root", *key_parts])

        cfg.set(dot_path, value)
        assert cfg.get(dot_path) == value

        with pytest.raises(ConfigError):
            cfg.set("", "x")
        with pytest.raises(ConfigError):
            cfg.set("global..video_quality", "720p")
        with pytest.raises(ConfigError):
            cfg.set("global.video_quality.nested", "720p")


def test_config_bare_filename_non_dict_and_0600_save(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: bare filename creation succeeds, save uses 0600, non-dict YAML raises ValidationError."""
    import stat

    from thinkiplex.utils.exceptions import ValidationError

    monkeypatch.chdir(tmp_path)
    cfg = Config("bare-config.yaml")
    bare_path = tmp_path / "bare-config.yaml"
    assert bare_path.exists()
    assert stat.S_IMODE(bare_path.stat().st_mode) == 0o600

    cfg.save()
    assert stat.S_IMODE(bare_path.stat().st_mode) == 0o600

    bad_yaml = tmp_path / "list.yaml"
    bad_yaml.write_text("- not\n- a\n- mapping\n", encoding="utf-8")
    with pytest.raises(ValidationError):
        Config(str(bad_yaml))
