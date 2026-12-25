#!/usr/bin/env python3
"""
ThinkiPlex Setup Wizard
-----------------------
This script guides users through setting up ThinkiPlex by creating a unified
configuration file that replaces the multiple config files in the old structure.
"""

import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

import inquirer
import yaml
from inquirer import errors

from thinkiplex.utils.config import _atomic_write_yaml, download_quality
from thinkiplex.utils.dotenv_writer import write_php_env_file
from thinkiplex.utils.paths import extract_course_slug, is_valid_thinkific_course_url


# Ensure the required directories exist
def ensure_dirs():
    """Create the required directories if they don't exist."""
    dirs = [
        "config",
        "data/courses",
        "logs",
    ]
    for d in dirs:
        os.makedirs(d, exist_ok=True)


# Load existing configuration if available
def load_existing_config():
    """Load existing configuration if available."""
    config_file = Path("config/thinkiplex.yaml")
    config = None
    if config_file.exists():
        with open(config_file, "r") as f:
            config = yaml.safe_load(f)
    config = config or {}
    # A section without any entry is None.
    config["global"] = config.get("global") or {
        "base_dir": str(Path.cwd()),
        "video_quality": "720p",
        "extract_audio": True,
        "audio_quality": 0,
        "audio_format": "mp3",
    }
    config["courses"] = config.get("courses") or {}
    return config


# Validate course link
def validate_course_link(answers, current):
    """Validate that the course link is a valid Thinkific URL."""
    if not current:
        return True  # Allow empty for now

    if not is_valid_thinkific_course_url(current):
        raise errors.ValidationError(
            "",
            reason="Please enter a valid Thinkific course URL (e.g., https://example.thinkific.com/courses/take/course-name)",
        )

    return True


# Get course name from URL
def get_course_name_from_url(url):
    """Extract course name from URL."""
    if not url:
        return ""

    try:
        return extract_course_slug(url)
    except ValueError:
        return ""


def _is_same_course(link, other):
    """Whether both links lead to the same course of the same school."""
    try:
        first, second = [
            (urlsplit(url).hostname, extract_course_slug(url)) for url in (link, other)
        ]
    except ValueError:
        return False
    return first == second


def validate_new_course(courses, link):
    """Refuse a course that has an entry. A new one would replace its cookie and settings."""
    validate_course_link({}, link)
    for name, course in courses.items():
        if link and _is_same_course(link, course.get("course_link", "")):
            raise errors.ValidationError(
                "",
                reason=f"This course is set up as {name}. Press Ctrl+C, start again and edit it.",
            )
    return True


def _free_name(name, courses):
    """The name, or name-2 and so on if another course has it, such as one of another school."""
    free, number = name, 2
    while free in courses:
        free, number = f"{name}-{number}", number + 1
    return free


def _ask(questions):
    """Ask the questions. Ctrl+C leaves the wizard, and nothing is saved."""
    answers = inquirer.prompt(questions)
    if answers is None:
        print("Nothing was changed.")
        sys.exit(130)
    return answers


