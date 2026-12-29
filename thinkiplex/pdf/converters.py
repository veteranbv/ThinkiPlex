"""
Converters for different file types to PDF.

This module provides functions to convert various file types to PDF format.
"""

import os
import tempfile
from html import escape
from pathlib import Path
from typing import Optional, Tuple, Union

import markdown
import pypdf

from ..utils.logging import get_logger
from ..utils.paths import apply_media_permissions
from .render import render_pdf

logger = get_logger()


def normalize_pdf_page_size(
    pdf_file: Union[str, Path], 
    output_file: Optional[Union[str, Path]] = None,
    target_size: Tuple[float, float] = (8.5*72, 11*72),  # Letter size in points
    preserve_aspect_ratio: bool = True,
    standard_sizes: bool = True
) -> Path:
    """
    Normalize the page size of a PDF file to make all pages consistent.
    
    Args:
        pdf_file: Path to the PDF file
        output_file: Path to save the normalized PDF file (optional)
        target_size: Target page size in points (width, height)
        preserve_aspect_ratio: Whether to preserve aspect ratio when resizing
        standard_sizes: Whether to detect and preserve standard paper sizes
        
    Returns:
        Path to the normalized PDF file
    """
    pdf_file = Path(pdf_file)
    
    if not pdf_file.exists():
        raise FileNotFoundError(f"PDF file not found: {pdf_file}")
    
    target = Path(output_file) if output_file is not None else None
    staged = None

    # Standard paper sizes in points (width, height)
    standard_paper_sizes = {
        # US sizes
        'letter': (8.5*72, 11*72),        # 8.5 x 11 inches
        'legal': (8.5*72, 14*72),         # 8.5 x 14 inches
        'tabloid': (11*72, 17*72),        # 11 x 17 inches
        # ISO A sizes
        'a4': (595, 842),                 # 210 x 297 mm
        'a3': (842, 1190),                # 297 x 420 mm
        'a5': (420, 595),                 # 148 x 210 mm
    }
        
    try:
        # Open the input PDF
        with open(pdf_file, 'rb') as f:
            reader = pypdf.PdfReader(f)
            writer = pypdf.PdfWriter()

            for page in reader.pages:
                # The part that a viewer shows, turned the way it shows it
                box = page.cropbox
                turn = pypdf.Transformation().rotate(-page.rotation)
                xs, ys = zip(*(turn.apply_on(corner) for corner in (box.lower_left, box.upper_right)))
                width, height = round(max(xs) - min(xs), 2), round(max(ys) - min(ys), 2)

                # Wide pages go on wide paper
                target_width, target_height = target_size
                if (width > height) != (target_width > target_height):
                    target_width, target_height = target_height, target_width

                # Keep pages on standard paper (1% tolerance) and close to the target (5%)
                papers = standard_paper_sizes.values() if standard_sizes else ()
                if any(
                    abs(min(width, height) - short) <= 0.01 * short
                    and abs(max(width, height) - long) <= 0.01 * long
                    for short, long in papers
                ) or (
                    abs(width - target_width) <= 0.05 * target_width
                    and abs(height - target_height) <= 0.05 * target_height
                ):
                    writer.add_page(page)
                    continue

                # Scale to 95% of the paper, which leaves a small margin, and center
                scale_x, scale_y = 0.95 * target_width / width, 0.95 * target_height / height
                if preserve_aspect_ratio:
                    scale_x = scale_y = min(scale_x, scale_y)
                writer.add_blank_page(target_width, target_height).merge_transformed_page(
                    page,
                    turn.translate(-min(xs), -min(ys))
                    .scale(scale_x, scale_y)
                    .translate(
                        (target_width - width * scale_x) / 2, (target_height - height * scale_y) / 2
                    ),
                )

            with tempfile.NamedTemporaryFile(
                dir=target.parent if target else None, suffix=".pdf", delete=False
            ) as out_f:
                staged = Path(out_f.name)
                writer.write(out_f)

        if not staged.stat().st_size:
            raise OSError("PDF writer produced an empty file")
        if target is None:
            result = staged
            staged = None
            return result
        apply_media_permissions(staged, target, pdf_file)
        os.replace(staged, target)
        return target
    except Exception as e:
        logger.error(f"Error normalizing PDF page size: {e}")
        return pdf_file
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def _css_string(value: str) -> str:
    """Hex escapes also keep literal HTML end tags out of the style element."""
    return "".join(f"\\{ord(char):x} " for char in value)


