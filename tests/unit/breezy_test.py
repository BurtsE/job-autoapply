import pathlib

import httpx
import pytest

from job_autoapply import collectors, models

DATA_DIR = pathlib.Path(__file__).parent.parent / 'data'
JOBS = (DATA_DIR / 'breezy_jobs.json').read_text(encoding='utf-8')
JOB_PAGE = (DATA_DIR / 'breezy_job.html').read_text(encoding='utf-8')
BOARD = models.KnownBoard(source=models.SourceKind.BREEZY, slug='acme', company='Acme')


@pytest.fixture
def profile(make_profile) -> models.Profile:
    return make_profile(
        title_keywords=['tester', 'devops'],
        title_stop_words=['manager'],
        locations=[models.Location(country='Greece')],
    )


class FakeBreezy:
    """Serve the saved list and job page of one board; remember every request."""

    def __init__(self, failing_paths: tuple[str, ...] = ()):
        self.failing_paths = failing_paths
        self.requests: list[httpx.Request] = []

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path in self.failing_paths:
            return httpx.Response(500)
        if request.url.path == '/json':
            return httpx.Response(200, text=JOBS, headers={'content-type': 'application/json'})
        return httpx.Response(200, text=JOB_PAGE)

    @property
    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]


def _collect(client: httpx.Client, profile: models.Profile, known_keys=()) -> list[models.Job]:
    return collectors.collect(board=BOARD, client=client, profile=profile, is_known=lambda key: key in known_keys)


def test_breezy_jobs_are_parsed_into_jobs(profile):
    """Checks the field mapping from the list to the common job model."""
    # when
    jobs = _collect(client=FakeBreezy().client(), profile=profile)

    # then
    first = jobs[0]
    assert first.key == 'breezy:Acme:1df497222680'
    assert first.title == 'Automation tester'
    assert first.apply_url == 'https://acme.breezy.hr/p/1df497222680-automation-tester'
    assert first.location == 'Thessaloniki, Greece; Remote'
    assert first.published_at is not None
    assert jobs[1].location == 'Skopje, Macedonia, North Macedonia'


def test_breezy_description_is_plain_text_from_the_structured_data_of_the_job_page(profile):
    """Checks that the description has no tags and keeps the paragraphs on their own lines."""
    # when
    jobs = _collect(client=FakeBreezy().client(), profile=profile)

    # then
    lines = jobs[0].description.splitlines()
    assert lines[0].startswith('We are looking for an experienced Software Engineer in Test')
    assert not any('<' in line for line in lines)


def test_breezy_job_page_is_fetched_only_for_a_new_job_that_passes_the_rules(profile):
    """Checks that a job outside the profile locations costs no request, because each page is one request."""
    # given
    fake = FakeBreezy()

    # when
    jobs = _collect(client=fake.client(), profile=profile)

    # then
    assert fake.paths == ['/json', '/p/1df497222680-automation-tester']
    assert [bool(job.description) for job in jobs] == [True, False]


def test_breezy_job_page_of_a_known_job_is_not_fetched_again(profile):
    """Checks that a stored job costs no request, so a daily run reads each page once."""
    # given
    fake = FakeBreezy()

    # when
    jobs = _collect(client=fake.client(), profile=profile, known_keys=('breezy:Acme:1df497222680',))

    # then
    assert fake.paths == ['/json']
    assert len(jobs) == 2


def test_breezy_job_page_error_skips_only_that_job(profile):
    """Checks that one failing job page does not lose the other jobs of the board."""
    # given
    fake = FakeBreezy(failing_paths=('/p/1df497222680-automation-tester',))

    # when
    jobs = _collect(client=fake.client(), profile=profile)

    # then
    assert [job.external_id for job in jobs] == ['7cacb71f6d44']


def test_breezy_job_page_without_structured_data_gives_an_empty_description(profile):
    """Checks that a changed page does not stop the board."""
    # given
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, text=JOBS if request.url.path == '/json' else '<html></html>')
        )
    )

    # when
    jobs = _collect(client=client, profile=profile)

    # then
    assert jobs[0].description == ''


def test_breezy_list_error_is_raised_so_the_run_logs_the_board(profile):
    """Checks that a failing list raises, because the run skips such a board and logs it."""
    # when / then
    with pytest.raises(httpx.HTTPStatusError):
        _collect(client=FakeBreezy(failing_paths=('/json',)).client(), profile=profile)
