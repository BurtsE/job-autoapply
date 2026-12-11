import datetime
import json
import logging
import subprocess
import sys

import pytest

from job_autoapply import models, settings
from job_autoapply.collectors import job_spy, job_spy_child

NAN = float('nan')


@pytest.fixture
def profile(make_profile) -> models.Profile:
    return make_profile(
        search_queries=['backend', 'python'],
        locations=[
            models.Location(country='Netherlands', country_code='nl', aliases=['Amsterdam']),
            models.Location(city='Remote'),
            models.Location(country='France', country_code='fr'),
        ],
    )


@pytest.fixture
def only_indeed(monkeypatch):
    monkeypatch.setattr(settings, 'JOBSPY_SITES', ['indeed'])


class FakeSearch:
    """Answer each call with the next canned rows; a canned exception is raised instead."""

    def __init__(self, answers: list[list[dict] | Exception] = ()):
        self._answers = list(answers)
        self.calls: list[dict] = []

    def __call__(self, **kwargs) -> list[dict]:
        self.calls.append(kwargs)
        answer = self._answers.pop(0) if self._answers else []
        if isinstance(answer, Exception):
            raise answer
        return answer


def _raw_job(job_id: str, **extra) -> dict:
    return {
        'id': job_id,
        'job_url': f'https://www.indeed.com/viewjob?jk={job_id}',
        'job_url_direct': None,
        'title': f'Engineer {job_id}',
        'company': 'Acme',
        'location': 'Amsterdam, NH, NL',
        'date_posted': '2024-05-01',
        'description': 'Build things.',
        'min_amount': NAN,
        'max_amount': NAN,
        'currency': NAN,
        'interval': NAN,
        **extra,
    }


def _collect(profile, fake_search, sleeps=None):
    sleeps = [] if sleeps is None else sleeps
    return job_spy.collect(profile=profile, sleep=sleeps.append, search_function=fake_search)


def test_row_becomes_an_aggregator_job_with_full_description_and_salary(profile, only_indeed):
    """Checks every job field, including the salary line added to the description."""
    # given
    row = _raw_job('a1', min_amount=50000.0, max_amount=70000.0, currency='EUR', interval='yearly')

    # when
    jobs = _collect(profile=profile, fake_search=FakeSearch([[row], []]))

    # then
    assert jobs == [
        models.Job(
            source=models.SourceKind.INDEED,
            company='Acme',
            external_id='a1',
            title='Engineer a1',
            location='Amsterdam, NH, NL',
            description='Build things.\nSalary: 50000 - 70000 EUR yearly',
            apply_url='https://www.indeed.com/viewjob?jk=a1',
            published_at=datetime.datetime(2024, 5, 1, tzinfo=datetime.timezone.utc),
            max_yearly_salary=70000,
            salary_currency='EUR',
        )
    ]


def test_direct_url_is_the_apply_url_and_a_missing_id_falls_back_to_the_url(profile, only_indeed):
    """Checks the apply link prefers the employer link and the id falls back to the job link."""
    # given
    row = _raw_job('a1', id=None, job_url_direct='https://jobs.lever.co/acme/1')

    # when
    jobs = _collect(profile=profile, fake_search=FakeSearch([[row], []]))

    # then
    assert [(job.external_id, job.apply_url) for job in jobs] == [
        ('https://www.indeed.com/viewjob?jk=a1', 'https://jobs.lever.co/acme/1')
    ]


def test_missing_values_do_not_crash_and_become_empty_fields(profile, only_indeed):
    """Checks None and NaN in every optional column give empty text and no date."""
    # given
    row = {'id': NAN, 'job_url': 'https://www.indeed.com/viewjob?jk=1', 'title': 'Dev', 'company': None,
           'location': NAN, 'date_posted': NAN, 'description': None, 'min_amount': None}

    # when
    jobs = _collect(profile=profile, fake_search=FakeSearch([[row], []]))

    # then
    assert [(job.company, job.location, job.description, job.published_at) for job in jobs] == [('', '', '', None)]


def test_row_without_a_job_url_is_skipped(profile, only_indeed):
    """Checks a row that has no link at all cannot become a job."""
    # given
    row = _raw_job('a1', job_url=NAN)

    # when
    jobs = _collect(profile=profile, fake_search=FakeSearch([[row], []]))

    # then
    assert jobs == []


