import logging
from datetime import datetime

import httpx

from job_autoapply import models, safe_log, settings

log = logging.getLogger(__name__)

SEARCH_URL = 'https://api.adzuna.com/v1/api/jobs/{country}/search/1'
RESULTS_PER_PAGE = 50
# Adzuna gives no currency; its salaries are yearly amounts in the currency of the country
CURRENCY_BY_COUNTRY = {'gb': 'GBP', 'nl': 'EUR', 'de': 'EUR', 'fr': 'EUR', 'es': 'EUR', 'at': 'EUR', 'be': 'EUR', 'it': 'EUR', 'ie': 'EUR', 'pl': 'PLN', 'ch': 'CHF', 'us': 'USD'}
PREDICTED_SALARY = '1'


def _format_salary(raw_job: dict) -> str:
    amounts = [
        f'{amount:.0f}' for amount in (raw_job.get('salary_min'), raw_job.get('salary_max')) if amount is not None
    ]
    return f"Salary: {' - '.join(amounts)}" if amounts else ''


def _yearly_salary(raw_job: dict, country: str) -> tuple[int | None, str | None]:
    """Return the stated yearly maximum and its currency; a salary Adzuna guessed is not a statement."""
    maximum = raw_job.get('salary_max')
    currency = CURRENCY_BY_COUNTRY.get(country)
    if maximum is None or currency is None or str(raw_job.get('salary_is_predicted')) == PREDICTED_SALARY:
        return None, None
    return int(maximum), currency


def _parse_job(raw_job: dict, country: str) -> models.Job:
    created = raw_job.get('created')
    max_yearly_salary, salary_currency = _yearly_salary(raw_job=raw_job, country=country)
    description_parts = [raw_job.get('description') or '', _format_salary(raw_job=raw_job)]
    return models.Job(
        source=models.SourceKind.ADZUNA,
        company=(raw_job.get('company') or {}).get('display_name') or '',
        external_id=str(raw_job['id']),
        title=raw_job['title'] or '',
        location=(raw_job.get('location') or {}).get('display_name') or '',
        description='\n'.join(part for part in description_parts if part),
        apply_url=raw_job['redirect_url'],
        published_at=datetime.fromisoformat(created) if created else None,
        max_yearly_salary=max_yearly_salary,
        salary_currency=salary_currency,
    )


def _search(country: str, keywords: str, client: httpx.Client) -> list[dict]:
    response = client.get(
        SEARCH_URL.format(country=country),
        params={
            'app_id': settings.ADZUNA_APP_ID,
            'app_key': settings.ADZUNA_APP_KEY,
            'what_or': keywords,
            'results_per_page': RESULTS_PER_PAGE,
            'max_days_old': settings.ADZUNA_MAX_DAYS_OLD,
            'content-type': 'application/json',
        },
    )
    response.raise_for_status()
    return response.json()['results']


def collect(profile: models.Profile, client: httpx.Client) -> list[models.Job]:
    """Search each profile country once with all keywords; the free plan allows few requests."""
    if not settings.ADZUNA_APP_ID or not settings.ADZUNA_APP_KEY:
        log.info("adzuna skipped: app id or app key is not set")
        return []
    countries = list(
        dict.fromkeys(location.country_code for location in profile.locations if location.country_code is not None)
    )
    keywords = ' '.join(profile.search_queries)
    jobs_by_id: dict[str, models.Job] = {}
    for country in countries[: settings.ADZUNA_MAX_REQUESTS_PER_RUN]:
        try:
            raw_jobs = _search(country=country, keywords=keywords, client=client)
        except httpx.HTTPStatusError as error:
            if not error.response.is_client_error:
                raise
            log.warning("adzuna search failed country=%s error=%s", country, safe_log.describe_error(error=error))
            continue
        for raw_job in raw_jobs:
            jobs_by_id.setdefault(str(raw_job['id']), _parse_job(raw_job=raw_job, country=country))
    return list(jobs_by_id.values())
