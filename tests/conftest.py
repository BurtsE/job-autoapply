import pytest

from job_autoapply import models, settings


@pytest.fixture
def make_profile():
    """Build a profile; the lists a test does not care about are empty."""

    def _make_profile(**fields) -> models.Profile:
        defaults = {'roles': [], 'levels': [], 'locations': [], 'excluded_companies': [], 'target_companies': []}
        return models.Profile(**{**defaults, **fields})

    return _make_profile


@pytest.fixture(autouse=True)
def greenhouse_is_sent_by_the_server(monkeypatch):
    """Let the server send Greenhouse forms in tests, so the server stage has a source to work on."""
    monkeypatch.setattr(settings, 'AUTO_SUBMIT_SOURCES', ['greenhouse'])
