import pathlib

import yaml

from . import models


def _parse_ats(raw_ats: str | None) -> models.SourceKind | None:
    """Unsupported ATS names are kept out, so the company stays in the list."""
    try:
        return models.SourceKind(raw_ats)
    except ValueError:
        return None


def _parse_source(raw_source: dict | None) -> models.JobSource | None:
    if raw_source is None:
        return None
    return models.JobSource(
        ats=_parse_ats(raw_ats=raw_source.get('ats')),
        slug=raw_source.get('slug'),
    )


def _parse_company(raw_company: dict) -> models.TargetCompany:
    return models.TargetCompany(
        name=raw_company['name'],
        source=_parse_source(raw_source=raw_company.get('source')),
    )


def _parse_location(raw_location: dict) -> models.Location:
    return models.Location(
        country=raw_location.get('country'),
        country_code=raw_location.get('country_code'),
        city=raw_location.get('city'),
        aliases=raw_location.get('aliases') or [],
        visa_needed=raw_location.get('visa_needed', False),
        min_salary_gross=raw_location.get('min_salary_gross'),
        currency=raw_location.get('currency', 'EUR'),
        priority=raw_location.get('priority', False),
    )


def load_profile(path: pathlib.Path) -> models.Profile:
    raw = yaml.safe_load(path.read_text(encoding='utf-8'))
    return models.Profile(
        roles=raw.get('roles') or [],
        levels=raw.get('levels') or [],
        title_keywords=raw.get('title_keywords') or [],
        title_stop_words=raw.get('title_stop_words') or [],
        search_queries=raw.get('search_queries') or [],
        locations=[_parse_location(raw_location=item) for item in raw.get('locations') or []],
        excluded_companies=raw.get('excluded_companies') or [],
        target_companies=[_parse_company(raw_company=item) for item in raw.get('target_companies') or []],
        min_company_employees=raw.get('min_company_employees'),
    )
