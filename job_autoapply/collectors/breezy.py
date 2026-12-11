import collections.abc
import json
import logging
import re
from datetime import datetime

import httpx

from job_autoapply import job_filter, models, safe_log

from . import constants, html_text

log = logging.getLogger(__name__)

JOBS_URL = 'https://{slug}.breezy.hr/json'
POSTING_PATTERN = re.compile(r'<script type="application/ld\+json">(.*?)</script>', re.DOTALL)
REMOTE_VALUE = 'remote'
REMOTE_LOCATION = 'Remote'


def company_name(slug: str, client: httpx.Client) -> str:
    """Take the company name from the first job of the list; the slug is the fallback for an empty list."""
    response = client.get(JOBS_URL.format(slug=slug))
    response.raise_for_status()
    for raw_job in response.json():
        name = ((raw_job.get('company') or {}).get('name') or '').strip()
        if name:
            return name
    return slug


def _join_location(raw_job: dict) -> str:
    parts = []
    for location in raw_job.get('locations') or [raw_job.get('location') or {}]:
        country_name = (location.get('country') or {}).get('name')
        parts.append(', '.join(part for part in (location.get('city'), country_name) if part))
        if (location.get('remote_details') or {}).get('value') == REMOTE_VALUE:
            parts.append(REMOTE_LOCATION)
    return constants.LOCATION_SEPARATOR.join(dict.fromkeys(part for part in parts if part))


def _parse_job(board: models.KnownBoard, raw_job: dict) -> models.Job:
    published = raw_job.get('published_date')
    return models.Job(
        source=models.SourceKind.BREEZY,
        company=board.company,
        external_id=raw_job['id'],
        title=raw_job.get('name') or '',
        location=_join_location(raw_job=raw_job),
        description='',
        apply_url=raw_job['url'],
        published_at=datetime.fromisoformat(published) if published else None,
    )


def parse_description(page: str) -> str:
    """Read the description from the structured job data of a job page."""
    match = POSTING_PATTERN.search(page)
    if match is None:
        return ''
    try:
        posting = json.loads(match.group(1))
    except ValueError:
        return ''
    return html_text.html_to_text(escaped_html=posting.get('description') or '')


def collect(
    board: models.KnownBoard,
    client: httpx.Client,
    profile: models.Profile,
    is_known: collections.abc.Callable[[str], bool],
) -> list[models.Job]:
    """Read the job list, then fetch the job page only of new jobs that pass the cheap rules.

    The list has no descriptions, and a job page is one request each.
    """
    response = client.get(JOBS_URL.format(slug=board.slug))
    response.raise_for_status()
    jobs = []
    for raw_job in response.json():
        job = _parse_job(board=board, raw_job=raw_job)
        if is_known(job.key) or not job_filter.check(job=job, profile=profile).passed:
            jobs.append(job)
            continue
        try:
            page = client.get(job.apply_url)
            page.raise_for_status()
        except httpx.HTTPError as error:
            log.warning("breezy details failed job=%s error=%s", job.key, safe_log.describe_error(error=error))
            continue
        job.description = parse_description(page=page.text)
        jobs.append(job)
    return jobs
