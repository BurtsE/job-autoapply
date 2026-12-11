import collections.abc
import html
import logging
import re
import urllib.parse

import attr
import httpx

from . import boards, job_filter, models, safe_log, settings, store
from .collectors import ashby, greenhouse, lever

log = logging.getLogger(__name__)

URL_PATTERN = re.compile(r'https?://[^\s"\'<>]+')
ANCHOR_PATTERN = re.compile(r'<a\s[^>]*?href\s*=\s*["\']([^"\']+)["\'][^>]*>(.*?)</a>', re.IGNORECASE | re.DOTALL)
TAG_PATTERN = re.compile(r'<[^>]*>')
APPLY_WORD = 'apply'
GREENHOUSE_JOB_ID_PARAM = 'gh_jid'
SECOND_LEVEL_SUFFIXES = frozenset({'co', 'com'})
MAX_SLUG_CANDIDATES = 3
LEGAL_FORM_WORDS = frozenset(
    {'ag', 'bv', 'gmbh', 'inc', 'limited', 'llc', 'ltd', 'nv', 'plc', 'sa', 'sarl', 'sas', 'se', 'sl', 'spa', 'srl'}
)
# Board lists asked for a company name; Lever keeps US and EU boards apart, so both are asked
NAME_GUESS_APIS = (
    (models.SourceKind.GREENHOUSE, boards.REGION_US, greenhouse.JOBS_URL),
    (models.SourceKind.LEVER, boards.REGION_US, lever.JOBS_URL),
    (models.SourceKind.LEVER, boards.REGION_EU, lever.EU_JOBS_URL),
    (models.SourceKind.ASHBY, boards.REGION_US, ashby.JOBS_URL),
)


@attr.s(kw_only=True, auto_attribs=True)
class ResolveResult:
    resolved_to_boards: int = 0
    new_boards: list[str] = attr.Factory(list)
    kept_as_jobs: int = 0


def _read_html_page(response: httpx.Response) -> str | None:
    """Return the start of an HTML page, cut at the size limit; other answers have no page."""
    if not response.is_success or 'html' not in response.headers.get('content-type', '').lower():
        return None
    body = b''
    for chunk in response.iter_bytes():
        body += chunk
        if len(body) >= settings.MAX_PAGE_BYTES:
            break
    return body[: settings.MAX_PAGE_BYTES].decode(response.encoding or 'utf-8', errors='replace')


def _board_in_page(page: str) -> boards.Board | None:
    """Find the employer board in the links of the page, if the page names exactly one board.

    A page with several boards, such as a footer of partner links, gives no safe answer.
    """
    found = {boards.board_from_url(url=url) for url in URL_PATTERN.findall(html.unescape(page))} - {None}
    return found.pop() if len(found) == 1 else None


def _external_apply_url(page: str, page_url: httpx.URL) -> str | None:
    """Return the link of an apply button that leads to another site."""
    for href, text in ANCHOR_PATTERN.findall(page):
        url = urllib.parse.urljoin(str(page_url), html.unescape(href))
        host = urllib.parse.urlsplit(url).hostname
        is_apply_text = APPLY_WORD in TAG_PATTERN.sub('', text).lower()
        if is_apply_text and host is not None and host != page_url.host and url.startswith(('http://', 'https://')):
            return url
    return None


def _greenhouse_job_id(urls: list[str]) -> str | None:
    """Return the `gh_jid` of the first link that has one; company career sites on Greenhouse carry it."""
    for url in urls:
        try:
            values = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get(GREENHOUSE_JOB_ID_PARAM)
        except ValueError:
            continue
        if values and values[0].isdigit():
            return values[0]
    return None


def _board_slug_candidates(company: str, urls: list[str]) -> list[str]:
    """Guess the board names: the company name and the main label of the career site host."""
    candidates = [re.sub(r'[^a-z0-9]', '', company.lower())]
    for url in urls:
        labels = (urllib.parse.urlsplit(url).hostname or '').lower().split('.')
        has_second_level_suffix = len(labels) >= 3 and labels[-2] in SECOND_LEVEL_SUFFIXES
        if len(labels) >= 2:
            candidates.append(labels[-3] if has_second_level_suffix else labels[-2])
    unique = list(dict.fromkeys(candidate for candidate in candidates if candidate))
    return unique[:MAX_SLUG_CANDIDATES]


def _board_with_job(job: models.Job, urls: list[str], client: httpx.Client) -> boards.Board | None:
    """Find the Greenhouse board of a career-site job by asking the public API for the `gh_jid` job.

    A job id that exists on the guessed board proves the guess. The API and the default form host serve every region.
    """
    job_id = _greenhouse_job_id(urls=urls)
    if job_id is None:
        return None
    for slug in _board_slug_candidates(company=job.company, urls=urls):
        response = client.get(greenhouse.JOB_URL.format(slug=slug, job_id=job_id))
        if response.status_code == httpx.codes.OK:
            return boards.Board(source=models.SourceKind.GREENHOUSE, slug=slug)
    return None


def _plain_text(text: str) -> str:
    return re.sub(r'[^a-z0-9]', '', text.lower())


