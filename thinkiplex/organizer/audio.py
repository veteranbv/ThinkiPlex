"""
Audio Extraction Module
---------------------
This module provides functionality for extracting audio from video files.
"""

import logging
import os
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from thinkiplex.downloader.php_wrapper import PHPDownloader
from thinkiplex.utils import Config
from thinkiplex.utils.paths import (
    apply_media_permissions,
    build_plex_episode_filename,
    resolve_within,
    sanitize_filename,
    sanitize_path_component,
)

logger = logging.getLogger(__name__)


def extract_episode_number(directory_name: str) -> str:
    """
    Extract the episode number from a directory name.

    Args:
        directory_name: Directory name

    Returns:
        Episode number as a string
    """
    # Extract the first number from the directory name
    match = re.search(r"^(\d+)", directory_name)
    if match:
        # Ensure the episode number is two digits
        ep_num = match.group(1)
        # Ensure the episode number is two digits
        if len(ep_num) == 1:
            ep_num = f"0{ep_num}"
        return ep_num
    return "01"  # Default to episode 1 if no number found


def extract_title(directory_name: str) -> str:
    """
    Extract the title from a directory name.

    Args:
        directory_name: Name of the directory

    Returns:
        Title as a string
    """
    # Remove leading episode number and dot
    title = re.sub(r"^\d+\.\s*", "", directory_name)

    # Remove trailing date if present
    title = re.sub(r"-\d+-\d+-\d+$", "", title)

    # Replace hyphens with spaces and capitalize words
    title = title.replace("-", " ").strip()
    title = " ".join(word.capitalize() for word in title.split())

    return title


def find_video_file(directory: Path) -> Optional[Path]:
    """
    Find a video file in a directory.

    Args:
        directory: Directory to search

    Returns:
        Path to the video file or None if not found
    """
    # Define common video extensions
    video_extensions = [".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v"]

    # First try to find in paths that might contain lesson videos
    priority_patterns = ["playback-lesson", "watch", "video", "playback"]

    # Look in priority directories first
    for root, _, files in os.walk(directory):
        # Check if this directory matches any priority patterns
        if any(pattern in root.lower() for pattern in priority_patterns):
            for file in sorted(files):
                if file.startswith(".") or ".temp_" in file:
                    continue
                file_ext = os.path.splitext(file)[1].lower()
                if file_ext in video_extensions:
                    return Path(root) / file

    # If not found in priority directories, search the entire directory
    for root, _, files in os.walk(directory):
        for file in sorted(files):
            if file.startswith(".") or ".temp_" in file:
                continue
            file_ext = os.path.splitext(file)[1].lower()
            if file_ext in video_extensions:
                return Path(root) / file

    return None


def extract_audio_to_original_directory(
    video_file: Path,
    audio_quality: int = 0,
    audio_format: str = "mp3",
) -> Optional[Path]:
    """
    Extract audio from a video file and save it with the same name in an 'audio' directory
    next to the video file.

    Args:
        video_file: Path to the video file
        audio_quality: Audio quality (0-9, where 0 is best)
        audio_format: Audio format (mp3, aac, flac, ogg)

    Returns:
        Path to the extracted audio file, or None if extraction failed
    """
    if not video_file.exists():
        logger.warning(f"Video file does not exist: {video_file}")
        return None

    # Create audio directory next to the video file
    audio_dir = video_file.parent.parent / "audio"
    os.makedirs(audio_dir, exist_ok=True)

    # Create output filename with the same name as the video file
    safe_format = sanitize_path_component(audio_format, fallback="mp3")
    output_filename = sanitize_filename(f"{video_file.stem}.{safe_format}")
    output_file = resolve_within(audio_dir, output_filename)

    # Skip if a non-empty audio file already exists
    if output_file.exists() and output_file.stat().st_size > 0:
        logger.info(f"Audio file already exists: {output_file}")
        return output_file

    fd, staged_name = tempfile.mkstemp(
        dir=audio_dir,
        prefix=".thinkiplex.tmp-",
        suffix=f".{safe_format}",
    )
    os.close(fd)
    staged_output = Path(staged_name)

    # Build ffmpeg command writing to staged sibling file
    ffmpeg_cmd = [
        "ffmpeg",
        "-y",
        "-i",
        str(video_file),
        "-vn",  # No video
        "-q:a",
        str(audio_quality),  # Audio quality
        str(staged_output),
    ]

    # Run ffmpeg and atomically commit on non-empty output
    try:
        logger.info(f"Extracting audio from {video_file} to {output_file}")
        subprocess.run(ffmpeg_cmd, check=True, capture_output=True)
        if not staged_output.is_file() or staged_output.stat().st_size == 0:
            raise RuntimeError(f"ffmpeg produced empty audio output for {video_file}")
        apply_media_permissions(staged_output, output_file, source_path=video_file)
        os.replace(staged_output, output_file)
        logger.info(f"Audio extraction complete: {output_file}")
        return output_file
    except subprocess.CalledProcessError as e:
        logger.error(f"Error extracting audio: {e}")
        if e.stderr:
            logger.error(f"ffmpeg stderr: {e.stderr.decode(errors='replace')}")
        return None
    except Exception as e:
        logger.error(f"Error extracting audio: {e}")
        return None
    finally:
        if staged_output.exists():
            try:
                staged_output.unlink()
            except OSError:
                pass


