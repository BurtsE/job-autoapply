import collections.abc
import logging
from datetime import datetime

import httpx

from job_autoapply import job_filter, models, safe_log, settings

from . import html_text

log = logging.getLogger(__name__)

BOARD_URL = 'https://boards-api.greenhouse.io/v1/boards/{slug}'
JOBS_URL = 'https://boards-api.greenhouse.io/v1/boards/{slug}/jobs'
JOB_URL = 'https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job_id}'


def _parse_job(board: models.KnownBoard, raw_job: dict, content: str = '') -> models.Job:
    return models.Job(
        source=models.SourceKind.GREENHOUSE,
        company=board.company,
        external_id=str(raw_job['id']),
        title=raw_job['title'] or '',
        location=(raw_job.get('location') or {}).get('name') or '',
        description=html_text.html_to_text(escaped_html=content),
        apply_url=raw_job['absolute_url'],
        published_at=datetime.fromisoformat(raw_job['first_published']) if raw_job.get('first_published') else None,
        ats_board_slug=board.slug,
        ats_board_region=board.region,
    )


def _fetch_description(board: models.KnownBoard, raw_job: dict, client: httpx.Client) -> str:
    url = JOB_URL.format(slug=board.slug, job_id=raw_job['id'])
    response = client.get(url)
    response.raise_for_status()
    return response.json().get('content') or ''


def light_jobs(board: models.KnownBoard, client: httpx.Client) -> list[models.Job]:
    """Read the light job list of a board, without descriptions."""
    response = client.get(JOBS_URL.format(slug=board.slug))
    response.raise_for_status()
    return [_parse_job(board=board, raw_job=raw_job) for raw_job in response.json()['jobs']]


def board_name(slug: str, client: httpx.Client) -> str:
    """Ask for the company name of a board; the slug stands in when the board gives none."""
    response = client.get(BOARD_URL.format(slug=slug))
    response.raise_for_status()
    return response.json().get('name') or slug


def collect(
    board: models.KnownBoard,
    client: httpx.Client,
    profile: models.Profile,
    is_known: collections.abc.Callable[[str], bool],
) -> list[models.Job]:
    """Read the light job list, then fetch the description only of new jobs that pass the cheap rules.

    The list with descriptions can be tens of megabytes, which is too much for a small server.
    """
    response = client.get(JOBS_URL.format(slug=board.slug))
    response.raise_for_status()
    raw_jobs = response.json()['jobs']
    del response
    jobs = []
    detail_requests = 0
    for raw_job in raw_jobs:
        job = _parse_job(board=board, raw_job=raw_job)
        if is_known(job.key) or not job_filter.check(job=job, profile=profile).passed:
            jobs.append(job)
            continue
        if detail_requests >= settings.GREENHOUSE_MAX_DETAILS_PER_BOARD:
            continue
        detail_requests += 1
        try:
            content = _fetch_description(board=board, raw_job=raw_job, client=client)
        except httpx.HTTPError as error:
            log.warning("greenhouse details failed job=%s error=%s", job.key, safe_log.describe_error(error=error))
            continue
        jobs.append(_parse_job(board=board, raw_job=raw_job, content=content))
    return jobs
