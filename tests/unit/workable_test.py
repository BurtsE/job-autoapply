import httpx
import pytest

from job_autoapply import models, settings
from job_autoapply.collectors import workable


class FakeSleep:
    def __init__(self):
        self.pauses: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.pauses.append(seconds)


def _raw_job(job_id: str = 'w-1', title: str = 'Backend Engineer', city: str = 'Utrecht', company: str = 'Acme Corp') -> dict:
    return {
        'id': job_id,
        'title': title,
        'url': f'https://jobs.workable.com/view/{job_id}/engineer',
        'description': '<p>Build the platform.</p>',
        'requirementsSection': '<ul><li>Python</li><li>SQL</li></ul>',
        'benefitsSection': '<p>Visa support.</p>',
        'created': '2026-09-08T11:33:07.188Z',
        'locations': [f'{city}, Utrecht, Netherlands'],
        'location': {'city': city, 'subregion': 'Utrecht', 'countryName': 'Netherlands'},
        'company': {'id': 'c-1', 'title': company, 'website': 'https://www.acme-site.com/'},
    }


def _widget_job(title: str = 'Backend Engineer', city: str = 'Utrecht', shortcode: str = 'ABC123') -> dict:
    return {'title': title, 'city': city, 'country': 'Netherlands', 'shortcode': shortcode}


class FakeWorkable:
    """Answer the search with pages of jobs and the account widget lists; remember every request."""

    def __init__(self, pages: dict[tuple[str, str], list[list[dict]]] | None = None, accounts: dict[str, list[dict]] | None = None):
        self.pages = pages if pages is not None else {('python', 'Netherlands'): [[_raw_job()]]}
        self.accounts = accounts if accounts is not None else {'acmecorp': [_widget_job()]}
        self.requests: list[httpx.Request] = []

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._handle))

    def search_requests(self) -> list[httpx.Request]:
        return [request for request in self.requests if request.url.host == 'jobs.workable.com']

    def widget_accounts(self) -> list[str]:
        return [request.url.path.rsplit('/', maxsplit=1)[-1] for request in self.requests if request.url.host == 'apply.workable.com']

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.host == 'jobs.workable.com':
            pages = self.pages[(request.url.params['query'], request.url.params['location'])]
            token = request.url.params.get('pageToken')
            index = int(token) if token is not None else 0
            next_token = str(index + 1) if index + 1 < len(pages) else None
            return httpx.Response(200, json={'jobs': pages[index], 'nextPageToken': next_token, 'totalSize': 1})
        account = request.url.path.rsplit('/', maxsplit=1)[-1]
        if account not in self.accounts:
            return httpx.Response(404)
        return httpx.Response(200, json={'name': account, 'jobs': self.accounts[account]})


@pytest.fixture
def profile(make_profile) -> models.Profile:
    return make_profile(
        title_keywords=['engineer'],
        search_queries=['python'],
        locations=[models.Location(country='Netherlands', country_code='nl')],
    )


@pytest.fixture
def sleep() -> FakeSleep:
    return FakeSleep()


def _collect(fake: FakeWorkable, profile: models.Profile, sleep: FakeSleep, known: frozenset[str] = frozenset()):
    return workable.collect(profile=profile, client=fake.client(), sleep=sleep, is_known=lambda key: key in known)


def test_workable_job_is_parsed_with_the_full_text_and_the_form_link(profile, sleep):
    """Checks the field mapping: the description, requirements and benefits are joined, and the link is the form."""
    # when
    [job] = _collect(fake=FakeWorkable(), profile=profile, sleep=sleep)

    # then
    assert job.key == 'workable:Acme Corp:w-1'
    assert job.title == 'Backend Engineer'
    assert job.location == 'Utrecht, Utrecht, Netherlands'
    assert job.description == 'Build the platform.\nPython\nSQL\nVisa support.'
    assert job.apply_url == 'https://apply.workable.com/acmecorp/j/ABC123/apply/'
    assert job.published_at is not None


def test_each_query_is_searched_in_each_profile_country(make_profile, sleep):
    """Checks that the search covers every query and country of the profile, as the other aggregators do."""
    # given
    profile = make_profile(
        search_queries=['python', 'golang'],
        locations=[models.Location(country='Netherlands'), models.Location(country='Germany'), models.Location(country='Germany', city='Berlin')],
    )
    pages = {(query, country): [[]] for query in ('python', 'golang') for country in ('Netherlands', 'Germany')}
    fake = FakeWorkable(pages=pages)

    # when
    _collect(fake=fake, profile=profile, sleep=sleep)

    # then
    assert [(request.url.params['query'], request.url.params['location']) for request in fake.search_requests()] == [
        ('python', 'Netherlands'),
        ('python', 'Germany'),
        ('golang', 'Netherlands'),
        ('golang', 'Germany'),
    ]


