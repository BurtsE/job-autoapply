import datetime

import httpx

from job_autoapply import boards, models, settings

from . import constants, html_text

# Each region has its own API with its own boards; the same slug can be a different board in the other region
JOBS_URL = 'https://api.lever.co/v0/postings/{slug}?mode=json&skip={skip}&limit={limit}'
EU_JOBS_URL = 'https://api.eu.lever.co/v0/postings/{slug}?mode=json&skip={skip}&limit={limit}'
PAGE_SIZE = 100
MILLISECONDS_IN_SECOND = 1000


def _join_locations(raw_job: dict) -> str:
    categories = raw_job.get('categories') or {}
    locations = [categories.get('location') or ''] + (categories.get('allLocations') or [])
    unique_locations = dict.fromkeys(location for location in locations if location)
    return constants.LOCATION_SEPARATOR.join(unique_locations)


def _join_description(raw_job: dict) -> str:
    parts = [raw_job.get('descriptionPlain') or '']
    for section in raw_job.get('lists') or []:
        parts.append(section.get('text') or '')
        parts.append(html_text.html_to_text(escaped_html=section.get('content') or ''))
    parts.append(raw_job.get('additionalPlain') or '')
    return '\n'.join(part for part in parts if part)


def _parse_job(company: str, raw_job: dict) -> models.Job:
    created_at = raw_job.get('createdAt')
    return models.Job(
        source=models.SourceKind.LEVER,
        company=company,
        external_id=raw_job['id'],
        title=raw_job['text'] or '',
        location=_join_locations(raw_job=raw_job),
        description=_join_description(raw_job=raw_job),
        apply_url=raw_job.get('applyUrl') or raw_job['hostedUrl'],
        published_at=(
            datetime.datetime.fromtimestamp(created_at / MILLISECONDS_IN_SECOND, tz=datetime.timezone.utc)
            if created_at is not None
            else None
        ),
    )


def _fetch_page(board: models.KnownBoard, client: httpx.Client, skip: int) -> list[dict]:
    jobs_url = EU_JOBS_URL if board.region == boards.REGION_EU else JOBS_URL
    response = client.get(jobs_url.format(slug=board.slug, skip=skip, limit=PAGE_SIZE))
    response.raise_for_status()
    raw_jobs = response.json()
    return raw_jobs if isinstance(raw_jobs, list) else []


def collect(board: models.KnownBoard, client: httpx.Client) -> list[models.Job]:
    """Read the board page by page, so one big response is never held in memory."""
    jobs = []
    for page_number in range(settings.LEVER_MAX_PAGES_PER_BOARD):
        raw_jobs = _fetch_page(board=board, client=client, skip=page_number * PAGE_SIZE)
        jobs.extend(_parse_job(company=board.company, raw_job=raw_job) for raw_job in raw_jobs)
        if len(raw_jobs) < PAGE_SIZE:
            break
    return jobs
