import typing
import urllib.parse

from . import models

GREENHOUSE_HOSTS = frozenset(
    {'boards.greenhouse.io', 'job-boards.greenhouse.io', 'job-boards.eu.greenhouse.io'}
)
GREENHOUSE_EU_HOSTS = frozenset({'job-boards.eu.greenhouse.io', 'boards-api.eu.greenhouse.io'})
GREENHOUSE_API_HOSTS = frozenset({'boards-api.greenhouse.io', 'boards-api.eu.greenhouse.io'})
REGION_US = 'us'
REGION_EU = 'eu'
GREENHOUSE_API_PATH_PREFIX = ('v1', 'boards')
GREENHOUSE_EMBED_SEGMENT = 'embed'
GREENHOUSE_EMBED_SLUG_PARAM = 'for'
ASHBY_HOST = 'jobs.ashbyhq.com'
LEVER_HOST = 'jobs.lever.co'
WORKABLE_FORM_HOST = 'apply.workable.com'
LEVER_EU_HOST = 'jobs.eu.lever.co'
LEVER_EU_API_HOST = 'api.eu.lever.co'
LEVER_API_PATH_PREFIX = ('v0', 'postings')
TEAMTAILOR_HOST_SUFFIX = '.teamtailor.com'
TEAMTAILOR_JOBS_SEGMENT = 'jobs'
FACTORIAL_HOST_SUFFIX = '.factorial.com'
FACTORIAL_OLD_HOST_SUFFIX = '.factorialhr.com'
FACTORIAL_JOB_SEGMENT = 'job_posting'
MANATAL_HOSTS = frozenset({'careers-page.com', 'www.careers-page.com'})
MANATAL_JOB_SEGMENT = 'job'
PINPOINT_HOST_SUFFIX = '.pinpointhq.com'
PINPOINT_POSTINGS_SEGMENT = 'postings'
BREEZY_HOST_SUFFIX = '.breezy.hr'
BREEZY_JOB_SEGMENT = 'p'


class Board(typing.NamedTuple):
    source: models.SourceKind
    slug: str
    region: str = REGION_US


def _first_segment_board(source: models.SourceKind, segments: list[str]) -> Board | None:
    return Board(source=source, slug=segments[0]) if segments else None


def _greenhouse_region(host: str) -> str:
    return REGION_EU if host in GREENHOUSE_EU_HOSTS else REGION_US


def _greenhouse_board(host: str, segments: list[str], query: dict[str, list[str]]) -> Board | None:
    region = _greenhouse_region(host=host)
    if segments and segments[0] == GREENHOUSE_EMBED_SEGMENT:
        slugs = query.get(GREENHOUSE_EMBED_SLUG_PARAM)
        if not slugs or not slugs[0]:
            return None
        return Board(source=models.SourceKind.GREENHOUSE, slug=slugs[0], region=region)
    if not segments:
        return None
    return Board(source=models.SourceKind.GREENHOUSE, slug=segments[0], region=region)


def _greenhouse_api_board(host: str, segments: list[str]) -> Board | None:
    prefix_length = len(GREENHOUSE_API_PATH_PREFIX)
    if tuple(segments[:prefix_length]) != GREENHOUSE_API_PATH_PREFIX or len(segments) <= prefix_length:
        return None
    return Board(source=models.SourceKind.GREENHOUSE, slug=segments[prefix_length], region=_greenhouse_region(host=host))


def _lever_api_board(segments: list[str]) -> Board | None:
    prefix_length = len(LEVER_API_PATH_PREFIX)
    if tuple(segments[:prefix_length]) != LEVER_API_PATH_PREFIX or len(segments) <= prefix_length:
        return None
    return Board(source=models.SourceKind.LEVER, slug=segments[prefix_length], region=REGION_EU)


def _teamtailor_board(host: str, segments: list[str]) -> Board | None:
    """Only a job page on the account host names a board; a custom career domain cannot be told from other sites."""
    if len(segments) < 2 or segments[0] != TEAMTAILOR_JOBS_SEGMENT or not segments[1][:1].isdigit():
        return None
    return Board(source=models.SourceKind.TEAMTAILOR, slug=host)


def factorial_host(host: str) -> str:
    """Return the current career site host: the old `factorialhr.com` addresses redirect to `factorial.com`."""
    if host.endswith(FACTORIAL_OLD_HOST_SUFFIX):
        return f'{host.removesuffix(FACTORIAL_OLD_HOST_SUFFIX)}{FACTORIAL_HOST_SUFFIX}'
    return host


def _factorial_board(host: str, segments: list[str]) -> Board | None:
    """Only a job page on a Factorial host names a board; a custom career domain cannot be told from other sites."""
    if len(segments) < 2 or segments[0] != FACTORIAL_JOB_SEGMENT:
        return None
    return Board(source=models.SourceKind.FACTORIAL, slug=factorial_host(host=host))


def _manatal_board(segments: list[str]) -> Board | None:
    """The career page is the first path segment; it is named by its own page or by a job page below it."""
    if not segments or (len(segments) > 1 and segments[1] != MANATAL_JOB_SEGMENT):
        return None
    return Board(source=models.SourceKind.MANATAL, slug=segments[0])


def _pinpoint_board(host: str, segments: list[str]) -> Board | None:
    """Only a postings page on the account host names a board; the other pages of the site are not jobs."""
    if PINPOINT_POSTINGS_SEGMENT not in segments[:2]:
        return None
    return Board(source=models.SourceKind.PINPOINT, slug=host.removesuffix(PINPOINT_HOST_SUFFIX))


def _breezy_board(host: str, segments: list[str]) -> Board | None:
    """Only a job page on the account host names a board; the host `app.breezy.hr` is the product, not an account."""
    if len(segments) < 2 or segments[0] != BREEZY_JOB_SEGMENT:
        return None
    return Board(source=models.SourceKind.BREEZY, slug=host.removesuffix(BREEZY_HOST_SUFFIX))


def board_from_url(url: str) -> Board | None:
    """Find the company board that a job link points to, if it is a known ATS."""
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return None
    if parsed.scheme not in ('http', 'https') or parsed.hostname is None:
        return None
    segments = [segment for segment in parsed.path.split('/') if segment]
    host = parsed.hostname.lower()
    if host in GREENHOUSE_HOSTS:
        return _greenhouse_board(host=host, segments=segments, query=urllib.parse.parse_qs(parsed.query))
    if host in GREENHOUSE_API_HOSTS:
        return _greenhouse_api_board(host=host, segments=segments)
    if host == ASHBY_HOST:
        return _first_segment_board(source=models.SourceKind.ASHBY, segments=segments)
    if host == LEVER_HOST:
        return _first_segment_board(source=models.SourceKind.LEVER, segments=segments)
    if host == LEVER_EU_HOST:
        board = _first_segment_board(source=models.SourceKind.LEVER, segments=segments)
        return board._replace(region=REGION_EU) if board is not None else None
    if host == LEVER_EU_API_HOST:
        return _lever_api_board(segments=segments)
    if host.endswith(TEAMTAILOR_HOST_SUFFIX):
        return _teamtailor_board(host=host, segments=segments)
    if host.endswith((FACTORIAL_HOST_SUFFIX, FACTORIAL_OLD_HOST_SUFFIX)):
        return _factorial_board(host=host, segments=segments)
    if host in MANATAL_HOSTS:
        return _manatal_board(segments=segments)
    if host.endswith(PINPOINT_HOST_SUFFIX):
        return _pinpoint_board(host=host, segments=segments)
    if host.endswith(BREEZY_HOST_SUFFIX):
        return _breezy_board(host=host, segments=segments)
    return None