def test_pages_are_followed_by_the_next_page_token_and_the_last_page_ends_the_search(profile, sleep):
    """Checks that the token of one answer is sent back as the page token, and a missing token stops the loop."""
    # given
    pages = {('python', 'Netherlands'): [[_raw_job('w-1')], [_raw_job('w-2')], [_raw_job('w-3')]]}
    fake = FakeWorkable(pages=pages)

    # when
    jobs = _collect(fake=fake, profile=profile, sleep=sleep)

    # then
    assert [job.external_id for job in jobs] == ['w-1', 'w-2', 'w-3']
    assert [request.url.params.get('pageToken') for request in fake.search_requests()] == [None, '1', '2']


def test_search_stops_at_the_page_cap(profile, sleep, monkeypatch):
    """Checks that a search with endless pages is cut at the cap, to bound the time of the run."""
    # given
    monkeypatch.setattr(settings, 'WORKABLE_MAX_PAGES_PER_SEARCH', 2)
    fake = FakeWorkable(pages={('python', 'Netherlands'): [[_raw_job(f'w-{number}')] for number in range(5)]})

    # when
    jobs = _collect(fake=fake, profile=profile, sleep=sleep)

    # then
    assert len(jobs) == 2
    assert len(fake.search_requests()) == 2


def test_requests_are_paused_between_pages_and_searches(make_profile, sleep):
    """Checks the pause before every request but the first, so the public API is not hammered."""
    # given
    profile = make_profile(search_queries=['python'], locations=[models.Location(country='Netherlands'), models.Location(country='Germany')])
    fake = FakeWorkable(pages={('python', 'Netherlands'): [[_raw_job('w-1')], [_raw_job('w-2')]], ('python', 'Germany'): [[]]})

    # when
    _collect(fake=fake, profile=profile, sleep=sleep)

    # then
    assert len(fake.search_requests()) == 3
    assert sleep.pauses[:2] == [settings.WORKABLE_REQUEST_PAUSE_SECONDS] * 2


def test_job_found_by_two_searches_is_kept_once(make_profile, sleep):
    """Checks the dedupe by job id across searches, because one job matches several queries."""
    # given
    profile = make_profile(
        title_keywords=['engineer'], search_queries=['python', 'golang'], locations=[models.Location(country='Netherlands')]
    )
    fake = FakeWorkable(pages={('python', 'Netherlands'): [[_raw_job('w-1')]], ('golang', 'Netherlands'): [[_raw_job('w-1')]]})

    # when
    jobs = _collect(fake=fake, profile=profile, sleep=sleep)

    # then
    assert [job.external_id for job in jobs] == ['w-1']


def test_failed_search_is_skipped_and_the_other_searches_go_on(make_profile, sleep):
    """Checks that one broken search never stops the run, as the failure rules of the collectors say."""
    # given
    profile = make_profile(title_keywords=['engineer'], search_queries=['python'], locations=[models.Location(country='Netherlands'), models.Location(country='Germany')])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == 'jobs.workable.com' and request.url.params['location'] == 'Netherlands':
            return httpx.Response(500)
        if request.url.host == 'jobs.workable.com':
            return httpx.Response(200, json={'jobs': [_raw_job('w-9', city='Berlin')], 'nextPageToken': None})
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))

    # when
    jobs = workable.collect(profile=profile, client=client, sleep=sleep, is_known=lambda key: False)

    # then
    assert [job.external_id for job in jobs] == ['w-9']


def test_failed_search_is_logged_by_error_class_without_the_query(profile, sleep, caplog):
    """Checks that a failed search shows the status and the path only, because a query string can hold secrets."""
    # given
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503)))

    # when
    workable.collect(profile=profile, client=client, sleep=sleep, is_known=lambda key: False)

    # then
    assert 'query=python' not in caplog.text
    assert '503 https://jobs.workable.com/api/v1/jobs' in caplog.text


def test_answer_that_is_not_json_is_a_failed_search(profile, sleep):
    """Checks that a page of HTML instead of JSON, such as a block page, does not crash the run."""
    # given
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200, text='<html>blocked</html>')))

    # when
    jobs = workable.collect(profile=profile, client=client, sleep=sleep, is_known=lambda key: False)

    # then
    assert jobs == []


def test_company_site_label_is_a_second_guess_of_the_account(profile, sleep):
    """Checks that an account named like the company site is found when the company name does not match."""
    # given
    fake = FakeWorkable(accounts={'acme-site': [_widget_job(shortcode='SITE01')]})

    # when
    [job] = _collect(fake=fake, profile=profile, sleep=sleep)

    # then
    assert job.apply_url == 'https://apply.workable.com/acme-site/j/SITE01/apply/'


