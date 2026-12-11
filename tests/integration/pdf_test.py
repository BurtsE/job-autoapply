import pytest

from job_autoapply import browser, pdf


@pytest.mark.chromium
def test_cv_is_rendered_to_a_pdf_file(tmp_path):
    """Checks that the real browser makes a PDF, and that the browser can be closed."""
    # given
    lazy_browser = browser.LazyBrowser()
    renderer = pdf.ChromiumCvRenderer(browser=lazy_browser)
    output_path = tmp_path / 'cv.pdf'

    # when
    renderer.render(cv_markdown='# Jane Doe\n\njane@example.com\n\n## Skills\n\n- Python\n', output_path=output_path)
    lazy_browser.close()

    # then
    assert output_path.read_bytes().startswith(b'%PDF')


@pytest.mark.chromium
def test_pdf_page_makes_no_network_request(tmp_path, form_server):
    """Checks that an image or script link written by the LLM is never fetched when the PDF is printed."""
    # given
    lazy_browser = browser.LazyBrowser()
    renderer = pdf.ChromiumCvRenderer(browser=lazy_browser)
    tracker_url = form_server.url('tracker.png')
    cv_markdown = f'# Jane Doe\n\n![x]({tracker_url})\n\n<img src="{tracker_url}"><script src="{tracker_url}"></script>\n'

    # when
    try:
        renderer.render(cv_markdown=cv_markdown, output_path=tmp_path / 'cv.pdf')
    finally:
        lazy_browser.close()

    # then
    assert (tmp_path / 'cv.pdf').read_bytes().startswith(b'%PDF')
    assert form_server.gets == []
