"""
PHP Downloader Wrapper
--------------------
This module provides a Python wrapper for the PHP downloader.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from thinkiplex.utils import Config
from thinkiplex.utils.dotenv_writer import write_php_env_file
from thinkiplex.utils.paths import extract_course_slug, resolve_within

logger = logging.getLogger(__name__)


def load_tracking_manifest(path: Path) -> Optional[Dict[str, Any]]:
    """Load a JSON object tracking manifest, returning None if missing or corrupt."""
    if not path.is_file():
        return None
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    return dict(data)


def merge_tracking_manifests(
    existing: Optional[Dict[str, Any]],
    incoming: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Monotonically merge two tracking manifest dicts without letting corrupt data win.

    When both manifests are valid dicts, every key from both is preserved and
    incoming values take precedence on key collisions. If either side is None
    (missing or corrupt), the valid side is preserved untouched.
    """
    existing_valid = isinstance(existing, dict)
    incoming_valid = isinstance(incoming, dict)
    if existing_valid and incoming_valid:
        assert existing is not None and incoming is not None
        merged = dict(existing)
        merged.update(incoming)
        return merged
    if existing_valid:
        assert existing is not None
        return dict(existing)
    if incoming_valid:
        assert incoming is not None
        return dict(incoming)
    return None


def atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    """Atomically write a JSON mapping to disk via sibling temp file and os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    rendered = json.dumps(data, indent=4, sort_keys=True)
    tmp_path = target.parent / f".json.tmp-{os.getpid()}-{secrets.token_hex(8)}"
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
            handle.write(rendered)
            handle.flush()
            os.fsync(handle.fileno())

        os.replace(tmp_path, target)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def sync_tracking_file(incoming_path: Path, target_path: Path) -> bool:
    """Merge incoming tracking manifest into target_path atomically.

    Preserves a valid target_path if incoming_path is unreadable or not a JSON
    mapping. Returns True if target_path holds a valid manifest afterward.
    """
    existing = load_tracking_manifest(target_path)
    incoming = load_tracking_manifest(incoming_path)
    if incoming is None and incoming_path.exists():
        logger.warning("Ignoring corrupt or non-object tracking manifest: %s", incoming_path)
    merged = merge_tracking_manifests(existing, incoming)
    if merged is None:
        return False
    atomic_write_json(target_path, merged)
    return True


def _cleanup_ephemeral_file(path: Path) -> None:
    """Remove an ephemeral secret or scratch file if present."""
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        logger.warning("Failed to remove temporary file %s: %s", path, exc)


def _validate_course_folder(course_folder: str) -> str:
    """Validate that a course folder name is a single safe relative segment."""
    if (
        not isinstance(course_folder, str)
        or not course_folder
        or "/" in course_folder
        or "\\" in course_folder
        or course_folder in (".", "..")
    ):
        raise ValueError(f"Unsafe course folder name: {course_folder!r}")
    return course_folder


class PHPDownloader:
    """Python wrapper for the PHP downloader."""

    def __init__(self, base_dir: Path, config: Optional[Config] = None):
        """
        Initialize the PHP downloader wrapper.

        Args:
            base_dir: Base directory of the project
            config: Configuration object (optional)
        """
        self.base_dir = Path(base_dir)
        self.config = config
        self.php_script = (
            self.base_dir / "thinkiplex" / "downloader" / "php" / "thinkidownloader3.php"
        )

        # Create necessary directories
        self._create_directories()

    def _create_directories(self) -> None:
        """Create necessary directories if they don't exist."""
        os.makedirs(self.base_dir / "data" / "courses", exist_ok=True)
        os.makedirs(self.base_dir / "config", exist_ok=True)

    def _downloads_dir_for(self, course_folder: str) -> Path:
        """Resolve the downloads directory for a validated course folder."""
        safe_folder = _validate_course_folder(course_folder)
        if self.config and "global" in self.config.config:
            base_dir_template = self.config.config["global"].get("base_dir")
            if base_dir_template and "{course_name}" in str(base_dir_template):
                formatted = str(base_dir_template).format(course_name=safe_folder)
                if "\\" in formatted or formatted.startswith("/"):
                    raise ValueError(f"Unsafe configured base_dir template: {formatted!r}")
                segments = [seg for seg in formatted.split("/") if seg and seg != "."]
                if not segments:
                    raise ValueError(f"Empty configured base_dir template: {formatted!r}")
                return resolve_within(self.base_dir, *segments)
        courses_root = self.base_dir / "data" / "courses"
        return resolve_within(courses_root, safe_folder, "downloads")

    def _php_course_dir_for(self, course_folder: str) -> Path:
        """Resolve the staging directory inside the PHP script directory."""
        safe_folder = _validate_course_folder(course_folder)
        return resolve_within(self.php_script.parent, safe_folder)

    def _stage_resume_tracking(self, downloads_dir: Path, php_course_dir: Path) -> None:
        """Merge durable and any in-progress staging tracking manifests before PHP runs.

        Prevents a retry after a partial PHP failure from overwriting newer
        staging progress with a stale downloads/.download_tracking manifest.
        """
        existing_tracking_file = downloads_dir / ".download_tracking"
        php_tracking_file = php_course_dir / ".download_tracking"

        existing_data = load_tracking_manifest(existing_tracking_file)
        staged_data = load_tracking_manifest(php_tracking_file)
        merged = merge_tracking_manifests(existing_data, staged_data)
        if merged is not None:
            os.makedirs(php_course_dir, exist_ok=True)
            atomic_write_json(php_tracking_file, merged)
            logger.info("Staged merged download tracking manifest for resume.")

    def download_course(
        self,
        course_link: str,
        client_date: str = "",
        cookie_data: str = "",
        video_quality: str = "720p",
    ) -> bool:
        """
        Download a course using the PHP downloader.

        Args:
            course_link: URL of the course to download
            client_date: Client date for authentication
            cookie_data: Cookie data for authentication
            video_quality: Video quality to download

        Returns:
            True if successful, False otherwise
        """
        logger.info(f"Downloading course: {course_link}")

        # Validate and extract course folder slug before touching the filesystem
        try:
            course_folder = extract_course_slug(course_link)
            downloads_dir = self._downloads_dir_for(course_folder)
            php_course_dir = self._php_course_dir_for(course_folder)
        except ValueError as e:
            logger.error(f"Invalid course link: {e}")
            return False

        # Check if PHP is installed
        try:
            subprocess.run(["php", "--version"], check=True, capture_output=True)
        except (subprocess.SubprocessError, FileNotFoundError):
            logger.error("PHP is not installed or not in the PATH. Cannot download course.")
            return False

        # Check if the PHP script exists
        if not self.php_script.exists():
            logger.error(f"PHP script not found: {self.php_script}")
            return False

        os.makedirs(php_course_dir, exist_ok=True)

        # Merge existing durable tracking with any leftover partial-run staging tracking
        try:
            self._stage_resume_tracking(downloads_dir, php_course_dir)
        except Exception as e:
            logger.warning(f"Failed to stage tracking manifest: {e}")

        php_env_file = self.php_script.parent / ".env"

        # Atomically write ephemeral 0600 .env file with provided parameters
        try:
            write_php_env_file(
                php_env_file,
                course_link=course_link,
                client_date=client_date,
                cookie_data=cookie_data,
                video_quality=video_quality,
            )
        except Exception as e:
            logger.error(f"Error creating environment file: {e}")
            return False

        prev_dir = os.getcwd()

        # Run the PHP script
        try:
            os.chdir(self.php_script.parent)
            subprocess.run(["php", str(self.php_script), course_link], check=True)
            logger.info("PHP downloader completed successfully")

            # Move downloaded media and merge tracking atomically before cleanup
            if not self._move_downloaded_course(course_folder):
                logger.error("Failed to commit downloaded course files safely.")
                return False

            # Remove any legacy root tracking file from the PHP directory if present
            old_tracking_file = self.php_script.parent / ".download_tracking"
            _cleanup_ephemeral_file(old_tracking_file)

            return True
        except subprocess.CalledProcessError as e:
            logger.error(f"Error running PHP downloader: {e}")
            return False
        finally:
            os.chdir(prev_dir)
            _cleanup_ephemeral_file(php_env_file)

    def download_selective(
        self,
        json_file: Path,
        client_date: str = "",
        cookie_data: str = "",
        video_quality: str = "720p",
    ) -> bool:
        """
        Download selective content from a course using the PHP downloader.

        Args:
            json_file: Path to the JSON file with course data
            client_date: Client date for authentication
            cookie_data: Cookie data for authentication
            video_quality: Video quality to download

        Returns:
            True if successful, False otherwise
        """
        logger.info(f"Downloading selective content from: {json_file}")

        # Check if PHP is installed
        try:
            subprocess.run(["php", "--version"], check=True, capture_output=True)
        except (subprocess.SubprocessError, FileNotFoundError):
            logger.error("PHP is not installed or not in the PATH. Cannot download course.")
            return False

        # Check if the PHP script exists
        if not self.php_script.exists():
            logger.error(f"PHP script not found: {self.php_script}")
            return False

        # Check if the JSON file exists
        if not json_file.exists():
            logger.error(f"JSON file not found: {json_file}")
            return False

        # Extract and validate course folder name from the JSON file
        try:
            with open(json_file, "r", encoding="utf-8") as f:
                course_data = json.load(f)
                course_folder = _validate_course_folder(str(course_data["course"]["slug"]))
                target_dir = self._downloads_dir_for(course_folder)
        except Exception as e:
            logger.error(f"Error reading JSON file: {e}")
            return False

        # Create the target directory if it doesn't exist
        os.makedirs(target_dir, exist_ok=True)

        # Set up environment variables
        env = os.environ.copy()
        env["COURSE_LINK"] = ""  # Not used for selective download
        env["CLIENT_DATE"] = client_date
        env["COOKIE_DATA"] = cookie_data
        env["VIDEO_DOWNLOAD_QUALITY"] = video_quality
        env["CHECK_UPDATES_ONLY"] = "false"
        env["COURSE_NAME"] = course_folder
        env["TARGET_DIR"] = str(target_dir)
        env["JSON_FILE"] = str(json_file.absolute())

        # Change to the PHP script directory
        prev_dir = os.getcwd()
        os.chdir(self.php_script.parent)

        try:
            # Run docker compose for selective download
            cmd = ["docker", "compose", "-f", "compose.selective.yaml", "up"]
            result = subprocess.run(cmd, capture_output=True, text=True, env=env)

            if result.returncode != 0:
                logger.error(f"Error running Docker Compose: {result.stderr}")
                return False

            logger.info("PHP downloader completed successfully")
            return True
        except Exception as e:
            logger.error(f"Error running PHP downloader: {e}")
            return False
        finally:
            # Change back to the previous directory
            os.chdir(prev_dir)

    def _move_downloaded_course(self, course_folder: str) -> bool:
        """
        Move downloaded course files to data/courses safely before cleanup.

        Media files are copied first, the tracking manifest is merged atomically
        without allowing corrupt data to overwrite valid history, and the
        staging directory is deleted only after every step succeeds.

        Args:
            course_folder: Validated single-segment name of the course folder

        Returns:
            True if commit succeeded, False if any copy or tracking write failed
        """
        downloads_dir = self._downloads_dir_for(course_folder)
        downloaded_dir = self._php_course_dir_for(course_folder)

        # Never allow downloaded_dir to resolve to php_dir itself
        if downloaded_dir == self.php_script.parent.resolve():
            raise ValueError("Refusing to operate on PHP root directory as a course folder")

        os.makedirs(downloads_dir, exist_ok=True)

        if not downloaded_dir.exists():
            if any(downloads_dir.iterdir()):
                logger.info(
                    f"Course was downloaded directly to the target directory: {downloads_dir}"
                )
            else:
                logger.warning("No course files found in either PHP directory or target directory")
            return True

        logger.info(f"Moving downloaded course from PHP directory to: {downloads_dir}")
        staged_tracking_item: Optional[Path] = None

        try:
            # Step 1: Copy all media files and subdirectories first
            for item in downloaded_dir.iterdir():
                if item.name == ".download_tracking":
                    staged_tracking_item = item
                    continue
                target_item = resolve_within(downloads_dir, item.name)
                if item.is_dir():
                    shutil.copytree(item, target_item, dirs_exist_ok=True)
                else:
                    shutil.copy2(item, target_item)

            # Step 2: Merge .download_tracking atomically without clobbering valid history
            if staged_tracking_item is not None:
                dest_tracking_file = downloads_dir / ".download_tracking"
                sync_tracking_file(staged_tracking_item, dest_tracking_file)
                logger.info("Updated tracking file with new download information")
        except Exception as e:
            logger.error(f"Failed to commit downloaded course files; keeping staging directory: {e}")
            return False

        # Step 3: Clean up staging directory ONLY after all copies and tracking commit succeeded
        try:
            shutil.rmtree(downloaded_dir)
            logger.info(f"Removed temporary course directory: {downloaded_dir}")
        except Exception as e:
            logger.warning(f"Failed to remove temporary course directory: {e}")

        return True

    def get_course_data(self, course_folder: str) -> Dict[str, Any]:
        """
        Get the course data from the JSON file.

        Args:
            course_folder: Name of the course folder

        Returns:
            Course data as a dictionary
        """
        logger.info(f"Getting course data for: {course_folder}")

        try:
            safe_folder = _validate_course_folder(course_folder)
            course_dir = resolve_within(self.base_dir / "data" / "courses", safe_folder)
        except ValueError as e:
            logger.error(f"Invalid course folder: {e}")
            return {}

        json_file = course_dir / f"{safe_folder}.json"

        if json_file.exists():
            try:
                with open(json_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    logger.info(f"Loaded course data from: {json_file}")
                    return data if isinstance(data, dict) else {}
            except Exception as e:
                logger.error(f"Error loading course data from {json_file}: {e}")

        # If not found, look for any JSON file in the course directory
        if course_dir.exists():
            json_files = sorted(course_dir.glob("*.json"))
            if json_files:
                try:
                    with open(json_files[0], "r", encoding="utf-8") as f:
                        data = json.load(f)
                        logger.info(f"Loaded course data from: {json_files[0]}")
                        return data if isinstance(data, dict) else {}
                except Exception as e:
                    logger.error(f"Error loading course data from {json_files[0]}: {e}")

        # If not found, look in the downloads directory
        downloads_dir = course_dir / "downloads"
        if downloads_dir.exists():
            json_files = sorted(downloads_dir.glob("*.json"))
            if json_files:
                try:
                    with open(json_files[0], "r", encoding="utf-8") as f:
                        data = json.load(f)
                        logger.info(f"Loaded course data from: {json_files[0]}")
                        return data if isinstance(data, dict) else {}
                except Exception as e:
                    logger.error(f"Error loading course data from {json_files[0]}: {e}")

        logger.warning(f"No course data found for: {course_folder}")
        return {}

    def check_for_updates(
        self,
        course_folder: str,
        course_link: str,
        client_date: str = "",
        cookie_data: str = "",
        video_quality: str = "720p",
    ) -> bool:
        """
        Check for updates to a course and download new content.

        Args:
            course_folder: Name of the course folder
            course_link: URL of the course to check
            client_date: Client date for authentication
            cookie_data: Cookie data for authentication
            video_quality: Video quality to download

        Returns:
            True if successful, False otherwise
        """
        logger.info(f"Checking for updates to course: {course_folder}")

        try:
            safe_folder = _validate_course_folder(course_folder)
            course_dir = resolve_within(self.base_dir / "data" / "courses", safe_folder)
            downloads_dir = self._downloads_dir_for(safe_folder)
            php_course_dir = self._php_course_dir_for(safe_folder)
        except ValueError as e:
            logger.error(f"Invalid course folder: {e}")
            return False

        # Check if PHP is installed
        try:
            subprocess.run(["php", "--version"], check=True, capture_output=True)
        except (subprocess.SubprocessError, FileNotFoundError):
            logger.error("PHP is not installed or not in the PATH. Cannot check for updates.")
            return False

        # Check if the PHP script exists
        if not self.php_script.exists():
            logger.error(f"PHP script not found: {self.php_script}")
            return False

        json_file = course_dir / f"{safe_folder}.json"

        # Check if the course directory exists
        if not course_dir.exists():
            logger.error(f"Course directory not found: {course_dir}")
            return False

        # Check if the JSON file exists
        if not json_file.exists():
            logger.error(f"Course JSON file not found: {json_file}")
            return False

        os.makedirs(php_course_dir, exist_ok=True)

        # Merge existing durable tracking with any leftover partial-run staging tracking
        try:
            self._stage_resume_tracking(downloads_dir, php_course_dir)
        except Exception as e:
            logger.warning(f"Failed to stage tracking manifest: {e}")

        # Copy the JSON file to the course directory in the PHP directory
        php_json_file = php_course_dir / json_file.name
        shutil.copy2(json_file, php_json_file)

        php_env_file = self.php_script.parent / ".env"

        # Atomically write ephemeral 0600 .env file with provided parameters
        try:
            write_php_env_file(
                php_env_file,
                course_link=course_link,
                client_date=client_date,
                cookie_data=cookie_data,
                video_quality=video_quality,
            )
        except Exception as e:
            logger.error(f"Error creating environment file: {e}")
            _cleanup_ephemeral_file(php_json_file)
            return False

        prev_dir = os.getcwd()

        # Run the PHP script
        try:
            os.chdir(self.php_script.parent)
            subprocess.run(["php", str(self.php_script), course_link], check=True)
            logger.info("PHP downloader completed successfully")

            if not self._move_downloaded_course(safe_folder):
                logger.error("Failed to commit updated course files safely.")
                return False

            old_tracking_file = self.php_script.parent / ".download_tracking"
            _cleanup_ephemeral_file(old_tracking_file)

            return True
        except subprocess.CalledProcessError as e:
            logger.error(f"Error running PHP downloader: {e}")
            return False
        finally:
            os.chdir(prev_dir)
            _cleanup_ephemeral_file(php_env_file)
            _cleanup_ephemeral_file(php_json_file)

    def _compare_course_data(self, current_data: Dict[str, Any], new_data: Dict[str, Any]) -> bool:
        """
        Compare current and new course data to check for updates.

        Args:
            current_data: Current course data
            new_data: New course data

        Returns:
            True if updates were found, False otherwise
        """
        raw_current = current_data.get("chapters") if isinstance(current_data, dict) else None
        raw_new = new_data.get("chapters") if isinstance(new_data, dict) else None
        current_list = (
            [c for c in raw_current if isinstance(c, dict) and isinstance(c.get("id"), (str, int))]
            if isinstance(raw_current, list)
            else []
        )
        new_list = (
            [c for c in raw_new if isinstance(c, dict) and isinstance(c.get("id"), (str, int))]
            if isinstance(raw_new, list)
            else []
        )

        current_by_id = {chapter["id"]: chapter for chapter in current_list}
        current_chapters = set(current_by_id.keys())
        new_chapters = {chapter["id"] for chapter in new_list}

        if new_chapters - current_chapters:
            logger.info(f"Found {len(new_chapters - current_chapters)} new chapters")
            return True

        # Check if existing chapters have new lessons or updated lesson timestamps
        for new_chapter in new_list:
            chapter_id = new_chapter["id"]
            current_chapter = current_by_id.get(chapter_id)
            if current_chapter is None:
                continue

            raw_cur_lessons = current_chapter.get("lessons")
            raw_new_lessons = new_chapter.get("lessons")
            cur_lessons_list = (
                [
                    lesson
                    for lesson in raw_cur_lessons
                    if isinstance(lesson, dict) and isinstance(lesson.get("id"), (str, int))
                ]
                if isinstance(raw_cur_lessons, list)
                else []
            )
            new_lessons_list = (
                [
                    lesson
                    for lesson in raw_new_lessons
                    if isinstance(lesson, dict) and isinstance(lesson.get("id"), (str, int))
                ]
                if isinstance(raw_new_lessons, list)
                else []
            )

            cur_lessons_by_id = {lesson["id"]: lesson for lesson in cur_lessons_list}
            new_lesson_ids = {lesson["id"] for lesson in new_lessons_list}

            if new_lesson_ids - set(cur_lessons_by_id.keys()):
                chapter_label = new_chapter.get("title") or new_chapter.get("name") or str(chapter_id)
                logger.info(
                    f"Found {len(new_lesson_ids - set(cur_lessons_by_id.keys()))} new lessons in chapter {chapter_label}"
                )
                return True

            for new_lesson in new_lessons_list:
                current_lesson = cur_lessons_by_id.get(new_lesson["id"])
                if current_lesson is None:
                    continue
                if new_lesson.get("updated_at") != current_lesson.get("updated_at"):
                    lesson_label = new_lesson.get("title") or new_lesson.get("name") or str(new_lesson["id"])
                    logger.info(f"Lesson '{lesson_label}' has been updated")
                    return True

        return False

    def run_php_script(
        self,
        course_url: str,
        cookie_data: str,
        video_quality: str = "720",
        check_updates_only: bool = False,
    ) -> Tuple[int, str]:
        """
        Run the PHP script using Docker.

        Args:
            course_url: URL of the course to download
            cookie_data: Cookie data for authentication
            video_quality: Video quality to download
            check_updates_only: Whether to only check for updates without downloading

        Returns:
            Tuple of (return code, output)
        """
        course_folder = extract_course_slug(course_url)
        target_dir = self._downloads_dir_for(course_folder)

        # Create the target directory if it doesn't exist
        os.makedirs(target_dir, exist_ok=True)

        # Set up environment variables
        env = os.environ.copy()
        env["COURSE_LINK"] = course_url
        env["CLIENT_DATE"] = ""
        env["COOKIE_DATA"] = cookie_data
        env["VIDEO_DOWNLOAD_QUALITY"] = video_quality
        env["CHECK_UPDATES_ONLY"] = str(check_updates_only).lower()
        env["COURSE_NAME"] = course_folder
        env["TARGET_DIR"] = str(target_dir)

        # Change to the PHP script directory
        prev_dir = os.getcwd()
        os.chdir(self.php_script.parent)

        try:
            # Run docker compose
            cmd = ["docker", "compose", "-f", "compose.yaml", "up"]
            result = subprocess.run(cmd, capture_output=True, text=True, env=env)
            return result.returncode, result.stdout
        finally:
            # Change back to the previous directory
            os.chdir(prev_dir)