def test_account_with_a_different_posting_is_not_taken_for_the_company(profile, sleep):
    """Checks the proof: a guessed account without a posting of the same title and city gives no form link."""
    # given
    fake = FakeWorkable(accounts={'acmecorp': [_widget_job(title='Cook'), _widget_job(city='Paris')]})

    # when
    [job] = _collect(fake=fake, profile=profile, sleep=sleep)

    # then
    assert job.apply_url == 'https://jobs.workable.com/view/w-1/engineer'


def test_two_postings_with_the_same_title_and_city_give_no_form_link(profile, sleep):
    """Checks that an unclear match is not guessed, because a wrong form would send the application to a wrong job."""
    # given
    fake = FakeWorkable(accounts={'acmecorp': [_widget_job(shortcode='AAA111'), _widget_job(shortcode='BBB222')]})

    # when
    [job] = _collect(fake=fake, profile=profile, sleep=sleep)

    # then
    assert job.apply_url == 'https://jobs.workable.com/view/w-1/engineer'


def test_posting_listed_once_per_location_counts_as_one_posting(profile, sleep):
    """Checks that the same shortcode repeated in the widget list does not look like an unclear match."""
    # given
    fake = FakeWorkable(accounts={'acmecorp': [_widget_job(), _widget_job()]})

    # when
    [job] = _collect(fake=fake, profile=profile, sleep=sleep)

    # then
    assert job.apply_url == 'https://apply.workable.com/acmecorp/j/ABC123/apply/'


def test_job_that_fails_the_profile_rules_gets_no_form_request(profile, sleep):
    """Checks that the form link is looked up only for jobs that can be applied to, to save requests."""
    # given
    fake = FakeWorkable(pages={('python', 'Netherlands'): [[_raw_job(title='Head Chef')]]})

    # when
    [job] = _collect(fake=fake, profile=profile, sleep=sleep)

    # then
    assert fake.widget_accounts() == []
    assert job.apply_url == 'https://jobs.workable.com/view/w-1/engineer'


def test_known_job_gets_no_form_request(profile, sleep):
    """Checks that a job already stored costs no lookup, because its link is stored."""
    # given
    fake = FakeWorkable()

    # when
    _collect(fake=fake, profile=profile, sleep=sleep, known=frozenset({'workable:Acme Corp:w-1'}))

    # then
    assert fake.widget_accounts() == []


def test_account_list_is_requested_once_for_many_jobs_of_a_company(profile, sleep):
    """Checks that the widget list of an account is kept for the run, so a big employer costs one request."""
    # given
    pages = {('python', 'Netherlands'): [[_raw_job('w-1'), _raw_job('w-2', title='Data Engineer')]]}
    fake = FakeWorkable(pages=pages, accounts={'acmecorp': [_widget_job(), _widget_job(title='Data Engineer', shortcode='DDD444')]})

    # when
    jobs = _collect(fake=fake, profile=profile, sleep=sleep)

    # then
    assert fake.widget_accounts() == ['acmecorp']
    assert [job.apply_url for job in jobs] == [
        'https://apply.workable.com/acmecorp/j/ABC123/apply/',
        'https://apply.workable.com/acmecorp/j/DDD444/apply/',
    ]


def test_new_job_over_the_lookup_cap_is_left_for_a_later_run(profile, sleep, monkeypatch):
    """Checks the per-run cap of account requests: a stored job is never looked up again, so it must not lose its form."""
    # given
    monkeypatch.setattr(settings, 'WORKABLE_MAX_FORM_LOOKUPS_PER_RUN', 1)
    pages = {('python', 'Netherlands'): [[_raw_job('w-1', company='First Co'), _raw_job('w-2', company='Second Co')]]}
    fake = FakeWorkable(pages=pages, accounts={'firstco': [_widget_job()], 'secondco': [_widget_job()]})

    # when
    jobs = _collect(fake=fake, profile=profile, sleep=sleep)

    # then
    assert [job.apply_url for job in jobs] == ['https://apply.workable.com/firstco/j/ABC123/apply/']
    assert fake.widget_accounts() == ['firstco']


def test_failed_account_request_keeps_the_job_with_the_job_board_link(profile, sleep, caplog):
    """Checks that a network error of the form lookup never loses the job or stops the run."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == 'jobs.workable.com':
            return httpx.Response(200, json={'jobs': [_raw_job()], 'nextPageToken': None})
        raise httpx.ConnectError('down', request=request)

    client = httpx.Client(transport=httpx.MockTransport(handler))

    # when
    [job] = workable.collect(profile=profile, client=client, sleep=sleep, is_known=lambda key: False)

    # then
    assert job.apply_url == 'https://jobs.workable.com/view/w-1/engineer'
    assert 'workable form lookup failed' in caplog.text
