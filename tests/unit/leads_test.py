import logging

import attr
import httpx
import pytest

from job_autoapply import boards, leads, models, settings, store

GREENHOUSE_URL = 'https://boards.greenhouse.io/newco/jobs/1'


class FakeSleep:
    def __init__(self):
        self.pauses: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.pauses.append(seconds)


@pytest.fixture
def profile(make_profile) -> models.Profile:
    """A profile that passes the test leads, so the company name lookup runs for them."""
    return make_profile(title_keywords=['engineer', 'job'], locations=[models.Location(city='Berlin')])


@pytest.fixture
def job_store(tmp_path) -> store.JobStore:
    return store.JobStore(path=tmp_path / 'state.sqlite3')


@pytest.fixture
def make_lead():
    def _make_lead(
        external_id: str, source: models.SourceKind = models.SourceKind.ADZUNA, apply_url: str | None = None
    ) -> models.Job:
        return models.Job(
            source=source,
            company=f'Company {external_id}',
            external_id=external_id,
            title=f'Job {external_id}',
            location='Berlin',
            description='snippet',
            apply_url=apply_url or f'https://aggregator.example/ad/{external_id}',
        )

    return _make_lead


@pytest.fixture
def make_client():
    """Build a client for aggregator links: `/ad/<id>` redirects to the target given for that id, or answers 200.

    A target of None means a network error. Requested paths are recorded.
    """

    def _make_client(targets: dict[str, str | None]) -> tuple[httpx.Client, list[str]]:
        requested_paths: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host != 'aggregator.example':
                return httpx.Response(200, text='employer page')
            requested_paths.append(request.url.path)
            target = targets.get(request.url.path.rsplit('/', maxsplit=1)[-1], '')
            if target is None:
                raise httpx.ConnectError('connection refused', request=request)
            if target:
                return httpx.Response(302, headers={'Location': target})
            return httpx.Response(200, text='generic page')

        return httpx.Client(transport=httpx.MockTransport(handler)), requested_paths

    return _make_client


def test_lead_redirected_to_a_greenhouse_board_adds_the_board_and_is_not_stored_as_a_job(
    job_store, make_lead, make_client, profile):
    """Checks that the board collector, not the aggregator copy, becomes the source of the job."""
    # given
    job_store.add_leads(jobs=[make_lead('1')])
    client, _ = make_client({'1': GREENHOUSE_URL})

    # when
    result = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert result == leads.ResolveResult(resolved_to_boards=1, new_boards=['Company 1'], kept_as_jobs=0)
    assert job_store.boards() == [
        models.KnownBoard(source=models.SourceKind.GREENHOUSE, slug='newco', company='Company 1')
    ]
    assert job_store.pending() == []
    assert job_store.pending_leads(limit=10) == []


def test_lead_redirected_to_a_teamtailor_job_page_adds_the_career_host_as_a_board(
    job_store, make_lead, make_client, profile
):
    """Checks that a Teamtailor job page on the account host gives a board, so the feed brings the full posting."""
    # given
    job_store.add_leads(jobs=[make_lead('1')])
    client, _ = make_client({'1': 'https://newco.teamtailor.com/jobs/123-engineer'})

    # when
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert job_store.boards() == [
        models.KnownBoard(source=models.SourceKind.TEAMTAILOR, slug='newco.teamtailor.com', company='Company 1')
    ]


def test_board_found_in_the_middle_of_the_redirect_chain_is_used(job_store, make_lead, make_client, profile):
    """Checks that the redirect history is searched too, because the last page may be a generic one."""
    # given
    job_store.add_leads(jobs=[make_lead('1')])
    client, _ = make_client({'1': 'https://jobs.lever.co/initech/l-1'})

    # when
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert [board.slug for board in job_store.boards()] == ['initech']


def test_lead_without_a_board_becomes_a_pending_job(job_store, make_lead, make_client, profile):
    """Checks that a job with no employer board is not lost: it is kept as a normal job."""
    # given
    lead = make_lead('1')
    job_store.add_leads(jobs=[lead])
    client, _ = make_client({})

    # when
    result = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert result.kept_as_jobs == 1
    assert job_store.boards() == []
    assert job_store.pending() == [lead]
    assert job_store.pending_leads(limit=10) == []


