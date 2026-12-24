"""
Fixtures and Hypothesis profile configuration for tests.
"""

import os
import shutil
import tempfile
from pathlib import Path

import hypothesis
import pytest

from tests.yaml_files import write_yaml

hypothesis.settings.register_profile(
    "ci",
    derandomize=True,
    database=None,
    deadline=None,
    print_blob=True,
    max_examples=100,
)
hypothesis.settings.register_profile(
    "explore",
    derandomize=False,
    database=None,
    deadline=None,
    print_blob=True,
    max_examples=500,
)
hypothesis.settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "ci"))


@pytest.fixture
def temp_config_file():
    """Create a temporary configuration file."""
    fd, name = tempfile.mkstemp(suffix=".yaml")
    os.close(fd)
    write_yaml(
        name,
        {
            "global": {
                "base_dir": "/tmp/thinkiplex",
                "video_quality": "720p",
                "extract_audio": True,
                "audio_quality": 0,
                "audio_format": "mp3",
                "ffmpeg_presentation_merge": True,
            },
            "courses": {
                "test-course": {
                    "course_link": "https://example.thinkific.com/courses/take/test-course",
                    "show_name": "Test Course",
                    "season": "01",
                    "video_quality": "720p",
                    "extract_audio": True,
                    "audio_quality": 0,
                    "audio_format": "mp3",
                    "client_date": "test-date",
                    "cookie_data": "test-cookie",
                    "video_download_quality": "720p",
                }
            },
        },
    )

    yield name
    os.unlink(name)


@pytest.fixture
def temp_dir():
    """Create a temporary directory."""
    with tempfile.TemporaryDirectory() as d:
        yield Path(d)


@pytest.fixture(scope="session")
def php() -> str:
    found = shutil.which("php")
    if found is None:
        if os.environ.get("CI"):
            pytest.fail("CI must have php, or these checks never run")
        pytest.skip("needs php with curl and mbstring")
    return found


@pytest.fixture(scope="session")
def ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found is None:
        if os.environ.get("CI"):
            pytest.fail("CI must have ffmpeg, or these checks never run")
        pytest.skip("needs ffmpeg")
    return found