def test_search_uses_the_joined_queries_and_the_country_name_for_each_profile_country(profile, only_indeed):
    """Checks the search term, the location text, the country mapping and the settings passed on."""
    # given
    fake_search = FakeSearch()

    # when
    _collect(profile=profile, fake_search=fake_search)

    # then
    assert fake_search.calls == [
        {
            'site': 'indeed',
            'search_term': 'backend OR python',
            'location': location,
            'country_indeed': country,
            'results_wanted': settings.JOBSPY_RESULTS_PER_SEARCH,
            'hours_old': settings.JOBSPY_HOURS_OLD,
        }
        for location, country in [('Amsterdam', 'netherlands'), ('France', 'france')]
    ]


def test_sites_setting_picks_the_searched_sites(profile, monkeypatch):
    """Checks only the sites in the setting are searched, and unknown names are ignored."""
    # given
    monkeypatch.setattr(settings, 'JOBSPY_SITES', ['glassdoor', 'nowhere'])
    fake_search = FakeSearch()

    # when
    _collect(profile=profile, fake_search=fake_search)

    # then
    assert {call['site'] for call in fake_search.calls} == {'glassdoor'}


def test_hellowork_searches_only_french_locations_and_indeed_searches_all(profile, monkeypatch):
    """Checks the per-site country list: HelloWork is French only, other sites keep every country."""
    # given
    monkeypatch.setattr(settings, 'JOBSPY_SITES', ['hellowork', 'linkedin'])
    fake_search = FakeSearch()

    # when
    _collect(profile=profile, fake_search=fake_search)

    # then
    assert [(call['site'], call['country_indeed']) for call in fake_search.calls] == [
        ('hellowork', 'france'),
        ('linkedin', 'netherlands'),
        ('linkedin', 'france'),
    ]


def test_jobs_keep_the_source_of_the_site_that_found_them(profile, monkeypatch):
    """Checks each job is marked with its own site, so the same posting on two sites is kept twice."""
    # given
    monkeypatch.setattr(settings, 'JOBSPY_SITES', ['linkedin', 'glassdoor'])
    rows = [_raw_job('a1')]
    fake_search = FakeSearch([rows, [], rows, []])

    # when
    jobs = _collect(profile=profile, fake_search=fake_search)

    # then
    assert [job.source for job in jobs] == [models.SourceKind.LINKEDIN, models.SourceKind.GLASSDOOR]


def test_failed_search_does_not_stop_the_next_one(profile, only_indeed, caplog):
    """Checks one failure logs a warning without the error text and the next search still runs."""
    # given
    fake_search = FakeSearch([RuntimeError('https://x.example/?token=secret'), [_raw_job('a1')]])

    # when
    with caplog.at_level(logging.WARNING):
        jobs = _collect(profile=profile, fake_search=fake_search)

    # then
    assert [job.external_id for job in jobs] == ['a1']
    assert [record.getMessage() for record in caplog.records] == ['jobspy search failed site=indeed error=RuntimeError']


def test_two_failures_in_a_row_disable_the_site_for_the_run(profile, monkeypatch, caplog):
    """Checks a blocked site is dropped after two failures, and the other sites are still searched."""
    # given
    monkeypatch.setattr(settings, 'JOBSPY_SITES', ['linkedin', 'glassdoor'])
    profile.locations.append(models.Location(country='Germany', country_code='de'))
    fake_search = FakeSearch([RuntimeError('blocked'), RuntimeError('blocked'), [], [], []])

    # when
    with caplog.at_level(logging.WARNING):
        _collect(profile=profile, fake_search=fake_search)

    # then
    assert [call['site'] for call in fake_search.calls] == ['linkedin', 'linkedin'] + ['glassdoor'] * 3
    assert [record.getMessage() for record in caplog.records].count('site disabled for this run site=linkedin') == 1


def test_a_success_between_failures_keeps_the_site_enabled(profile, only_indeed):
    """Checks only failures in a row count, so a failure after a success does not disable the site."""
    # given
    profile.locations.append(models.Location(country='Germany', country_code='de'))
    fake_search = FakeSearch([RuntimeError('blocked'), [], RuntimeError('blocked')])

    # when
    _collect(profile=profile, fake_search=fake_search)

    # then
    assert len(fake_search.calls) == 3


