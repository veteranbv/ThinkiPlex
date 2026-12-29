"""Exercise every HTML rendering path without using the network."""

from unittest.mock import patch

import pytest
from PIL import Image
from pypdf import PdfReader

from thinkiplex.pdf import converters, formatter


def test_pdf_markup_and_assets(tmp_path):
    name = 'A"<tag>&'
    output = tmp_path / "out.pdf"
    with patch("thinkiplex.pdf.render.HTML") as html:
        for suffix, convert in [
            ("txt", converters.convert_text_to_pdf),
            ("md", converters.convert_markdown_to_pdf),
            ("html", converters.convert_html_to_pdf),
        ]:
            source = tmp_path / f"{name}.{suffix}"
            source.write_text(name if suffix == "txt" else "body")
            convert(source, output)
        formatter.create_section_header(name, output, name)
        formatter.create_toc_page(
            [{"title": name, "level": 0}, {"title": name, "level": name, "page": name}],
            output,
            name,
            name,
        )
        formatter.create_cover_page(name, output, name)
    assert html.call_count == 6
    for call in html.call_args_list:
        markup = call.kwargs["string"]
        assert name not in markup and "A&quot;&lt;tag&gt;&amp;" in markup
        fetch = call.kwargs["url_fetcher"]
        for url in [
            source.as_uri(),
            "http://127.0.0.1/",
            "https://school.example/",
            "thinkiplex:cover",
        ]:
            with pytest.raises(ValueError):
                fetch(url)


def test_only_cover_can_use_selected_image(tmp_path):
    cover = tmp_path / "cover.png"
    Image.new("RGB", (10, 10), "blue").save(cover)
    pdf = tmp_path / "page.pdf"
    formatter.create_cover_page("Demo", pdf, course_image=str(cover))
    assert len(PdfReader(pdf).pages[0].images) == 1
    lesson = tmp_path / "page.html"
    lesson.write_text(f'<img src="{cover.as_uri()}"><img src="thinkiplex:cover">text')
    converters.convert_html_to_pdf(lesson, pdf)
    assert not PdfReader(pdf).pages[0].images
    alias = tmp_path / "alias.png"
    alias.symlink_to(cover)
    formatter.create_cover_page("Demo", pdf, course_image=str(alias))
    assert not PdfReader(pdf).pages[0].images
