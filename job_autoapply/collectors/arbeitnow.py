import collections.abc
import datetime

import httpx

from job_autoapply import models, settings

from . import constants, html_text

JOBS_URL = 'https://www.arbeitnow.com/api/job-board-api?visa_sponsorship=true&page={page}'
REMOTE_LOCATION = 'Remote'


# The job page's apply link redirects to the employer's own form.
APPLY_SUFFIX = '/apply'


def _join_location(raw_job: dict) -> str:
    locations = [raw_job.get('location') or '']
    if raw_job.get('remote'):
        locations.append(REMOTE_LOCATION)
    return constants.LOCATION_SEPARATOR.join(location for location in locations if location)


def _parse_job(raw_job: dict) -> models.Job:
    created_at = raw_job.get('created_at')
    return models.Job(
        source=models.SourceKind.ARBEITNOW,
        company=raw_job['company_name'] or '',
        external_id=raw_job['slug'],
        title=raw_job['title'] or '',
        location=_join_location(raw_job=raw_job),
        description=html_text.html_to_text(escaped_html=raw_job.get('description') or ''),
        apply_url=raw_job['url'].rstrip('/') + APPLY_SUFFIX,
        published_at=datetime.datetime.fromtimestamp(created_at, tz=datetime.timezone.utc) if created_at is not None else None,
    )


def collect(client: httpx.Client, sleep: collections.abc.Callable[[float], None]) -> list[models.Job]:
    """Read pages until one is empty, the last one is reached or the page limit is hit."""
    jobs = []
    for page in range(1, settings.ARBEITNOW_MAX_PAGES + 1):
        if page > 1:
            sleep(settings.ARBEITNOW_PAGE_PAUSE_SECONDS)
        response = client.get(JOBS_URL.format(page=page))
        response.raise_for_status()
        body = response.json()
        if not body['data']:
            break
        jobs += [_parse_job(raw_job=raw_job) for raw_job in body['data']]
        if not (body.get('links') or {}).get('next'):
            break
    return jobs