@pytest.mark.parametrize('bad_url', ['http://[bad', 'ftp://aggregator.example/ad/1', 'http://'])
def test_lead_with_a_malformed_link_is_kept_as_a_job_and_the_next_lead_is_still_resolved(
    job_store, make_lead, make_client, bad_url, profile):
    """Checks that one bad link neither crashes every run nor blocks the other leads."""
    # given
    bad_lead = make_lead('1', apply_url=bad_url)
    job_store.add_leads(jobs=[bad_lead, make_lead('2')])
    client, _ = make_client({'2': GREENHOUSE_URL})

    # when
    result = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert (result.kept_as_jobs, result.resolved_to_boards) == (1, 1)
    assert job_store.pending() == [bad_lead]
    assert job_store.pending_leads(limit=10) == []


def test_page_with_two_different_boards_gives_no_board(job_store, make_lead, profile):
    """Checks that a footer of partner links does not make the first ATS link the employer board."""
    # given
    page = (
        '<a href="https://boards.greenhouse.io/partner/jobs/1">Partner</a> '
        '<a href="https://jobs.lever.co/other">Other</a>'
    )
    lead = make_lead('1')
    job_store.add_leads(jobs=[lead])
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, text=page, headers={'content-type': 'text/html'})
        )
    )

    # when
    result = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert (result.resolved_to_boards, result.kept_as_jobs) == (0, 1)
    assert job_store.boards() == []


def test_page_that_repeats_one_board_gives_that_board(job_store, make_lead, profile):
    """Checks that the same board in several links of a page is still found."""
    # given
    page = (
        '<a href="https://boards.greenhouse.io/acme/jobs/1">Apply</a> '
        '<script src="https://boards.greenhouse.io/embed/job_board/js?for=acme"></script>'
    )
    job_store.add_leads(jobs=[make_lead('1')])
    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, text=page, headers={'content-type': 'text/html'})
        )
    )

    # when
    result = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert result.resolved_to_boards == 1
    assert [board.slug for board in job_store.boards()] == ['acme']


def test_lead_redirected_to_an_eu_greenhouse_board_keeps_the_region(job_store, make_lead, make_client, profile):
    """Checks that the discovered board is collected from the EU API later."""
    # given
    job_store.add_leads(jobs=[make_lead('1')])
    client, _ = make_client({'1': 'https://job-boards.eu.greenhouse.io/eurco/jobs/1'})

    # when
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert [(board.slug, board.region) for board in job_store.boards()] == [('eurco', 'eu')]


def test_lead_redirected_to_an_eu_lever_board_keeps_the_region(job_store, make_lead, make_client, profile):
    """Checks that the discovered Lever board is collected from the EU API, as the US API has other boards."""
    # given
    job_store.add_leads(jobs=[make_lead('1')])
    client, _ = make_client({'1': 'https://jobs.eu.lever.co/eurco/l-1'})

    # when
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert [(board.source, board.slug, board.region) for board in job_store.boards()] == [
        (models.SourceKind.LEVER, 'eurco', 'eu')
    ]


def test_resolve_limit_holds_and_the_rest_is_resolved_next_run(job_store, make_lead, make_client, profile):
    """Checks the per-run cap, which keeps the number of requests to other sites small."""
    # given
    job_store.add_leads(jobs=[make_lead(str(number)) for number in range(3)])
    client, requested_paths = make_client({})

    # when
    first_run = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=2
    )
    second_run = leads.resolve_pending(profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=2)

    # then
    assert (first_run.kept_as_jobs, second_run.kept_as_jobs) == (2, 1)
    assert requested_paths == ['/ad/2', '/ad/1', '/ad/0']


def test_network_error_leaves_the_lead_pending_and_does_not_stop_the_others(
    job_store, make_lead, make_client, caplog, profile):
    """Checks that a broken link is tried again next run and the other leads are still resolved."""
    # given
    job_store.add_leads(jobs=[make_lead('1'), make_lead('2')])
    client, _ = make_client({'1': None, '2': GREENHOUSE_URL})

    # when
    with caplog.at_level(logging.WARNING):
        result = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert result.resolved_to_boards == 1
    assert [job.external_id for job in job_store.pending_leads(limit=10)] == ['1']
    assert [record.levelname for record in caplog.records] == ['WARNING']


