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


def _planned_moves(data_dir: Path, unreadable: List[OSError]) -> List[Tuple[Path, Optional[Path]]]:
    """
    List every file of the old layout with its new place, or None if it has none.

    A folder that cannot be listed is added to `unreadable`.
    """
    courses_dir = data_dir / "courses"
    moves: List[Tuple[Path, Optional[Path]]] = []
    for kind in ("downloads", "plex"):
        old_dir = data_dir / kind
        if not os.path.lexists(old_dir):
            continue
        for folder, subfolders, names in os.walk(old_dir, onerror=unreadable.append):
            for name in names:
                old = Path(folder, name)
                course, *rest = old.relative_to(old_dir).parts
                moves.append((old, courses_dir.joinpath(course, kind, *rest) if rest else None))
            # A linked folder is not walked, so its files are not copied either.
            links = [Path(folder, name) for name in subfolders if Path(folder, name).is_symlink()]
            moves.extend((link, None) for link in links)
    if os.path.lexists(courses_dir):
        for _, _, names in os.walk(courses_dir, onerror=unreadable.append):
            old_files = [courses_dir / name for name in names if name.endswith(".json")]
            moves.extend((old, courses_dir / old.stem / old.name) for old in old_files)
            break
    return moves


def _file_id(path: Path) -> Optional[Tuple[int, int]]:
    """Identify the file behind a path, also through links."""
    try:
        status = os.stat(path)
    except OSError:
        return None
    return status.st_dev, status.st_ino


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
        True if successful, False if a file could not be read or copied
    """
    base_dir = Path.cwd()
    data_dir = base_dir / "data"
    copied: List[Path] = []
    left: List[str] = []
    unreadable: List[OSError] = []
    moves = _planned_moves(data_dir, unreadable)
    left.extend(
        f"{Path(e.filename).relative_to(base_dir)}: could not be read ({e.strerror})"
        for e in unreadable
    )
    failed = bool(unreadable)

    for old, new in moves:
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

    # A link in data/courses to an old file is no copy of it.
    linked = {_file_id(new) for _, new in moves if new}
    left.extend(
        f"{old.relative_to(base_dir)}: a link in data/courses leads to it"
        for old in copied
        if _file_id(old) in linked
    )
    copied = [old for old in copied if _file_id(old) not in linked]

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
