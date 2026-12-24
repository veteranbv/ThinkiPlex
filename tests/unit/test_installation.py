"""The installation guides and the package data lead to a program that starts."""

from __future__ import annotations

import ast
import re
import sys
from fnmatch import fnmatch
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
GUIDES = [REPO / "README.md", REPO / "DEVELOPMENT.md", *sorted((REPO / "docs").rglob("*.md"))]
MODULES = {"pyyaml": "yaml", "python-dotenv": "dotenv"}  # Where the two names differ.


@pytest.fixture
def pyproject():
    tomllib = pytest.importorskip("tomllib")
    return tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))


@pytest.mark.parametrize("guide", GUIDES, ids=lambda guide: guide.name)
def test_guide_can_be_followed(guide):
    text = guide.read_text(encoding="utf-8")
    # The name is free on PyPI, so anybody could put a package there.
    assert re.findall(r"pip install [^\n`]*\bthinkiplex\b", text, re.IGNORECASE) == []
    assert "yourusername" not in text
    for source in re.findall(r"^\s*cp (\S+) ", text, re.MULTILINE):
        assert (REPO / source).is_file(), source


def test_every_package_is_installed(pyproject):
    include = pyproject["tool"]["setuptools"]["packages"]["find"]["include"]
    folders = [file.parent.relative_to(REPO) for file in (REPO / "thinkiplex").rglob("__init__.py")]
    assert len(folders) > 5
    for folder in folders:
        assert any(fnmatch(".".join(folder.parts), pattern) for pattern in include), folder


def test_dependencies_are_the_packages_that_the_code_imports(pyproject):
    names = [re.split(r"[<>=~!\[ ]", entry)[0] for entry in pyproject["project"]["dependencies"]]
    imported = set()
    for file in (REPO / "thinkiplex").rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported |= {alias.name.split(".")[0] for alias in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                imported.add(node.module.split(".")[0])
    ours = imported - set(sys.stdlib_module_names) - {"thinkiplex"}
    assert sorted(MODULES.get(name, name) for name in names) == sorted(ours)