def test_same_board_found_by_two_leads_is_stored_once(job_store, make_lead, make_client, profile):
    """Checks that two postings of one employer add one board and name it once in the summary."""
    # given
    job_store.add_leads(jobs=[make_lead('1'), make_lead('2')])
    client, _ = make_client({'1': GREENHOUSE_URL, '2': GREENHOUSE_URL})

    # when
    result = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert result.resolved_to_boards == 2
    assert result.new_boards == ['Company 2']
    assert len(job_store.boards()) == 1


def test_arbeitnow_link_to_a_board_needs_no_request(job_store, make_lead, make_client, profile):
    """Checks that a direct employer link is used without a request, so the pause is not wasted."""
    # given
    job_store.add_leads(
        jobs=[make_lead('1', source=models.SourceKind.ARBEITNOW, apply_url='https://jobs.ashbyhq.com/globex/a1')]
    )
    client, requested_paths = make_client({})

    # when
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert requested_paths == []
    assert [board.slug for board in job_store.boards()] == ['globex']


@pytest.mark.parametrize(
    'source',
    [models.SourceKind.INDEED, models.SourceKind.GLASSDOOR, models.SourceKind.LINKEDIN, models.SourceKind.HELLOWORK],
)
def test_jobspy_direct_link_to_a_board_needs_no_request(source, job_store, make_lead, make_client, profile):
    """Checks that an employer link from a scraped site is used without a request to that site."""
    # given
    job_store.add_leads(
        jobs=[make_lead('1', source=source, apply_url='https://boards.greenhouse.io/globex/jobs/1')]
    )
    client, requested_paths = make_client({})

    # when
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert requested_paths == []
    assert [(board.source, board.slug) for board in job_store.boards()] == [
        (models.SourceKind.GREENHOUSE, 'globex')
    ]


def test_adzuna_link_to_a_board_is_not_trusted_without_a_request(job_store, make_lead, make_client, profile):
    """Checks that Adzuna links are always followed, because they are redirects of the aggregator."""
    # given
    job_store.add_leads(jobs=[make_lead('1', apply_url='https://aggregator.example/ad/1')])
    client, requested_paths = make_client({})

    # when
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert requested_paths == ['/ad/1']


def test_pause_is_made_between_requests_only(job_store, make_lead, make_client, monkeypatch, profile):
    """Checks the pause between requests, so other sites are not hit too fast."""
    # given
    monkeypatch.setattr(settings, 'RESOLVE_PAUSE_SECONDS', 1.5)
    job_store.add_leads(jobs=[make_lead(str(number)) for number in range(3)])
    client, _ = make_client({})
    sleep = FakeSleep()

    # when
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=sleep, limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert sleep.pauses == [1.5, 1.5]


def test_known_lead_is_not_queued_again(job_store, make_lead, make_client, profile):
    """Checks that an aggregator job seen again after it was resolved is not looked up twice."""
    # given
    job_store.add_leads(jobs=[make_lead('1')])
    client, requested_paths = make_client({})
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # when
    new_count = job_store.add_leads(jobs=[make_lead('1')])
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert new_count == 0
    assert requested_paths == ['/ad/1']


@pytest.fixture
def make_page_client():
    """Build a client where every aggregator link answers with the given page."""

    def _make_page_client(page: str, content_type: str = 'text/html; charset=utf-8') -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, text=page, headers={'content-type': content_type})

        return httpx.Client(transport=httpx.MockTransport(handler))

    return _make_page_client


def test_board_in_the_apply_link_of_the_job_page_is_found(job_store, make_lead, make_page_client, profile):
    """Checks that an aggregator page with the employer ATS link in its Apply button gives the board."""
    # given
    job_store.add_leads(jobs=[make_lead('1', source=models.SourceKind.ARBEITNOW)])
    client = make_page_client('<html><a class="btn" href="https://jobs.ashbyhq.com/acme/abc/application">Apply</a>')

    # when
    result = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert result.resolved_to_boards == 1
    assert [board.slug for board in job_store.boards()] == ['acme']
    assert job_store.pending() == []


def test_html_escaped_greenhouse_embed_url_in_the_page_is_found(job_store, make_lead, make_page_client, profile):
    """Checks that an embed script URL with an escaped ampersand still gives the board."""
    # given
    job_store.add_leads(jobs=[make_lead('1')])
    client = make_page_client(
        '<script src="https://boards.greenhouse.io/embed/job_board/js?for=newco&amp;b=https%3A%2F%2Fx"></script>'
    )

    # when
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert [(board.source, board.slug) for board in job_store.boards()] == [
        (models.SourceKind.GREENHOUSE, 'newco')
    ]


