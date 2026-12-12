import enum
import pathlib
from datetime import datetime

import attr


class SourceKind(enum.StrEnum):
    GREENHOUSE = 'greenhouse'
    ASHBY = 'ashby'
    LEVER = 'lever'
    WORKABLE = 'workable'
    TEAMTAILOR = 'teamtailor'
    FACTORIAL = 'factorial'
    MANATAL = 'manatal'
    PINPOINT = 'pinpoint'
    BREEZY = 'breezy'
    ADZUNA = 'adzuna'
    ARBEITNOW = 'arbeitnow'
    INDEED = 'indeed'
    GLASSDOOR = 'glassdoor'
    LINKEDIN = 'linkedin'
    HELLOWORK = 'hellowork'


class JobStatus(enum.StrEnum):
    PENDING = 'pending'
    REJECTED = 'rejected'
    SCORED = 'scored'
    PREPARED = 'prepared'
    MANUAL = 'manual'
    FILLED = 'filled'
    SENT = 'sent'


class LlmProvider(enum.StrEnum):
    CLAUDE_CLI = 'claude_cli'
    OPENAI_COMPATIBLE = 'openai_compatible'


class SubmitMode(enum.StrEnum):
    OFF = 'off'
    DRY_RUN = 'dry_run'
    AUTO = 'auto'


class ApplicationMode(enum.StrEnum):
    DRY_RUN = 'dry_run'
    AUTO = 'auto'


class ApplicationStatus(enum.StrEnum):
    SENT = 'sent'
    FILLED = 'filled'
    MANUAL = 'manual'
    FAILED = 'failed'
    UNCONFIRMED = 'unconfirmed'


class Channel(enum.StrEnum):
    BROWSER = 'browser'
    API = 'api'
    ASSISTED = 'assisted'


class BoardOrigin(enum.StrEnum):
    PROFILE = 'profile'
    SEED = 'seed'
    DISCOVERED = 'discovered'
    DISCOVERY = 'discovery'


@attr.s(kw_only=True, auto_attribs=True)
class JobSource:
    ats: SourceKind | None = None
    slug: str | None = None


@attr.s(kw_only=True, auto_attribs=True)
class KnownBoard:
    source: SourceKind
    slug: str
    company: str
    region: str = 'us'


@attr.s(kw_only=True, auto_attribs=True)
class TargetCompany:
    name: str
    source: JobSource | None = None


@attr.s(kw_only=True, auto_attribs=True)
class Location:
    country: str | None = None
    country_code: str | None = None
    city: str | None = None
    aliases: list[str] = attr.Factory(list)
    visa_needed: bool = False
    min_salary_gross: int | None = None
    currency: str = 'EUR'
    priority: bool = False


@attr.s(kw_only=True, auto_attribs=True)
class Profile:
    roles: list[str]
    levels: list[str]
    title_keywords: list[str] = attr.Factory(list)
    title_stop_words: list[str] = attr.Factory(list)
    search_queries: list[str] = attr.Factory(list)
    locations: list[Location]
    excluded_companies: list[str]
    target_companies: list[TargetCompany]
    min_company_employees: int | None = None


@attr.s(kw_only=True, auto_attribs=True)
class CompanySize:
    employees: int | None
    evidence: str


@attr.s(kw_only=True, auto_attribs=True)
class Job:
    source: SourceKind
    company: str
    external_id: str
    title: str
    location: str
    description: str
    apply_url: str
    published_at: datetime | None = None
    score: int | None = None
    reason: str | None = None
    max_yearly_salary: int | None = None
    salary_currency: str | None = None
    ats_board_slug: str | None = None
    ats_board_region: str | None = None

    @property
    def key(self) -> str:
        return f'{self.source}:{self.company}:{self.external_id}'


@attr.s(kw_only=True, auto_attribs=True)
class Application:
    job_key: str
    company: str
    title: str
    source: SourceKind
    apply_url: str
    mode: ApplicationMode
    status: ApplicationStatus
    attempted_at: datetime
    reason: str | None = None
    screenshot_path: pathlib.Path | None = None
    channel: Channel | None = None
