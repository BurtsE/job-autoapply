import contextlib
import html
import pathlib
import typing

import markdown
from playwright import sync_api

from . import browser

CSS_PATH = pathlib.Path(__file__).parent / 'cv.css'
PAGE_MARGIN = '12mm'

HTML_TEMPLATE = '<html><head><meta charset="utf-8"><style>{css}</style></head><body>{body}</body></html>'


class RenderError(Exception):
    pass


class CvRenderer(typing.Protocol):
    def render(self, cv_markdown: str, output_path: pathlib.Path) -> None: ...


def build_html(cv_markdown: str) -> str:
    """Render Markdown to a page; raw HTML in the text is shown as text, because the text comes from an LLM."""
    body = markdown.markdown(text=html.escape(cv_markdown, quote=False))
    return HTML_TEMPLATE.format(css=CSS_PATH.read_text(encoding='utf-8'), body=body)


class ChromiumCvRenderer:
    """Print CVs with the shared browser."""

    def __init__(self, browser: browser.LazyBrowser) -> None:
        self._browser = browser

    def render(self, cv_markdown: str, output_path: pathlib.Path) -> None:
        try:
            self._print(page_html=build_html(cv_markdown=cv_markdown), output_path=output_path)
        except sync_api.Error as error:
            raise RenderError(f"cannot render the pdf: {type(error).__name__}") from error

    def _print(self, page_html: str, output_path: pathlib.Path) -> None:
        """Print the page with JavaScript off and every network request blocked."""
        page = self._browser.launch().new_page(java_script_enabled=False)
        try:
            page.route('**/*', lambda route: route.abort())
            page.set_content(html=page_html)
            page.pdf(
                path=str(output_path),
                format='A4',
                margin={'top': PAGE_MARGIN, 'bottom': PAGE_MARGIN, 'left': PAGE_MARGIN, 'right': PAGE_MARGIN},
            )
        finally:
            with contextlib.suppress(sync_api.Error):
                page.close()