def test_page_with_other_content_type_is_not_parsed(job_store, make_lead, make_page_client, profile):
    """Checks that a body that is not HTML is ignored, even if it holds a board URL."""
    # given
    lead = make_lead('1')
    job_store.add_leads(jobs=[lead])
    client = make_page_client('https://jobs.lever.co/initech/1', content_type='text/plain')

    # when
    result = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert result.kept_as_jobs == 1
    assert job_store.boards() == []


def test_page_without_ats_links_keeps_the_lead_as_a_job_with_the_external_apply_link(
    job_store, make_lead, make_page_client, profile):
    """Checks that the apply link to the employer site replaces the aggregator link of the kept job."""
    # given
    job_store.add_leads(jobs=[make_lead('1')])
    client = make_page_client(
        '<a href="/about">About us</a><a href="https://careers.example.org/job/7?x=1&amp;y=2"><b>Apply</b> now</a>'
    )

    # when
    result = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert result.kept_as_jobs == 1
    assert [job.apply_url for job in job_store.pending()] == ['https://careers.example.org/job/7?x=1&y=2']


def test_page_without_any_apply_link_keeps_the_original_url(job_store, make_lead, make_page_client, profile):
    """Checks that the original link stays when the page has no clear apply link."""
    # given
    lead = make_lead('1')
    job_store.add_leads(jobs=[lead])
    client = make_page_client('<a href="https://other.example.org/blog">Read more</a>')

    # when
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert job_store.pending() == [lead]


def test_page_bigger_than_the_limit_is_cut_and_is_not_an_error(
    job_store, make_lead, make_page_client, monkeypatch, profile):
    """Checks that a huge page is read only up to the limit, so a link after the limit is not seen."""
    # given
    monkeypatch.setattr(settings, 'MAX_PAGE_BYTES', 100)
    job_store.add_leads(jobs=[make_lead('1')])
    client = make_page_client('<p>' + 'x' * 200 + '</p><a href="https://jobs.lever.co/late/1">Apply</a>')

    # when
    result = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert result.kept_as_jobs == 1
    assert job_store.boards() == []
    assert job_store.pending_leads(limit=10) == []


@pytest.fixture
def make_career_site_client():
    """Build a client where the career site answers 200 and the Greenhouse API knows jobs only on given boards.

    `known_jobs` holds (slug, job id) pairs. Job id requests are recorded; board lists answer 404.
    The EU API host fails, as it has no DNS record.
    """

    def _make_career_site_client(known_jobs: set[tuple[str, str, str]]) -> tuple[httpx.Client, list[str]]:
        api_requests: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == 'boards-api.eu.greenhouse.io':
                raise httpx.ConnectError('name or service not known', request=request)
            if not request.url.host.startswith('boards-api'):
                return httpx.Response(200, text='career site')
            if request.url.path.endswith('/jobs'):
                return httpx.Response(404, json={})
            api_requests.append(f'{request.url.host}{request.url.path}')
            _, _, _, slug, _, job_id = request.url.path.split('/')
            found = (slug, job_id) in known_jobs
            return httpx.Response(200 if found else 404, json={})

        return httpx.Client(transport=httpx.MockTransport(handler)), api_requests

    return _make_career_site_client


def test_career_site_link_with_gh_jid_finds_the_board_by_the_host_name(
    job_store, make_lead, make_career_site_client, profile
):
    """Checks that a Greenhouse job behind a company domain gets its board, so the form can be filled."""
    # given
    lead = make_lead('1', apply_url='https://careers.datadoghq.com/detail/1/?gh_jid=555')
    job_store.add_leads(jobs=[lead])
    client, api_requests = make_career_site_client({('datadoghq', '555')})

    # when
    result = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert result == leads.ResolveResult(resolved_to_boards=1, new_boards=['Company 1'], kept_as_jobs=0)
    assert [board.slug for board in job_store.boards()] == ['datadoghq']
    assert 'boards-api.greenhouse.io/v1/boards/company1/jobs/555' in api_requests


def test_career_site_link_on_no_guessed_board_is_resolved_and_not_left_pending(
    job_store, make_lead, make_career_site_client, profile):
    """Checks that a missed guess asks only the one real API host: a failed request would keep the lead pending for ever."""
    # given
    job_store.add_leads(jobs=[make_lead('1', apply_url='https://jobs.example.co.uk/x?gh_jid=7')])
    client, api_requests = make_career_site_client(set())

    # when
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert job_store.pending_leads(limit=10) == []
    assert {request.split('/')[0] for request in api_requests} == {'boards-api.greenhouse.io'}


