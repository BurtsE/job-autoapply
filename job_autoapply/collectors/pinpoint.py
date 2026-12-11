import re

import httpx

from job_autoapply import models

from . import constants, html_text

POSTINGS_URL = 'https://{slug}.pinpointhq.com/postings.json'
HOME_URL = 'https://{slug}.pinpointhq.com/'
TITLE_PATTERN = re.compile(r'<title>\s*Jobs at (.+?)\s*\|', re.IGNORECASE)
REMOTE_WORKPLACE = 'remote'
REMOTE_LOCATION = 'Remote'
DESCRIPTION_SECTIONS = (
    ('description', None),
    ('key_responsibilities', 'key_responsibilities_header'),
    ('skills_knowledge_expertise', 'skills_knowledge_expertise_header'),
    ('benefits', 'benefits_header'),
)


def company_name(slug: str, client: httpx.Client) -> str:
    """Take the company name from the title of the career site home page; the slug is the fallback."""
    response = client.get(HOME_URL.format(slug=slug))
    response.raise_for_status()
    match = TITLE_PATTERN.search(response.text)
    return match.group(1) if match is not None else slug


def _join_location(raw_job: dict) -> str:
    location = raw_job.get('location') or {}
    parts = [location.get('city') or '', location.get('name') or '']
    if raw_job.get('workplace_type') == REMOTE_WORKPLACE:
        parts.append(REMOTE_LOCATION)
    return constants.LOCATION_SEPARATOR.join(dict.fromkeys(part for part in parts if part))


def _join_description(raw_job: dict) -> str:
    parts = []
    for body_key, header_key in DESCRIPTION_SECTIONS:
        body = html_text.html_to_text(escaped_html=raw_job.get(body_key) or '')
        if body and header_key is not None:
            parts.append(raw_job.get(header_key) or '')
        parts.append(body)
    return '\n'.join(part for part in parts if part)


def _parse_job(board: models.KnownBoard, raw_job: dict) -> models.Job:
    return models.Job(
        source=models.SourceKind.PINPOINT,
        company=board.company,
        external_id=str(raw_job['id']),
        title=raw_job.get('title') or '',
        location=_join_location(raw_job=raw_job),
        description=_join_description(raw_job=raw_job),
        apply_url=raw_job['url'],
    )


def collect(board: models.KnownBoard, client: httpx.Client) -> list[models.Job]:
    """Read the public list of postings; it holds the full descriptions."""
    response = client.get(POSTINGS_URL.format(slug=board.slug))
    response.raise_for_status()
    return [_parse_job(board=board, raw_job=raw_job) for raw_job in response.json()['data']]
