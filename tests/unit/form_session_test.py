import pytest
from playwright import sync_api

from job_autoapply import form_browser


class BrokenPage:
    """A page whose every call fails the way a closed browser does."""

    url = 'https://example.com/form'

    def evaluate(self, *args, **kwargs):
        raise sync_api.Error('page closed')


def test_playwright_error_before_the_click_becomes_a_form_error():
    """Checks that a browser error while preparing the submit fails one job, not the whole run."""
    # given
    session = form_browser.PlaywrightFormSession(page=BrokenPage())

    # when / then
    with pytest.raises(form_browser.FormError):
        session.submit()