def test_career_site_link_whose_job_is_on_no_guessed_board_is_kept_as_a_job(
    job_store, make_lead, make_career_site_client, profile):
    """Checks that a wrong guess never creates a board: only an existing job id proves it."""
    # given
    job_store.add_leads(jobs=[make_lead('1', apply_url='https://careers.example.com/x?gh_jid=9')])
    client, _ = make_career_site_client(set())

    # when
    result = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert (result.kept_as_jobs, result.resolved_to_boards) == (1, 0)
    assert job_store.boards() == []


def test_career_site_link_without_a_numeric_gh_jid_makes_no_api_request(
    job_store, make_lead, make_career_site_client, profile):
    """Checks that a link with no usable job id does not cost API requests."""
    # given
    job_store.add_leads(jobs=[make_lead('1', apply_url='https://careers.example.com/x?gh_jid=abc')])
    client, api_requests = make_career_site_client(set())

    # when
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert api_requests == []


def test_newest_leads_are_resolved_first_so_old_failing_leads_do_not_block_fresh_ones(
    job_store, make_lead, make_client, profile
):
    """Checks the order: an old lead that fails stays pending, and the next run still reaches the fresh lead."""
    # given
    job_store.add_leads(jobs=[make_lead('old')])
    client, requested_paths = make_client({'old': None, 'fresh': GREENHOUSE_URL})
    leads.resolve_pending(profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=1)
    job_store.add_leads(jobs=[make_lead('fresh')])
    requested_paths.clear()

    # when
    result = leads.resolve_pending(profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=1)

    # then
    assert result.resolved_to_boards == 1
    assert requested_paths == ['/ad/fresh']
    assert [job.external_id for job in job_store.pending_leads(limit=10)] == ['old']


def test_lead_redirected_to_an_old_factorial_address_adds_the_current_career_host_as_a_board(
    job_store, make_lead, make_client, profile):
    """Checks that the old address and the current one give one board, so the list is read at the address that answers."""
    # given
    job_store.add_leads(jobs=[make_lead('1')])
    client, _ = make_client({'1': 'https://newco.factorialhr.com/job_posting/engineer-123'})

    # when
    leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )

    # then
    assert job_store.boards() == [
        models.KnownBoard(source=models.SourceKind.FACTORIAL, slug='newco.factorial.com', company='Company 1')
    ]


@pytest.fixture
def make_board_api_client():
    """Build a client where the lead link is blocked and the board lists hold the given titles.

    `titles_by_list` maps a board list address (host and path) to its titles; other lists answer 404.
    Board list requests are recorded.
    """

    def _make_board_api_client(titles_by_list: dict[str, list[str]]) -> tuple[httpx.Client, list[str]]:
        requested_lists: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.host == 'aggregator.example':
                return httpx.Response(403, text='blocked')
            board_list = f'{request.url.host}{request.url.path}'
            requested_lists.append(board_list)
            titles = titles_by_list.get(board_list)
            if titles is None:
                return httpx.Response(404, json={})
            if request.url.host.endswith('lever.co'):
                return httpx.Response(200, json=[{'text': title} for title in titles])
            return httpx.Response(200, json={'jobs': [{'title': title} for title in titles]})

        return httpx.Client(transport=httpx.MockTransport(handler)), requested_lists

    return _make_board_api_client


def _resolve(profile, job_store, client) -> leads.ResolveResult:
    return leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=FakeSleep(), limit=settings.MAX_RESOLVES_PER_RUN
    )


def test_blocked_lead_whose_company_board_has_the_same_title_adds_that_board(
    job_store, make_lead, make_board_api_client, profile):
    """Checks that a job site that blocks the server still leads to the company form, found by the company name."""
    # given
    lead = attr.evolve(make_lead('1'), company='Acme B.V.', title='Backend Engineer (m/f/d)')
    job_store.add_leads(jobs=[lead])
    client, _ = make_board_api_client({'boards-api.greenhouse.io/v1/boards/acme/jobs': ['Backend Engineer (M/F/D)']})

    # when
    result = _resolve(profile=profile, job_store=job_store, client=client)

    # then
    assert result == leads.ResolveResult(resolved_to_boards=1, new_boards=['Acme B.V.'], kept_as_jobs=0)
    assert [(board.source, board.slug) for board in job_store.boards()] == [(models.SourceKind.GREENHOUSE, 'acme')]
    assert job_store.pending() == []


