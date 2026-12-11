import datetime
import json
import pathlib

import httpx
import pytest

from job_autoapply import board_discovery, models, settings, store

FITTING_JOB = {'id': 1, 'title': 'Backend Engineer', 'location': {'name': 'Berlin'}, 'absolute_url': 'https://x.example/1'}
OTHER_JOB = {'id': 2, 'title': 'Chef', 'location': {'name': 'Paris'}, 'absolute_url': 'https://x.example/2'}
CRAWLS = ['CC-MAIN-3', 'CC-MAIN-2', 'CC-MAIN-1', 'CC-MAIN-0']
NOW = datetime.datetime(2026, 6, 1, 12, 0, tzinfo=datetime.timezone.utc)
HN_PAGE_SIZE = 2
TEAMTAILOR_FEED = b'<rss><channel><title>Acme Bank</title></channel></rss>'


def _make_lead(external_id: str, apply_url: str) -> models.Job:
    return models.Job(
        source=models.SourceKind.ADZUNA,
        company=f'Company {external_id}',
        external_id=external_id,
        title='Backend Engineer',
        location='Berlin',
        description='snippet',
        apply_url=apply_url,
    )


class FakeSleep:
    def __init__(self):
        self.pauses: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.pauses.append(seconds)


class FakeWeb:
    """Serve the crawl list, the index lines per host, and the board API; record every request path."""

    def __init__(
        self,
        index_urls: dict[str, list[str]],
        board_jobs: dict[str, list[dict]],
        failing_crawls=(),
        crawl_list_failing: bool = False,
        hn_comments: dict[str, list[str]] | None = None,
        hn_failing: bool = False,
        teamtailor_hosts: dict[str, str] | None = None,
    ):
        self.index_urls = index_urls
        self.board_jobs = board_jobs
        self.failing_crawls = set(failing_crawls)
        self.crawl_list_failing = crawl_list_failing
        self.hn_comments = hn_comments or {}
        self.hn_failing = hn_failing
        self.teamtailor_hosts = teamtailor_hosts or {}
        self.hn_params: list[dict[str, str]] = []
        self.hn_user_agents: list[str] = []
        self.requests: list[str] = []

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request.url.path)
        if request.url.host == 'index.commoncrawl.org':
            return self._handle_index(request=request)
        if request.url.host == 'hn.algolia.com':
            return self._handle_hn(request=request)
        if request.url.host.endswith('.teamtailor.com') or request.url.host in self.teamtailor_hosts.values():
            return self._handle_teamtailor(request=request)
        slug = request.url.path.split('/')[3]
        if slug not in self.board_jobs:
            return httpx.Response(404, json={'error': 'not found'})
        if request.url.path.endswith('/jobs'):
            return httpx.Response(200, json={'jobs': self.board_jobs[slug]})
        return httpx.Response(200, json={'name': slug.title()})

    def _handle_teamtailor(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if request.url.path == '/jobs.rss':
            return httpx.Response(200, content=TEAMTAILOR_FEED)
        if host in self.teamtailor_hosts.values():
            return httpx.Response(200)
        target = self.teamtailor_hosts.get(host.removesuffix('.teamtailor.com'))
        if target is None:
            return httpx.Response(404)
        if target == host:
            return httpx.Response(200)
        return httpx.Response(301, headers={'location': f'https://{target}/'})

    def _handle_hn(self, request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        self.hn_params.append(params)
        self.hn_user_agents.append(request.headers['user-agent'])
        if self.hn_failing:
            return httpx.Response(503, text='unavailable')
        comments = self.hn_comments.get(params['query'], [])
        start = int(params['page']) * HN_PAGE_SIZE
        hits = [{'comment_text': text} for text in comments[start : start + HN_PAGE_SIZE]]
        return httpx.Response(200, json={'hits': hits, 'nbPages': -(-len(comments) // HN_PAGE_SIZE)})

    def _handle_index(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == '/collinfo.json' and self.crawl_list_failing:
            return httpx.Response(500, text='error')
        if request.url.path == '/collinfo.json':
            return httpx.Response(200, json=[{'id': crawl_id} for crawl_id in CRAWLS])
        crawl_id = request.url.path.removeprefix('/').removesuffix('-index')
        if crawl_id in self.failing_crawls:
            return httpx.Response(504, text='gateway timeout')
        params = request.url.params
        if params.get('showNumPages') == 'true':
            return httpx.Response(200, json={'pages': 1})
        host = params['url'].removesuffix('/*')
        lines = [json.dumps({'url': url}) for url in self.index_urls.get(host, [])]
        return httpx.Response(200, text='\n'.join(lines))


class BrokenBoardApiWeb(FakeWeb):
    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == 'boards-api.greenhouse.io':
            return httpx.Response(500, text='server error')
        return super().handle(request=request)


@pytest.fixture
def profile(make_profile) -> models.Profile:
    return make_profile(title_keywords=['engineer'], locations=[models.Location(city='Berlin')])


@pytest.fixture
def job_store(tmp_path) -> store.JobStore:
    return store.JobStore(path=tmp_path / 'state.sqlite3')


@pytest.fixture
def checked_path(tmp_path):
    return tmp_path / 'checked.txt'


@pytest.fixture
def teamtailor_checked_path(tmp_path):
    return tmp_path / 'teamtailor_checked.txt'


@pytest.fixture
def discover(profile, job_store, checked_path, teamtailor_checked_path):
    def _discover(
        web: FakeWeb,
        sleep: FakeSleep | None = None,
        slugs_path: pathlib.Path | None = None,
        now: datetime.datetime = NOW,
    ) -> board_discovery.DiscoveryResult:
        return board_discovery.discover(
            client=web.client(),
            sleep=sleep or FakeSleep(),
            profile=profile,
            job_store=job_store,
            checked_path=checked_path,
            teamtailor_checked_path=teamtailor_checked_path,
            now=now,
            slugs_path=slugs_path,
        )

    return _discover


def test_slugs_come_from_all_hosts_without_embed_links_and_duplicates(discover, job_store):
    """Checks which links name a board: three hosts, the EU region kept, embed links skipped, one entry per slug."""
    # given
    web = FakeWeb(
        index_urls={
            'boards.greenhouse.io': [
                'https://boards.greenhouse.io/alpha/jobs/1',
                'https://boards.greenhouse.io/alpha/jobs/2',
                'https://boards.greenhouse.io/embed/job_app?for=hidden',
                'https://boards.greenhouse.io/embed/js',
            ],
            'job-boards.greenhouse.io': ['https://job-boards.greenhouse.io/Beta'],
            'job-boards.eu.greenhouse.io': ['https://job-boards.eu.greenhouse.io/gamma/jobs/9'],
        },
        board_jobs={slug: [FITTING_JOB] for slug in ('alpha', 'beta', 'gamma', 'hidden')},
    )

    # when
    result = discover(web=web)

    # then
    assert result.candidates == 3
    assert {(board.slug, board.region) for board in job_store.boards()} == {('alpha', 'us'), ('beta', 'us'), ('gamma', 'eu')}


def test_busy_index_is_retried_and_a_crawl_that_keeps_failing_gives_way_to_an_older_one(discover):
    """Checks the 504 case: the same crawl is asked once more after a pause, then the next older crawl is used."""
    # given
    web = FakeWeb(
        index_urls={'boards.greenhouse.io': ['https://boards.greenhouse.io/alpha/jobs/1']},
        board_jobs={'alpha': [FITTING_JOB]},
        failing_crawls={'CC-MAIN-3'},
    )
    sleep = FakeSleep()

    # when
    result = discover(web=web, sleep=sleep)

    # then
    assert result.sources_used == ['CC-MAIN-2', 'hacker-news']
    assert result.candidates == 1
    assert sleep.pauses[:1] == [10]


def test_discovery_stops_after_two_crawls_that_keep_failing(discover):
    """Checks that the run ends with no candidates instead of walking back through every old crawl."""
    # given
    web = FakeWeb(index_urls={}, board_jobs={}, failing_crawls=CRAWLS)

    # when
    result = discover(web=web)

    # then
    assert (result.sources_used, result.candidates) == (['hacker-news'], 0)
    assert '/CC-MAIN-1-index' not in web.requests


def test_known_boards_are_not_checked_again(discover, job_store):
    """Checks that a slug the store already has as a board costs no request to the board API."""
    # given
    job_store.add_board(
        source=models.SourceKind.GREENHOUSE, slug='Alpha', company='Alpha', origin=models.BoardOrigin.PROFILE
    )
    web = FakeWeb(
        index_urls={'boards.greenhouse.io': ['https://boards.greenhouse.io/alpha/jobs/1']},
        board_jobs={'alpha': [FITTING_JOB]},
    )

    # when
    result = discover(web=web)

    # then
    assert result.checked == 0
    assert '/v1/boards/alpha/jobs' not in web.requests


def test_board_with_a_fitting_job_is_added_with_its_company_name_and_one_without_is_not(discover, job_store):
    """Checks the keep rule: the profile title and location rules decide."""
    # given
    web = FakeWeb(
        index_urls={
            'boards.greenhouse.io': ['https://boards.greenhouse.io/fits/jobs/1', 'https://boards.greenhouse.io/other/jobs/1']
        },
        board_jobs={'fits': [OTHER_JOB, FITTING_JOB], 'other': [OTHER_JOB]},
    )

    # when
    result = discover(web=web)

    # then
    assert result.kept == ['Fits']
    assert [(board.slug, board.company) for board in job_store.boards()] == [('fits', 'Fits')]


def test_second_run_skips_slugs_checked_before_even_when_they_were_rejected(discover):
    """Checks the checked list: a rejected slug and a missing board are not asked again."""
    # given
    web = FakeWeb(
        index_urls={
            'boards.greenhouse.io': [f'https://boards.greenhouse.io/{slug}/jobs/1' for slug in ('fits', 'other', 'gone')]
        },
        board_jobs={'fits': [FITTING_JOB], 'other': [OTHER_JOB]},
    )
    discover(web=web)
    web.requests.clear()

    # when
    result = discover(web=web)

    # then
    assert result.checked == 0
    assert not any(path.startswith('/v1/boards') for path in web.requests)


def test_board_check_that_fails_is_tried_again_in_the_next_run(discover, checked_path):
    """Checks that a server error does not mark the slug as checked, so a good board is not lost."""
    # given
    web = BrokenBoardApiWeb(
        index_urls={'boards.greenhouse.io': ['https://boards.greenhouse.io/alpha/jobs/1']},
        board_jobs={'alpha': [FITTING_JOB]},
    )

    # when
    result = discover(web=web)

    # then
    assert (result.checked, result.kept) == (1, [])
    assert not checked_path.exists()


def test_one_run_checks_at_most_the_capped_number_of_slugs_and_the_next_run_goes_on(discover, monkeypatch):
    """Checks the per-run cap: the rest of the slugs waits for the next run, with a pause between requests."""
    # given
    monkeypatch.setattr(settings, 'DISCOVERY_MAX_BOARDS_PER_RUN', 2)
    monkeypatch.setattr(settings, 'DISCOVERY_REQUEST_PAUSE_SECONDS', 7)
    slugs = ['a1', 'b2', 'c3']
    web = FakeWeb(
        index_urls={'boards.greenhouse.io': [f'https://boards.greenhouse.io/{slug}/jobs/1' for slug in slugs]},
        board_jobs={slug: [FITTING_JOB] for slug in slugs},
    )
    sleep = FakeSleep()

    # when
    first = discover(web=web, sleep=sleep)
    second = discover(web=web)

    # then
    assert (first.checked, second.checked) == (2, 1)
    assert sleep.pauses == [7]


def test_slug_file_replaces_the_index_and_its_boards_are_checked_the_same_way(discover, job_store, tmp_path):
    """Checks the way around a broken index: slugs come from a file, bad lines are skipped, the index is not asked."""
    # given
    slugs_path = tmp_path / 'slugs.txt'
    slugs_path.write_text('Fits\nother\n\nnot a slug\nembed\n', encoding='utf-8')
    web = FakeWeb(index_urls={}, board_jobs={'fits': [FITTING_JOB], 'other': [OTHER_JOB]})

    # when
    result = discover(web=web, slugs_path=slugs_path)

    # then
    assert (result.sources_used, result.candidates, result.kept) == (['slugs.txt'], 2, ['Fits'])
    assert [board.slug for board in job_store.boards()] == ['fits']


def test_hn_comments_give_greenhouse_slugs_from_every_link_shape():
    """Checks the slug rules on comment text: escaped html, bare links, the EU host, embed links, odd segments."""
    # given
    comments = [
        '<a href="https:&#x2F;&#x2F;boards.greenhouse.io&#x2F;Alpha&#x2F;jobs&#x2F;1">link</a>',
        'Apply at job-boards.greenhouse.io/beta. Or https://job-boards.eu.greenhouse.io/gamma/jobs/9)',
        'https://boards.greenhouse.io/embed/job_app?for=Delta and https://boards.greenhouse.io/embed/js',
        'https://boards.greenhouse.io/v1 https://boards.greenhouse.io/not%20a%20slug',
    ]
    web = FakeWeb(index_urls={}, board_jobs={}, hn_comments={'greenhouse.io': comments})

    # when
    candidates = board_discovery.collect_hn_candidates(client=web.client(), now=NOW)

    # then
    assert {(board.slug, board.region) for board in candidates.greenhouse.values()} == {
        ('alpha', 'us'),
        ('beta', 'us'),
        ('gamma', 'eu'),
        ('delta', 'us'),
    }


def test_hn_comments_give_teamtailor_account_names_without_non_account_hosts():
    """Checks that only account hosts count: www, app, career and support are product hosts, not companies."""
    # given
    comments = [
        'Jobs: https://Tibber.teamtailor.com/jobs/1 and lunar.teamtailor.com',
        'See www.teamtailor.com, app.teamtailor.com, career.teamtailor.com, support.teamtailor.com',
        'A page at other.sub.teamtailor.com is not an account',
    ]
    web = FakeWeb(index_urls={}, board_jobs={}, hn_comments={'teamtailor.com': comments})

    # when
    candidates = board_discovery.collect_hn_candidates(client=web.client(), now=NOW)

    # then
    assert candidates.teamtailor_names == {'tibber', 'lunar'}


def test_hn_search_reads_every_page_within_the_day_window_with_a_generic_user_agent():
    """Checks the request: page after page up to the page count, recent comments only, nothing personal sent."""
    # given
    comments = [f'https://boards.greenhouse.io/slug{number}' for number in range(5)]
    web = FakeWeb(index_urls={}, board_jobs={}, hn_comments={'greenhouse.io': comments})

    # when
    candidates = board_discovery.collect_hn_candidates(client=web.client(), now=NOW)

    # then
    greenhouse_requests = [params for params in web.hn_params if params['query'] == 'greenhouse.io']
    oldest = int(NOW.timestamp()) - settings.DISCOVERY_HN_DAYS * 24 * 60 * 60
    assert len(candidates.greenhouse) == 5
    assert [params['page'] for params in greenhouse_requests] == ['0', '1', '2']
    assert greenhouse_requests[0]['numericFilters'] == f'created_at_i>{oldest}'
    assert greenhouse_requests[0]['tags'] == 'comment'
    assert set(web.hn_user_agents) == {board_discovery.HN_USER_AGENT}


def test_hn_failure_gives_no_candidates_and_raises_nothing():
    """Checks that a broken Hacker News answer never stops a discovery run."""
    # given
    web = FakeWeb(index_urls={}, board_jobs={}, hn_failing=True)

    # when
    candidates = board_discovery.collect_hn_candidates(client=web.client(), now=NOW)

    # then
    assert (candidates.greenhouse, candidates.teamtailor_names) == ({}, set())


def test_run_without_a_slug_file_checks_the_union_of_crawl_and_hn_slugs(discover, job_store):
    """Checks that both sources feed one run, and a slug found by both is checked once."""
    # given
    web = FakeWeb(
        index_urls={'boards.greenhouse.io': ['https://boards.greenhouse.io/alpha/jobs/1', 'https://boards.greenhouse.io/both']},
        board_jobs={slug: [FITTING_JOB] for slug in ('alpha', 'both', 'beta')},
        hn_comments={'greenhouse.io': ['https://boards.greenhouse.io/beta', 'https://boards.greenhouse.io/both/jobs/2']},
    )

    # when
    result = discover(web=web)

    # then
    assert result.sources_used == ['CC-MAIN-3', 'hacker-news']
    assert (result.candidates, result.checked) == (3, 3)
    assert {board.slug for board in job_store.boards()} == {'alpha', 'beta', 'both'}


def test_failing_crawl_list_gives_no_crawl_candidates_and_hn_still_works(discover, job_store):
    """Checks that a Common Crawl error of any kind, here a broken crawl list, does not stop the run."""
    # given
    web = FakeWeb(
        index_urls={},
        board_jobs={'beta': [FITTING_JOB]},
        hn_comments={'greenhouse.io': ['https://boards.greenhouse.io/beta']},
        crawl_list_failing=True,
    )
    sleep = FakeSleep()

    # when
    result = discover(web=web, sleep=sleep)

    # then
    assert result.sources_used == ['hacker-news']
    assert [board.slug for board in job_store.boards()] == ['beta']


def test_broken_hn_leaves_the_crawl_candidates_in_place(discover, job_store):
    """Checks that Hacker News being down does not hide the other source."""
    # given
    web = FakeWeb(
        index_urls={'boards.greenhouse.io': ['https://boards.greenhouse.io/alpha/jobs/1']},
        board_jobs={'alpha': [FITTING_JOB]},
        hn_failing=True,
    )

    # when
    result = discover(web=web)

    # then
    assert result.kept == ['Alpha']


def test_slug_file_ignores_hn(discover, tmp_path):
    """Checks that a slug file means file only: Hacker News is not asked."""
    # given
    slugs_path = tmp_path / 'slugs.txt'
    slugs_path.write_text('alpha\n', encoding='utf-8')
    web = FakeWeb(
        index_urls={}, board_jobs={'alpha': [FITTING_JOB]}, hn_comments={'greenhouse.io': ['https://boards.greenhouse.io/beta']}
    )

    # when
    result = discover(web=web, slugs_path=slugs_path)

    # then
    assert (result.sources_used, result.candidates, web.hn_params) == (['slugs.txt'], 1, [])


def test_hn_teamtailor_names_become_boards_and_known_or_checked_names_are_skipped(discover, job_store, teamtailor_checked_path):
    """Checks the Teamtailor path: new names are added, a known host and a checked name cost no request."""
    # given
    job_store.add_board(
        source=models.SourceKind.TEAMTAILOR, slug='known.teamtailor.com', company='Known', origin=models.BoardOrigin.SEED
    )
    teamtailor_checked_path.write_text(f'seen {NOW.date().isoformat()}\n', encoding='utf-8')
    web = FakeWeb(
        index_urls={},
        board_jobs={},
        hn_comments={'teamtailor.com': ['fresh.teamtailor.com known.teamtailor.com seen.teamtailor.com']},
        teamtailor_hosts={'fresh': 'jobs.fresh.example', 'known': 'known.teamtailor.com', 'seen': 'seen.teamtailor.com'},
    )

    # when
    result = discover(web=web)

    # then
    assert result.teamtailor_added == ['fresh']
    assert result.teamtailor_checked == 1
    assert {board.slug for board in job_store.boards()} == {'known.teamtailor.com', 'jobs.fresh.example'}
    assert teamtailor_checked_path.read_text(encoding='utf-8').split() == ['seen', '2026-06-01', 'fresh', '2026-06-01']


def test_summary_shows_sources_greenhouse_kept_and_teamtailor_added(discover):
    """Checks the console lines for all three parts of a run."""
    # given
    web = FakeWeb(
        index_urls={},
        board_jobs={'beta': [FITTING_JOB]},
        hn_comments={
            'greenhouse.io': ['https://boards.greenhouse.io/beta'],
            'teamtailor.com': ['fresh.teamtailor.com'],
        },
        teamtailor_hosts={'fresh': 'fresh.teamtailor.com'},
    )
    result = discover(web=web)

    # when
    lines = board_discovery.format_summary(result=result)

    # then
    assert lines == [
        'Sources used: CC-MAIN-3, hacker-news',
        'Candidate slugs: 1, not known or checked yet: 1',
        'Checked: 1',
        'Greenhouse boards kept: 1',
        '  Beta',
        'Teamtailor names checked: 1, boards added: 1',
        '  fresh',
        'Leads resolved to boards: 0, new boards: 0, kept as jobs: 0',
    ]


def test_slug_checked_without_a_fitting_job_is_checked_again_after_the_recheck_period(discover, job_store, monkeypatch):
    """Checks that a company that posts a fitting job later is found: the slug is asked again after the period."""
    # given
    monkeypatch.setattr(settings, 'DISCOVERY_RECHECK_DAYS', 30)
    web = FakeWeb(
        index_urls={'boards.greenhouse.io': ['https://boards.greenhouse.io/late/jobs/1']}, board_jobs={'late': [OTHER_JOB]}
    )
    discover(web=web)
    web.board_jobs['late'] = [FITTING_JOB]

    # when
    too_early = discover(web=web, now=NOW + datetime.timedelta(days=29))
    in_time = discover(web=web, now=NOW + datetime.timedelta(days=31))

    # then
    assert (too_early.checked, in_time.checked) == (0, 1)
    assert [board.slug for board in job_store.boards()] == ['late']


def test_slug_line_without_a_date_counts_as_checked_long_ago(discover, checked_path):
    """Checks the old file format: a line with only a slug is checked again."""
    # given
    checked_path.write_text('alpha\n', encoding='utf-8')
    web = FakeWeb(
        index_urls={'boards.greenhouse.io': ['https://boards.greenhouse.io/alpha/jobs/1']}, board_jobs={'alpha': [OTHER_JOB]}
    )

    # when
    result = discover(web=web)

    # then
    assert result.checked == 1
    assert checked_path.read_text(encoding='utf-8').splitlines() == ['alpha', 'alpha 2026-06-01']


def test_newest_check_date_of_a_slug_wins(discover, checked_path):
    """Checks that a later check hides an older one, so a re-checked slug waits a full period again."""
    # given
    checked_path.write_text('alpha 2020-01-01\nalpha 2026-05-30\n', encoding='utf-8')
    web = FakeWeb(
        index_urls={'boards.greenhouse.io': ['https://boards.greenhouse.io/alpha/jobs/1']}, board_jobs={'alpha': [FITTING_JOB]}
    )

    # when
    result = discover(web=web)

    # then
    assert result.checked == 0


def test_discovery_also_resolves_waiting_leads_up_to_its_own_cap(discover, job_store, monkeypatch):
    """Checks that the nightly job looks up leads too, newest first, with its own cap."""
    # given
    monkeypatch.setattr(settings, 'DISCOVERY_MAX_RESOLVES', 1)
    old_lead = _make_lead(external_id='old', apply_url='https://boards.greenhouse.io/oldco/jobs/1')
    fresh_lead = _make_lead(external_id='fresh', apply_url='https://boards.greenhouse.io/newco/jobs/1')
    job_store.add_leads(jobs=[old_lead])
    job_store.add_leads(jobs=[fresh_lead])
    web = FakeWeb(index_urls={}, board_jobs={})

    # when
    result = discover(web=web)

    # then
    assert (result.resolved.resolved_to_boards, result.resolved.new_boards) == (1, [fresh_lead.company])
    assert [job.external_id for job in job_store.pending_leads(limit=10)] == ['old']
