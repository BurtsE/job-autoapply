import collections.abc
import contextlib
import datetime
import html
import json
import logging
import pathlib
import re

import attr
import httpx

from . import boards, job_filter, leads, models, safe_log, settings, store, teamtailor_boards
from .collectors import greenhouse

log = logging.getLogger(__name__)

HTTP_TIMEOUT_SECONDS = 60
CRAWL_LIST_URL = 'https://index.commoncrawl.org/collinfo.json'
CRAWL_INDEX_URL = 'https://index.commoncrawl.org/{crawl_id}-index'
# The index is often down for hours; short tries leave the night time for the sources that answer
MAX_CRAWLS = 2
MAX_ATTEMPTS = 2
RETRY_PAUSE_SECONDS = 10
RETRY_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
CHECKED_FILE_NAME = 'discovery_checked.txt'
TEAMTAILOR_CHECKED_FILE_NAME = 'discovery_teamtailor_checked.txt'
HN_SOURCE_NAME = 'hacker-news'
SLUG_PATTERN = re.compile(r'^[a-z0-9][a-z0-9_-]*$')
NOT_SLUG_SEGMENTS = frozenset({'v1', 'robots.txt', 'favicon.ico'})
HN_SEARCH_URL = 'https://hn.algolia.com/api/v1/search_by_date'
HN_QUERIES = ('greenhouse.io', 'teamtailor.com')
HN_HITS_PER_PAGE = 1000
HN_MAX_PAGES = 50
HN_USER_AGENT = 'Mozilla/5.0 (compatible; job-board-discovery)'
SECONDS_PER_DAY = 24 * 60 * 60
GREENHOUSE_LINK_PATTERN = re.compile(
    r'(?:https?://)?(?:job-)?boards(?:\.eu)?\.greenhouse\.io/[^\s"\'<>]+', re.IGNORECASE
)
TEAMTAILOR_NAME_PATTERN = re.compile(r'(?<![a-z0-9.-])([a-z0-9][a-z0-9-]*)\.teamtailor\.com', re.IGNORECASE)
LINK_TRAILING_CHARACTERS = '.,;:!?)]}'
NOT_TEAMTAILOR_ACCOUNTS = frozenset({'www', 'app', 'career', 'careers', 'support', 'api', 'docs', 'help', 'blog'})

Sleep = collections.abc.Callable[[float], None]


class IndexUnavailable(Exception):
    """The Common Crawl index kept failing for one crawl."""


CRAWL_ERRORS = (IndexUnavailable, httpx.HTTPError, ValueError, KeyError, TypeError)


@attr.s(kw_only=True, auto_attribs=True)
class HnCandidates:
    greenhouse: dict[str, boards.Board] = attr.Factory(dict)
    teamtailor_names: set[str] = attr.Factory(set)


@attr.s(kw_only=True, auto_attribs=True)
class DiscoveryResult:
    sources_used: list[str] = attr.Factory(list)
    candidates: int = 0
    unchecked: int = 0
    checked: int = 0
    kept: list[str] = attr.Factory(list)
    teamtailor_checked: int = 0
    teamtailor_added: list[str] = attr.Factory(list)
    resolved: leads.ResolveResult = attr.Factory(leads.ResolveResult)


def _board_from_link(url: str, allow_embed: bool) -> boards.Board | None:
    """Return the Greenhouse board that a link names, with the slug rules of discovery."""
    board = boards.board_from_url(url=url)
    if board is None or board.source != models.SourceKind.GREENHOUSE:
        return None
    is_embed = f'/{boards.GREENHOUSE_EMBED_SEGMENT}/' in url or url.endswith(f'/{boards.GREENHOUSE_EMBED_SEGMENT}')
    if is_embed and not allow_embed:
        return None
    slug = board.slug.lower()
    if slug in NOT_SLUG_SEGMENTS or SLUG_PATTERN.match(slug) is None:
        return None
    return board._replace(slug=slug)


def board_from_index_url(url: str) -> boards.Board | None:
    """Return the Greenhouse board that an indexed link names; embed and file-like links name none."""
    return _board_from_link(url=url, allow_embed=False)