def convert_markdown_to_pdf(
    markdown_file: Union[str, Path], output_file: Optional[Union[str, Path]] = None
) -> Path:
    """
    Convert a markdown file to PDF.

    Args:
        markdown_file: Path to the markdown file
        output_file: Path to save the PDF file (optional)

    Returns:
        Path to the generated PDF file
    """
    markdown_file = Path(markdown_file)

    if not markdown_file.exists():
        raise FileNotFoundError(f"Markdown file not found: {markdown_file}")

    # If output file is not specified, use the same name with .pdf extension
    if output_file is None:
        output_file = markdown_file.with_suffix(".pdf")
    else:
        output_file = Path(output_file)

    # Read markdown content
    with open(markdown_file, "r", encoding="utf-8") as f:
        md_content = f.read()

    # Convert markdown to HTML
    html_content = markdown.markdown(
        md_content,
        extensions=[
            "markdown.extensions.tables",
            "markdown.extensions.fenced_code",
            "markdown.extensions.toc",
            "markdown.extensions.nl2br",
        ],
    )

    # Add basic styling
    styled_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <title>{escape(markdown_file.stem)}</title>
        <style>
            body {{
                font-family: Arial, sans-serif;
                line-height: 1.6;
                margin: 2em;
                font-size: 12pt;
            }}
            h1, h2, h3, h4, h5, h6 {{
                margin-top: 1.5em;
                margin-bottom: 0.5em;
                page-break-after: avoid;
            }}
            h1 {{
                font-size: 24pt;
                border-bottom: 1px solid #ddd;
                padding-bottom: 0.3em;
            }}
            h2 {{
                font-size: 20pt;
                border-bottom: 1px solid #eee;
                padding-bottom: 0.2em;
            }}
            h3 {{ font-size: 16pt; }}
            h4 {{ font-size: 14pt; }}
            p, ul, ol, table {{
                margin-bottom: 1em;
            }}
            pre {{
                background-color: #f5f5f5;
                padding: 1em;
                border-radius: 5px;
                overflow-x: auto;
                font-size: 10pt;
            }}
            code {{
                background-color: #f5f5f5;
                padding: 0.2em 0.4em;
                border-radius: 3px;
                font-size: 10pt;
            }}
            blockquote {{
                border-left: 4px solid #ddd;
                padding-left: 1em;
                color: #666;
                margin-left: 0;
            }}
            table {{
                border-collapse: collapse;
                width: 100%;
            }}
            table, th, td {{
                border: 1px solid #ddd;
            }}
            th, td {{
                padding: 0.5em;
                text-align: left;
            }}
            th {{
                background-color: #f5f5f5;
            }}
            img {{
                max-width: 100%;
                height: auto;
            }}
            @page {{
                size: letter;
                margin: 2cm;
                @top-center {{
                    content: "{_css_string(markdown_file.stem)}";
                    font-size: 9pt;
                    color: #7f8c8d;
                    font-style: italic;
                    border-bottom: 1px solid #ecf0f1;
                    padding-bottom: 0.3em;
                    margin-bottom: 1em;
                    font-family: Arial, sans-serif;
                }}
                @bottom-center {{
                    content: counter(page);
                    font-size: 10pt;
                    font-family: Arial, sans-serif;
                }}
                @bottom-right {{
                    content: "Generated with ThinkiPlex";
                    font-size: 8pt;
                    color: #95a5a6;
                    font-family: Arial, sans-serif;
                }}
            }}
        </style>
    </head>
    <body>
        {html_content}
    </body>
    </html>
    """

    # Convert HTML to PDF
    try:
        render_pdf(styled_html, output_file)
        logger.info(f"Converted markdown to PDF: {output_file}")
        return output_file
    except Exception as e:
        logger.error(f"Error converting markdown to PDF: {e}")
        raise


def convert_html_to_pdf(
    html_file: Union[str, Path], output_file: Optional[Union[str, Path]] = None
) -> Path:
    """
    Convert an HTML file to PDF.

    Args:
        html_file: Path to the HTML file
        output_file: Path to save the PDF file (optional)

    Returns:
        Path to the generated PDF file
    """
    html_file = Path(html_file)

    if not html_file.exists():
        raise FileNotFoundError(f"HTML file not found: {html_file}")

    # If output file is not specified, use the same name with .pdf extension
    if output_file is None:
        output_file = html_file.with_suffix(".pdf")
    else:
        output_file = Path(output_file)

    # Read HTML content
    with open(html_file, "r", encoding="utf-8") as f:
        html_content = f.read()

    # Create a simple HTML wrapper with styling
    styled_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <title>{escape(html_file.stem)}</title>
        <style>
            body {{
                font-family: Arial, sans-serif;
                line-height: 1.6;
                margin: 2em;
                font-size: 12pt;
            }}
            h1, h2, h3, h4, h5, h6 {{
                margin-top: 1.5em;
                margin-bottom: 0.5em;
            }}
            p, ul, ol, table {{
                margin-bottom: 1em;
            }}
            img {{
                max-width: 100%;
                height: auto;
            }}
            @page {{
                size: letter;
                margin: 2cm;
                @top-center {{
                    content: "{_css_string(html_file.stem)}";
                    font-size: 9pt;
                    color: #7f8c8d;
                    font-style: italic;
                    border-bottom: 1px solid #ecf0f1;
                    padding-bottom: 0.3em;
                    margin-bottom: 1em;
                    font-family: Arial, sans-serif;
                }}
                @bottom-center {{
                    content: counter(page);
                    font-size: 10pt;
                    font-family: Arial, sans-serif;
                }}
                @bottom-right {{
                    content: "Generated with ThinkiPlex";
                    font-size: 8pt;
                    color: #95a5a6;
                    font-family: Arial, sans-serif;
                }}
            }}
        </style>
    </head>
    <body>
        {html_content}
    </body>
    </html>
    """

    # Convert HTML to PDF
    try:
        render_pdf(styled_html, output_file)
        logger.info(f"Converted HTML to PDF: {output_file}")
        return output_file
    except Exception as e:
        logger.error(f"Error converting HTML to PDF: {e}")
        raise


