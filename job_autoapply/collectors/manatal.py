import time

import httpx

from job_autoapply import models, settings

from . import html_text

JOBS_URL = 'https://www.careers-page.com/api/v1.0/c/{slug}/jobs/'
COMPANY_URL = 'https://www.careers-page.com/api/v1.0/c/{slug}/'
JOB_URL = 'https://www.careers-page.com/{slug}/job/{job_hash}'
PAGE_SIZE = 100


def company_name(slug: str, client: httpx.Client) -> str:
    """Ask for the company name of a career page; the slug stands in when the page gives none."""
    time.sleep(settings.MANATAL_REQUEST_PAUSE_SECONDS)
    response = client.get(COMPANY_URL.format(slug=slug))
    response.raise_for_status()
    return (response.json().get('name') or '').strip() or slug


def _parse_job(board: models.KnownBoard, raw_job: dict) -> models.Job:
    return models.Job(
        source=models.SourceKind.MANATAL,
        company=board.company,
        external_id=raw_job['hash'],
        title=raw_job.get('position_name') or '',
        location=raw_job.get('location_display') or '',
        description=html_text.html_to_text(escaped_html=raw_job.get('description') or ''),
        apply_url=JOB_URL.format(slug=board.slug, job_hash=raw_job['hash']),
    )


def collect(board: models.KnownBoard, client: httpx.Client) -> list[models.Job]:
    """Read the public job list page by page; the list holds the descriptions, so no job page is needed.

    The site blocks an address that sends many requests in a minute, so every request waits a little first.
    """
    jobs = []
    for page_number in range(1, settings.MANATAL_MAX_PAGES_PER_BOARD + 1):
        time.sleep(settings.MANATAL_REQUEST_PAUSE_SECONDS)
        response = client.get(JOBS_URL.format(slug=board.slug), params={'page': page_number, 'page_size': PAGE_SIZE})
        response.raise_for_status()
        answer = response.json()
        jobs.extend(_parse_job(board=board, raw_job=raw_job) for raw_job in answer['results'])
        if not answer.get('next'):
            break
    return jobs