def _company_slugs(company: str) -> list[str]:
    """Guess the board names from the company name: as one word and with hyphens, without the legal form.

    Single letters are dropped too, because they are the parts of forms like B.V. or S.L.
    """
    words = [
        word for word in re.findall(r'[a-z0-9]+', company.lower()) if len(word) > 1 and word not in LEGAL_FORM_WORDS
    ]
    return list(dict.fromkeys(slug for slug in (''.join(words), '-'.join(words)) if slug))


class BoardGuesser:
    """Find the board of a company by its name; a posting with the same title on that board proves the guess.

    Only jobs that pass the profile rules are looked up. The board lists are kept for the run, as one company often
    has many leads.
    """

    def __init__(self, client: httpx.Client, profile: models.Profile):
        self._client = client
        self._profile = profile
        self._titles: dict[tuple[models.SourceKind, str, str], set[str]] = {}

    def board_for(self, job: models.Job) -> boards.Board | None:
        title = _plain_text(job.title)
        if not title or not job_filter.check(job=job, profile=self._profile).passed:
            return None
        for slug in _company_slugs(company=job.company):
            for source, region, url in NAME_GUESS_APIS:
                if title in self._board_titles(source=source, region=region, url=url, slug=slug):
                    return boards.Board(source=source, slug=slug, region=region)
        return None

    def _board_titles(self, source: models.SourceKind, region: str, url: str, slug: str) -> set[str]:
        key = (source, region, slug)
        if key not in self._titles:
            self._titles[key] = self._load_titles(source=source, url=url, slug=slug)
        return self._titles[key]

    def _load_titles(self, source: models.SourceKind, url: str, slug: str) -> set[str]:
        """Return the posting titles of a board; a missing board or a failed request gives none, so the lead is kept."""
        try:
            response = self._client.get(url.format(slug=slug, skip=0, limit=lever.PAGE_SIZE))
            data = response.json() if response.status_code == httpx.codes.OK else None
        except (httpx.HTTPError, ValueError):
            return set()
        if source == models.SourceKind.LEVER:
            return _posting_titles(postings=data, title_key='text')
        return _posting_titles(postings=data.get('jobs') if isinstance(data, dict) else None, title_key='title')


def _posting_titles(postings: object, title_key: str) -> set[str]:
    """Return the plain titles of a board list; an answer of another shape gives none."""
    if not isinstance(postings, list):
        return set()
    return {_plain_text(str(posting.get(title_key) or '')) for posting in postings if isinstance(posting, dict)}


def _look_up_employer(
    job: models.Job, client: httpx.Client, board_guesser: BoardGuesser
) -> tuple[boards.Board | None, str]:
    """Follow the link; return the board found in the redirects, the page, the job id or the company name.

    Also return the best apply link.
    """
    with client.stream('GET', job.apply_url, follow_redirects=True) as response:
        urls = [job.apply_url, *(str(step.url) for step in response.history), str(response.url)]
        for url in urls:
            board = boards.board_from_url(url=url)
            if board is not None:
                return board, job.apply_url
        page = _read_html_page(response=response)
        board = _board_in_page(page=page) if page is not None else None
        apply_url = job.apply_url
        if page is not None:
            apply_url = _external_apply_url(page=page, page_url=response.url) or apply_url
    if board is None:
        board = _board_with_job(job=job, urls=urls, client=client)
    if board is None:
        board = board_guesser.board_for(job=job)
    return board, apply_url


def _save_outcome(
    job: models.Job, board: boards.Board | None, job_store: store.JobStore, result: ResolveResult
) -> None:
    """A found board replaces the job: the board collector fetches the full posting. Otherwise keep the job."""
    if board is None:
        job_store.add(jobs=[job])
        result.kept_as_jobs += 1
    else:
        is_new_board = job_store.add_board(
            source=board.source,
            slug=board.slug,
            company=job.company,
            origin=models.BoardOrigin.DISCOVERED,
            region=board.region,
        )
        result.resolved_to_boards += 1
        if is_new_board:
            result.new_boards.append(job.company)
    job_store.mark_lead_resolved(job=job, board=board)


def resolve_pending(
    profile: models.Profile,
    job_store: store.JobStore,
    client: httpx.Client,
    sleep: collections.abc.Callable[[float], None],
    limit: int,
) -> ResolveResult:
    """Look up the employer board of the newest leads, at most the limit; a lead with a network error stays pending."""
    result = ResolveResult()
    board_guesser = BoardGuesser(client=client, profile=profile)
    has_requested = False
    for job in job_store.pending_leads(limit=limit):
        board = boards.board_from_url(url=job.apply_url)
        if board is None:
            if has_requested:
                sleep(settings.RESOLVE_PAUSE_SECONDS)
            has_requested = True
            try:
                board, apply_url = _look_up_employer(job=job, client=client, board_guesser=board_guesser)
                job = attr.evolve(job, apply_url=apply_url)
            except (httpx.UnsupportedProtocol, httpx.InvalidURL, ValueError) as error:
                log.warning("lead has a bad link job=%s error=%s", job.key, type(error).__name__)
            except httpx.HTTPError as error:
                log.warning("resolve failed job=%s error=%s", job.key, safe_log.describe_error(error=error))
                continue
        _save_outcome(job=job, board=board, job_store=job_store, result=result)
    return result
