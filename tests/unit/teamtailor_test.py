import pathlib

import httpx
import pytest

from job_autoapply import collectors, models

FEED = (pathlib.Path(__file__).parent.parent / 'data' / 'teamtailor_jobs.rss').read_bytes()


class FakeTeamtailor:
    """Answer the feed of one career host; remember every request."""

    def __init__(self, status: int = 200):
        self.status = status
        self.requests: list[httpx.Request] = []

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.status, content=FEED)


def _collect(client: httpx.Client) -> list[models.Job]:
    return collectors.COLLECTORS[models.SourceKind.TEAMTAILOR](
        board=models.KnownBoard(source=models.SourceKind.TEAMTAILOR, slug='jobs.acme.example', company='Acme Bank'),
        client=client,
    )


def test_teamtailor_jobs_are_parsed_into_jobs():
    """Checks the field mapping from the feed items to the common job model."""
    # when
    jobs = _collect(client=FakeTeamtailor().client())

    # then
    first = jobs[0]
    assert first.key == 'teamtailor:Acme Bank:8845245'
    assert first.title == 'Senior Backend Engineer'
    assert first.apply_url == 'https://jobs.acme.example/jobs/8845245-senior-backend-engineer'
    assert first.location == 'Copenhagen, Denmark; Stockholm, Sweden'
    assert first.description == 'Build the platform.\nPython & SQL'
    assert first.published_at is not None


def test_teamtailor_board_is_read_from_the_feed_of_its_career_host():
    """Checks that the board slug is the career host, so a custom domain is read at its own address."""
    # given
    fake = FakeTeamtailor()

    # when
    _collect(client=fake.client())

    # then
    assert [str(request.url) for request in fake.requests] == ['https://jobs.acme.example/jobs.rss']


def test_teamtailor_item_without_a_job_id_in_its_link_is_skipped():
    """Checks that an item that has no numeric id cannot get a wrong key."""
    # when
    jobs = _collect(client=FakeTeamtailor().client())

    # then
    assert [job.external_id for job in jobs] == ['8845245', '8794741']


def test_teamtailor_job_without_locations_has_an_empty_location():
    """Checks that an empty location list gives an empty text, not an error."""
    # when
    jobs = _collect(client=FakeTeamtailor().client())

    # then
    assert jobs[1].location == ''
    assert jobs[1].published_at is None


def test_teamtailor_feed_error_is_raised_so_the_run_logs_the_board():
    """Checks that a failing feed raises, because the run skips such a board and logs it."""
    # when / then
    with pytest.raises(httpx.HTTPStatusError):
        _collect(client=FakeTeamtailor(status=404).client())