def convert_text_to_pdf(
    text_file: Union[str, Path], output_file: Optional[Union[str, Path]] = None
) -> Path:
    """
    Convert a text file to PDF.

    Args:
        text_file: Path to the text file
        output_file: Path to save the PDF file (optional)

    Returns:
        Path to the generated PDF file
    """
    text_file = Path(text_file)

    if not text_file.exists():
        raise FileNotFoundError(f"Text file not found: {text_file}")

    # If output file is not specified, use the same name with .pdf extension
    if output_file is None:
        output_file = text_file.with_suffix(".pdf")
    else:
        output_file = Path(output_file)

    # Read text content
    with open(text_file, "r", encoding="utf-8") as f:
        text_content = f.read()

    # Convert text to HTML
    html_content = f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="utf-8">
        <title>{escape(text_file.stem)}</title>
        <style>
            body {{
                font-family: monospace;
                line-height: 1.6;
                margin: 2em;
                white-space: pre-wrap;
                font-size: 11pt;
            }}
            @page {{
                size: letter;
                margin: 2cm;
                @top-center {{
                    content: "{_css_string(text_file.stem)}";
                    font-size: 9pt;
                    color: #7f8c8d;
                    font-style: italic;
                    border-bottom: 1px solid #ecf0f1;
                    padding-bottom: 0.3em;
                    margin-bottom: 1em;
                    font-family: Arial, sans-serif;
                }}
                @bottom-center {{
                    content: counter(page);
                    font-size: 10pt;
                    font-family: Arial, sans-serif;
                }}
                @bottom-right {{
                    content: "Generated with ThinkiPlex";
                    font-size: 8pt;
                    color: #95a5a6;
                    font-family: Arial, sans-serif;
                }}
            }}
        </style>
    </head>
    <body>
        {escape(text_content)}
    </body>
    </html>
    """

    # Convert HTML to PDF
    try:
        render_pdf(html_content, output_file)
        logger.info(f"Converted text to PDF: {output_file}")
        return output_file
    except Exception as e:
        logger.error(f"Error converting text to PDF: {e}")
        raise


def count_pages(pdf_file: Union[str, Path]) -> int:
    """Count the pages of a PDF file."""
    with open(pdf_file, "rb") as f:
        return len(pypdf.PdfReader(f).pages)


def merge_pdfs(pdf_files: list[Union[str, Path]], output_file: Union[str, Path]) -> Path:
    """
    Merge multiple PDF files into a single PDF.

    Args:
        pdf_files: List of paths to PDF files
        output_file: Path to save the merged PDF file

    Returns:
        Path to the merged PDF file

    Raises:
        Exception: If one of the files is missing or cannot be read
    """
    output_file = Path(output_file)

    merger = pypdf.PdfWriter()

    # Add each PDF file to the merger
    for pdf_file in pdf_files:
        merger.append(str(pdf_file))

    # Write the merged PDF to the output file
    try:
        merger.write(str(output_file))
        merger.close()
        logger.info(f"Merged {len(pdf_files)} PDF files into: {output_file}")
        return output_file
    except Exception as e:
        logger.error(f"Error merging PDF files: {e}")
        raise
