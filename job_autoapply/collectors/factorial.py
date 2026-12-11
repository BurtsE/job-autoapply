import collections.abc
import html.parser
import logging
import re
import urllib.parse

import attr
import httpx

from job_autoapply import job_filter, models, safe_log

from . import html_text

log = logging.getLogger(__name__)

BOARD_URL = 'https://{host}/'
JOB_PATH_PATTERN = re.compile(r'^/job_posting/[^/]*?-(\d+)$')
JOB_ITEM_CLASS = 'job-offer-item'
DESCRIPTION_CLASS = 'styledText'
REMOTE_LOCATION_KEY = 'remote'
CITY_LOCATION_KEY_PREFIX = 'city:'
REMOTE_LOCATION = 'Remote'
COMPANY_TITLE_SEPARATOR = ' - '


@attr.s(kw_only=True, auto_attribs=True)
class _ListedJob:
    link: str
    location_key: str
    title: str = ''


class _BoardParser(html.parser.HTMLParser):
    """Read the job items of a career site home page; the title is the first text of an item."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.jobs: list[_ListedJob] = []
        self.page_title = ''
        self._is_in_page_title = False
        self._current: _ListedJob | None = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'title':
            self._is_in_page_title = True
        elif tag == 'li' and JOB_ITEM_CLASS in (attributes.get('class') or '').split():
            self._current = _ListedJob(
                link=attributes.get('data-job-postings-url') or '',
                location_key=attributes.get('data-location-key') or '',
            )
            self.jobs.append(self._current)

    def handle_endtag(self, tag):
        if tag == 'title':
            self._is_in_page_title = False
        elif tag == 'li':
            self._current = None

    def handle_data(self, data):
        text = data.strip()
        if not text:
            return
        if self._is_in_page_title:
            self.page_title += text
        elif self._current is not None and not self._current.title:
            self._current.title = text


class _DescriptionParser(html.parser.HTMLParser):
    """Collect the inner HTML of the description block of a job page."""

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        if self._depth == 0:
            if tag == 'div' and DESCRIPTION_CLASS in (dict(attrs).get('class') or '').split():
                self._depth = 1
            return
        if tag == 'div':
            self._depth += 1
        self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        if self._depth == 0:
            return
        if tag == 'div':
            self._depth -= 1
            if self._depth == 0:
                return
        self.parts.append(f'</{tag}>')

    def handle_data(self, data):
        if self._depth > 0:
            self.parts.append(data)

    def handle_entityref(self, name):
        if self._depth > 0:
            self.parts.append(f'&{name};')

    def handle_charref(self, name):
        if self._depth > 0:
            self.parts.append(f'&#{name};')


def _external_id(link: str) -> str | None:
    """Return the numeric job id at the end of a job link."""
    match = JOB_PATH_PATTERN.match(urllib.parse.urlsplit(link).path)
    return match.group(1) if match is not None else None


def _location(location_key: str) -> str:
    if location_key == REMOTE_LOCATION_KEY:
        return REMOTE_LOCATION
    return location_key.removeprefix(CITY_LOCATION_KEY_PREFIX).title()


def company_name(host: str, page: str) -> str:
    """Take the company name from the page title; the host is the fallback."""
    parser = _BoardParser()
    parser.feed(page)
    name = parser.page_title.split(COMPANY_TITLE_SEPARATOR)[0].strip()
    return name or host


def parse_description(page: str) -> str:
    """Turn the description block of a job page into plain text."""
    parser = _DescriptionParser()
    parser.feed(page)
    return html_text.html_to_text(escaped_html=''.join(parser.parts))


def _parse_job(board: models.KnownBoard, listed: _ListedJob, description: str = '') -> models.Job | None:
    external_id = _external_id(link=listed.link)
    if external_id is None:
        return None
    path = urllib.parse.urlsplit(listed.link).path
    return models.Job(
        source=models.SourceKind.FACTORIAL,
        company=board.company,
        external_id=external_id,
        title=listed.title,
        location=_location(location_key=listed.location_key),
        description=description,
        apply_url=f'https://{board.slug}{path}',
    )


def parse_board(board: models.KnownBoard, page: str) -> list[models.Job]:
    """Turn the home page of a career site into jobs without descriptions; an item without a job id is skipped."""
    parser = _BoardParser()
    parser.feed(page)
    jobs = (_parse_job(board=board, listed=listed) for listed in parser.jobs)
    return [job for job in jobs if job is not None]


def collect(
    board: models.KnownBoard,
    client: httpx.Client,
    profile: models.Profile,
    is_known: collections.abc.Callable[[str], bool],
) -> list[models.Job]:
    """Read the job list, then fetch the job page only of new jobs that pass the cheap rules.

    The list has no descriptions, and a job page is one request each.
    """
    response = client.get(BOARD_URL.format(host=board.slug))
    response.raise_for_status()
    jobs = []
    for job in parse_board(board=board, page=response.text):
        if is_known(job.key) or not job_filter.check(job=job, profile=profile).passed:
            jobs.append(job)
            continue
        try:
            page = client.get(job.apply_url)
            page.raise_for_status()
        except httpx.HTTPError as error:
            log.warning("factorial details failed job=%s error=%s", job.key, safe_log.describe_error(error=error))
            continue
        job.description = parse_description(page=page.text)
        jobs.append(job)
    return jobs
