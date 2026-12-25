"""The course PDF must say where each file is and which files it lacks."""

from __future__ import annotations

import json
import re
import struct
import sys
import tempfile
import types
import zlib
from pathlib import Path
from unittest.mock import Mock

import pypdf
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from weasyprint import HTML

from thinkiplex.pdf import generator

with pytest.MonkeyPatch.context() as without_menu:
    # The command line needs this to start, but not to make a PDF.
    without_menu.setitem(sys.modules, "inquirer", types.SimpleNamespace(errors=None))
    from thinkiplex.main import generate_pdf


def write_pdf(path: Path, marker: str, pages: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    page = "<p style='break-after: page'>{} {}</p>"
    HTML(string="".join(page.format(marker, n + 1) for n in range(pages))).write_pdf(path)


def rewrite(path: Path, password: str = "") -> None:
    """Write a PDF again without compression, and with a password if there is one."""
    writer = pypdf.PdfWriter()
    writer.append_pages_from_reader(pypdf.PdfReader(path))
    if password:
        writer.encrypt(password, use_128bit=True)
    with open(path, "wb") as file:
        writer.write(file)


@pytest.fixture
def downloads(tmp_path, monkeypatch) -> Path:
    use_folder(tmp_path, monkeypatch)
    return tmp_path / "data/courses/demo/downloads"


def use_folder(folder: Path, patch: pytest.MonkeyPatch) -> None:
    class Config:
        def __init__(self, _file):
            self.config = {"global": {"base_dir": str(folder)}}

        def get_course_config(self, _course):
            return {"show_name": "Demo"}

    patch.chdir(folder)
    patch.setattr(generator, "Config", Config)


def read(folder: Path) -> tuple[list[str], dict[str, int], dict[str, int]]:
    """The text of every page, and the page of each title in the bookmarks and contents."""
    reader = pypdf.PdfReader(folder / "data/courses/demo/demo_resources.pdf")
    pages = [page.extract_text() for page in reader.pages]

    def walk(items) -> dict[str, int]:
        found: dict[str, int] = {}
        for item in items:
            if isinstance(item, list):
                found.update(walk(item))
            else:
                found[item.title] = reader.get_destination_page_number(item) + 1
        return found

    bookmarks = walk(reader.outline)
    contents = " ".join(pages[1 : min(bookmarks.values()) - 1])
    listed = re.findall(r"(\d+)\s*(File [A-Za-z]+)", contents)
    return pages, bookmarks, {title: int(page) for page, title in listed}


def test_contents_and_bookmarks_name_the_real_page(downloads, capsys):
    write_pdf(downloads / "1. one/1.a/file-x.pdf", "MARK-X", 4)
    write_pdf(downloads / "1. one/2.b/file-b.pdf", "MARK-B", 1)
    (downloads / "2. two/1.c").mkdir(parents=True)
    (downloads / "2. two/1.c/file-c.txt").write_text("MARK-C\n" * 150)
    write_pdf(downloads / "2. two/2.d/file-d.pdf", "MARK-D", 2)
    assert generate_pdf("demo") is True
    pages, bookmarks, contents = read(downloads.parents[3])
    first = [next(n for n, text in enumerate(pages, 1) if f"MARK-{x}" in text) for x in "XBCD"]
    assert list(contents.values()) == first
    assert first[:3] == [4, 8, 10] and first[3] > 11
    assert bookmarks == {"One": 3, "Two": 9, **contents}
    assert "not in the PDF" not in capsys.readouterr().out


def test_long_contents_count_their_own_pages(downloads):
    names = [f"{a}{b}" for a in "wxyz" for b in "abcdefghijklmno"]
    for number, name in enumerate(names):
        write_pdf(downloads / f"1. one/{number + 1}.x/file-{name}.pdf", f"MARK-{name}.", 1)
    assert generate_pdf("demo") is True
    pages, bookmarks, contents = read(downloads.parents[3])
    assert bookmarks["One"] > 3
    assert len(contents) == len(names)
    for name in names:
        page = contents[f"File {name.capitalize()}"]
        assert page == bookmarks[f"File {name.capitalize()}"]
        assert f"MARK-{name}." in pages[page - 1]


def test_chapters_have_their_name_and_their_own_files(downloads):
    """Also when two chapters or a chapter and a file have the same name."""
    write_pdf(downloads / "1. AWS-basics/1.a/aws-basics.pdf", "MARK-A", 1)
    write_pdf(downloads / "1. AWS-basics/2.b/file-b.pdf", "MARK-B", 1)
    write_pdf(downloads / "2. AWS-basics/1.c/file-c.pdf", "MARK-C", 1)
    write_pdf(downloads / "3. The end/1.d/file-d.pdf", "MARK-D", 1)
    assert generate_pdf("demo") is True
    reader = pypdf.PdfReader(downloads.parent / "demo_resources.pdf")

    def titles(items) -> list:
        return [titles(item) if isinstance(item, list) else item.title for item in items]

    assert titles(reader.outline) == [
        "AWS Basics", ["Aws Basics", "File B"], "AWS Basics", ["File C"], "The End", ["File D"],
    ]  # fmt: skip
    pages = [" ".join(page.extract_text().split()) for page in reader.pages]
    assert "AWS Basics" in pages[1] and "The End" in pages[1]
    assert "AWS Basics" in pages[2] and "The End" in pages[7]


def test_course_whose_name_cannot_be_a_folder_gets_a_pdf(downloads):
    write_pdf(downloads / "1. one/1.a/file-a.pdf", "MARK-A", 1)
    assert generate_pdf("demo-") is True
    assert "MARK-A" in "".join(read(downloads.parents[3])[0])
    assert [path.name for path in downloads.parents[1].iterdir()] == ["demo"]


def test_lesson_of_a_stopped_download_is_not_in_the_pdf(downloads, capsys):
    """Its files wait in a hidden folder until they are whole."""
    write_pdf(downloads / "1. one/1.a/file-x.pdf", "MARK-A", 1)
    waiting = downloads / "1. one/.partial"
    (waiting / "2.b").mkdir(parents=True)
    (waiting / "2.b/file-b.html").write_text("<p>MARK-B, half a les")
    (waiting / "2.b/file-c.pdf").write_bytes(b"%PDF-1.7\n1 0 obj")
    assert generate_pdf("demo") is True
    pages, bookmarks, _ = read(downloads.parents[3])
    assert "MARK-B" not in "".join(pages)
    assert list(bookmarks) == ["One", "File X"]
    assert "not in the PDF" not in capsys.readouterr().out


def picture(width: int, height: int) -> bytes:
    """A black PNG."""
    parts = {
        b"IHDR": struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0),
        b"IDAT": zlib.compress(bytes(width + 1) * height),
        b"IEND": b"",
    }
    chunks = (struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d)) for k, d in parts.items())
    return b"\x89PNG\r\n\x1a\n" + b"".join(chunks)


