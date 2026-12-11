import collections.abc
import logging
import re
import urllib.parse
from datetime import datetime

import httpx

from job_autoapply import job_filter, models, safe_log, settings

from . import constants, html_text

log = logging.getLogger(__name__)

SEARCH_URL = 'https://jobs.workable.com/api/v1/jobs'
WIDGET_URL = 'https://apply.workable.com/api/v1/widget/accounts/{account}'
FORM_URL = 'https://apply.workable.com/{account}/j/{shortcode}/apply/'
MAX_ACCOUNT_CANDIDATES = 3


def _join_locations(raw_job: dict) -> str:
    """Use the list of locations; the single location is the fallback."""
    location = raw_job.get('location') or {}
    single = ', '.join(part for part in (location.get('city'), location.get('subregion'), location.get('countryName')) if part)
    locations = [text for text in raw_job.get('locations') or [] if text] or ([single] if single else [])
    return constants.LOCATION_SEPARATOR.join(dict.fromkeys(locations))


def _join_description(raw_job: dict) -> str:
    parts = [raw_job.get(name) or '' for name in ('description', 'requirementsSection', 'benefitsSection')]
    return '\n'.join(text for text in (html_text.html_to_text(escaped_html=part) for part in parts) if text)


def _parse_job(raw_job: dict) -> models.Job:
    created = raw_job.get('created')
    return models.Job(
        source=models.SourceKind.WORKABLE,
        company=(raw_job.get('company') or {}).get('title') or '',
        external_id=raw_job['id'],
        title=raw_job['title'] or '',
        location=_join_locations(raw_job=raw_job),
        description=_join_description(raw_job=raw_job),
        apply_url=raw_job['url'],
        published_at=datetime.fromisoformat(created) if created else None,
    )


def _search_countries(profile: models.Profile) -> list[str]:
    return list(dict.fromkeys(location.country for location in profile.locations if location.country))


def _search(
    query: str, country: str, client: httpx.Client, sleep: collections.abc.Callable[[float], None]
) -> list[dict]:
    """Read the pages of one search; the next-page token is empty on the last page."""
    raw_jobs: list[dict] = []
    page_token = None
    for page_number in range(settings.WORKABLE_MAX_PAGES_PER_SEARCH):
        if page_number > 0:
            sleep(settings.WORKABLE_REQUEST_PAUSE_SECONDS)
        params = {'query': query, 'location': country}
        if page_token is not None:
            params['pageToken'] = page_token
        response = client.get(SEARCH_URL, params=params)
        response.raise_for_status()
        body = response.json()
        raw_jobs += body['jobs']
        page_token = body.get('nextPageToken')
        if not body['jobs'] or not page_token:
            break
    return raw_jobs


def _search_all(
    profile: models.Profile, client: httpx.Client, sleep: collections.abc.Callable[[float], None]
) -> list[dict]:
    """Search each query in each profile country; a failed search is skipped and the others go on."""
    raw_jobs_by_id: dict[str, dict] = {}
    is_first_search = True
    for query in profile.search_queries:
        for country in _search_countries(profile=profile):
            if not is_first_search:
                sleep(settings.WORKABLE_REQUEST_PAUSE_SECONDS)
            is_first_search = False
            try:
                found = _search(query=query, country=country, client=client, sleep=sleep)
            except (httpx.HTTPError, ValueError, KeyError) as error:
                log.warning("workable search failed country=%s error=%s", country, safe_log.describe_error(error=error))
                continue
            for raw_job in found:
                raw_jobs_by_id.setdefault(raw_job['id'], raw_job)
    return list(raw_jobs_by_id.values())


