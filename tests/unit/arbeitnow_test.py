import httpx
import pytest

from job_autoapply import models, settings
from job_autoapply.collectors import arbeitnow


class FakeSleep:
    def __init__(self):
        self.pauses: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.pauses.append(seconds)


def _raw_job(slug: str) -> dict:
    return {
        'slug': slug,
        'company_name': 'Acme',
        'title': f'Engineer {slug}',
        'description': '&lt;p&gt;Build things.&lt;/p&gt;&lt;p&gt;Visa help.&lt;/p&gt;',
        'remote': True,
        'url': f'https://www.arbeitnow.com/jobs/{slug}',
        'tags': ['python'],
        'location': 'Berlin',
        'created_at': 1700000000,
    }


@pytest.fixture
def make_paged_client():
    """Build a client that serves the given pages; a page past the end is empty. Requested pages are recorded."""

    def _make_paged_client(pages: list[dict]) -> tuple[httpx.Client, list[str]]:
        requested_pages: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            page = int(request.url.params['page'])
            requested_pages.append(request.url.params['page'])
            if page > len(pages):
                return httpx.Response(200, json={'data': [], 'links': {'next': None}})
            return httpx.Response(200, json=pages[page - 1])

        return httpx.Client(transport=httpx.MockTransport(handler)), requested_pages

    return _make_paged_client


def test_arbeitnow_jobs_are_parsed_into_jobs(make_paged_client):
    """Checks the field mapping from the board response to the common job model."""
    # given
    client, _ = make_paged_client([{'data': [_raw_job('a')], 'links': {'next': None}}])

    # when
    jobs = arbeitnow.collect(client=client, sleep=FakeSleep())

    # then
    first = jobs[0]
    assert first.key == 'arbeitnow:Acme:a'
    assert first.source == models.SourceKind.ARBEITNOW
    assert first.location == 'Berlin; Remote'
    assert first.description == 'Build things.\nVisa help.'
    assert first.apply_url == 'https://www.arbeitnow.com/jobs/a/apply'
    assert first.published_at is not None


def test_arbeitnow_stops_on_an_empty_page(make_paged_client):
    """Checks that reading stops at an empty page, even if the response promises a next page."""
    # given
    client, requested_pages = make_paged_client(
        [
            {'data': [_raw_job('a')], 'links': {'next': 'page2'}},
            {'data': [], 'links': {'next': 'page3'}},
        ]
    )

    # when
    jobs = arbeitnow.collect(client=client, sleep=FakeSleep())

    # then
    assert [job.external_id for job in jobs] == ['a']
    assert requested_pages == ['1', '2']


def test_arbeitnow_stops_at_the_page_limit(make_paged_client, monkeypatch):
    """Checks that the page limit holds, so one run does not read the whole board."""
    # given
    monkeypatch.setattr(settings, 'ARBEITNOW_MAX_PAGES', 2)
    client, requested_pages = make_paged_client(
        [{'data': [_raw_job(str(page))], 'links': {'next': 'more'}} for page in range(5)]
    )

    # when
    jobs = arbeitnow.collect(client=client, sleep=FakeSleep())

    # then
    assert [job.external_id for job in jobs] == ['0', '1']
    assert requested_pages == ['1', '2']


def test_arbeitnow_stops_when_there_is_no_next_link(make_paged_client):
    """Checks that the last page ends reading without one more request."""
    # given
    client, requested_pages = make_paged_client(
        [
            {'data': [_raw_job('a')], 'links': {'next': 'page2'}},
            {'data': [_raw_job('b')], 'links': {}},
            {'data': [_raw_job('c')], 'links': {}},
        ]
    )

    # when
    jobs = arbeitnow.collect(client=client, sleep=FakeSleep())

    # then
    assert [job.external_id for job in jobs] == ['a', 'b']
    assert requested_pages == ['1', '2']


def test_arbeitnow_pauses_between_pages_but_not_before_the_first(make_paged_client, monkeypatch):
    """Checks the pause between requests, so the public API is not hit too fast."""
    # given
    monkeypatch.setattr(settings, 'ARBEITNOW_PAGE_PAUSE_SECONDS', 2.5)
    client, _ = make_paged_client(
        [
            {'data': [_raw_job('a')], 'links': {'next': 'page2'}},
            {'data': [_raw_job('b')], 'links': {'next': None}},
        ]
    )
    sleep = FakeSleep()

    # when
    arbeitnow.collect(client=client, sleep=sleep)

    # then
    assert sleep.pauses == [2.5]
