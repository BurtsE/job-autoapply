import collections.abc
import datetime
import json
import logging
import math
import subprocess
import sys

from job_autoapply import models, safe_log, settings

log = logging.getLogger(__name__)

SEARCH_TERM_SEPARATOR = ' OR '
COUNTRY_INDEED = {
    'nl': 'netherlands',
    'de': 'germany',
    'es': 'spain',
    'fr': 'france',
    'gb': 'uk',
}
# Sites that work in some countries only; other sites search every profile country.
SITE_COUNTRY_CODES = {models.SourceKind.HELLOWORK: frozenset({'fr'})}
MAX_FAILURES_IN_ROW = 2
YEARLY_INTERVAL = 'yearly'

SearchFunction = collections.abc.Callable[..., list[dict]]


class SearchChildError(Exception):
    """The search process failed: it crashed, timed out or gave unreadable output."""


def search(
    site: str, search_term: str, location: str, country_indeed: str, results_wanted: int, hours_old: int
) -> list[dict]:
    """Run one JobSpy search in a child process and return the rows as dicts."""
    params = {
        'site': site,
        'search_term': search_term,
        'location': location,
        'country_indeed': country_indeed,
        'results_wanted': results_wanted,
        'hours_old': hours_old,
    }
    try:
        completed = subprocess.run(
            [sys.executable, '-m', 'job_autoapply.collectors.job_spy_child'],
            input=json.dumps(params),
            stdout=subprocess.PIPE,
            text=True,
            timeout=settings.JOBSPY_TIMEOUT_SECONDS,
            check=True,
        )
        rows = json.loads(completed.stdout)
    except (subprocess.SubprocessError, ValueError) as error:
        raise SearchChildError(type(error).__name__) from error
    if not isinstance(rows, list):
        raise SearchChildError('unexpected output')
    return rows


def _clean(value: object) -> object:
    """Turn the missing values of a table (NaN) into None."""
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def _format_salary(raw_job: dict) -> str:
    bounds = (_clean(raw_job.get('min_amount')), _clean(raw_job.get('max_amount')))
    amounts = [f'{amount:.0f}' for amount in bounds if amount is not None]
    if not amounts:
        return ''
    details = [_clean(raw_job.get('currency')), _clean(raw_job.get('interval'))]
    return ' '.join(['Salary:', ' - '.join(amounts), *(str(detail) for detail in details if detail)])


def _yearly_salary(raw_job: dict) -> tuple[int | None, str | None]:
    """Return the stated yearly maximum and its currency; other intervals are not compared."""
    maximum = _clean(raw_job.get('max_amount'))
    currency = _clean(raw_job.get('currency'))
    if maximum is None or not currency or str(_clean(raw_job.get('interval'))).lower() != YEARLY_INTERVAL:
        return None, None
    return int(maximum), str(currency)


def _parse_date(value: object) -> datetime.datetime | None:
    value = _clean(value)
    if value is None:
        return None
    parsed = datetime.datetime.fromisoformat(str(value))
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=datetime.timezone.utc)


def _parse_job(raw_job: dict, source: models.SourceKind) -> models.Job | None:
    job_url = _clean(raw_job.get('job_url'))
    if not job_url:
        return None
    description_parts = [_clean(raw_job.get('description')) or '', _format_salary(raw_job=raw_job)]
    max_yearly_salary, salary_currency = _yearly_salary(raw_job=raw_job)
    return models.Job(
        source=source,
        company=_clean(raw_job.get('company')) or '',
        external_id=str(_clean(raw_job.get('id')) or job_url),
        title=_clean(raw_job.get('title')) or '',
        location=_clean(raw_job.get('location')) or '',
        description='\n'.join(part for part in description_parts if part),
        apply_url=_clean(raw_job.get('job_url_direct')) or job_url,
        published_at=_parse_date(raw_job.get('date_posted')),
        max_yearly_salary=max_yearly_salary,
        salary_currency=salary_currency,
    )


def _location_text(location: models.Location) -> str:
    return location.aliases[0] if location.aliases else (location.city or location.country or '')


def _searches(profile: models.Profile, site: models.SourceKind) -> list[tuple[str, str]]:
    """Return the distinct (location text, country) pairs a site should search."""
    allowed_codes = SITE_COUNTRY_CODES.get(site)
    pairs = []
    for location in profile.locations:
        code = location.country_code
        if code not in COUNTRY_INDEED or (allowed_codes is not None and code not in allowed_codes):
            continue
        pairs.append((_location_text(location=location), COUNTRY_INDEED[code]))
    return list(dict.fromkeys(pairs))


def _enabled_sites() -> list[models.SourceKind]:
    sites = []
    for name in settings.JOBSPY_SITES:
        try:
            sites.append(models.SourceKind(name))
        except ValueError:
            log.warning("jobspy site ignored: unknown site name=%s", name)
    return sites


def collect(
    profile: models.Profile, sleep: collections.abc.Callable[[float], None], search_function: SearchFunction = search
) -> list[models.Job]:
    """Search each site in each profile country; a site that fails twice in a row is off for the run."""
    if not profile.search_queries:
        return []
    search_term = SEARCH_TERM_SEPARATOR.join(profile.search_queries)
    jobs_by_key: dict[str, models.Job] = {}
    has_searched = False
    for site in _enabled_sites():
        failures_in_row = 0
        for location_text, country in _searches(profile=profile, site=site):
            if has_searched:
                sleep(settings.JOBSPY_PAUSE_SECONDS)
            has_searched = True
            try:
                raw_jobs = search_function(
                    site=site.value,
                    search_term=search_term,
                    location=location_text,
                    country_indeed=country,
                    results_wanted=settings.JOBSPY_RESULTS_PER_SEARCH,
                    hours_old=settings.JOBSPY_HOURS_OLD,
                )
            except Exception as error:  # noqa: BLE001 - scraping must never stop the run
                log.warning("jobspy search failed site=%s error=%s", site.value, type(error).__name__)
                failures_in_row += 1
                if failures_in_row >= MAX_FAILURES_IN_ROW:
                    log.warning("site disabled for this run site=%s", site.value)
                    break
                continue
            failures_in_row = 0
            for raw_job in raw_jobs:
                job = _parse_job(raw_job=raw_job, source=site)
                if job is not None:
                    jobs_by_key.setdefault(job.key, job)
    return list(jobs_by_key.values())