def _account_candidates(raw_job: dict) -> list[str]:
    """Guess the account name of the company: its name as one word or with hyphens, and the main label of its site."""
    company = raw_job.get('company') or {}
    name = (company.get('title') or '').lower()
    labels = (urllib.parse.urlsplit(company.get('website') or '').hostname or '').lower().split('.')
    site_label = labels[-2] if len(labels) >= 2 else ''
    candidates = [re.sub(r'[^a-z0-9]', '', name), re.sub(r'[^a-z0-9]+', '-', name).strip('-'), site_label]
    return list(dict.fromkeys(candidate for candidate in candidates if candidate))[:MAX_ACCOUNT_CANDIDATES]


def _same_text(left: str | None, right: str | None) -> bool:
    return (left or '').strip().lower() == (right or '').strip().lower()


def _matching_shortcodes(raw_job: dict, account_jobs: list[dict]) -> set[str]:
    """Find the postings of the account with the same title and city; one posting can be listed once per location."""
    city = (raw_job.get('location') or {}).get('city')
    return {
        account_job['shortcode']
        for account_job in account_jobs
        if _same_text(account_job.get('title'), raw_job['title']) and (not city or _same_text(account_job.get('city'), city))
    }


class FormLinkFinder:
    """Find the application form of a search result.

    The search result has only a link to the job-board page, and its sign-in page is no form for us.
    The public widget list of the company account names the posting, so a guessed account is proven by a posting
    with the same title and city. The lists are kept for the run, and the number of list requests is capped.
    """

    def __init__(self, client: httpx.Client, sleep: collections.abc.Callable[[float], None]) -> None:
        self._client = client
        self._sleep = sleep
        self._account_jobs: dict[str, list[dict] | None] = {}
        self._requests = 0

    def is_exhausted(self) -> bool:
        """Tell whether the run has used all its account list requests."""
        return self._requests >= settings.WORKABLE_MAX_FORM_LOOKUPS_PER_RUN

    def find(self, raw_job: dict) -> str | None:
        for account in _account_candidates(raw_job=raw_job):
            account_jobs = self._load_account_jobs(account=account)
            if account_jobs is None:
                continue
            shortcodes = _matching_shortcodes(raw_job=raw_job, account_jobs=account_jobs)
            if len(shortcodes) == 1:
                return FORM_URL.format(account=account, shortcode=shortcodes.pop())
        return None

    def _load_account_jobs(self, account: str) -> list[dict] | None:
        """Return the postings of an account; None if it does not exist or the request cap is reached."""
        if account in self._account_jobs:
            return self._account_jobs[account]
        if self._requests >= settings.WORKABLE_MAX_FORM_LOOKUPS_PER_RUN:
            return None
        if self._requests > 0:
            self._sleep(settings.WORKABLE_REQUEST_PAUSE_SECONDS)
        self._requests += 1
        try:
            response = self._client.get(WIDGET_URL.format(account=account))
            account_jobs = response.json()['jobs'] if response.status_code == httpx.codes.OK else None
        except (httpx.HTTPError, ValueError, KeyError) as error:
            log.warning("workable form lookup failed account=%s error=%s", account, safe_log.describe_error(error=error))
            account_jobs = None
        self._account_jobs[account] = account_jobs
        return account_jobs


def collect(
    profile: models.Profile,
    client: httpx.Client,
    sleep: collections.abc.Callable[[float], None],
    is_known: collections.abc.Callable[[str], bool],
) -> list[models.Job]:
    """Search the job board, then look for the form link only of new jobs that pass the cheap rules.

    A job without a form link keeps its job-board link. A new job over the lookup cap is left for a later run.
    """
    finder = FormLinkFinder(client=client, sleep=sleep)
    jobs = []
    for raw_job in _search_all(profile=profile, client=client, sleep=sleep):
        job = _parse_job(raw_job=raw_job)
        if not is_known(job.key) and job_filter.check(job=job, profile=profile).passed:
            if finder.is_exhausted():
                # A stored job is never looked up again, so it must not be stored without its form
                continue
            job.apply_url = finder.find(raw_job=raw_job) or job.apply_url
        jobs.append(job)
    return jobs