@pytest.mark.parametrize("folder, size", [("home", (1280, 720)), ("R&D #1 100% caf\u00e9", (600, 1800))])
def test_picture_of_the_course_is_on_the_cover(tmp_path, monkeypatch, folder, size):
    """Above the name and the date, which stay on the page."""
    (tmp_path / folder).mkdir()
    use_folder(tmp_path / folder, monkeypatch)
    course = tmp_path / folder / "data/courses/demo"
    write_pdf(course / "downloads/1. one/1.a/file-x.pdf", "MARK-X", 1)
    (course / "cover.png").write_bytes(picture(*size))
    assert generate_pdf("demo") is True
    cover, contents = pypdf.PdfReader(course / "demo_resources.pdf").pages[:2]
    assert (len(cover.images), len(contents.images)) == (1, 0)
    assert "Demo" in cover.extract_text() and "Generated on" in cover.extract_text()


@pytest.mark.parametrize(
    "name, shown",
    [
        ("AWS for Dr. McDonald's iOS team", "AWS for Dr. McDonald's iOS Team"),
        ("the way to R&D <basics> &amp; more", "The Way to R&D <basics> &amp; More"),
    ],
)
def test_name_of_the_course_keeps_its_letters(downloads, name, shown):
    write_pdf(downloads / "1. one/1.a/file-a.pdf", "MARK-A", 1)
    (downloads.parent / "demo.json").write_text(json.dumps({"course": {"name": name}}))
    assert generate_pdf("demo") is True
    pages = [" ".join(page.split()) for page in read(downloads.parents[3])[0]]
    assert shown in pages[0] and shown in pages[1] and shown.upper() in pages[2], pages[:3]


