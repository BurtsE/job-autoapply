import json
import pathlib

import httpx
import pytest

from job_autoapply import collectors, models

POSTINGS = json.loads((pathlib.Path(__file__).parent.parent / 'data' / 'pinpoint_postings.json').read_text(encoding='utf-8'))
BOARD = models.KnownBoard(source=models.SourceKind.PINPOINT, slug='acme', company='Acme')


class FakePinpoint:
    """Answer the postings list of one board; remember every request."""

    def __init__(self, status: int = 200):
        self.status = status
        self.requests: list[httpx.Request] = []

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, json=POSTINGS)


def _collect(client: httpx.Client) -> list[models.Job]:
    return collectors.COLLECTORS[models.SourceKind.PINPOINT](board=BOARD, client=client)


def test_pinpoint_jobs_are_parsed_into_jobs():
    """Checks the field mapping from the postings list to the common job model."""
    # when
    jobs = _collect(client=FakePinpoint().client())

    # then
    first = jobs[0]
    assert first.key == 'pinpoint:Acme:610925'
    assert first.title == 'Senior Technical Success Engineer'
    assert first.apply_url == 'https://acme.pinpointhq.com/en/postings/6fc547ee-7139-41eb-92c8-add28d89e8c5'
    assert first.published_at is None


def test_pinpoint_location_joins_city_office_and_remote_workplace_without_repeats():
    """Checks that a remote job keeps its city and says it is remote, because the location rules look for the word."""
    # when
    jobs = _collect(client=FakePinpoint().client())

    # then
    assert [job.location for job in jobs] == ['London; Remote', 'Berlin; Berlin office']


def test_pinpoint_description_joins_the_sections_with_their_headers_as_plain_text():
    """Checks that the requirements and the benefits are not lost, and the block comments of the HTML are dropped."""
    # when
    jobs = _collect(client=FakePinpoint().client())

    # then
    lines = jobs[0].description.splitlines()
    assert lines[0].startswith("Hi")
    assert lines[lines.index("What you'll do") + 1].startswith('Build AI workflows')
    assert "What you'll bring" in lines
    assert 'What we offer' in lines
    assert not any('<' in line for line in lines)


def test_pinpoint_board_is_read_from_the_postings_list_of_its_subdomain():
    """Checks the list address."""
    # given
    fake = FakePinpoint()

    # when
    _collect(client=fake.client())

    # then
    assert [str(request.url) for request in fake.requests] == ['https://acme.pinpointhq.com/postings.json']


def test_pinpoint_list_error_is_raised_so_the_run_logs_the_board():
    """Checks that a failing list raises, because the run skips such a board and logs it."""
    # when / then
    with pytest.raises(httpx.HTTPStatusError):
        _collect(client=FakePinpoint(status=404).client())
