"""
Cleanup Module
------------
This module provides functions to clean up and consolidate the data structure.
"""

import filecmp
import logging
import os
import shutil
import tempfile
from pathlib import Path
from typing import List, Optional, Tuple

logger = logging.getLogger(__name__)


def _planned_moves(data_dir: Path) -> List[Tuple[Path, Optional[Path]]]:
    """List every file of the old layout with its new place, or None if it has none."""
    courses_dir = data_dir / "courses"
    moves: List[Tuple[Path, Optional[Path]]] = []
    for kind in ("downloads", "plex"):
        old_dir = data_dir / kind
        for folder, subfolders, names in os.walk(old_dir):
            for name in names:
                old = Path(folder, name)
                course, *rest = old.relative_to(old_dir).parts
                moves.append((old, courses_dir.joinpath(course, kind, *rest) if rest else None))
            # A linked folder is not walked, so its files are not copied either.
            links = [Path(folder, name) for name in subfolders if Path(folder, name).is_symlink()]
            moves.extend((link, None) for link in links)
    for old in courses_dir.glob("*.json"):
        if old.is_file():
            moves.append((old, courses_dir / old.stem / old.name))
    return moves


def _copy_if_missing(old: Path, new: Path) -> bool:
    """Copy a file, but never over another one. Returns True if `new` now equals `old`."""
    if not os.path.lexists(new):
        os.makedirs(new.parent, exist_ok=True)
        # A copy that is cut off must not get the final name.
        fd, partial = tempfile.mkstemp(dir=new.parent, prefix=".cleanup-")
        os.close(fd)
        try:
            shutil.copy2(old, partial)
            os.replace(partial, new)
        except BaseException:
            os.remove(partial)
            raise
    return filecmp.cmp(old, new, shallow=False)


def _remove_old(files: List[Path], data_dir: Path) -> None:
    for old in files:
        old.unlink()
    for kind in ("downloads", "plex"):
        for folder, _, _ in os.walk(data_dir / kind, topdown=False):
            if not os.listdir(folder) and not os.path.islink(folder):
                os.rmdir(folder)


def consolidate_data_structure() -> bool:
    """
    Consolidate the data structure by moving everything to data/courses.

    An old file is removed only when the same file is in its new place.

    Returns:
        True if successful, False if a file could not be copied
    """
    base_dir = Path.cwd()
    data_dir = base_dir / "data"
    copied: List[Path] = []
    left: List[str] = []
    failed = False

    for old, new in _planned_moves(data_dir):
        name = old.relative_to(base_dir)
        if new is None:
            left.append(f"{name}: not in the folder of a course")
            continue
        try:
            if _copy_if_missing(old, new):
                copied.append(old)
            else:
                left.append(f"{name}: a different file is at {new.relative_to(base_dir)}")
        except OSError as e:
            failed = True
            left.append(f"{name}: could not be copied ({e})")

    print(f"\n{len(copied)} old files are now also in data/courses.")
    if left:
        print("These stay where they are:")
        for line in left:
            print(f"  {line}")

    if copied:
        print("Would you like to remove the old copies of the files in data/courses?")
        response = input("Enter 'y' to remove, any other key to keep them: ")
        if response.lower() == "y":
            _remove_old(copied, data_dir)
            print("Old copies removed.")
        else:
            print("Old copies kept.")

    if failed:
        print("\nNot all files were copied.")
        return False
    print("\nData structure consolidation complete.")
    return True


def run_cleanup() -> bool:
    """
    Run the cleanup process.

    Returns:
        True if successful, False otherwise
    """
    print("ThinkiPlex Data Structure Cleanup")
    print("================================")
    print("This will consolidate all data into the data/courses directory.")
    print("Each course will have its own directory with downloads, plex, and metadata.")
    print()

    # Confirm with the user
    response = input("Are you sure you want to continue? (y/n): ")
    if response.lower() != "y":
        print("Cleanup cancelled.")
        return False

    # Run the consolidation
    return consolidate_data_structure()
