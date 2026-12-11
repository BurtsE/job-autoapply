import logging

import httpx
import pytest

from job_autoapply import models, settings
from job_autoapply.collectors import adzuna


@pytest.fixture
def profile(make_profile) -> models.Profile:
    return make_profile(
        search_queries=['backend', 'python'],
        locations=[
            models.Location(country='Netherlands', country_code='nl'),
            models.Location(city='Remote'),
            models.Location(country='Germany', country_code='de'),
        ],
    )


@pytest.fixture
def with_keys(monkeypatch):
    monkeypatch.setattr(settings, 'ADZUNA_APP_ID', 'id-1')
    monkeypatch.setattr(settings, 'ADZUNA_APP_KEY', 'key-1')


def _raw_job(job_id: str, **extra) -> dict:
    return {
        'id': job_id,
        'title': f'Engineer {job_id}',
        'description': 'Build things...',
        'company': {'display_name': 'Acme'},
        'location': {'display_name': 'Amsterdam'},
        'redirect_url': f'https://www.adzuna.nl/land/ad/{job_id}',
        'created': '2024-05-01T10:00:00Z',
        **extra,
    }


@pytest.fixture
def make_client():
    """Build a client that answers per country with a status and results; requests are recorded."""

    def _make_client(answers: dict[str, tuple[int, list[dict]]]) -> tuple[httpx.Client, list[httpx.Request]]:
        requests: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            country = request.url.path.split('/')[4]
            status, results = answers[country]
            return httpx.Response(status, json={'results': results})

        return httpx.Client(transport=httpx.MockTransport(handler)), requests

    return _make_client


def test_adzuna_is_skipped_without_keys(profile, make_client, caplog):
    """Checks that no request is sent without keys, and one info line says why."""
    # given
    client, requests = make_client({'nl': (200, [_raw_job('1')])})

    # when
    with caplog.at_level(logging.INFO):
        jobs = adzuna.collect(profile=profile, client=client)

    # then
    assert jobs == []
    assert requests == []
    assert [record.levelname for record in caplog.records] == ['INFO']


def test_adzuna_asks_each_profile_country_once_with_the_query_and_keys(profile, with_keys, make_client):
    """Checks the request parameters and that locations without a country code are not searched."""
    # given
    client, requests = make_client({'nl': (200, []), 'de': (200, [])})

    # when
    adzuna.collect(profile=profile, client=client)

    # then
    assert [request.url.path for request in requests] == [
        '/v1/api/jobs/nl/search/1',
        '/v1/api/jobs/de/search/1',
    ]
    assert dict(requests[0].url.params) == {
        'app_id': 'id-1',
        'app_key': 'key-1',
        'what_or': 'backend python',
        'results_per_page': '50',
        'max_days_old': '7',
        'content-type': 'application/json',
    }


def test_adzuna_results_are_parsed_with_salary_in_the_description(profile, with_keys, make_client):
    """Checks the field mapping, and that the salary is kept in the text for the rules and the scorer."""
    # given
    client, _ = make_client(
        {'nl': (200, [_raw_job('1', salary_min=60000.0, salary_max=80000.0)]), 'de': (200, [])}
    )

    # when
    jobs = adzuna.collect(profile=profile, client=client)

    # then
    assert [job.key for job in jobs] == ['adzuna:Acme:1']
    assert jobs[0].description == 'Build things...\nSalary: 60000 - 80000'
    assert jobs[0].location == 'Amsterdam'
    assert jobs[0].apply_url == 'https://www.adzuna.nl/land/ad/1'
    assert jobs[0].published_at is not None


def test_adzuna_client_error_for_one_country_does_not_stop_the_others(profile, with_keys, make_client, caplog):
    """Checks that a country the API does not support is skipped with a warning."""
    # given
    client, _ = make_client({'nl': (400, []), 'de': (200, [_raw_job('2')])})

    # when
    with caplog.at_level(logging.WARNING):
        jobs = adzuna.collect(profile=profile, client=client)

    # then
    assert [job.external_id for job in jobs] == ['2']
    assert [record.levelname for record in caplog.records] == ['WARNING']


def test_adzuna_same_job_found_in_two_countries_is_kept_once(profile, with_keys, make_client):
    """Checks that a job seen twice in one run is not collected twice."""
    # given
    client, _ = make_client({'nl': (200, [_raw_job('1')]), 'de': (200, [_raw_job('1'), _raw_job('2')])})

    # when
    jobs = adzuna.collect(profile=profile, client=client)

    # then
    assert [job.external_id for job in jobs] == ['1', '2']


def test_adzuna_stops_at_the_request_cap(profile, with_keys, make_client, monkeypatch):
    """Checks the per-run cap, because the free plan allows only a few requests."""
    # given
    monkeypatch.setattr(settings, 'ADZUNA_MAX_REQUESTS_PER_RUN', 1)
    client, requests = make_client({'nl': (200, []), 'de': (200, [])})

    # when
    adzuna.collect(profile=profile, client=client)

    # then
    assert [request.url.path for request in requests] == ['/v1/api/jobs/nl/search/1']


@pytest.mark.parametrize(
    ('extra', 'expected'),
    [
        ({'salary_max': 80000.0}, (80000, 'EUR')),
        ({'salary_max': 80000.0, 'salary_is_predicted': '1'}, (None, None)),
        ({'salary_max': 80000.0, 'salary_is_predicted': '0'}, (80000, 'EUR')),
        ({}, (None, None)),
    ],
    ids=['stated', 'predicted', 'not predicted', 'no salary'],
)
def test_adzuna_yearly_salary_is_structured_only_when_stated(profile, with_keys, make_client, extra, expected):
    """Checks that a salary Adzuna guessed never rejects a job."""
    # given
    client, _ = make_client({'nl': (200, [_raw_job('1', **extra)]), 'de': (200, [])})

    # when
    [job] = adzuna.collect(profile=profile, client=client)

    # then
    assert (job.max_yearly_salary, job.salary_currency) == expected
