"""
Scripts Module
------------
This module provides functions that replace the shell scripts in the root directory.
"""

import contextlib
import json
import logging
import os
import subprocess
from pathlib import Path
from typing import List, Optional, Tuple

from thinkiplex.utils.config import Config
from thinkiplex.utils.paths import extract_course_slug, resolve_within, sanitize_path_component

logger = logging.getLogger(__name__)


def _merge_presentations() -> str:
    """Whether to make the slides of a presentation into a video, as config.php reads it."""
    try:
        return "true" if Config().get("global.ffmpeg_presentation_merge", True) else "false"
    except Exception as e:  # A mistake elsewhere in the file must not stop the download.
        logger.warning(f"Failed to load the configuration: {e}")
        return "true"


def _find_course(slug: str) -> Tuple[str, str]:
    """
    Find the configured course that a course file belongs to.

    The name in the config can differ from the link, and two sites can have a
    course with the same slug. The cookie must not go to the wrong one.

    Returns:
        Name and link of the course
    """
    found = []
    for name, course in Config().get_courses().items():
        with contextlib.suppress(ValueError):  # Another course may have a bad link.
            if extract_course_slug(course["course_link"]) == slug:
                found.append((name, course["course_link"]))
    if len(found) != 1:
        raise ValueError(f"{len(found)} courses in the config have a link to {slug}, not 1")
    return found[0]


def run_php_downloader(
    course_link: Optional[str] = None,
    json_file: Optional[str] = None,
    client_date: str = "",
    cookie_data: str = "",
    video_quality: str = "720p",
) -> bool:
    """
    Run the PHP downloader directly.

    Args:
        course_link: URL of the course to download
        json_file: Path to a JSON file for selective downloading
        client_date: Client date for authentication
        cookie_data: Cookie data for authentication
        video_quality: Video quality to download

    Returns:
        True if successful, False otherwise
    """
    logger.info("Running PHP downloader...")

    base_dir = Path.cwd()
    script = base_dir / "thinkiplex" / "downloader" / "php" / "thinkidownloader3.php"

    try:
        if json_file:
            with open(json_file, encoding="utf-8") as f:
                course_name, course_link = _find_course(json.load(f)["course"]["slug"])
            arguments = ["--json", str(Path(json_file).absolute())]
        elif course_link:
            course_name = extract_course_slug(course_link)
            arguments = [course_link]
        else:
            logger.error("No course link or JSON file specified")
            return False
        course_name = sanitize_path_component(course_name, fallback="course")
        target_dir = resolve_within(base_dir / "data" / "courses", course_name, "downloads")
        os.makedirs(target_dir, exist_ok=True)

        env = {
            **os.environ,
            "COURSE_LINK": course_link,
            "CLIENT_DATE": client_date,
            "COOKIE_DATA": cookie_data,
            "VIDEO_DOWNLOAD_QUALITY": video_quality,
            "FFMPEG_PRESENTATION_MERGE": _merge_presentations(),
            "TARGET_DIR": str(target_dir),
        }
        subprocess.run(["php", str(script), *arguments], check=True, cwd=target_dir, env=env)
        logger.info("PHP downloader completed successfully")
        return True
    except Exception as e:
        logger.error(f"Error running PHP downloader: {e!r}")
        return False


def run_php_downloader_docker(
    client_date: str = "",
    cookie_data: str = "",
    video_quality: str = "720p",
    course_link: str = "",
    course_name: str = "",
) -> bool:
    """
    Run the PHP downloader with Docker.

    Args:
        client_date: Client date for authentication
        cookie_data: Cookie data for authentication
        video_quality: Video quality to download
        course_link: URL of the course to download
        course_name: Name of the course folder

    Returns:
        True if successful, False otherwise
    """
    logger.info("Running PHP downloader with Docker...")

    # Get the base directory
    base_dir = Path.cwd()

    # Set up paths
    php_dir = base_dir / "thinkiplex" / "downloader" / "php"

    # Check if the PHP directory exists
    if not php_dir.exists():
        logger.error(f"PHP directory not found: {php_dir}")
        return False

    # Check if Docker files exist
    compose_file = php_dir / "compose.yaml"
    if not compose_file.exists():
        logger.error(f"Docker compose file not found: {compose_file}")
        return False

    # Extract course name from URL if not provided
    if not course_name and course_link:
        try:
            course_name = extract_course_slug(course_link)
            logger.info(f"Extracted course name from URL: {course_name}")
        except ValueError as e:
            logger.warning(
                f"Could not extract course name from URL: {e}. Using 'course' as default."
            )
            course_name = "course"

    if not course_name:
        logger.error("No course name provided or could be extracted from the URL.")
        return False

    safe_course_name = sanitize_path_component(course_name, fallback="course")

    # Create the course data directory safely within data/courses
    course_data_dir = resolve_within(base_dir / "data" / "courses", safe_course_name, "downloads")
    os.makedirs(course_data_dir, exist_ok=True)
    logger.info(f"Ensuring course data directory exists: {course_data_dir}")

    merge_presentations = _merge_presentations()

    # Change to the PHP directory
    os.chdir(php_dir)

    try:
        # Set environment variables for Docker
        env = os.environ.copy()
        env["COURSE_LINK"] = course_link
        env["CLIENT_DATE"] = client_date
        env["COOKIE_DATA"] = cookie_data
        env["VIDEO_DOWNLOAD_QUALITY"] = video_quality
        env["FFMPEG_PRESENTATION_MERGE"] = merge_presentations
        env["COURSE_NAME"] = safe_course_name
        env["TARGET_DIR"] = str(course_data_dir)

        # Run docker compose with environment variables
        cmd = ["docker", "compose", "-f", "compose.yaml", "up", "--exit-code-from", "thinkidownloader"]

        logger.info(f"Running Docker command from directory: {os.getcwd()}")
        logger.info(f"Command: {' '.join(cmd)}")
        logger.info(f"Course link: {course_link}")
        logger.info(f"Course name: {course_name}")
        logger.info(f"Data directory: {course_data_dir}")
        logger.info(f"Target directory: {course_data_dir}")

        subprocess.run(cmd, check=True, env=env)

        logger.info("Docker download completed successfully")
        return True
    except subprocess.CalledProcessError as e:
        logger.error(f"Error running Docker: {e}")
        return False
    except Exception as e:
        logger.error(f"Unexpected error running Docker: {e}")
        return False
    finally:
        # Change back to the base directory
        os.chdir(base_dir)


