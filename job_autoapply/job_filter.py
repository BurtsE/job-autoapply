import re

import attr

from . import models


@attr.s(kw_only=True, auto_attribs=True)
class FilterResult:
    passed: bool
    reason: str | None = None


def contains_word(text: str, word: str) -> bool:
    """Match whole words only, so "intern" does not match "internal"."""
    pattern = rf'(?<!\w){re.escape(word.strip())}(?!\w)'
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


def _salary_floor(location: models.Location) -> int:
    """An unset minimum is the lowest: it sets no limit."""
    return location.min_salary_gross if location.min_salary_gross is not None else 0


def _location_matches(job: models.Job, location: models.Location) -> bool:
    names = [location.country, location.city, *location.aliases]
    return any(contains_word(text=job.location, word=name) for name in names if name)


def matching_location(job: models.Job, profile: models.Profile) -> models.Location | None:
    """Return the profile location that rules a job placed in several locations.

    A location where no visa is needed wins, because the candidate can take the job there. Among the
    candidates, the lowest minimum salary wins, because the job is good if one of its locations pays enough.
    """
    matches = [location for location in profile.locations if _location_matches(job=job, location=location)]
    candidates = [location for location in matches if not location.visa_needed] or matches
    return min(candidates, key=_salary_floor, default=None)


def is_priority_location(job: models.Job, profile: models.Profile) -> bool:
    """Tell if any priority location of the profile matches the job, in any of its locations."""
    return any(location.priority and _location_matches(job=job, location=location) for location in profile.locations)


def location_name(location: models.Location | None) -> str:
    """Name a profile location for a prompt."""
    if location is None:
        return 'unknown'
    return location.city or location.country or 'unknown'


def salary_text(location: models.Location | None) -> str:
    """Write the minimum salary of a profile location with its currency for a prompt."""
    if location is None or location.min_salary_gross is None:
        return 'not set'
    return f'{location.min_salary_gross} {location.currency}'


def salary_expectation_fact(location: models.Location | None) -> str:
    """State the salary expectation as a known fact; empty if the location has no minimum."""
    if location is None or location.min_salary_gross is None:
        return ''
    return f'Salary expectation for this job: {location.min_salary_gross} {location.currency} gross per year'


def _pays_below_minimum(job: models.Job, location: models.Location) -> bool:
    """Compare only a stated yearly maximum in the same currency; anything else is unknown, so the job stays."""
    if job.max_yearly_salary is None or job.salary_currency is None or location.min_salary_gross is None:
        return False
    return job.salary_currency.upper() == location.currency.upper() and job.max_yearly_salary < location.min_salary_gross


def _rejected(reason: str) -> FilterResult:
    return FilterResult(passed=False, reason=reason)


def check(job: models.Job, profile: models.Profile) -> FilterResult:
    """Apply cheap rules before the LLM: company, title words, location."""
    if job.company.lower() in [company.lower() for company in profile.excluded_companies]:
        return _rejected(reason="excluded company")
    for stop_word in profile.title_stop_words:
        if contains_word(text=job.title, word=stop_word):
            return _rejected(reason=f'title has stop word "{stop_word.strip()}"')
    if not any(contains_word(text=job.title, word=keyword) for keyword in profile.title_keywords):
        return _rejected(reason="title does not match roles")
    location = matching_location(job=job, profile=profile)
    if location is None:
        return _rejected(reason="location not in profile")
    if _pays_below_minimum(job=job, location=location):
        return _rejected(reason="salary below the minimum")
    return FilterResult(passed=True)
