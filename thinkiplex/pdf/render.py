"""Keep lesson markup from fetching files or network resources."""

from pathlib import Path
from typing import Any, Optional, Union

from weasyprint import HTML


class _PageAssets:
    """Only the generated cover has a resource, supplied by the caller."""

    _fail_on_errors = False  # WeasyPrint 70 checks this when skipping a blocked image.

    def __init__(self, cover: Optional[Path]) -> None:
        self.cover = cover

    def __call__(self, url: str) -> Any:
        cover = self.cover
        if url != "thinkiplex:cover" or not cover or cover.is_symlink() or not cover.is_file():
            raise ValueError("External PDF resource blocked")

        data = cover.read_bytes()
        try:
            from weasyprint.urls import URLFetcherResponse
        except ImportError:  # Older WeasyPrint releases use dictionaries.
            return {"string": data}
        return URLFetcherResponse(url, body=data)


def render_pdf(markup: str, output: Union[str, Path], cover: Optional[Path] = None) -> None:
    HTML(string=markup, url_fetcher=_PageAssets(cover)).write_pdf(output)
