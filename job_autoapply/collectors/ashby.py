from datetime import datetime

import httpx

from job_autoapply import models

from . import constants

SALARY_COMPONENT_TYPE = 'Salary'
YEARLY_INTERVAL = '1 YEAR'
JOBS_URL = 'https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true'


def _join_locations(raw_job: dict) -> str:
    locations = [raw_job.get('location') or '']
    locations += [secondary.get('location') or '' for secondary in raw_job.get('secondaryLocations') or []]
    return constants.LOCATION_SEPARATOR.join(location for location in locations if location)


def _yearly_salary(raw_job: dict) -> tuple[int | None, str | None]:
    """Return the highest stated yearly salary and its currency; other intervals are not compared."""
    compensation = raw_job.get('compensation') or {}
    components = list(compensation.get('summaryComponents') or [])
    for tier in compensation.get('compensationTiers') or []:
        components += tier.get('components') or []
    yearly = [
        component
        for component in components
        if component.get('compensationType') == SALARY_COMPONENT_TYPE
        and component.get('interval') == YEARLY_INTERVAL
        and component.get('maxValue') is not None
        and component.get('currencyCode')
    ]
    if not yearly:
        return None, None
    best = max(yearly, key=lambda component: component['maxValue'])
    return int(best['maxValue']), best['currencyCode']


def _parse_job(company: str, raw_job: dict) -> models.Job:
    max_yearly_salary, salary_currency = _yearly_salary(raw_job=raw_job)
    return models.Job(
        source=models.SourceKind.ASHBY,
        company=company,
        external_id=raw_job['id'],
        title=raw_job['title'] or '',
        location=_join_locations(raw_job=raw_job),
        description=raw_job.get('descriptionPlain') or '',
        apply_url=raw_job['applyUrl'],
        published_at=datetime.fromisoformat(raw_job['publishedAt']) if raw_job.get('publishedAt') else None,
        max_yearly_salary=max_yearly_salary,
        salary_currency=salary_currency,
    )


def collect(board: models.KnownBoard, client: httpx.Client) -> list[models.Job]:
    response = client.get(JOBS_URL.format(slug=board.slug))
    response.raise_for_status()
    return [
        _parse_job(company=board.company, raw_job=raw_job)
        for raw_job in response.json()['jobs']
        if raw_job.get('isListed', True)
    ]