def _open_stream(client: httpx.Client, url: str, params: dict[str, str], sleep: Sleep) -> httpx.Response:
    """Start a GET and return the open answer; busy answers and network errors are retried with a growing pause."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            response = client.send(client.build_request('GET', url, params=params), stream=True)
        except httpx.TransportError as error:
            reason = type(error).__name__
        else:
            if response.status_code not in RETRY_STATUS_CODES:
                return response
            response.close()
            reason = f'status {response.status_code}'
        log.warning("index request failed url=%s attempt=%s reason=%s", url, attempt, reason)
        if attempt < MAX_ATTEMPTS:
            sleep(RETRY_PAUSE_SECONDS * attempt)
    raise IndexUnavailable(url)


def _stream_lines(client: httpx.Client, url: str, params: dict[str, str], sleep: Sleep) -> collections.abc.Iterator[str]:
    """Yield the lines of an answer one by one, so a big answer is never held in memory."""
    with contextlib.closing(_open_stream(client=client, url=url, params=params, sleep=sleep)) as response:
        if not response.is_success:
            raise IndexUnavailable(f'{url} status {response.status_code}')
        try:
            yield from response.iter_lines()
        except httpx.TransportError as error:
            raise IndexUnavailable(url) from error


def newest_crawl_ids(client: httpx.Client, sleep: Sleep) -> list[str]:
    """Return the ids of the newest crawls, newest first."""
    text = ''.join(_stream_lines(client=client, url=CRAWL_LIST_URL, params={}, sleep=sleep))
    return [crawl['id'] for crawl in json.loads(text)][:MAX_CRAWLS]


def _page_count(client: httpx.Client, index_url: str, host: str, sleep: Sleep) -> int:
    params = {'url': f'{host}/*', 'output': 'json', 'showNumPages': 'true'}
    text = ''.join(_stream_lines(client=client, url=index_url, params=params, sleep=sleep))
    return int(json.loads(text)['pages'])


def _indexed_urls(client: httpx.Client, index_url: str, host: str, sleep: Sleep) -> collections.abc.Iterator[str]:
    for page in range(_page_count(client=client, index_url=index_url, host=host, sleep=sleep)):
        params = {'url': f'{host}/*', 'output': 'json', 'fl': 'url', 'page': str(page)}
        for line in _stream_lines(client=client, url=index_url, params=params, sleep=sleep):
            try:
                yield json.loads(line)['url']
            except (ValueError, KeyError, TypeError):
                continue


def _collect_from_newest_crawl(client: httpx.Client, sleep: Sleep, result: DiscoveryResult) -> dict[str, boards.Board]:
    candidates: dict[str, boards.Board] = {}
    for crawl_id in newest_crawl_ids(client=client, sleep=sleep):
        index_url = CRAWL_INDEX_URL.format(crawl_id=crawl_id)
        try:
            for host in sorted(boards.GREENHOUSE_HOSTS):
                for url in _indexed_urls(client=client, index_url=index_url, host=host, sleep=sleep):
                    board = board_from_index_url(url=url)
                    if board is not None:
                        candidates.setdefault(board.slug, board)
        except IndexUnavailable as error:
            log.warning("crawl skipped crawl=%s error=%s", crawl_id, error)
            continue
        result.sources_used.append(crawl_id)
        break
    return candidates


def collect_candidates(client: httpx.Client, sleep: Sleep, result: DiscoveryResult) -> dict[str, boards.Board]:
    """Collect board slugs from the newest crawl that answers; a crawl that keeps failing is replaced by an older one.

    Any other failure of the index gives no candidates, so the other sources still run.
    """
    try:
        return _collect_from_newest_crawl(client=client, sleep=sleep, result=result)
    except CRAWL_ERRORS as error:
        log.warning("common crawl failed error=%s", safe_log.describe_error(error=error))
        return {}


def _hn_comment_texts(client: httpx.Client, query: str, now: datetime.datetime) -> list[str]:
    """Return the unescaped texts of the recent comments that match the query."""
    oldest = int(now.timestamp()) - settings.DISCOVERY_HN_DAYS * SECONDS_PER_DAY
    texts: list[str] = []
    page = 0
    page_count = 1
    while page < min(page_count, HN_MAX_PAGES):
        params = {
            'query': query,
            'tags': 'comment',
            'numericFilters': f'created_at_i>{oldest}',
            'hitsPerPage': str(HN_HITS_PER_PAGE),
            'page': str(page),
        }
        response = client.get(HN_SEARCH_URL, params=params, headers={'User-Agent': HN_USER_AGENT})
        response.raise_for_status()
        answer = response.json()
        page_count = int(answer['nbPages'])
        texts.extend(html.unescape(hit.get('comment_text') or '') for hit in answer['hits'])
        page += 1
    return texts


def _greenhouse_boards_in_text(text: str) -> list[boards.Board]:
    links = (match.group(0).rstrip(LINK_TRAILING_CHARACTERS) for match in GREENHOUSE_LINK_PATTERN.finditer(text))
    found = (
        _board_from_link(url=link if link.lower().startswith('http') else f'https://{link}', allow_embed=True)
        for link in links
    )
    return [board for board in found if board is not None]


def _teamtailor_names_in_text(text: str) -> set[str]:
    names = {match.group(1).lower() for match in TEAMTAILOR_NAME_PATTERN.finditer(text)}
    return names - NOT_TEAMTAILOR_ACCOUNTS


def collect_hn_candidates(client: httpx.Client, now: datetime.datetime) -> HnCandidates:
    """Collect board slugs and Teamtailor account names from recent Hacker News comments; an error gives none."""
    candidates = HnCandidates()
    for query in HN_QUERIES:
        try:
            texts = _hn_comment_texts(client=client, query=query, now=now)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as error:
            log.warning("hacker news request failed query=%s error=%s", query, safe_log.describe_error(error=error))
            continue
        for text in texts:
            for board in _greenhouse_boards_in_text(text=text):
                candidates.greenhouse.setdefault(board.slug, board)
            candidates.teamtailor_names |= _teamtailor_names_in_text(text=text)
    return candidates


def candidates_from_file(path: pathlib.Path, result: DiscoveryResult) -> dict[str, boards.Board]:
    """Read board slugs, one per line, for when the index is down or a list comes from elsewhere."""
    slugs = {line.strip().lower() for line in path.read_text(encoding='utf-8').splitlines()}
    result.sources_used.append(path.name)
    return {
        slug: boards.Board(source=models.SourceKind.GREENHOUSE, slug=slug)
        for slug in sorted(slugs)
        if SLUG_PATTERN.match(slug) is not None and slug not in {*NOT_SLUG_SEGMENTS, boards.GREENHOUSE_EMBED_SEGMENT}
    }


class CheckedList:
    """A text file with one "name date" line per check; the newest date of a name counts.

    A line with no date is from an older version and counts as checked long ago.
    """

    def __init__(self, path: pathlib.Path):
        self._path = path

    def recent(self, now: datetime.datetime) -> set[str]:
        """Return the names checked less than the re-check period ago."""
        oldest = now.date() - datetime.timedelta(days=settings.DISCOVERY_RECHECK_DAYS)
        newest_dates: dict[str, datetime.date] = {}
        for name, checked_on in self._read():
            if checked_on is not None and checked_on > newest_dates.get(name, datetime.date.min):
                newest_dates[name] = checked_on
        return {name for name, checked_on in newest_dates.items() if checked_on > oldest}

    def remember(self, name: str, now: datetime.datetime) -> None:
        """Write at once, so a stopped run keeps its progress."""
        with self._path.open('a', encoding='utf-8') as checked_file:
            checked_file.write(f'{name} {now.date().isoformat()}\n')

    def _read(self) -> list[tuple[str, datetime.date | None]]:
        if not self._path.exists():
            return []
        entries = []
        for line in self._path.read_text(encoding='utf-8').splitlines():
            parts = line.split()
            if not parts:
                continue
            try:
                checked_on = datetime.date.fromisoformat(parts[1]) if len(parts) > 1 else None
            except ValueError:
                checked_on = None
            entries.append((parts[0], checked_on))
        return entries


def _has_fitting_job(slug: str, client: httpx.Client, profile: models.Profile) -> bool:
    board = models.KnownBoard(source=models.SourceKind.GREENHOUSE, slug=slug, company=slug)
    jobs = greenhouse.light_jobs(board=board, client=client)
    return any(job_filter.check(job=job, profile=profile).passed for job in jobs)


def _check_board(
    candidate: boards.Board, client: httpx.Client, profile: models.Profile, job_store: store.JobStore
) -> str | None:
    """Add the board when it has a fitting job and return its company; a missing board counts as rejected."""
    try:
        if not _has_fitting_job(slug=candidate.slug, client=client, profile=profile):
            return None
        company = greenhouse.board_name(slug=candidate.slug, client=client)
    except httpx.HTTPStatusError as error:
        if error.response.status_code != httpx.codes.NOT_FOUND:
            raise
        return None
    job_store.add_board(
        source=candidate.source,
        slug=candidate.slug,
        company=company,
        origin=models.BoardOrigin.DISCOVERY,
        region=candidate.region,
    )
    return company


def _check_greenhouse_slugs(
    candidates: dict[str, boards.Board],
    client: httpx.Client,
    sleep: Sleep,
    profile: models.Profile,
    job_store: store.JobStore,
    checked_list: CheckedList,
    now: datetime.datetime,
    result: DiscoveryResult,
) -> None:
    known = {board.slug.lower() for board in job_store.boards() if board.source == models.SourceKind.GREENHOUSE}
    checked = checked_list.recent(now=now)
    new_slugs = sorted(set(candidates) - known - checked)
    result.candidates = len(candidates)
    result.unchecked = len(new_slugs)
    for slug in new_slugs[: settings.DISCOVERY_MAX_BOARDS_PER_RUN]:
        if result.checked:
            sleep(settings.DISCOVERY_REQUEST_PAUSE_SECONDS)
        result.checked += 1
        try:
            company = _check_board(candidate=candidates[slug], client=client, profile=profile, job_store=job_store)
        except (httpx.HTTPError, ValueError, KeyError) as error:
            # Not remembered: a later run asks again
            log.warning("board check failed slug=%s error=%s", slug, safe_log.describe_error(error=error))
            continue
        checked_list.remember(name=slug, now=now)
        if company is not None:
            result.kept.append(company)


def _add_teamtailor_names(
    names: set[str],
    client: httpx.Client,
    sleep: Sleep,
    job_store: store.JobStore,
    checked_list: CheckedList,
    now: datetime.datetime,
    result: DiscoveryResult,
) -> None:
    known_hosts = {board.slug.lower() for board in job_store.boards() if board.source == models.SourceKind.TEAMTAILOR}
    checked = checked_list.recent(now=now)
    new_names = sorted(name for name in names - checked if f'{name}{boards.TEAMTAILOR_HOST_SUFFIX}' not in known_hosts)
    for name in new_names[: settings.DISCOVERY_MAX_BOARDS_PER_RUN]:
        if result.teamtailor_checked:
            sleep(settings.DISCOVERY_REQUEST_PAUSE_SECONDS)
        result.teamtailor_checked += 1
        result.teamtailor_added += teamtailor_boards.add_seed_boards(names=[name], job_store=job_store, client=client)
        checked_list.remember(name=name, now=now)


def discover(
    client: httpx.Client,
    sleep: Sleep,
    profile: models.Profile,
    job_store: store.JobStore,
    checked_path: pathlib.Path,
    teamtailor_checked_path: pathlib.Path,
    now: datetime.datetime,
    slugs_path: pathlib.Path | None = None,
) -> DiscoveryResult:
    """Find new boards with a fitting job, then look up the boards of waiting leads; no message is sent and no LLM is called.

    A slug file replaces all sources. Otherwise Common Crawl and Hacker News both give Greenhouse slugs,
    and Hacker News also gives Teamtailor account names.
    """
    result = DiscoveryResult()
    teamtailor_names: set[str] = set()
    if slugs_path is not None:
        candidates = candidates_from_file(path=slugs_path, result=result)
    else:
        candidates = collect_candidates(client=client, sleep=sleep, result=result)
        hn_candidates = collect_hn_candidates(client=client, now=now)
        result.sources_used.append(HN_SOURCE_NAME)
        candidates = {**hn_candidates.greenhouse, **candidates}
        teamtailor_names = hn_candidates.teamtailor_names
    _check_greenhouse_slugs(
        candidates=candidates,
        client=client,
        sleep=sleep,
        profile=profile,
        job_store=job_store,
        checked_list=CheckedList(path=checked_path),
        now=now,
        result=result,
    )
    _add_teamtailor_names(
        names=teamtailor_names,
        client=client,
        sleep=sleep,
        job_store=job_store,
        checked_list=CheckedList(path=teamtailor_checked_path),
        now=now,
        result=result,
    )
    result.resolved = leads.resolve_pending(
        profile=profile, job_store=job_store, client=client, sleep=sleep, limit=settings.DISCOVERY_MAX_RESOLVES
    )
    return result


def format_summary(result: DiscoveryResult) -> list[str]:
    """Write the result as short lines for the console."""
    return [
        f'Sources used: {", ".join(result.sources_used) or "none"}',
        f'Candidate slugs: {result.candidates}, not known or checked yet: {result.unchecked}',
        f'Checked: {result.checked}',
        f'Greenhouse boards kept: {len(result.kept)}',
        *(f'  {company}' for company in result.kept),
        f'Teamtailor names checked: {result.teamtailor_checked}, boards added: {len(result.teamtailor_added)}',
        *(f'  {name}' for name in result.teamtailor_added),
        f'Leads resolved to boards: {result.resolved.resolved_to_boards}, '
        f'new boards: {len(result.resolved.new_boards)}, kept as jobs: {result.resolved.kept_as_jobs}',
        *(f'  {company}' for company in result.resolved.new_boards),
    ]