def test_a_second_course_has_its_own_chapter_names(downloads):
    other = downloads.parents[1] / "other"
    write_pdf(downloads / "1. Algebra/1.a/file-a.pdf", "MARK-A", 1)
    write_pdf(other / "downloads/1. Biology/1.a/file-b.pdf", "MARK-B", 1)
    maker = generator.PDFGenerator()
    maker.generate_course_pdf("demo")
    maker.generate_course_pdf("other")
    assert pypdf.PdfReader(other / "other_resources.pdf").outline[0].title == "Biology"


def test_nothing_is_left_behind(downloads, tmp_path, monkeypatch):
    (tmp_path / "temporary").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temporary"))
    write_pdf(downloads / "1. one/1.a/file-x.pdf", "MARK-X", 1)
    assert generate_pdf("demo") is True
    assert generate_pdf("mistyped") is False
    assert list((tmp_path / "temporary").iterdir()) == []
    assert [course.name for course in downloads.parents[1].iterdir()] == ["demo"]


@pytest.mark.parametrize(
    "kind, reason",
    [
        ("locked", "not been decrypted"),
        ("broken", "ended unexpectedly"),
        ("empty", "empty file"),
        ("no pages", "the file has no pages"),
        ("latin-1", "can't decode"),
    ],
)
def test_file_that_cannot_be_read_is_named(downloads, capsys, kind, reason):
    write_pdf(downloads / "1. one/1.a/file-x.pdf", "MARK-X", 1)
    write_pdf(downloads / "1. one/3.c/file-c.pdf", "MARK-C", 1)
    bad = downloads / "1. one/2.b/file-b.pdf"
    write_pdf(bad, "MARK-B", 2)
    if kind == "locked":
        rewrite(bad, password="secret")
    elif kind == "broken":
        bad.write_bytes(bad.read_bytes()[:200])
    elif kind == "empty":
        bad.write_bytes(b"")
    elif kind == "no pages":
        pypdf.PdfWriter().write(bad)
    else:
        bad = bad.with_suffix(".html")
        bad.write_bytes("<p>Caf\u00e9</p>".encode("latin-1"))
        bad.with_suffix(".pdf").unlink()
    assert generate_pdf("demo") is False
    lines = [x for x in capsys.readouterr().out.splitlines() if f"1. one/2.b/{bad.name}: " in x]
    assert len(lines) == 1 and reason in lines[0]
    pages, bookmarks, contents = read(downloads.parents[3])
    assert contents == {"File X": 4, "File C": 5}
    assert "MARK-C" in pages[4]


def test_error_without_a_message_is_named(downloads, capsys, monkeypatch):
    write_pdf(downloads / "1. one/1.a/file-x.pdf", "MARK-X", 1)
    (downloads / "1. one/1.a/file-y.txt").write_text("MARK-Y")
    monkeypatch.setattr(generator, "convert_text_to_pdf", Mock(side_effect=AssertionError))
    assert generate_pdf("demo") is False
    assert "1. one/1.a/file-y.txt: cannot be read (AssertionError)" in capsys.readouterr().out


def test_page_without_its_content_is_empty_like_in_a_viewer(downloads):
    path = downloads / "1. one/1.a/file-x.pdf"
    write_pdf(path, "MARK-X", 2)
    rewrite(path)
    path.write_bytes(re.sub(rb"/Contents \d+ 0 R", b"/Contents 99 0 R", path.read_bytes(), count=1))
    assert generate_pdf("demo") is True
    pages, _, contents = read(downloads.parents[3])
    assert contents == {"File X": 4}
    assert pages[3] == "" and "MARK-X 2" in pages[4]


