import json
import logging
import pathlib

import httpx
import pytest

from job_autoapply import __main__, models, run_command, run_deadline, settings, store

DATA_DIR = pathlib.Path(__file__).parent.parent / 'data'
GREENHOUSE_URL = 'https://boards.greenhouse.io/newco/jobs/1'
SECRET_KEY = 'secret-key-value'


@pytest.fixture
def profile(make_profile) -> models.Profile:
    return make_profile(
        roles=['Backend Engineer'],
        levels=['senior'],
        title_keywords=['engineer'],
        search_queries=['backend engineer'],
        locations=[models.Location(country='Germany', country_code='de', aliases=['Berlin'])],
    )


@pytest.fixture
def job_store(tmp_path) -> store.JobStore:
    return store.JobStore(path=tmp_path / 'state.sqlite3')


def _arbeitnow_job(slug: str) -> dict:
    return {
        'slug': slug,
        'company_name': f'Company {slug}',
        'title': 'Backend Engineer',
        'description': 'Python',
        'remote': False,
        'url': f'https://www.arbeitnow.com/jobs/{slug}',
        'location': 'Berlin',
        'created_at': 1700000000,
    }


def _make_client(arbeitnow_slugs: list[str], redirects: dict[str, str], adzuna_status: int = 200) -> httpx.Client:
    """Serve one Arbeitnow page, redirects from its job links and the Greenhouse board `newco`."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == 'www.arbeitnow.com' and request.url.path == '/api/job-board-api':
            return httpx.Response(200, json={'data': [_arbeitnow_job(slug) for slug in arbeitnow_slugs], 'links': {}})
        if request.url.host == 'www.arbeitnow.com':
            # The apply link of a job page ends with /apply and redirects to the employer.
            target = redirects.get(request.url.path.removesuffix('/apply').rsplit('/', maxsplit=1)[-1])
            if target is not None:
                return httpx.Response(302, headers={'Location': target})
            return httpx.Response(200, text='generic page')
        if request.url.host == 'api.adzuna.com':
            return httpx.Response(adzuna_status, json={'results': []})
        if request.url.host == 'boards-api.greenhouse.io':
            return httpx.Response(200, json=json.loads((DATA_DIR / 'greenhouse_jobs.json').read_text()))
        return httpx.Response(200, text='employer page')

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def run(profile, job_store, make_fake_llm, fake_renderer, failing_form_opener, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'DATA_DIR', tmp_path / 'data')
    monkeypatch.setattr(settings, 'SCORE_THRESHOLD', 101)

    def _run(client: httpx.Client) -> run_command.RunSummary:
        summary = run_command.RunSummary()
        run_command.run(
            profile=profile,
            cv_text='# Jane Doe',
            answers_text='',
            form_answers_text='',
            job_store=job_store,
            client=client,
            llm_client=make_fake_llm([]),
            score_llm_client=make_fake_llm([{'score': 80, 'reason': 'ok', 'red_flags': [], 'sponsorship': 'offered', 'sponsorship_evidence': ''}] * 10),
            cv_renderer=fake_renderer,
            letter_renderer=fake_renderer,
            form_opener=failing_form_opener,
            sleep=lambda seconds: None,
            summary=summary,
            deadline=run_deadline.RunDeadline(seconds=3600),
        )
        return summary

    return _run


def test_lead_redirected_to_a_board_gives_the_board_jobs_in_the_same_run(run, job_store):
    """Checks that boards are collected after leads are resolved, so the full job comes in the same run."""
    # given
    client = _make_client(arbeitnow_slugs=['x'], redirects={'x': GREENHOUSE_URL})

    # when
    summary = run(client)

    # then
    assert summary.new_lead_count == 1
    assert summary.resolved.new_boards == ['Company x']
    assert summary.resolved.kept_as_jobs == 0
    assert summary.new_count == 3
    assert [board.company for board in job_store.boards()] == ['Company x']


def test_lead_without_a_board_is_counted_as_a_new_job(run, job_store):
    """Checks that an aggregator job with no employer board enters the normal pipeline."""
    # given
    client = _make_client(arbeitnow_slugs=['y'], redirects={})

    # when
    summary = run(client)

    # then
    assert summary.resolved.kept_as_jobs == 1
    assert summary.new_count == 1
    assert job_store.boards() == []


def test_lead_is_not_resolved_again_in_the_next_run(run, job_store):
    """Checks that the same aggregator job seen in two runs is one job, not two."""
    # given
    client = _make_client(arbeitnow_slugs=['y'], redirects={})
    run(client)

    # when
    summary = run(client)

    # then
    assert summary.new_lead_count == 0
    assert summary.new_count == 0


@pytest.mark.parametrize('adzuna_status', [401, 500])
def test_adzuna_error_does_not_leak_the_key_into_logs_or_output(
    run, monkeypatch, caplog, capsys, adzuna_status
):
    """Checks that the Adzuna key, which is sent in the URL query, never appears in logs or printed output."""
    # given
    monkeypatch.setattr(settings, 'ADZUNA_APP_ID', 'app-id-value')
    monkeypatch.setattr(settings, 'ADZUNA_APP_KEY', SECRET_KEY)

    # when
    __main__.configure_logging()
    with caplog.at_level(logging.INFO):
        run(_make_client(arbeitnow_slugs=[], redirects={}, adzuna_status=adzuna_status))

    # then
    assert any('adzuna' in record.getMessage() for record in caplog.records)
    assert SECRET_KEY not in caplog.text
    assert SECRET_KEY not in capsys.readouterr().out


def test_workable_job_is_stored_as_a_job_with_its_form_link_and_is_not_a_lead(profile, job_store):
    """Checks that a Workable result skips the employer lookup of leads, because the form link is already known."""

    # given
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == 'jobs.workable.com':
            raw_job = {
                'id': 'w-1',
                'title': 'Backend Engineer',
                'url': 'https://jobs.workable.com/view/w-1/backend-engineer',
                'locations': ['Berlin, Germany'],
                'location': {'city': 'Berlin', 'countryName': 'Germany'},
                'company': {'title': 'Acme', 'website': 'https://acme.example/'},
            }
            return httpx.Response(200, json={'jobs': [raw_job], 'nextPageToken': None})
        if request.url.host == 'apply.workable.com':
            return httpx.Response(200, json={'jobs': [{'title': 'Backend Engineer', 'city': 'Berlin', 'shortcode': 'ABC123'}]})
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))

    # when
    new_count = run_command.collect_leads(profile=profile, job_store=job_store, client=client, sleep=lambda seconds: None)

    # then
    assert new_count == 1
    assert job_store.pending_leads(limit=10) == []
    assert [(job.key, job.apply_url) for job in job_store.pending()] == [
        ('workable:Acme:w-1', 'https://apply.workable.com/acme/j/ABC123/apply/')
    ]