def run_php_downloader_docker_selective(
    json_file: str,
    client_date: str = "",
    cookie_data: str = "",
    video_quality: str = "720p",
    course_name: str = "",
) -> bool:
    """
    Run the PHP downloader with Docker for selective downloads.

    Args:
        json_file: Path to the JSON file with course data
        client_date: Client date for authentication
        cookie_data: Cookie data for authentication
        video_quality: Video quality to download
        course_name: Name of the course folder

    Returns:
        True if successful, False otherwise
    """
    logger.info("Running PHP downloader with Docker for selective downloads...")

    # Get the base directory
    base_dir = Path.cwd()

    # Set up paths
    php_dir = base_dir / "thinkiplex" / "downloader" / "php"

    # Check if the PHP directory exists
    if not php_dir.exists():
        logger.error(f"PHP directory not found: {php_dir}")
        return False

    # Check if Docker files exist
    compose_file = php_dir / "compose.selective.yaml"
    if not compose_file.exists():
        logger.error(f"Docker compose file not found: {compose_file}")
        return False

    # Check if the JSON file exists
    json_path = Path(json_file)
    if not json_path.exists():
        logger.error(f"JSON file not found: {json_path}")
        return False

    # Extract course name from JSON if not provided
    if not course_name:
        try:
            with open(json_path, "r") as f:
                data = json.load(f)
                course_name = data["course"]["slug"]
                logger.info(f"Extracted course name from JSON: {course_name}")
        except Exception as e:
            logger.warning(
                f"Could not extract course name from JSON: {e}. Using 'course' as default."
            )
            course_name = "course"

    # Create the course data directory safely within data/courses
    safe_course_name = sanitize_path_component(course_name, fallback="course")
    course_data_dir = resolve_within(base_dir / "data" / "courses", safe_course_name, "downloads")
    os.makedirs(course_data_dir, exist_ok=True)
    logger.info(f"Ensuring course data directory exists: {course_data_dir}")

    merge_presentations = _merge_presentations()

    # Change to the PHP directory
    os.chdir(php_dir)

    try:
        # Set environment variables for Docker
        env = os.environ.copy()
        env["CLIENT_DATE"] = client_date
        env["COOKIE_DATA"] = cookie_data
        env["VIDEO_DOWNLOAD_QUALITY"] = video_quality
        env["FFMPEG_PRESENTATION_MERGE"] = merge_presentations
        env["COURSE_NAME"] = safe_course_name
        env["TARGET_DIR"] = str(course_data_dir)
        env["JSON_FILE"] = str(json_path.absolute())

        # Run docker compose with environment variables
        cmd = ["docker", "compose", "-f", "compose.selective.yaml", "up", "--exit-code-from", "thinkidownloader"]

        logger.info(f"Running Docker command from directory: {os.getcwd()}")
        logger.info(f"Command: {' '.join(cmd)}")
        logger.info(f"JSON file: {json_path.name}")
        logger.info(f"Course name: {course_name}")
        logger.info(f"Data directory: {course_data_dir}")
        logger.info(f"Target directory: {course_data_dir}")

        subprocess.run(cmd, check=True, env=env)

        logger.info("Docker selective download completed successfully")
        return True
    except subprocess.CalledProcessError as e:
        logger.error(f"Error running Docker for selective download: {e}")
        return False
    except Exception as e:
        logger.error(f"Unexpected error running Docker for selective download: {e}")
        return False
    finally:
        # Change back to the base directory
        os.chdir(base_dir)


def list_courses() -> List[str]:
    """
    List available courses.

    Returns:
        List of course names
    """
    logger.info("Listing available courses...")

    # Get the base directory
    base_dir = Path.cwd()

    # Set up paths - everything is now in data/courses
    courses_dir = base_dir / "data" / "courses"

    # Get the list of courses
    courses = []

    print("\nAvailable courses:")
    print("------------------")
    if courses_dir.exists():
        for item in courses_dir.iterdir():
            if item.is_dir():
                course_name = item.name
                courses.append(course_name)

                # Check if course has been downloaded
                downloads_dir = item / "downloads"
                if downloads_dir.exists() and any(downloads_dir.iterdir()):
                    status = "Downloaded"
                else:
                    status = "Not downloaded"

                # Check if course has been organized for Plex
                plex_dir = item / "plex"
                if plex_dir.exists() and any(plex_dir.iterdir()):
                    plex_status = "Organized"
                else:
                    plex_status = "Not organized"

                print(f"- {course_name}")
                print(f"  Status: {status}")
                print(f"  Plex: {plex_status}")
                print()
    else:
        print("No courses directory found.")

    return courses
