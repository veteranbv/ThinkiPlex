"""
Audio Extraction Module
---------------------
This module provides functionality for extracting audio from video files.
"""

import contextlib
import json
import logging
import os
import re
import subprocess
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

from thinkiplex.utils import Config
from thinkiplex.utils.paths import (
    apply_media_permissions,
    build_plex_episode_filename,
    course_folder_name,
    resolve_within,
    sanitize_filename,
    sanitize_path_component,
)

logger = logging.getLogger(__name__)

VIDEO_EXTENSIONS = (".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v")
# Average kbit/s of LAME for quality 0 to 9: https://trac.ffmpeg.org/wiki/Encode/MP3
MP3_BITRATES = (245, 225, 190, 175, 165, 130, 115, 100, 85, 65)
EPISODE_NUMBERS = ".episode_numbers"  # In the downloads folder.
STAGED_PREFIX = ".thinkiplex.tmp-"


class Episode(NamedTuple):
    """A video of a course and its place in Plex."""

    number: str
    title: str
    video: Path
    folder: str  # Relative to the downloads folder.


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


def _course_order(path: Path) -> List[Tuple[int, str]]:
    """Sort key that puts folder 10 after folder 2."""
    numbers = [(re.match(r"\d+", part), part) for part in path.parts]
    return [(int(number.group()) if number else 0, part) for number, part in numbers]


def find_video_files(chapter: Path) -> List[Path]:
    """
    Find the videos of a chapter, in course order.

    Leaves out unfinished downloads, which are hidden, and the single slides an
    older version could leave beside the video of a whole presentation.
    """
    found = []
    for root, folders, files in os.walk(chapter):
        folders[:] = [folder for folder in folders if not folder.startswith(".")]
        videos = [
            file
            for file in files
            if file.lower().endswith(VIDEO_EXTENSIONS)
            and not file.startswith(".")
            and ".temp_" not in file
        ]
        whole = [file for file in videos if not re.fullmatch(r"\d+-slide\.mp4", file)]
        if videos and not whole:
            logger.warning(f"Not in Plex, because it has only single slides: {root}")
        found += [Path(root) / file for file in whole]
    return sorted(found, key=lambda video: _course_order(video.relative_to(chapter)))


def _load_episode_numbers(file: Path) -> Dict[str, Any]:
    try:
        saved = json.loads(file.read_text(encoding="utf-8"))
        return {
            video: {"number": int(entry["number"]), "title": str(entry["title"])}
            for video, entry in saved.items()
        }
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
        logger.warning(f"Numbering the episodes again, because {file} is damaged: {e!r}")
        return {}


