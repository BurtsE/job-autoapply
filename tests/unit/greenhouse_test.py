import httpx
import pytest

from job_autoapply import collectors, models, settings

BOARD = models.KnownBoard(source=models.SourceKind.GREENHOUSE, slug='acme', company='Acme')


@pytest.fixture
def profile(make_profile) -> models.Profile:
    return make_profile(
        title_keywords=['engineer'],
        title_stop_words=['manager'],
        locations=[models.Location(country='Germany', aliases=['Berlin']), models.Location(city='Remote')],
    )


def _collect(client, profile, known_keys=(), board=BOARD):
    return collectors.collect(board=board, client=client, profile=profile, is_known=lambda key: key in known_keys)


def _raw_job(job_id: int, title: str = 'Backend Engineer', location: str = 'Berlin') -> dict:
    return {'id': job_id, 'title': title, 'location': {'name': location}, 'absolute_url': f'https://x.example/{job_id}'}


def _recording_client(raw_jobs: list[dict], failing_ids: tuple[int, ...] = ()):
    """Serve a list without content and details with content; record every request."""
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.url.host, request.url.path, request.url.query))
        if request.url.path.endswith('/jobs'):
            return httpx.Response(200, json={'jobs': raw_jobs})
        job_id = int(request.url.path.rsplit('/', maxsplit=1)[-1])
        if job_id in failing_ids:
            return httpx.Response(500, text='server error')
        return httpx.Response(200, json={**_raw_job(job_id), 'content': f'&lt;p&gt;text {job_id}&lt;/p&gt;'})

    return httpx.Client(transport=httpx.MockTransport(handler)), requests


def test_greenhouse_jobs_are_parsed_into_jobs(make_client, profile):
    """Checks the field mapping from the board response to the common job model."""
    # when
    jobs = _collect(client=make_client(), profile=profile)

    # then
    first = jobs[0]
    assert len(jobs) == 3
    assert first.key == 'greenhouse:Acme:4001'
    assert first.title == 'Senior Backend Engineer'
    assert first.location == 'Berlin, Germany'
    assert first.apply_url == 'https://boards.greenhouse.io/acme/jobs/4001'
    assert first.published_at is not None
    assert first.published_at.isoformat() == '2026-11-20T10:15:30-05:00'


def test_greenhouse_description_is_plain_text_without_tags_or_entities(make_client, profile):
    """Checks that escaped HTML becomes readable text, as the scorer needs plain text."""
    # when
    jobs = _collect(client=make_client(), profile=profile)

    # then
    assert jobs[0].description == 'We build payments & billing.\nPython\nSQL\nWe do not offer visa sponsorship.'


def test_greenhouse_job_without_first_published_has_no_publish_date(make_client, profile):
    """Checks that updated_at is not used as a publish date, as it changes on every edit."""
    # when
    jobs = _collect(client=make_client(), profile=profile)

    # then
    assert [job.published_at is None for job in jobs] == [False, True, True]


def test_null_text_fields_become_empty_strings(profile):
    """Checks that a posting with null content, location or title is stored instead of breaking the database."""
    # given
    raw = {'id': 1, 'title': None, 'location': {'name': None}, 'absolute_url': 'https://x.example/1', 'content': None}
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={'jobs': [raw]})))

    # when
    [job] = _collect(client=client, profile=profile)

    # then
    assert (job.title, job.location, job.description) == ('', '', '')


def test_list_is_requested_without_content(profile):
    """Checks that the job list is light, because a board list with descriptions can be tens of megabytes."""
    # given
    client, requests = _recording_client(raw_jobs=[_raw_job(1)])

    # when
    _collect(client=client, profile=profile)

    # then
    assert requests[0] == ('boards-api.greenhouse.io', '/v1/boards/acme/jobs', b'')


def test_details_are_fetched_only_for_new_jobs_that_pass_the_cheap_rules(profile):
    """Checks that rejected and already stored jobs cost no detail request, yet are still returned."""
    # given
    raw_jobs = [
        _raw_job(1),
        _raw_job(2, title='Sales Manager'),
        _raw_job(3, location='Tokyo'),
        _raw_job(4),
    ]
    client, requests = _recording_client(raw_jobs=raw_jobs)

    # when
    jobs = _collect(client=client, profile=profile, known_keys=['greenhouse:Acme:4'])

    # then
    assert [path for _, path, _ in requests[1:]] == ['/v1/boards/acme/jobs/1']
    assert {job.external_id: job.description for job in jobs} == {'1': 'text 1', '2': '', '3': '', '4': ''}


def test_details_over_the_cap_are_not_returned_this_run(profile, monkeypatch):
    """Checks that a huge board cannot flood a run with detail requests; the rest comes next run."""
    # given
    monkeypatch.setattr(settings, 'GREENHOUSE_MAX_DETAILS_PER_BOARD', 2)
    client, requests = _recording_client(raw_jobs=[_raw_job(1), _raw_job(2), _raw_job(3)])

    # when
    jobs = _collect(client=client, profile=profile)

    # then
    assert [job.external_id for job in jobs] == ['1', '2']
    assert len(requests) == 3


def test_job_with_a_failed_detail_request_is_skipped(profile, caplog):
    """Checks that one failing detail does not stop the board, and the job is retried next run."""
    # given
    client, _ = _recording_client(raw_jobs=[_raw_job(1), _raw_job(2)], failing_ids=(1,))

    # when
    jobs = _collect(client=client, profile=profile)

    # then
    assert [job.external_id for job in jobs] == ['2']
    assert 'greenhouse details failed job=greenhouse:Acme:1 error=500' in caplog.text


def test_eu_board_is_read_from_the_common_api_host(profile):
    """Checks that an EU board uses the one API host, because the EU API host does not exist."""
    # given
    client, requests = _recording_client(raw_jobs=[_raw_job(1)])
    board = models.KnownBoard(source=models.SourceKind.GREENHOUSE, slug='eurco', company='Eurco', region='eu')

    # when
    _collect(client=client, profile=profile, board=board)

    # then
    assert {host for host, _, _ in requests} == {'boards-api.greenhouse.io'}
    assert len(requests) == 2


def test_jobs_remember_the_board_they_came_from(make_client, profile):
    """Checks that the slug and region are kept, so a company-site apply link can still get its ATS form."""
    # when
    jobs = _collect(client=make_client(), profile=profile)

    # then
    assert {(job.ats_board_slug, job.ats_board_region) for job in jobs} == {('acme', 'us')}
