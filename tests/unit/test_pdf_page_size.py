"""Pages of unusual sizes are fitted on standard paper, whichever way they are turned."""

from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from pypdf import PdfReader, PdfWriter
from pypdf.annotations import Link
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, RectangleObject

from thinkiplex.pdf.converters import normalize_pdf_page_size

LETTER = (612, 792)


def write_page(path: Path, box: tuple, turned: int = 0, crop: tuple | None = None, content: str = "") -> Path:
    """Write a page with an A in its lower left and a B in its upper right corner, before it is turned."""
    writer = PdfWriter()
    page = writer.add_blank_page(100, 100)
    page.mediabox = RectangleObject(box)
    left, bottom, right, top = crop or box
    if crop:
        page.cropbox = RectangleObject(crop)
    page.rotate(turned)
    font = {"/Type": "/Font", "/Subtype": "/Type1", "/BaseFont": "/Helvetica"}
    fonts = DictionaryObject({NameObject("/F1"): dictionary(font)})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): fonts})
    text = "BT /F1 1 Tf 1 0 0 1 {} {} Tm ({}) Tj ET\n"
    stream = DecodedStreamObject()
    stream.set_data((text.format(left, bottom, "A") + text.format(right, top, "B") + content).encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    writer.add_annotation(0, Link(rect=(left, bottom, right, top), url="https://example.com/"))
    writer.write(path)
    return path


def dictionary(items: dict) -> DictionaryObject:
    return DictionaryObject({NameObject(key): NameObject(value) for key, value in items.items()})


def look(path: Path) -> tuple[tuple, dict[str, tuple]]:
    """The size of the first page, and where its letters are."""
    page = PdfReader(path).pages[0]
    found = {}

    def visit(text, matrix, text_matrix, _font, _size):
        x, y = text_matrix[4], text_matrix[5]
        a, b, c, d, e, f = matrix
        if text.strip():
            found[text.strip()] = (a * x + c * y + e, b * x + d * y + f)

    page.extract_text(visitor_text=visit)
    return (float(page.mediabox.width), float(page.mediabox.height)), found


def fit(path: Path, **options) -> Path:
    return normalize_pdf_page_size(path, path.with_name("fitted.pdf"), **options)


@pytest.mark.parametrize(
    "box, turned, paper, a, b",
    [
        ((0, 0, 300, 300), 0, LETTER, (15.3, 105.3), (596.7, 686.7)),
        ((0, 0, 960, 540), 0, (792, 612), (19.8, 94.39), (772.2, 517.61)),
        ((0, 0, 540, 960), 90, (792, 612), (19.8, 517.61), (772.2, 94.39)),
        ((0, 0, 540, 960), 270, (792, 612), (772.2, 94.39), (19.8, 517.61)),
        ((0, 0, 300, 300), 180, LETTER, (596.7, 686.7), (15.3, 105.3)),
        ((50, -20, 350, 280), 0, LETTER, (15.3, 105.3), (596.7, 686.7)),
        ((0, 0, 1275.5, 1650.25), 0, LETTER, (15.3, 19.93), (596.7, 772.07)),
    ],
)
def test_page_is_scaled_and_centered(tmp_path, box, turned, paper, a, b):
    size, found = look(fit(write_page(tmp_path / "page.pdf", box, turned)))
    assert size == paper
    assert found == {"A": pytest.approx(a, abs=0.05), "B": pytest.approx(b, abs=0.05)}


@pytest.mark.parametrize(
    "box, turned",
    [
        ((0, 0, *LETTER), 0),
        ((0, 0, *LETTER), 90),
        ((0, 0, 792, 612), 0),
        ((0, 0, 595, 842), 0),
        ((0, 0, 1190, 842), 0),
        ((0, 0, 600, 820), 0),
        ((0, 0, 820, 600), 0),
        ((30, 30, 625, 872), 0),
    ],
)
def test_page_on_standard_paper_stays_as_it_is(tmp_path, box, turned):
    path = write_page(tmp_path / "page.pdf", box, turned)
    fitted = fit(path)
    assert look(fitted) == look(path)
    assert PdfReader(fitted).pages[0].rotation == turned


def test_only_the_visible_part_counts(tmp_path):
    trimmed = write_page(tmp_path / "trimmed.pdf", (0, 0, 655, 902), crop=(30, 30, 625, 872))
    assert look(fit(trimmed)) == look(trimmed)
    cut = write_page(tmp_path / "cut.pdf", (0, 0, 900, 900), crop=(100, 200, 400, 500))
    size, found = look(fit(cut))
    assert size == LETTER and found["A"] == pytest.approx((15.3, 105.3))


def test_links_move_with_the_page(tmp_path):
    path = fit(write_page(tmp_path / "page.pdf", (0, 0, 540, 960), 90))
    (link,) = PdfReader(path).pages[0]["/Annots"]
    left, bottom, right, top = RectangleObject(link.get_object()["/Rect"])
    assert sorted([left, right]) == pytest.approx([19.8, 772.2], abs=0.05)
    assert sorted([bottom, top]) == pytest.approx([94.39, 517.61], abs=0.05)


def test_page_can_be_stretched(tmp_path):
    path = write_page(tmp_path / "page.pdf", (0, 0, 300, 300))
    _, found = look(fit(path, preserve_aspect_ratio=False))
    assert found == {"A": pytest.approx((15.3, 19.8)), "B": pytest.approx((596.7, 772.2))}


def test_standard_paper_can_be_fitted_too(tmp_path):
    path = write_page(tmp_path / "page.pdf", (0, 0, 842, 1190))
    assert look(fit(path))[0] == (842, 1190)
    assert look(fit(path, standard_sizes=False))[0] == LETTER


@pytest.mark.parametrize("end", ["%", "%x", "q Q %"])
def test_comment_at_the_end_of_a_page_does_not_hang(tmp_path, end):
    size, found = look(fit(write_page(tmp_path / "page.pdf", (0, 0, 300, 300), content=end)))
    assert size == LETTER and set(found) == {"A", "B"}


side = st.integers(min_value=200, max_value=50000).map(lambda tenths: tenths / 10)
offset = st.integers(min_value=-5000, max_value=5000).map(lambda tenths: tenths / 10)


@given(left=offset, bottom=offset, width=side, height=side, turned=st.sampled_from([0, 90, 180, 270]))
@example(left=0, bottom=0, width=612, height=792, turned=90)
@example(left=10, bottom=-20, width=540, height=960, turned=90)
def test_any_page_ends_up_whole_on_its_paper(tmp_path_factory, left, bottom, width, height, turned):
    path = write_page(
        tmp_path_factory.getbasetemp() / "any.pdf", (left, bottom, left + width, bottom + height), turned
    )
    before, after = look(path), look(fit(path))
    if turned in (90, 270):
        width, height = height, width
    if after == before:
        papers = [LETTER, (612, 1008), (792, 1224), (595, 842), (842, 1190), (420, 595)]
        assert any(
            abs(min(width, height) - short) < 0.06 * short and abs(max(width, height) - long) < 0.06 * long
            for short, long in papers
        )
        return
    (paper_width, paper_height), found = after
    assert (paper_width, paper_height) == (LETTER[::-1] if width > height else LETTER)
    (ax, ay), (bx, by) = found["A"], found["B"]
    # Centered, with its shape, and as large as it can be with a margin
    assert (ax + bx, ay + by) == pytest.approx((paper_width, paper_height), abs=0.1)
    assert abs(ax - bx) * height == pytest.approx(
        abs(ay - by) * width, rel=0.02, abs=0.1 * max(width, height)
    )
    assert max(abs(ax - bx) / paper_width, abs(ay - by) / paper_height) == pytest.approx(0.95, abs=0.001)
    # Turned the way it was shown
    assert (ax < bx, ay < by) == {
        0: (True, True),
        90: (True, False),
        180: (False, False),
        270: (False, True),
    }[turned]