# Main wizard function
def setup_wizard():
    """Run the setup wizard to configure ThinkiPlex."""
    print("ThinkiPlex Setup Wizard")
    print("======================")
    print("This wizard will help you configure ThinkiPlex for your courses.")
    print()
    print("TIP: To authenticate with Thinkific, follow these steps:")
    print("1. Open your Thinkific course in Chrome/Firefox and log in")
    print("2. Press F12 to open Developer Tools and go to the Network tab")
    print("3. Refresh the page")
    print("4. Find a request to 'courses/take/your-course-name'")
    print("5. Look for 'date' in request headers for Client Date value")
    print("6. Look for 'cookie' in request headers for Cookie Data value")
    print()

    # Ensure directories exist
    ensure_dirs()

    # Load existing configuration
    config = load_existing_config()

    # Global settings
    questions = [
        inquirer.List(
            "action",
            message="What would you like to do?",
            choices=[
                ("Configure a new course", "new"),
                ("Edit an existing course configuration", "edit"),
                ("Update global settings", "global"),
            ],
        ),
    ]

    answers = _ask(questions)

    if answers["action"] == "global":
        # Global settings
        global_questions = [
            inquirer.List(
                "video_quality",
                message="Default video quality to download:",
                choices=[
                    ("Original File", "Original File"),
                    ("1080p", "1080p"),
                    ("720p", "720p"),
                    ("540p", "540p"),
                    ("360p", "360p"),
                    ("224p", "224p"),
                ],
                default=config["global"].get("video_quality", "720p"),
            ),
            inquirer.Confirm(
                "extract_audio",
                message="Extract audio from videos by default?",
                default=config["global"].get("extract_audio", True),
            ),
            inquirer.List(
                "audio_quality",
                message="Default audio quality (0=best, 9=worst):",
                choices=[
                    ("0 (Best)", 0),
                    ("1", 1),
                    ("2", 2),
                    ("3", 3),
                    ("4", 4),
                    ("5", 5),
                    ("6", 6),
                    ("7", 7),
                    ("8", 8),
                    ("9 (Worst)", 9),
                ],
                default=config["global"].get("audio_quality", 0),
            ),
            inquirer.List(
                "audio_format",
                message="Default audio format:",
                choices=["mp3", "aac", "flac", "ogg"],
                default=config["global"].get("audio_format", "mp3"),
            ),
        ]

        global_answers = _ask(global_questions)

        # Update global settings
        config["global"].update(global_answers)

    elif answers["action"] == "edit":
        # Edit existing course
        if not config["courses"]:
            print("No courses configured yet. Please add a course first.")
            return

        course_choices = list(config["courses"].keys())
        edit_questions = [
            inquirer.List(
                "course",
                message="Which course would you like to edit?",
                choices=course_choices,
            ),
        ]

        edit_answers = _ask(edit_questions)
        selected_course = edit_answers["course"]
        course_config = config["courses"][selected_course]

        # Now edit this course
        edit_course_questions = [
            inquirer.Text(
                "course_link",
                message="Course link (leave empty to keep current):",
                default=course_config.get("course_link", ""),
            ),
            inquirer.Text(
                "show_name",
                message="Show name for Plex:",
                default=course_config.get("show_name", ""),
            ),
            inquirer.Text(
                "season",
                message="Season number:",
                default=course_config.get("season", "01"),
            ),
            inquirer.List(
                "video_quality",
                message="Video quality to download:",
                choices=[
                    ("Original File", "Original File"),
                    ("1080p", "1080p"),
                    ("720p", "720p"),
                    ("540p", "540p"),
                    ("360p", "360p"),
                    ("224p", "224p"),
                ],
                default=download_quality({**config["global"], **course_config}),
            ),
            inquirer.Confirm(
                "extract_audio",
                message="Extract audio from videos:",
                default=course_config.get(
                    "extract_audio", config["global"].get("extract_audio", True)
                ),
            ),
            inquirer.Text(
                "client_date",
                message="Client date (from browser network request 'date' header):",
                default=course_config.get("client_date", ""),
            ),
            inquirer.Text(
                "cookie_data",
                message="Cookie data (from browser network request 'cookie' header):",
                default=course_config.get("cookie_data", ""),
            ),
        ]

        course_answers = _ask(edit_course_questions)

        # Only update if link is provided
        if course_answers["course_link"]:
            course_config["course_link"] = course_answers["course_link"]

        # Update other settings
        course_config["show_name"] = course_answers["show_name"]
        course_config["season"] = course_answers["season"]
        course_config["video_quality"] = course_answers["video_quality"]
        course_config["extract_audio"] = course_answers["extract_audio"]
        course_config["client_date"] = course_answers["client_date"]
        course_config["cookie_data"] = course_answers["cookie_data"]
        course_config.pop("video_download_quality", None)  # It would win over the answer.

        # Update the course in the config
        config["courses"][selected_course] = course_config

    else:  # New course
        # Get course details
        course_questions = [
            inquirer.Text(
                "course_link",
                message="Course link (e.g., https://example.thinkific.com/courses/take/course-name):",
                validate=lambda _, link: validate_new_course(config["courses"], link),
            ),
            inquirer.Text(
                "show_name",
                message="Show name for Plex:",
                default=lambda answers: get_course_name_from_url(answers["course_link"])
                .replace("-", " ")
                .title(),
            ),
            inquirer.Text(
                "season",
                message="Season number:",
                default="01",
            ),
            inquirer.List(
                "video_quality",
                message="Video quality to download:",
                choices=[
                    ("Original File", "Original File"),
                    ("1080p", "1080p"),
                    ("720p", "720p"),
                    ("540p", "540p"),
                    ("360p", "360p"),
                    ("224p", "224p"),
                ],
                default=download_quality(config["global"]),
            ),
            inquirer.Confirm(
                "extract_audio",
                message="Extract audio from videos:",
                default=config["global"].get("extract_audio", True),
            ),
            inquirer.Text(
                "client_date",
                message="Client date (from browser network request 'date' header):",
                default="",
            ),
            inquirer.Text(
                "cookie_data",
                message="Cookie data (from browser network request 'cookie' header):",
                default="",
            ),
        ]

        course_answers = _ask(course_questions)

        # Extract the course name from the URL to use as a key
        course_name = get_course_name_from_url(course_answers["course_link"])
        if not course_name:
            course_name = course_answers["show_name"].lower().replace(" ", "-")
        course_name = _free_name(course_name, config["courses"])

        # Add the course to the config
        config["courses"][course_name] = course_answers
        print(f"\nAdded course with identifier: {course_name}")
        print("Use this identifier when running commands like:")
        print(f"  thinkiplex --course {course_name}")

    # Save the configuration atomically with 0600 permissions
    _atomic_write_yaml(Path("config/thinkiplex.yaml"), config, mode=0o600)

    print("\nConfiguration saved to config/thinkiplex.yaml")
    
    if answers["action"] == "new":
        print("\nYou can now process your course with:")
        print(f"  thinkiplex --course {course_name}")
    elif answers["action"] == "edit":
        course_name = edit_answers["course"]
        print("\nYou can now process your updated course with:")
        print(f"  thinkiplex --course {course_name}")

    # Create PHP environment file if needed
    if answers["action"] == "new" or answers["action"] == "edit":
        # Get the appropriate course identifier
        if answers["action"] == "new":
            selected_course = course_name  # Use the extracted course name
        else:
            selected_course = edit_answers["course"]
            
        course_config = config["courses"][selected_course]

        # Create PHP environment file
        write_php_env_file(
            Path("config/php_downloader.env"),
            course_link=course_config.get("course_link", ""),
            client_date=course_config.get("client_date", ""),
            cookie_data=course_config.get("cookie_data", ""),
            video_quality=download_quality(course_config),
            header_comment=f"Generated by ThinkiPlex Setup Wizard on {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        )

        print("PHP downloader environment file created at config/php_downloader.env")

    print("\nSetup complete! You can now run ThinkiPlex with:")
    print("  python -m thinkiplex")
    print("Or to select a specific course:")
    print("  python -m thinkiplex --course <course-name>")


if __name__ == "__main__":
    try:
        setup_wizard()
    except KeyboardInterrupt:
        print("\nSetup cancelled.")
        sys.exit(1)