def find_episodes(course_dir: Path) -> List[Episode]:
    """
    Find every video of a course and give it an episode number and a title.

    Both are kept in a file, so a lesson that is added later gets the next free
    number and the episodes that are in Plex already stay what they are.
    """
    numbers_file = course_dir / EPISODE_NUMBERS
    saved = _load_episode_numbers(numbers_file)
    known = len(saved)
    chapters = [d for d in course_dir.iterdir() if d.name[0].isdigit() and d.is_dir()]
    episodes = []
    for chapter in sorted(chapters, key=lambda d: _course_order(d.relative_to(course_dir))):
        videos = find_video_files(chapter)
        folders = [video.parent for video in videos]
        for video in videos:
            key = video.relative_to(course_dir).as_posix()
            if key not in saved:
                title = extract_title(chapter.name)
                if len(videos) > 1:
                    alone = video.parent != chapter and folders.count(video.parent) == 1
                    title += " - " + extract_title(video.parent.name if alone else video.stem)
                number = max((e["number"] for e in saved.values()), default=0) + 1
                saved[key] = {"number": number, "title": title}
            episodes.append(
                Episode(
                    number=f"{saved[key]['number']:02d}",
                    title=saved[key]["title"],
                    video=video,
                    folder=video.parent.relative_to(course_dir).as_posix(),
                )
            )
    if len(saved) > known:
        staged = numbers_file.with_name(f"{STAGED_PREFIX}numbers")
        staged.write_text(json.dumps(saved, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(staged, numbers_file)
    return sorted(episodes, key=lambda episode: int(episode.number))


def describe_episode(
    episode: Episode, show_name: str, session_types: Dict[str, Dict[str, str]]
) -> str:
    """Describe an episode by the first configured session type that matches its folder."""
    title, folder = episode.title, episode.folder.lower()
    names = {"title": title, "show_name": show_name, "ep_num": episode.number}
    for session_key, session_info in session_types.items():
        if session_key not in folder:
            continue
        default = (
            f"{session_key.replace('-', ' ').title()} focusing on {title}. "
            f"Part of the {show_name} course."
        )
        try:
            match = re.search(session_info.get("pattern", ""), folder)  # Without one, any folder fits.
            kind = "template" if match and "template" in session_info else "default_template"
            if kind not in session_info:
                return default
            groups = match.groups() if match else ()
            return session_info[kind].format(*groups, session_num=(*groups, "")[0], **names)
        except (re.error, AttributeError, IndexError, KeyError, TypeError, ValueError) as e:
            logger.warning(f"The session type {session_key} in the configuration is wrong: {e!r}")
            return default
    return f"Episode {episode.number} of the {show_name} course."


def _is_current(output: Path, video: Path) -> bool:
    """Whether the sound of this video was extracted already."""
    if not output.exists() or output.stat().st_size == 0:
        return False
    return output.stat().st_mtime >= video.stat().st_mtime


def _has_no_sound(error: subprocess.CalledProcessError) -> bool:
    return b"does not contain any stream" in (error.stderr or b"")


def _remove_abandoned(folder: Path) -> None:
    """Remove what a crash left. A file that changed in the last day may be in use."""
    for path in folder.glob(f"{STAGED_PREFIX}*"):
        with contextlib.suppress(OSError):
            if time.time() - path.stat().st_mtime > 24 * 60 * 60:
                path.unlink()


def _report_unknown_episodes(output_dir: Path, season: str, expected: Set[str]) -> None:
    """Name the episodes that belong to no video. They are the user's to delete."""
    unknown = sorted(
        path.name
        for path in output_dir.iterdir()
        if re.search(rf"\bs{re.escape(season)}e\d+\b", path.name)
        and not path.name.startswith(".")
        and path.name not in expected
    )
    if unknown:
        logger.warning(
            f"These files in {output_dir} belong to no video of the course, for example because "
            f"an older version made them. Delete them if you do not need them: {', '.join(unknown)}"
        )


def _quality_options(audio_format: str, audio_quality: int) -> List[str]:
    """The ffmpeg options for our scale from 0 (best) to 9 (worst).

    MP3 has the same scale. For Vorbis a higher number is better. The scale of AAC is
    neither, so AAC gets the average bitrate that MP3 has at this quality.
    """
    quality = min(max(int(audio_quality), 0), 9)
    if audio_format == "aac":
        return ["-b:a", f"{MP3_BITRATES[quality]}k"]
    return ["-q:a", str(9 - quality if audio_format == "ogg" else quality)]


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
    _remove_abandoned(audio_dir)

    # Create output filename with the same name as the video file
    safe_format = sanitize_path_component(audio_format, fallback="mp3")
    output_filename = sanitize_filename(f"{video_file.stem}.{safe_format}")
    output_file = resolve_within(audio_dir, output_filename)

    if _is_current(output_file, video_file):
        logger.info(f"Audio file already exists: {output_file}")
        return output_file

    fd, staged_name = tempfile.mkstemp(
        dir=audio_dir,
        prefix=STAGED_PREFIX,
        suffix=f".{safe_format}",
    )
    os.close(fd)
    staged_output = Path(staged_name)

    # Build ffmpeg command writing to staged sibling file. Without -nostdin, a "q" typed in the
    # terminal ends it early without an error, and in the background of a terminal it hangs.
    ffmpeg_cmd = [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-i",
        str(video_file),
        "-vn",  # No video
        *_quality_options(safe_format, audio_quality),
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
        if _has_no_sound(e):
            return None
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
    session_types: Optional[Dict[str, Dict[str, str]]] = None,
    episodes: Optional[List[Episode]] = None,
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
        session_types: Dictionary of session type patterns and their description templates
        episodes: The videos to process (default: every video of the course)

    Returns:
        List of processed files, with the video itself where there is no sound to extract
    """
    logger.info(f"Extracting audio from {course_dir} to {output_dir}")

    # Create output directory
    os.makedirs(output_dir, exist_ok=True)

    processed_files = []

    # Default session type patterns if none provided
    if session_types is None:
        session_types = {}

    _remove_abandoned(output_dir)
    expected = set()
    chapters = set()
    for episode in find_episodes(course_dir) if episodes is None else episodes:
        ep_num, title, video_file = episode.number, episode.title, episode.video

        # The transcription takes one sound file per chapter, from the first video with sound
        chapter = Path(episode.folder).parts[0]
        if chapter not in chapters and extract_audio_to_original_directory(
            video_file=video_file,
            audio_quality=audio_quality,
            audio_format=audio_format,
        ):
            chapters.add(chapter)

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
        expected.add(output_file.name)

        if _is_current(output_file, video_file):
            logger.info(f"Skipping {title} (already exists)")
            processed_files.append(str(output_file))
            continue

        description = describe_episode(episode, show_name, session_types)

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
            prefix=STAGED_PREFIX,
            suffix=f".{safe_format}",
        )
        os.close(fd)
        staged_output = Path(staged_name)

        ffmpeg_cmd = [
            "ffmpeg",
            "-nostdin",
            "-y",
            "-i",
            str(video_file),
            "-vn",  # Disable video
            *_quality_options(safe_format, audio_quality),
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
            if _has_no_sound(e):
                logger.info(f"No audiobook, because this video has no sound: {video_file}")
                processed_files.append(str(video_file))
                continue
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

    _report_unknown_episodes(output_dir, season, expected)
    return processed_files


def extract_course_audio(
    course_name: str,
    base_dir: Path,
    show_name: Optional[str] = None,
    season: str = "01",
    audio_quality: int = 0,
    audio_format: str = "mp3",
    videos: bool = True,
    audio: bool = True,
) -> bool:
    """
    Put a course into Plex: its videos, and their sound as an audiobook.

    Args:
        course_name: Name of the course
        base_dir: Base directory for the course
        show_name: Name of the show (defaults to course_name)
        season: Season number
        audio_quality: Audio quality (0-9, where 0 is best)
        audio_format: Audio format (mp3, aac, flac, ogg)
        videos: Whether to put the videos into Plex
        audio: Whether to extract the sound

    Returns:
        True if everything the course has is in Plex, False otherwise
    """
    config = None
    try:
        config = Config(str(base_dir / "config" / "thinkiplex.yaml"))
    except Exception as e:
        logger.warning(f"Failed to load the configuration: {e}")

    # The first one that matches a lesson describes it, so those of the course come first.
    session_types = {}
    if config:
        own = config.get("courses", {}).get(course_name, {}).get("session_types") or {}
        shared = config.get("global.session_types") or {}
        session_types = {**own, **{k: v for k, v in shared.items() if k not in own}}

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
    safe_course_name = course_folder_name(course_name)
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
        episodes = find_episodes(course_dir)
        total = len(episodes)
        if not episodes:
            logger.warning(f"No videos found in {course_dir}")
        complete = True
        if audio:
            done = extract_audio(
                course_dir=course_dir,
                output_dir=output_dir,
                show_name=safe_show_name,
                season=safe_season,
                audio_quality=audio_quality,
                audio_format=audio_format,
                session_types=session_types,
                episodes=episodes,
            )
            logger.info(f"Audiobooks: {len(done)} of {total} videos")
            complete = len(done) == total
        if videos:
            done = process_videos_for_plex(
                course_dir=course_dir,
                output_dir=video_output_dir,
                show_name=safe_show_name,
                season=safe_season,
                session_types=session_types,
                episodes=episodes,
            )
            logger.info(f"Videos: {len(done)} of {total}")
            complete = complete and len(done) == total
        return complete
    except Exception as e:
        logger.error(f"Failed to put the course into Plex: {e}")
        return False


def process_videos_for_plex(
    course_dir: Path,
    output_dir: Path,
    show_name: str,
    season: str = "01",
    session_types: Optional[Dict[str, Dict[str, str]]] = None,
    episodes: Optional[List[Episode]] = None,
) -> List[str]:
    """
    Process video files for Plex.

    Args:
        course_dir: Directory containing the course content
        output_dir: Directory to output video files
        show_name: Name of the show
        season: Season number
        session_types: Dictionary of session type patterns and their description templates
                      e.g. {"workshop": {"pattern": "workshop-(\\d+)",
                                           "template": "Workshop session {0} providing hands-on practice"}}
        episodes: The videos to process (default: every video of the course)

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

    # Evaluate each episode individually (never skip the whole directory by file count,
    # which masked updated source files and counted stray temp/corrupt files).
    _remove_abandoned(output_dir)
    expected = set()
    for episode in find_episodes(course_dir) if episodes is None else episodes:
        ep_num, title, video_file = episode.number, episode.title, episode.video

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
        expected.add(output_file.name)

        description = describe_episode(episode, show_name, session_types)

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
            prefix=STAGED_PREFIX,
            suffix=video_ext,
        )
        os.close(fd)
        staged_output = Path(staged_name)

        try:
            logger.info(f"Adding metadata to {title}")

            ffmpeg_cmd = [
                "ffmpeg",
                "-nostdin",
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
            logger.error(f"Failed to process video {video_file}: {e}")
        finally:
            if staged_output.exists():
                try:
                    staged_output.unlink()
                except OSError:
                    pass

    _report_unknown_episodes(output_dir, season, expected)
    logger.info(f"Video processing complete. {len(processed_files)} files processed.")
    return processed_files
