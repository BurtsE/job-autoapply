import json
import pathlib
import time

import httpx
import pytest

from job_autoapply import collectors, models, settings

PAGE = json.loads((pathlib.Path(__file__).parent.parent / 'data' / 'manatal_jobs.json').read_text(encoding='utf-8'))
BOARD = models.KnownBoard(source=models.SourceKind.MANATAL, slug='acme', company='Acme Staffing')


class FakeManatal:
    """Serve the saved page as every page of the list until the last page; remember every request."""

    def __init__(self, last_page: int = 1, status: int = 200):
        self.last_page = last_page
        self.status = status
        self.requests: list[httpx.Request] = []

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        page_number = int(request.url.params['page'])
        has_next = page_number < self.last_page
        return httpx.Response(self.status, json={**PAGE, 'next': 'https://next.example/' if has_next else None})


@pytest.fixture(autouse=True)
def no_request_pause(monkeypatch):
    monkeypatch.setattr(settings, 'MANATAL_REQUEST_PAUSE_SECONDS', 0)


def _collect(client: httpx.Client) -> list[models.Job]:
    return collectors.COLLECTORS[models.SourceKind.MANATAL](board=BOARD, client=client)


def test_manatal_jobs_are_parsed_into_jobs():
    """Checks the field mapping from the list answer to the common job model."""
    # when
    jobs = _collect(client=FakeManatal().client())

    # then
    first = jobs[0]
    assert first.key == 'manatal:Acme Staffing:RY75837R'
    assert first.title == 'Czech-Speaking Content Moderator | Portugal'
    assert first.location == 'Lisbon, Portugal'
    assert first.apply_url == 'https://www.careers-page.com/acme/job/RY75837R'
    assert first.published_at is None


def test_manatal_description_is_plain_text_without_tags_or_entities():
    """Checks that the HTML of the description becomes lines of text."""
    # when
    jobs = _collect(client=FakeManatal().client())

    # then
    lines = jobs[0].description.splitlines()
    assert lines[0] == 'About the Client'
    assert 'Location: Lisbon, Portugal' in lines
    assert 'Language Requirements: Czech (C2) & English (B2+)' in lines


def test_manatal_list_is_read_page_by_page_until_there_is_no_next_page(monkeypatch):
    """Checks that all pages are read up to the limit, because a board can hold more jobs than one page."""
    # given
    monkeypatch.setattr(settings, 'MANATAL_MAX_PAGES_PER_BOARD', 5)
    fake = FakeManatal(last_page=3)

    # when
    jobs = _collect(client=fake.client())

    # then
    assert [request.url.params['page'] for request in fake.requests] == ['1', '2', '3']
    assert len(jobs) == 6


def test_manatal_reading_stops_at_the_page_limit(monkeypatch):
    """Checks that a huge board cannot take the whole run."""
    # given
    monkeypatch.setattr(settings, 'MANATAL_MAX_PAGES_PER_BOARD', 2)
    fake = FakeManatal(last_page=50)

    # when
    _collect(client=fake.client())

    # then
    assert len(fake.requests) == 2


def test_manatal_list_asks_for_big_pages_so_a_board_takes_one_request():
    """Checks the page size, because the site blocks an address that sends many requests in a minute."""
    # given
    fake = FakeManatal()

    # when
    _collect(client=fake.client())

    # then
    assert fake.requests[0].url.params['page_size'] == '100'


def test_manatal_board_is_read_from_the_api_of_its_slug():
    """Checks the list address."""
    # given
    fake = FakeManatal()

    # when
    _collect(client=fake.client())

    # then
    assert fake.requests[0].url.path == '/api/v1.0/c/acme/jobs/'


def test_manatal_list_error_is_raised_so_the_run_logs_the_board():
    """Checks that a failing list raises, because the run skips such a board and logs it."""
    # when / then
    with pytest.raises(httpx.HTTPStatusError):
        _collect(client=FakeManatal(status=404).client())


def test_company_name_waits_before_every_request_so_the_site_does_not_block_the_address(monkeypatch):
    """Checks the pause before each name request, because adding boards from a seed list sends them back to back."""
    # given
    pause_seconds = 0.05
    monkeypatch.setattr(settings, 'MANATAL_REQUEST_PAUSE_SECONDS', pause_seconds)
    events = []
    monkeypatch.setattr(time, 'sleep', events.append)

    def respond(request):
        events.append('request')
        return httpx.Response(200, json={'name': 'Acme'})

    client = httpx.Client(transport=httpx.MockTransport(respond))

    # when
    names = [collectors.manatal.company_name(slug=slug, client=client) for slug in ('acme', 'globex')]

    # then
    assert names == ['Acme', 'Acme']
    assert events == [pause_seconds, 'request', pause_seconds, 'request']