def test_slides_are_fitted_on_the_paper_of_the_course(downloads):
    slides = pypdf.PdfWriter()
    for _ in range(2):
        slides.add_blank_page(960, 540)
    (downloads / "1. one/1.a").mkdir(parents=True)
    slides.write(downloads / "1. one/1.a/slides.pdf")
    write_pdf(downloads / "1. one/2.b/file-b.pdf", "MARK-B", 1)
    assert generate_pdf("demo") is True
    reader = pypdf.PdfReader(downloads.parents[3] / "data/courses/demo/demo_resources.pdf")
    sizes = [(round(page.mediabox.width), round(page.mediabox.height)) for page in reader.pages]
    assert sizes[3:5] == [(792, 612)] * 2 and (960, 540) not in sizes


def test_only_unreadable_files(downloads, capsys):
    bad = downloads / "1. one/1.a/file-x.pdf"
    bad.parent.mkdir(parents=True)
    bad.write_bytes(b"no pdf")
    assert generate_pdf("demo") is False
    assert "1. one/1.a/file-x.pdf: " in capsys.readouterr().out


def test_other_file_types_are_named_and_are_no_error(downloads, capsys):
    write_pdf(downloads / "1. one/1.a/file-x.pdf", "MARK-X", 1)
    for name in ("sheet.xlsx", ".DS_Store", ".download_tracking", "talk.mp4"):
        (downloads / "1. one/1.a" / name).write_bytes(b"x")
    assert generate_pdf("demo") is True
    out = capsys.readouterr().out
    assert "1. one/1.a/sheet.xlsx" in out
    assert ".DS_Store" not in out and ".download_tracking" not in out and "talk.mp4" not in out


@pytest.mark.parametrize(
    "name, title",
    [
        ("understanding-context.html", "Understanding Context"),
        ("troubleshooting-the-router.pdf", "Troubleshooting the Router"),
        ("q2jgdeessmmkkywkpvnz-handbook.pdf", "Handbook"),
        ("my_first_steps.pdf", "My First Steps"),
        ("intro_summary.md", "Intro"),
    ],
)
def test_titles_keep_their_words(downloads, name, title):
    write_pdf(downloads / f"1. one/1.a/{name}", "MARK-X", 1)
    if not name.endswith(".pdf"):
        (downloads / f"1. one/1.a/{name}").write_text("MARK-X")
    assert generate_pdf("demo") is True
    _, bookmarks, _ = read(downloads.parents[3])
    assert list(bookmarks) == ["One", title]


@pytest.mark.property
@settings(max_examples=12)
@given(st.lists(st.lists(st.integers(0, 3), min_size=1, max_size=3), min_size=1, max_size=3))
@example([[2, 1], [1]])
@example([[0, 3], [0], [1]])
def test_every_file_is_where_the_contents_say(modules):
    """Each number is the page count of a file. Files with 0 pages cannot be read."""
    with tempfile.TemporaryDirectory() as name, pytest.MonkeyPatch.context() as patch:
        folder = Path(name).resolve()
        use_folder(folder, patch)
        good: list[str] = []
        letters = iter("BCDEFGHIJ")
        for number, sizes in enumerate(modules, 1):
            for place, size in enumerate(sizes, 1):
                letter = next(letters)
                path = (
                    folder / f"data/courses/demo/downloads/{number}. m/{place}.l/file-{letter}.pdf"
                )
                write_pdf(path, f"MARK-{letter}", max(size, 1))
                if size:
                    good.append(letter)
                else:
                    path.write_bytes(b"no pdf")
        assert generate_pdf("demo") is all(size for sizes in modules for size in sizes)
        patch.chdir("/")
        if not good:
            return
        reader = pypdf.PdfReader(folder / "data/courses/demo/demo_resources.pdf")
        pages = [page.extract_text() for page in reader.pages]
        contents = {t[-1]: int(p) for p, t in re.findall(r"(\d+)\s*(File [A-Z])", pages[1])}
        assert contents == {
            letter: next(n for n, text in enumerate(pages, 1) if f"MARK-{letter} 1" in text)
            for letter in good
        }