def test_pause_is_made_between_searches_only(profile, only_indeed):
    """Checks the injected sleep is called once between two searches, not before the first."""
    # given
    sleeps: list[float] = []

    # when
    _collect(profile=profile, fake_search=FakeSearch(), sleeps=sleeps)

    # then
    assert sleeps == [settings.JOBSPY_PAUSE_SECONDS]


def test_salary_that_is_not_yearly_is_not_kept_as_a_structured_amount(profile, only_indeed):
    """Checks that an hourly or monthly maximum is never compared with a yearly minimum."""
    # given
    row = _raw_job('a1', min_amount=40.0, max_amount=60.0, currency='EUR', interval='hourly')

    # when
    [job] = _collect(profile=profile, fake_search=FakeSearch([[row], []]))

    # then
    assert (job.max_yearly_salary, job.salary_currency) == (None, None)


class FakeJobspyModule:
    def __init__(self, frame):
        self._frame = frame

    def scrape_jobs(self, **kwargs):
        return self._frame


def test_child_rows_have_none_for_missing_values_and_text_dates(monkeypatch):
    """Checks that the child output is plain JSON data: no NaN, no date objects, so the parent can parse it."""
    # given
    pandas = pytest.importorskip('pandas')
    frame = pandas.DataFrame([{'id': 'a1', 'date_posted': datetime.date(2024, 5, 1), 'max_amount': NAN}])
    monkeypatch.setitem(sys.modules, 'jobspy', FakeJobspyModule(frame=frame))

    # when
    rows = job_spy_child.scrape_rows(
        site='indeed', search_term='x', location='y', country_indeed='z', results_wanted=1, hours_old=1
    )

    # then
    assert rows == [{'id': 'a1', 'date_posted': '2024-05-01T00:00:00.000', 'max_amount': None}]


def test_child_reports_a_blocked_site_as_an_error(monkeypatch):
    """Checks that an empty result with site errors fails the search, so the site is counted as failed."""
    # given
    pandas = pytest.importorskip('pandas')
    frame = pandas.DataFrame([])
    frame.attrs['errors'] = ['403']
    monkeypatch.setitem(sys.modules, 'jobspy', FakeJobspyModule(frame=frame))

    # when / then
    with pytest.raises(job_spy_child.SearchBlockedError):
        job_spy_child.scrape_rows(
            site='indeed', search_term='x', location='y', country_indeed='z', results_wanted=1, hours_old=1
        )


class FakeSubprocess:
    """Stand in for the `subprocess` module: the next call returns the output or raises the canned error."""

    SubprocessError = subprocess.SubprocessError
    PIPE = subprocess.PIPE

    def __init__(self, answer: str | Exception):
        self._answer = answer
        self.calls: list[dict] = []

    def run(self, command, **kwargs):
        self.calls.append({'command': command, **kwargs})
        if isinstance(self._answer, Exception):
            raise self._answer
        return subprocess.CompletedProcess(args=command, returncode=0, stdout=self._answer)


def _search(**extra):
    return job_spy.search(
        site='indeed', search_term='x', location='y', country_indeed='z', results_wanted=5, hours_old=24, **extra
    )


def test_search_runs_the_child_with_the_params_and_the_timeout(monkeypatch):
    """Checks that the search goes to a child process with a time limit, so a hang cannot stall the run."""
    # given
    fake = FakeSubprocess(answer='[{"id": "a1"}]')
    monkeypatch.setattr(job_spy, 'subprocess', fake)
    monkeypatch.setattr(settings, 'JOBSPY_TIMEOUT_SECONDS', 12.0)

    # when
    rows = _search()

    # then
    assert rows == [{'id': 'a1'}]
    assert fake.calls[0]['timeout'] == 12.0
    assert json.loads(fake.calls[0]['input'])['site'] == 'indeed'


@pytest.mark.parametrize(
    'answer',
    [
        subprocess.CalledProcessError(returncode=1, cmd='child'),
        subprocess.TimeoutExpired(cmd='child', timeout=1),
        'not json',
        '{"a": 1}',
    ],
)
def test_child_crash_timeout_or_bad_output_fails_the_search(monkeypatch, answer):
    """Checks that every child failure is one failed search, so site disabling still works."""
    # given
    monkeypatch.setattr(job_spy, 'subprocess', FakeSubprocess(answer=answer))

    # when / then
    with pytest.raises(job_spy.SearchChildError):
        _search()
