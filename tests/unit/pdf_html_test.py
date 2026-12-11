from job_autoapply import pdf


def test_raw_html_of_the_text_is_shown_as_text_and_markdown_still_works():
    """Checks that a script or an image tag written by the LLM does not reach the page as markup."""
    # when
    page = pdf.build_html(cv_markdown='# Jane\n\n<script>alert(1)</script>\n\n- Cut time by >30% & more\n')

    # then
    assert '<script>alert' not in page
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in page
    assert '<h1>Jane</h1>' in page
    assert '<li>Cut time by &gt;30% &amp; more</li>' in page
