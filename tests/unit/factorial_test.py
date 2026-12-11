import pathlib

import httpx
import pytest

from job_autoapply import collectors, models

DATA_DIR = pathlib.Path(__file__).parent.parent / 'data'
BOARD_PAGE = (DATA_DIR / 'factorial_board.html').read_text(encoding='utf-8')
JOB_PAGE = (DATA_DIR / 'factorial_job.html').read_text(encoding='utf-8')
BOARD = models.KnownBoard(source=models.SourceKind.FACTORIAL, slug='jobs.acme.example', company='Acme')


@pytest.fixture
def profile(make_profile) -> models.Profile:
    return make_profile(
        title_keywords=['engineer', 'architect'],
        title_stop_words=['manager'],
        locations=[models.Location(city='Barcelona'), models.Location(city='Remote')],
    )


class FakeFactorial:
    """Serve the saved home page and job page of one career host; remember every request."""

    def __init__(self, failing_paths: tuple[str, ...] = ()):
        self.failing_paths = failing_paths
        self.requests: list[httpx.Request] = []

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path in self.failing_paths:
            return httpx.Response(500)
        return httpx.Response(200, text=BOARD_PAGE if request.url.path == '/' else JOB_PAGE)

    @property
    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]


def _collect(client: httpx.Client, profile: models.Profile, known_keys=()) -> list[models.Job]:
    return collectors.collect(board=BOARD, client=client, profile=profile, is_known=lambda key: key in known_keys)


def test_factorial_jobs_are_parsed_into_jobs(profile):
    """Checks the field mapping from the career site list to the common job model."""
    # when
    jobs = _collect(client=FakeFactorial().client(), profile=profile)

    # then
    first = jobs[0]
    assert first.key == 'factorial:Acme:335029'
    assert first.title == 'AI Architect'
    assert first.location == 'Remote'
    assert first.apply_url == 'https://jobs.acme.example/job_posting/ai-architect-335029'
    assert [(job.external_id, job.location) for job in jobs[1:]] == [
        ('331515', 'A Coruña'),
        ('337931', 'Barcelona'),
    ]


def test_factorial_description_is_plain_text_of_the_description_block(profile):
    """Checks that tags and entities are gone and the list items stay on their own lines."""
    # when
    jobs = _collect(client=FakeFactorial().client(), profile=profile)

    # then
    assert jobs[0].description == (
        'Somos un equipo apasionado por la tecnología. Trabajamos con una cultura de alta confianza.\n'
        '¿Cuál será tu propósito?\n'
        'Como Arquitecto/a de Inteligencia Artificial, diseñarás arquitecturas escalables & seguras.\n'
        'Experiencia con Python y Azure.\n'
        'Conocimiento de RAG.'
    )


def test_factorial_job_page_is_fetched_only_for_a_new_job_that_passes_the_rules(profile):
    """Checks that a job the cheap rules reject costs no request, because each page is one request."""
    # given
    fake = FakeFactorial()

    # when
    jobs = _collect(client=fake.client(), profile=profile)

    # then
    assert fake.paths == ['/', '/job_posting/ai-architect-335029']
    assert [bool(job.description) for job in jobs] == [True, False, False]


def test_factorial_job_page_of_a_known_job_is_not_fetched_again(profile):
    """Checks that a stored job costs no request, so a daily run reads each page once."""
    # given
    fake = FakeFactorial()

    # when
    jobs = _collect(client=fake.client(), profile=profile, known_keys=('factorial:Acme:335029',))

    # then
    assert fake.paths == ['/']
    assert len(jobs) == 3


def test_factorial_job_page_error_skips_only_that_job(profile):
    """Checks that one failing job page does not lose the other jobs of the board."""
    # given
    fake = FakeFactorial(failing_paths=('/job_posting/ai-architect-335029',))

    # when
    jobs = _collect(client=fake.client(), profile=profile)

    # then
    assert [job.external_id for job in jobs] == ['331515', '337931']


def test_factorial_board_is_read_from_the_home_page_of_its_host(profile):
    """Checks that the board slug is the career host."""
    # given
    fake = FakeFactorial()

    # when
    _collect(client=fake.client(), profile=profile)

    # then
    assert str(fake.requests[0].url) == 'https://jobs.acme.example/'


def test_factorial_list_error_is_raised_so_the_run_logs_the_board(profile):
    """Checks that a failing list raises, because the run skips such a board and logs it."""
    # when / then
    with pytest.raises(httpx.HTTPStatusError):
        _collect(client=FakeFactorial(failing_paths=('/',)).client(), profile=profile)


def test_factorial_item_without_a_job_id_in_its_link_is_skipped(profile):
    """Checks that an item that has no numeric id cannot get a wrong key."""
    # given
    page = "<ul><li class='job-offer-item' data-job-postings-url='https://jobs.acme.example/about' data-location-key='remote'>x</li></ul>"
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, text=page)))

    # when
    jobs = _collect(client=client, profile=profile)

    # then
    assert jobs == []
