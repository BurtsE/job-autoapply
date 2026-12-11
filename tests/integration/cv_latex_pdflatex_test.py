import pathlib
import shutil

import pytest

from job_autoapply import cv_latex

LATEX_DIR = pathlib.Path(__file__).parent.parent / 'data' / 'latex'

pytestmark = pytest.mark.skipif(shutil.which('pdflatex') is None, reason='pdflatex is not installed')


class FailingFallback:
    def render(self, cv_markdown: str, output_path: pathlib.Path) -> None:
        raise AssertionError('the browser fallback was used')


def test_cv_is_compiled_into_a_pdf_with_pdflatex(tmp_path):
    """Checks that the generated document really compiles, so the converter output is valid LaTeX."""
    # given
    renderer = cv_latex.LatexCvRenderer(
        template_dir=LATEX_DIR,
        command='pdflatex -interaction=nonstopmode -halt-on-error',
        timeout_seconds=120,
        fallback=FailingFallback(),
    )
    cv_markdown = (LATEX_DIR / 'cv.md').read_text(encoding='utf-8')

    # when
    renderer.render(cv_markdown=cv_markdown, output_path=tmp_path / 'cv.pdf')

    # then
    assert (tmp_path / 'cv.pdf').read_bytes().startswith(b'%PDF')