def test_company_board_without_the_same_title_gives_no_board(job_store, make_lead, make_board_api_client, profile):
    """Checks that a board with the company name is not enough: another company can use the same name."""
    # given
    lead = attr.evolve(make_lead('1'), company='Acme', title='Backend Engineer')
    job_store.add_leads(jobs=[lead])
    client, _ = make_board_api_client({'boards-api.greenhouse.io/v1/boards/acme/jobs': ['Frontend Engineer']})

    # when
    result = _resolve(profile=profile, job_store=job_store, client=client)

    # then
    assert (result.resolved_to_boards, result.kept_as_jobs) == (0, 1)
    assert job_store.boards() == []


def test_lead_found_on_an_eu_lever_board_keeps_the_region(job_store, make_lead, make_board_api_client, profile):
    """Checks that an EU Lever board is read from the EU API, because the same name can be another board in the US."""
    # given
    lead = attr.evolve(make_lead('1'), company='Acme', title='Backend Engineer')
    job_store.add_leads(jobs=[lead])
    client, _ = make_board_api_client({'api.eu.lever.co/v0/postings/acme': ['Backend Engineer']})

    # when
    _resolve(profile=profile, job_store=job_store, client=client)

    # then
    [board] = job_store.boards()
    assert (board.source, board.slug, board.region) == (models.SourceKind.LEVER, 'acme', boards.REGION_EU)


def test_company_name_of_two_words_is_tried_as_one_word_and_with_a_hyphen(
    job_store, make_lead, make_board_api_client, profile
):
    """Checks both usual board names of a company with a space or a dot in its name."""
    # given
    lead = attr.evolve(make_lead('1'), company='Talon.One', title='Backend Engineer')
    job_store.add_leads(jobs=[lead])
    client, requested_lists = make_board_api_client(
        {'api.ashbyhq.com/posting-api/job-board/talon-one': ['Backend Engineer']}
    )

    # when
    _resolve(profile=profile, job_store=job_store, client=client)

    # then
    assert 'boards-api.greenhouse.io/v1/boards/talonone/jobs' in requested_lists
    assert [(board.source, board.slug) for board in job_store.boards()] == [(models.SourceKind.ASHBY, 'talon-one')]


def test_board_lists_are_asked_once_per_run_for_a_company_with_many_leads(
    job_store, make_lead, make_board_api_client, profile
):
    """Checks that an agency with many leads costs one request per board list, not one per lead."""
    # given
    job_store.add_leads(
        jobs=[attr.evolve(make_lead(external_id), company='Agency', title=f'Job {external_id}') for external_id in '12']
    )
    client, requested_lists = make_board_api_client({})

    # when
    result = _resolve(profile=profile, job_store=job_store, client=client)

    # then
    assert result.kept_as_jobs == 2
    assert len(requested_lists) == len(leads.NAME_GUESS_APIS)
    assert len(set(requested_lists)) == len(requested_lists)


def test_failed_board_list_request_keeps_the_lead_as_a_job_and_not_pending(job_store, make_lead, profile):
    """Checks that a broken board API never keeps a lead pending, which would block the queue."""
    # given
    job_store.add_leads(jobs=[attr.evolve(make_lead('1'), company='Acme', title='Backend Engineer')])

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == 'aggregator.example':
            return httpx.Response(403, text='blocked')
        raise httpx.ConnectError('connection refused', request=request)

    # when
    result = _resolve(profile=profile, job_store=job_store, client=httpx.Client(transport=httpx.MockTransport(handler)))

    # then
    assert result.kept_as_jobs == 1
    assert job_store.pending_leads(limit=10) == []


def test_lead_that_the_profile_rules_reject_costs_no_board_list_request(
    job_store, make_lead, make_board_api_client, profile
):
    """Checks that the company name lookup is spent only on jobs the person may want."""
    # given
    job_store.add_leads(jobs=[attr.evolve(make_lead('1'), company='Acme', title='Sales Manager')])
    client, requested_lists = make_board_api_client({})

    # when
    _resolve(profile=profile, job_store=job_store, client=client)

    # then
    assert requested_lists == []