def extract_audio(
    course_dir: Path,
    output_dir: Path,
    show_name: str,
    season: str = "01",
    audio_quality: int = 0,
    audio_format: str = "mp3",
    metadata: Optional[Dict[str, str]] = None,
    chapter_titles: Optional[Dict[str, str]] = None,
    session_types: Optional[Dict[str, Dict[str, str]]] = None,
) -> List[str]:
    """
    Extract audio from video files in a course directory.

    Args:
        course_dir: Directory containing the course content
        output_dir: Directory to output audio files
        show_name: Name of the show
        season: Season number
        audio_quality: Audio quality (0-9, where 0 is best)
        audio_format: Audio format (mp3, aac, flac, ogg)
        metadata: Additional metadata to add to the audio files
        chapter_titles: Mapping of chapter IDs to titles
        session_types: Dictionary of session type patterns and their description templates

    Returns:
        List of processed files
    """
    logger.info(f"Extracting audio from {course_dir} to {output_dir}")

    # Create output directory
    os.makedirs(output_dir, exist_ok=True)

    processed_files = []

    # Get all numbered directories and sort them
    numbered_dirs = []
    for item in os.listdir(course_dir):
        if not item[0].isdigit():
            continue

        dir_num_match = re.search(r"^(\d+)", item)
        if dir_num_match:
            dir_num = int(dir_num_match.group(1))
            numbered_dirs.append((dir_num, item))

    # Sort directories by number
    numbered_dirs.sort()

    # Filter to only include directories with video files
    video_dirs = []
    for dir_num, dir_name in numbered_dirs:
        dir_path = course_dir / dir_name
        if not dir_path.is_dir():
            continue

        video_file = find_video_file(dir_path)
        if video_file:
            video_dirs.append((dir_num, dir_name))
            # Also extract audio to the original directory with the same name
            extract_audio_to_original_directory(
                video_file=video_file,
                audio_quality=audio_quality,
                audio_format=audio_format,
            )

    # Default session type patterns if none provided
    if session_types is None:
        session_types = {}

    # Process each directory with video files, assigning sequential episode numbers starting from 01
    for i, (_, dir_name) in enumerate(video_dirs):
        # Assign sequential episode number starting from 1
        ep_num = f"{i + 1:02d}"  # Format as two digits with leading zero

        dir_path = course_dir / dir_name
        video_file = find_video_file(dir_path)

        if not video_file:
            logger.warning(f"No video file found in {dir_path}")
            continue

        # Extract title from directory name
        title = extract_title(dir_name)

        # If we have chapter titles, try to find a better title
        if chapter_titles and ep_num in chapter_titles:
            title = chapter_titles[ep_num]

        logger.info(f"Processing {title}")

        # Create sanitized output filename within output_dir, preserving episode identity
        safe_format = sanitize_path_component(audio_format, fallback="mp3")
        output_filename = build_plex_episode_filename(
            show_name=show_name,
            season=season,
            episode=ep_num,
            title=title,
            extension=f".{safe_format}",
        )
        output_file = resolve_within(output_dir, output_filename)

        # Skip if a non-empty file already exists
        if output_file.exists() and output_file.stat().st_size > 0:
            logger.info(f"Skipping {title} (already exists)")
            processed_files.append(str(output_file))
            continue

        # Generate a description based on the title and directory name
        description = f"Episode {ep_num} of the {show_name} course."

        # Apply session type detection based on configured patterns
        dir_name_lower = dir_name.lower()

        # Try to match session type patterns
        for session_key, session_info in session_types.items():
            if session_key in dir_name_lower:
                # Try to extract session number if pattern provided
                if "pattern" in session_info:
                    match = re.search(session_info["pattern"], dir_name_lower)
                    if match and "template" in session_info:
                        # If found a number, format it into the template
                        try:
                            # Try positional formatting first
                            description = session_info["template"].format(
                                match.group(1), title=title, show_name=show_name, ep_num=ep_num
                            )
                        except (IndexError, KeyError):
                            # Fall back to keyword formatting
                            description = session_info["template"].format(
                                title=title,
                                show_name=show_name,
                                session_num=match.group(1),
                                ep_num=ep_num,
                            )
                    else:
                        # Use default template if no match found
                        description = session_info.get(
                            "default_template",
                            f"{session_key.replace('-', ' ').title()} focusing on {title}. Part of the {show_name} course.",
                        )
                else:
                    # No pattern defined, use simple template
                    description = session_info.get(
                        "template",
                        f"{session_key.replace('-', ' ').title()} focusing on {title}. Part of the {show_name} course.",
                    )
                break

        # Build metadata arguments
        metadata_args = [
            "-metadata",
            f"title={title}",
            "-metadata",
            f"artist={show_name}",
            "-metadata",
            f"album={show_name}",
            "-metadata",
            f"track={ep_num}",
            "-metadata",
            f"date={datetime.now().year}",
            "-metadata",
            "genre=Educational",
            "-metadata",
            f"description={description}",
            "-metadata",
            f"comment=Part of the {show_name} course",
        ]

        # Add custom metadata if provided
        if metadata:
            for key, value in metadata.items():
                metadata_args.extend(["-metadata", f"{key}={value}"])

        # Stage ffmpeg output to a unique sibling temp file before atomic swap
        fd, staged_name = tempfile.mkstemp(
            dir=output_dir,
            prefix=".thinkiplex.tmp-",
            suffix=f".{safe_format}",
        )
        os.close(fd)
        staged_output = Path(staged_name)

        ffmpeg_cmd = [
            "ffmpeg",
            "-y",
            "-i",
            str(video_file),
            "-vn",  # Disable video
            "-q:a",
            str(audio_quality),  # Audio quality (0-9, where 0 is best)
            *metadata_args,
            str(staged_output),
        ]

        # Run ffmpeg and atomically commit only verified output
        try:
            subprocess.run(
                ffmpeg_cmd,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            if not staged_output.is_file() or staged_output.stat().st_size == 0:
                raise RuntimeError(f"ffmpeg produced empty audio output for {title}")
            apply_media_permissions(staged_output, output_file, source_path=video_file)
            os.replace(staged_output, output_file)
            logger.info(f"Processed {title}")
            processed_files.append(str(output_file))
        except subprocess.CalledProcessError as e:
            logger.error(f"Error processing {title}: {e}")
            if e.stderr:
                logger.error(f"ffmpeg stderr: {e.stderr.decode(errors='replace')}")
        except Exception as e:
            logger.error(f"Error processing {title}: {e}")
        finally:
            if staged_output.exists():
                try:
                    staged_output.unlink()
                except OSError:
                    pass

    return processed_files


def extract_course_audio(
    course_name: str,
    base_dir: Path,
    show_name: Optional[str] = None,
    season: str = "01",
    audio_quality: int = 0,
    audio_format: str = "mp3",
) -> bool:
    """
    Extract audio from a course.

    Args:
        course_name: Name of the course
        base_dir: Base directory for the course
        show_name: Name of the show (defaults to course_name)
        season: Season number
        audio_quality: Audio quality (0-9, where 0 is best)
        audio_format: Audio format (mp3, aac, flac, ogg)

    Returns:
        True if successful, False otherwise
    """
    # Get course data to extract chapter titles
    course_data = {}
    config = None
    try:
        config = Config(str(base_dir / "config" / "thinkiplex.yaml"))
        downloader = PHPDownloader(base_dir, config=config)
        course_data = downloader.get_course_data(course_name)
    except Exception as e:
        logger.warning(f"Failed to get course data: {e}")

    # Read session types from config if available
    session_types = None
    if config:
        # Try to get global session types first
        session_types = config.get("session_types", {})

        # Check for course-specific session types that would override globals
        course_configs = config.get("courses", {})
        if course_name in course_configs:
            course_config = course_configs.get(course_name, {})
            if "session_types" in course_config:
                # Course-specific settings override global settings
                session_types = course_config.get("session_types")

    if not session_types:
        # Default empty session types if not defined in config
        session_types = {}
        logger.info("No session types found in configuration")

    # Extract chapter titles from course data
    chapter_titles = {}
    if course_data and "chapters" in course_data:
        for chapter in course_data.get("chapters", []):
            chapter_id = chapter.get("id", "")
            chapter_title = chapter.get("title", "")
            if chapter_id and chapter_title:
                chapter_titles[chapter_id] = chapter_title

    # If we have episodes in the course data, create a mapping of episode numbers to titles
    episode_titles = {}
    if course_data and "chapters" in course_data:
        episode_index = 1
        for chapter in course_data.get("chapters", []):
            for episode in chapter.get("episodes", []):
                if episode.get("type") == "video":
                    episode_id = episode.get("id", "")
                    episode_title = episode.get("title", "")
                    if episode_id and episode_title:
                        episode_titles[f"{episode_index:02d}"] = episode_title
                        episode_index += 1

    if show_name is None:
        show_name = course_name

    # Format the show name for directory naming
    # Check if show_name already contains the year to avoid duplication
    if "-" in course_name and not re.search(r"\(\d{4}\)", show_name):
        year = course_name.split("-")[-1]
        if year.isdigit() and len(year) == 4:
            formatted_show_name = f"{show_name} ({year})"
        else:
            formatted_show_name = show_name
    else:
        formatted_show_name = show_name

    # Create sanitized contained paths
    safe_course_name = sanitize_path_component(course_name, fallback="course")
    safe_show_name = sanitize_path_component(formatted_show_name, fallback=safe_course_name)
    safe_season = sanitize_path_component(season, fallback="01")
    course_root = resolve_within(base_dir / "data" / "courses", safe_course_name)
    course_dir = course_root / "downloads"

    output_dir = resolve_within(
        course_root / "plex" / "audiobooks",
        safe_show_name,
        f"Season {safe_season}",
    )
    video_output_dir = resolve_within(
        course_root / "plex" / "home-video",
        safe_show_name,
        f"Season {safe_season}",
    )

    os.makedirs(output_dir, exist_ok=True)
    os.makedirs(video_output_dir, exist_ok=True)

    # Extract audio and sync videos using per-file freshness checks
    try:
        extract_audio(
            course_dir=course_dir,
            output_dir=output_dir,
            show_name=safe_show_name,
            season=safe_season,
            audio_quality=audio_quality,
            audio_format=audio_format,
            chapter_titles=episode_titles,
            session_types=session_types,
        )

        process_videos_for_plex(
            course_dir=course_dir,
            output_dir=video_output_dir,
            show_name=safe_show_name,
            season=safe_season,
            chapter_titles=episode_titles,
            session_types=session_types,
        )

        return True
    except Exception as e:
        logger.error(f"Failed to extract audio: {e}")
        return False


def process_videos_for_plex(
    course_dir: Path,
    output_dir: Path,
    show_name: str,
    season: str = "01",
    chapter_titles: Optional[Dict[str, str]] = None,
    session_types: Optional[Dict[str, Dict[str, str]]] = None,
) -> List[str]:
    """
    Process video files for Plex.

    Args:
        course_dir: Directory containing the course content
        output_dir: Directory to output video files
        show_name: Name of the show
        season: Season number
        chapter_titles: Mapping of chapter IDs to titles
        session_types: Dictionary of session type patterns and their description templates
                      e.g. {"workshop": {"pattern": "workshop-(\\d+)",
                                           "template": "Workshop session {0} providing hands-on practice"}}

    Returns:
        List of processed files
    """
    logger.info(f"Processing videos from {course_dir} to {output_dir}")

    # Create output directory
    os.makedirs(output_dir, exist_ok=True)

    # Default session type patterns if none provided
    if session_types is None:
        session_types = {}

    processed_files = []

    # Get all numbered directories and sort them
    numbered_dirs = []
    for item in os.listdir(course_dir):
        if not item[0].isdigit():
            continue

        dir_num_match = re.search(r"^(\d+)", item)
        if dir_num_match:
            dir_num = int(dir_num_match.group(1))
            numbered_dirs.append((dir_num, item))

    # Sort directories by number
    numbered_dirs.sort()

    # Filter to only include directories with video files
    video_dirs = []
    for dir_num, dir_name in numbered_dirs:
        dir_path = course_dir / dir_name
        if not dir_path.is_dir():
            continue

        video_file = find_video_file(dir_path)
        if video_file:
            video_dirs.append((dir_num, dir_name, video_file))

    # Evaluate each episode individually (never skip the whole directory by file count,
    # which masked updated source files and counted stray temp/corrupt files).
    for i, (_, dir_name, video_file) in enumerate(video_dirs):
        # Assign sequential episode number starting from 1
        ep_num = f"{i + 1:02d}"  # Format as two digits with leading zero

        # Extract title from directory name
        title = extract_title(dir_name)

        # If we have chapter titles, try to find a better title
        if chapter_titles and ep_num in chapter_titles:
            title = chapter_titles[ep_num]

        logger.info(f"Processing video {title}")

        # Get original file extension and build a collision-free Plex target filename
        video_ext = os.path.splitext(video_file)[1]
        output_filename = build_plex_episode_filename(
            show_name=show_name,
            season=season,
            episode=ep_num,
            title=title,
            extension=video_ext,
        )
        output_file = resolve_within(output_dir, output_filename)

        # Generate a description based on the title and directory name
        description = f"Episode {ep_num} of the {show_name} course."

        # Apply session type detection based on configured patterns
        dir_name_lower = dir_name.lower()

        # Try to match session type patterns
        for session_key, session_info in session_types.items():
            if session_key in dir_name_lower:
                # Try to extract session number if pattern provided
                if "pattern" in session_info:
                    match = re.search(session_info["pattern"], dir_name_lower)
                    if match and "template" in session_info:
                        # If found a number, format it into the template
                        try:
                            # Try positional formatting first
                            description = session_info["template"].format(
                                match.group(1), title=title, show_name=show_name, ep_num=ep_num
                            )
                        except (IndexError, KeyError):
                            # Fall back to keyword formatting
                            description = session_info["template"].format(
                                title=title,
                                show_name=show_name,
                                session_num=match.group(1),
                                ep_num=ep_num,
                            )
                    else:
                        # Use default template if no match found
                        description = session_info.get(
                            "default_template",
                            f"{session_key.replace('-', ' ').title()} focusing on {title}. Part of the {show_name} course.",
                        )
                else:
                    # No pattern defined, use simple template
                    description = session_info.get(
                        "template",
                        f"{session_key.replace('-', ' ').title()} focusing on {title}. Part of the {show_name} course.",
                    )

                break

        # Check if an up-to-date non-empty output file already exists
        skip_processing = False
        if output_file.exists():
            source_mtime = os.path.getmtime(video_file)
            target_mtime = os.path.getmtime(output_file)
            source_size = os.path.getsize(video_file)
            target_size = os.path.getsize(output_file)

            # Skip only when target is non-empty, newer than source, and within 10% size delta
            if (
                target_size > 0
                and target_mtime > source_mtime
                and abs(target_size - source_size) / max(source_size, 1) < 0.10
            ):
                logger.info(f"Skipping video {title} (already exists and is up to date)")
                processed_files.append(str(output_file))
                skip_processing = True
            else:
                logger.info(f"Re-processing {title} (file changed or size mismatch)")

        if skip_processing:
            continue

        # Write ffmpeg output to a unique hidden sibling temp file, then atomically swap
        fd, staged_name = tempfile.mkstemp(
            dir=output_dir,
            prefix=".thinkiplex.tmp-",
            suffix=video_ext,
        )
        os.close(fd)
        staged_output = Path(staged_name)

        try:
            logger.info(f"Adding metadata to {title}")

            ffmpeg_cmd = [
                "ffmpeg",
                "-y",
                "-i",
                str(video_file),
                "-metadata",
                f"title={title}",
                "-metadata",
                f"episode_id={ep_num}",
                "-metadata",
                f"season_number={season}",
                "-metadata",
                f"episode_sort={ep_num}",
                "-metadata",
                f"show={show_name}",
                "-metadata",
                f"description={description}",
                "-codec",
                "copy",  # Copy without re-encoding
                str(staged_output),
            ]

            subprocess.run(
                ffmpeg_cmd,
                check=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

            if not staged_output.is_file() or staged_output.stat().st_size == 0:
                raise RuntimeError(f"ffmpeg produced empty video output for {title}")

            apply_media_permissions(staged_output, output_file, source_path=video_file)
            os.replace(staged_output, output_file)

            logger.info(f"Processed video {title} with metadata")
            processed_files.append(str(output_file))
        except Exception as e:
            logger.error(f"Failed to process video: {e}")
        finally:
            if staged_output.exists():
                try:
                    staged_output.unlink()
                except OSError:
                    pass

    logger.info(f"Video processing complete. {len(processed_files)} files processed.")
    return processed_files
