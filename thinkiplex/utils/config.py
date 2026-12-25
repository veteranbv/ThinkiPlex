"""
Configuration utilities for ThinkiPlex.

This module provides functions for loading, validating, and managing configuration.
"""

import os
import secrets
from pathlib import Path
from typing import Any, Dict, Optional

import yaml
from pydantic import ValidationError as PydanticValidationError

from .exceptions import ConfigError, ValidationError
from .logging import get_logger
from .schemas import ThinkiPlexConfig

logger = get_logger()


def _atomic_write_yaml(path: Path, data: Dict[str, Any], *, mode: int = 0o600) -> None:
    """Atomically write YAML configuration to disk with restricted permissions."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    # The order counts: the first session type that fits a lesson describes it.
    rendered = yaml.safe_dump(data, default_flow_style=False, sort_keys=False)
    tmp_path = target.parent / f".yaml.tmp-{os.getpid()}-{secrets.token_hex(8)}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW

    fd = os.open(tmp_path, flags, mode)
    try:
        try:
            os.fchmod(fd, mode)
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


def download_quality(course_config: Dict[str, Any]) -> str:
    """The quality of the videos of a course. Its option has two names."""
    for name in ("video_download_quality", "video_quality"):
        if course_config.get(name):
            return course_config[name]
    return "720p"


class Config:
    """Configuration manager for ThinkiPlex."""

    def __init__(self, config_file: str = "config/thinkiplex.yaml"):
        """Initialize the configuration manager.

        Args:
            config_file: Path to the configuration file

        Raises:
            ConfigError: If the configuration file cannot be loaded
            ValidationError: If the configuration is invalid
        """
        self.config_file = config_file
        self.config = self._load_config()
        self.validate_config()

    def _load_config(self) -> Dict[str, Any]:
        """Load configuration from YAML file or create default if not exists.

        Returns:
            Dictionary with loaded configuration

        Raises:
            ConfigError: If the configuration file cannot be loaded
            ValidationError: If the YAML root is not a mapping
        """
        if not os.path.exists(self.config_file):
            self._create_default_config()

        try:
            with open(self.config_file, "r", encoding="utf-8") as f:
                loaded = yaml.safe_load(f)
        except (yaml.YAMLError, IOError) as e:
            logger.error(f"Failed to load configuration: {e}")
            raise ConfigError(f"Failed to load configuration: {e}") from e

        if not isinstance(loaded, dict):
            raise ValidationError("Invalid configuration: root YAML document must be a mapping")
        return loaded

    def validate_config(self) -> None:
        """Validate the configuration against the schema.

        Raises:
            ValidationError: If the configuration is invalid
        """
        if not isinstance(self.config, dict):
            raise ValidationError("Invalid configuration: configuration must be a mapping")
        try:
            ThinkiPlexConfig(**self.config)
            logger.debug("Configuration validated successfully")
        except (PydanticValidationError, TypeError) as e:
            logger.error(f"Invalid configuration: {e}")
            raise ValidationError(f"Invalid configuration: {e}") from e

    def _create_default_config(self) -> None:
        """Create a default configuration file."""
        default_config = {
            "global": {
                "base_dir": os.getcwd(),
                "video_quality": "720p",
                "extract_audio": True,
                "audio_quality": 0,
                "audio_format": "mp3",
            },
            "courses": {
                "example-course": {
                    "course_link": "https://example.thinkific.com/courses/take/example-course",
                    "show_name": "Example Course",
                    "season": "01",
                    "video_quality": "720p",
                    "extract_audio": True,
                    "audio_quality": 0,
                    "audio_format": "mp3",
                }
            },
        }

        _atomic_write_yaml(Path(self.config_file), default_config, mode=0o600)

        print(
            f"Default configuration created at {self.config_file}. Please edit it with your course details."
        )

    def get(self, path: str, fallback: Any = None) -> Any:
        """Get a configuration value using dot notation.

        Args:
            path: Configuration path (e.g., "global.video_quality")
            fallback: Fallback value if path is not found

        Returns:
            Configuration value or fallback
        """
        if not path:
            return fallback

        parts = path.split(".")
        value: Any = self.config

        for part in parts:
            if isinstance(value, dict) and part in value:
                value = value[part]
            else:
                return fallback

        return value

    def get_course_config(self, course_name: str) -> Dict[str, Any]:
        """Get the configuration for a specific course.

        Args:
            course_name: Name of the course

        Returns:
            Dictionary with course configuration or empty dict if not found
        """
        if "courses" not in self.config or course_name not in self.config["courses"]:
            return {}

        # Start with a copy of the global settings
        course_config = self.config["global"].copy()

        # Override with course-specific settings
        course_config.update(self.config["courses"][course_name])

        return course_config

    def get_courses(self) -> Dict[str, Dict[str, Any]]:
        """Get all configured courses.

        Returns:
            Dictionary of course configurations
        """
        return self.config.get("courses", {})

    def set(self, path: str, value: Any) -> None:
        """Set a configuration value using dot notation.

        Args:
            path: Configuration path (e.g., "global.video_quality")
            value: Value to set

        Raises:
            ConfigError: If the path is empty or traverses a non-mapping value
        """
        if not path or any(not part for part in path.split(".")):
            raise ConfigError(f"Invalid configuration path: {path!r}")

        parts = path.split(".")
        config: Dict[str, Any] = self.config

        # Navigate to the parent of the target key
        for part in parts[:-1]:
            if part not in config:
                config[part] = {}
            elif not isinstance(config[part], dict):
                raise ConfigError(
                    f"Cannot traverse non-mapping key {part!r} in configuration path {path!r}"
                )
            config = config[part]

        # Set the value
        config[parts[-1]] = value

    def save(self) -> None:
        """Save the configuration to file atomically with 0600 permissions.

        Raises:
            ConfigError: If the configuration cannot be saved
            ValidationError: If the configuration is invalid
        """
        # Validate before touching disk
        self.validate_config()
        try:
            _atomic_write_yaml(Path(self.config_file), self.config, mode=0o600)
            logger.debug(f"Configuration saved to {self.config_file}")
        except (yaml.YAMLError, OSError) as e:
            logger.error(f"Failed to save configuration: {e}")
            raise ConfigError(f"Failed to save configuration: {e}") from e

    def get_path(self, path: str, fallback: Optional[str] = None) -> Path:
        """Get a path configuration value.

        Args:
            path: Configuration path (e.g., "global.base_dir")
            fallback: Fallback value if path is not found

        Returns:
            Path object
        """
        path_str = self.get(path, fallback=fallback)
        if path_str:
            return Path(path_str)

        if fallback:
            return Path(fallback)

        return Path()
