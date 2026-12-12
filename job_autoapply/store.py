from __future__ import annotations

import datetime
import logging
import pathlib
import sqlite3

from . import boards, models

log = logging.getLogger(__name__)

CREATE_JOBS_TABLE = """
CREATE TABLE IF NOT EXISTS jobs (
    key TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    company TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT NOT NULL,
    description TEXT NOT NULL,
    apply_url TEXT NOT NULL,
    published_at TEXT,
    first_seen_at TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    score INTEGER,
    files_dir TEXT,
    submit_failures INTEGER NOT NULL DEFAULT 0,
    max_yearly_salary INTEGER,
    salary_currency TEXT,
    ats_board_slug TEXT,
    ats_board_region TEXT
)
"""

CREATE_BOARDS_TABLE = """
CREATE TABLE IF NOT EXISTS boards (
    source TEXT NOT NULL,
    slug TEXT NOT NULL,
    company TEXT NOT NULL,
    origin TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    region TEXT NOT NULL DEFAULT 'us',
    PRIMARY KEY (source, slug)
)
"""

SELECT_BOARD_EXISTS = 'SELECT 1 FROM boards WHERE source = ? AND lower(slug) = ?'

INSERT_BOARD = """
INSERT OR IGNORE INTO boards (source, slug, company, origin, first_seen_at, region)
VALUES (?, ?, ?, ?, ?, ?)
"""

CREATE_LEADS_TABLE = """
CREATE TABLE IF NOT EXISTS leads (
    key TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    company TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    location TEXT NOT NULL,
    apply_url TEXT NOT NULL,
    description TEXT NOT NULL,
    published_at TEXT,
    first_seen_at TEXT NOT NULL,
    resolved_at TEXT,
    board_source TEXT,
    board_slug TEXT,
    max_yearly_salary INTEGER,
    salary_currency TEXT,
    ats_board_slug TEXT,
    ats_board_region TEXT
)
"""

INSERT_LEAD = """
INSERT OR IGNORE INTO leads (
    key, source, company, external_id, title, location, description, apply_url, published_at, first_seen_at,
    max_yearly_salary, salary_currency, ats_board_slug, ats_board_region
)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

SELECT_PENDING_LEADS = """
SELECT source, company, external_id, title, location, description, apply_url, published_at,
    max_yearly_salary, salary_currency, ats_board_slug, ats_board_region
FROM leads WHERE resolved_at IS NULL ORDER BY first_seen_at DESC, rowid DESC LIMIT ?
"""

UPDATE_LEAD_RESOLVED = 'UPDATE leads SET resolved_at = ?, board_source = ?, board_slug = ? WHERE key = ?'

CREATE_APPLICATIONS_TABLE = """
CREATE TABLE IF NOT EXISTS applications (
    job_key TEXT PRIMARY KEY,
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    source TEXT NOT NULL,
    apply_url TEXT NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    screenshot_path TEXT,
    attempted_at TEXT NOT NULL
)
"""

CREATE_CHALLENGES_TABLE = """
CREATE TABLE IF NOT EXISTS challenges (
    job_key TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    first_seen_at TEXT NOT NULL
)
"""

REPLACE_APPLICATION = """
INSERT OR REPLACE INTO applications (
    job_key, company, title, source, apply_url, mode, status, reason, screenshot_path, attempted_at, channel
)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

SELECT_APPLICATIONS = """
SELECT job_key, company, title, source, apply_url, mode, status, reason, screenshot_path, attempted_at, channel
FROM applications ORDER BY attempted_at, rowid
"""

CREATE_COMPANY_SIZES_TABLE = """
CREATE TABLE IF NOT EXISTS company_sizes (
    company TEXT PRIMARY KEY,
    employees INTEGER,
    evidence TEXT NOT NULL,
    checked_at TEXT NOT NULL
)
"""

SELECT_COMPANY_SIZES = 'SELECT company, employees, evidence FROM company_sizes'

REPLACE_COMPANY_SIZE = """
INSERT OR REPLACE INTO company_sizes (company, employees, evidence, checked_at) VALUES (?, ?, ?, ?)
"""

SELECT_NEW_BY_SOURCE = 'SELECT source, COUNT(*) FROM jobs WHERE first_seen_at >= ? GROUP BY source ORDER BY source'

SELECT_NEW_BOARDS_BY_SOURCE = (
    'SELECT source, COUNT(*) FROM boards WHERE first_seen_at >= ? GROUP BY source ORDER BY source'
)

UPDATE_STATUS = 'UPDATE jobs SET status = ? WHERE key = ?'

SELECT_COMPANY_BOARD = """
SELECT slug, region FROM boards WHERE source = ? AND lower(company) = lower(?) ORDER BY rowid LIMIT 1
"""
UPDATE_JOB_BOARD = 'UPDATE jobs SET ats_board_slug = ?, ats_board_region = ? WHERE key = ?'
SELECT_BOARDS = 'SELECT source, slug, company, region FROM boards ORDER BY rowid'

ADDED_COLUMNS = (
    ('applications', 'channel', 'TEXT'),
    ('jobs', 'files_dir', 'TEXT'),
    ('jobs', 'submit_failures', 'INTEGER NOT NULL DEFAULT 0'),
    ('jobs', 'max_yearly_salary', 'INTEGER'),
    ('jobs', 'salary_currency', 'TEXT'),
    ('boards', 'region', "TEXT NOT NULL DEFAULT 'us'"),
    ('jobs', 'ats_board_slug', 'TEXT'),
    ('jobs', 'ats_board_region', 'TEXT'),
    ('leads', 'max_yearly_salary', 'INTEGER'),
    ('leads', 'salary_currency', 'TEXT'),
    ('leads', 'ats_board_slug', 'TEXT'),
    ('leads', 'ats_board_region', 'TEXT'),
)

UPDATE_SUBMIT_FAILURES = 'UPDATE jobs SET submit_failures = submit_failures + 1 WHERE key = ?'

SELECT_SUBMIT_FAILURES = 'SELECT submit_failures FROM jobs WHERE key = ?'

RENAME_ATS_COLUMN = 'ALTER TABLE jobs RENAME COLUMN ats TO source'

INSERT_JOB = """
INSERT OR IGNORE INTO jobs (
    key, source, company, external_id, title, location, description, apply_url,
    published_at, first_seen_at, max_yearly_salary, salary_currency, ats_board_slug, ats_board_region, status
)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

SELECT_JOB_EXISTS = 'SELECT 1 FROM jobs WHERE key = ?'

SELECT_PENDING = """
SELECT source, company, external_id, title, location, description, apply_url, published_at,
    max_yearly_salary, salary_currency, ats_board_slug, ats_board_region
FROM jobs WHERE status = ? ORDER BY first_seen_at, rowid
"""

SELECT_READY_TO_PREPARE = """
SELECT source, company, external_id, title, location, description, apply_url, published_at,
    max_yearly_salary, salary_currency, ats_board_slug, ats_board_region, score, reason
FROM jobs WHERE status = ? AND score >= ? ORDER BY score DESC, rowid
"""

SELECT_BY_STATUS = """
SELECT source, company, external_id, title, location, description, apply_url, published_at,
    max_yearly_salary, salary_currency, ats_board_slug, ats_board_region, score, reason
FROM jobs WHERE status IN ({placeholders}) ORDER BY score DESC, rowid
"""

UPDATE_PREPARED = 'UPDATE jobs SET status = ?, files_dir = ? WHERE key = ?'

SELECT_JOB_STATE = 'SELECT status, reason FROM jobs WHERE key = ?'

UPDATE_JOB_STATE = 'UPDATE jobs SET status = ?, reason = COALESCE(?, reason) WHERE key = ?'

CLEAR_OLD_REJECTED_DESCRIPTIONS = "UPDATE jobs SET description = '' WHERE status = ? AND first_seen_at < ? AND description != ''"

PAGE_COUNT = 'PRAGMA page_count'

FREE_PAGE_COUNT = 'PRAGMA freelist_count'

PAGE_SIZE = 'PRAGMA page_size'

UPDATE_DECISION = 'UPDATE jobs SET status = ?, reason = ?, score = ? WHERE key = ?'

CREATE_MAIL_CHECKS_TABLE = """
CREATE TABLE IF NOT EXISTS mail_checks (
    message_id TEXT PRIMARY KEY,
    received_at TEXT NOT NULL,
    kind TEXT NOT NULL,
    checked_at TEXT NOT NULL
)
"""

SELECT_MAIL_CHECK_IDS = 'SELECT message_id FROM mail_checks'

INSERT_MAIL_CHECK = """
INSERT OR REPLACE INTO mail_checks (message_id, received_at, kind, checked_at)
VALUES (?, ?, ?, ?)
"""


class JobStore:
    def __init__(self, path: pathlib.Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(path)
        self._connection.execute(CREATE_JOBS_TABLE)
        self._connection.execute(CREATE_BOARDS_TABLE)
        self._connection.execute(CREATE_LEADS_TABLE)
        self._connection.execute(CREATE_APPLICATIONS_TABLE)
        self._connection.execute(CREATE_CHALLENGES_TABLE)
        self._connection.execute(CREATE_COMPANY_SIZES_TABLE)
        self._connection.execute(CREATE_MAIL_CHECKS_TABLE)
        self._add_missing_columns()
        self._connection.commit()

    def _add_missing_columns(self) -> None:
        """Bring a database made by an older version up to date; the real database is kept."""
        job_columns = self._columns(table='jobs')
        if 'ats' in job_columns:
            self._connection.execute(RENAME_ATS_COLUMN)
        for table, column, definition in ADDED_COLUMNS:
            if column not in self._columns(table=table):
                self._connection.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')

    def _columns(self, table: str) -> list[str]:
        return [row[1] for row in self._connection.execute(f'PRAGMA table_info({table})')]

    def close(self) -> None:
        self._connection.close()

    def checked_mail_ids(self) -> set[str]:
        """Return the ids of the mails that were already decided."""
        return {row[0] for row in self._connection.execute(SELECT_MAIL_CHECK_IDS)}

    def save_mail_check(self, message_id: str, received_at: datetime.datetime, kind: str) -> None:
        """Remember that a mail was decided, so it is not asked about again."""
        checked_at = datetime.datetime.now(tz=datetime.timezone.utc)
        self._connection.execute(INSERT_MAIL_CHECK, (message_id, received_at.isoformat(), kind, checked_at.isoformat()))
        self._connection.commit()

    def add(self, jobs: list[models.Job]) -> int:
        """Store unknown jobs as pending and return how many were new."""
        return self._insert_jobs(query=INSERT_JOB, jobs=jobs, extra_values=(models.JobStatus.PENDING,))

    def has_job(self, key: str) -> bool:
        """Tell whether a job is already stored."""
        return self._connection.execute(SELECT_JOB_EXISTS, (key,)).fetchone() is not None

    def add_board(
        self, source: models.SourceKind, slug: str, company: str, origin: models.BoardOrigin, region: str = 'us'
    ) -> bool:
        """Remember a company board and return whether it was new; slugs are compared without case."""
        slug = slug.lower()
        if self._connection.execute(SELECT_BOARD_EXISTS, (str(source), slug)).fetchone() is not None:
            return False
        cursor = self._connection.execute(
            INSERT_BOARD, (str(source), slug, company, str(origin), datetime.datetime.now(tz=datetime.timezone.utc).isoformat(), region)
        )
        self._connection.commit()
        return cursor.rowcount == 1

    def boards(self) -> list[models.KnownBoard]:
        """Return all known boards, oldest first."""
        rows = self._connection.execute(SELECT_BOARDS).fetchall()
        return [
            models.KnownBoard(source=models.SourceKind(source), slug=slug, company=company, region=region)
            for source, slug, company, region in rows
        ]

    def attach_known_board(self, job: models.Job) -> None:
        """Give a Greenhouse job that has no board the board of its company from the boards table, and store it."""
        if job.source != models.SourceKind.GREENHOUSE or job.ats_board_slug is not None:
            return
        row = self._connection.execute(SELECT_COMPANY_BOARD, (str(job.source), job.company)).fetchone()
        if row is None:
            return
        job.ats_board_slug, job.ats_board_region = row
        self._connection.execute(UPDATE_JOB_BOARD, (job.ats_board_slug, job.ats_board_region, job.key))
        self._connection.commit()

    def add_leads(self, jobs: list[models.Job]) -> int:
        """Queue unknown aggregator jobs for board lookup and return how many were new."""
        return self._insert_jobs(query=INSERT_LEAD, jobs=jobs)

    def _insert_jobs(self, query: str, jobs: list[models.Job], extra_values: tuple = ()) -> int:
        seen_at = datetime.datetime.now(tz=datetime.timezone.utc).isoformat()
        new_count = 0
        for job in jobs:
            values = (
                job.key,
                str(job.source),
                job.company,
                job.external_id,
                job.title,
                job.location,
                job.description,
                job.apply_url,
                job.published_at.isoformat() if job.published_at is not None else None,
                seen_at,
                job.max_yearly_salary,
                job.salary_currency,
                job.ats_board_slug,
                job.ats_board_region,
                *extra_values,
            )
            new_count += self._connection.execute(query, values).rowcount
        self._connection.commit()
        return new_count

    def pending_leads(self, limit: int) -> list[models.Job]:
        """Return leads not yet looked up, newest first, so old leads that keep failing never block fresh ones."""
        rows = self._connection.execute(SELECT_PENDING_LEADS, (limit,)).fetchall()
        return [self._to_job(row=row) for row in rows]

    def mark_lead_resolved(self, job: models.Job, board: boards.Board | None) -> None:
        """Close a lead; the board is None when the employer link was not found."""
        board_source, board_slug = (str(board[0]), board[1]) if board is not None else (None, None)
        self._connection.execute(
            UPDATE_LEAD_RESOLVED,
            (datetime.datetime.now(tz=datetime.timezone.utc).isoformat(), board_source, board_slug, job.key),
        )
        self._connection.commit()

    def pending(self) -> list[models.Job]:
        """Return jobs without a decision, oldest first."""
        rows = self._connection.execute(SELECT_PENDING, (models.JobStatus.PENDING,)).fetchall()
        return [self._to_job(row=row) for row in rows]

    def ready_to_prepare(self, min_score: int) -> list[models.Job]:
        """Return scored jobs with at least the given score, best first."""
        rows = self._connection.execute(
            SELECT_READY_TO_PREPARE, (models.JobStatus.SCORED, min_score)
        ).fetchall()
        return [self._to_job(row=row) for row in rows]

    def with_status(self, statuses: list[models.JobStatus]) -> list[models.Job]:
        """Return jobs in any of the statuses, best score first."""
        query = SELECT_BY_STATUS.format(placeholders=', '.join('?' for _ in statuses))
        return [self._to_job(row=row) for row in self._connection.execute(query, statuses).fetchall()]

    def company_sizes(self) -> dict[str, models.CompanySize]:
        """Return the stored size of each checked company, by normalized name."""
        rows = self._connection.execute(SELECT_COMPANY_SIZES).fetchall()
        return {
            company: models.CompanySize(employees=employees, evidence=evidence)
            for company, employees, evidence in rows
        }

    def save_company_size(self, company: str, size: models.CompanySize) -> None:
        """Store the size of a company, replacing an older answer."""
        checked_at = datetime.datetime.now(tz=datetime.timezone.utc).isoformat()
        self._connection.execute(REPLACE_COMPANY_SIZE, (company, size.employees, size.evidence, checked_at))
        self._connection.commit()

    def count_new_by_source(self, since: datetime.datetime) -> dict[str, int]:
        """Count the jobs first seen at or after the given time, per source."""
        return dict(self._connection.execute(SELECT_NEW_BY_SOURCE, (since.isoformat(),)).fetchall())

    def count_new_boards_by_source(self, since: datetime.datetime) -> dict[str, int]:
        """Count the boards first seen at or after the given time, per source."""
        return dict(self._connection.execute(SELECT_NEW_BOARDS_BY_SOURCE, (since.isoformat(),)).fetchall())

    def save_application(self, application: models.Application, *, challenge: bool = False) -> None:
        """Store the result of one attempt; a later attempt for the same job replaces it."""
        with self._connection:
            self._write_application(application)
            if challenge:
                # A later assisted confirmation replaces the attempt, but not this observation.
                self._connection.execute(
                    'INSERT OR IGNORE INTO challenges VALUES (?, ?, ?)',
                    (application.job_key, application.source, application.attempted_at.isoformat()),
                )
                self._connection.execute(UPDATE_JOB_STATE, (models.JobStatus.MANUAL, application.reason, application.job_key))
            elif application.status == models.ApplicationStatus.SENT:
                self._connection.execute(UPDATE_STATUS, (models.JobStatus.SENT, application.job_key))

    def challenge_counts(self) -> dict[str, int]:
        """Count distinct jobs with an observed challenge, excluding predicted hand-overs."""
        return dict(self._connection.execute('SELECT source, COUNT(*) FROM challenges GROUP BY source'))

    def _write_application(self, application: models.Application) -> None:
        screenshot_path = application.screenshot_path
        self._connection.execute(
            REPLACE_APPLICATION,
            (
                application.job_key,
                application.company,
                application.title,
                str(application.source),
                application.apply_url,
                str(application.mode),
                str(application.status),
                application.reason,
                str(screenshot_path) if screenshot_path is not None else None,
                application.attempted_at.isoformat(),
                application.channel,
            ),
        )

    def applications(self) -> list[models.Application]:
        """Return all attempts, oldest first."""
        rows = self._connection.execute(SELECT_APPLICATIONS).fetchall()
        return [
            models.Application(
                job_key=job_key,
                company=company,
                title=title,
                source=models.SourceKind(source),
                apply_url=apply_url,
                mode=models.ApplicationMode(mode),
                status=models.ApplicationStatus(status),
                reason=reason,
                screenshot_path=pathlib.Path(screenshot_path) if screenshot_path is not None else None,
                attempted_at=datetime.datetime.fromisoformat(attempted_at),
                channel=models.Channel(channel) if channel else None,
            )
            for job_key, company, title, source, apply_url, mode, status, reason, screenshot_path, attempted_at, channel in rows
        ]

    def add_submit_failure(self, job: models.Job) -> int:
        """Count one failed form run of the job and return how many failed so far."""
        self._connection.execute(UPDATE_SUBMIT_FAILURES, (job.key,))
        self._connection.commit()
        return self._connection.execute(SELECT_SUBMIT_FAILURES, (job.key,)).fetchone()[0]

    def job_state(self, job_key: str) -> tuple[models.JobStatus, str | None] | None:
        """Return the status and the reason of a job, or None for an unknown job."""
        row = self._connection.execute(SELECT_JOB_STATE, (job_key,)).fetchone()
        return (models.JobStatus(row[0]), row[1]) if row is not None else None

    def set_job_state(self, job_key: str, status: models.JobStatus, reason: str | None) -> None:
        """Set the status of a job; a reason of None keeps the old one."""
        self._connection.execute(UPDATE_JOB_STATE, (status, reason, job_key))
        self._connection.commit()

    def clear_old_rejected_descriptions(self, older_than: datetime.datetime) -> int:
        """Empty the description of rejected jobs first seen before the time; the row stays, so the job is not collected again."""
        cursor = self._connection.execute(
            CLEAR_OLD_REJECTED_DESCRIPTIONS, (models.JobStatus.REJECTED, older_than.isoformat())
        )
        self._connection.commit()
        return cursor.rowcount

    def _size_bytes(self) -> int:
        return self._connection.execute(PAGE_COUNT).fetchone()[0] * self._connection.execute(PAGE_SIZE).fetchone()[0]

    def vacuum_if_sparse(self, min_free_share: float) -> bool:
        """Shrink the file when free pages are at least the given share of all pages; return whether it did."""
        page_count = self._connection.execute(PAGE_COUNT).fetchone()[0]
        free_count = self._connection.execute(FREE_PAGE_COUNT).fetchone()[0]
        if page_count == 0 or free_count / page_count < min_free_share:
            return False
        size_before = self._size_bytes()
        self._connection.commit()
        self._connection.execute('VACUUM')
        log.info("database vacuumed size_before_bytes=%s size_after_bytes=%s", size_before, self._size_bytes())
        return True

    def mark_filled(self, job: models.Job) -> None:
        self._set_status(job=job, status=models.JobStatus.FILLED)

    def mark_sent(self, job: models.Job) -> None:
        self._set_status(job=job, status=models.JobStatus.SENT)

    def mark_reopened(self, job: models.Job) -> None:
        """Put the job back to the prepared queue after a send that the form refused."""
        self._set_status(job=job, status=models.JobStatus.PREPARED)

    def mark_rejected(self, job: models.Job, reason: str) -> None:
        self._decide(job=job, status=models.JobStatus.REJECTED, reason=reason, score=None)

    def mark_scored(self, job: models.Job, score: int, reason: str) -> None:
        self._decide(job=job, status=models.JobStatus.SCORED, reason=reason, score=score)

    def mark_prepared(self, job: models.Job, files_dir: pathlib.Path) -> None:
        self._connection.execute(UPDATE_PREPARED, (models.JobStatus.PREPARED, str(files_dir), job.key))
        self._connection.commit()

    def mark_manual(self, job: models.Job, reason: str) -> None:
        self._decide(job=job, status=models.JobStatus.MANUAL, reason=reason, score=job.score)

    @staticmethod
    def _to_job(row: tuple) -> models.Job:
        (
            source, company, external_id, title, location, description, apply_url, published_at,
            max_yearly_salary, salary_currency, ats_board_slug, ats_board_region, *decision,
        ) = row
        score, reason = decision if decision else (None, None)
        return models.Job(
            source=models.SourceKind(source),
            company=company,
            external_id=external_id,
            title=title,
            location=location,
            description=description,
            apply_url=apply_url,
            published_at=datetime.datetime.fromisoformat(published_at) if published_at is not None else None,
            score=score,
            reason=reason,
            max_yearly_salary=max_yearly_salary,
            salary_currency=salary_currency,
            ats_board_slug=ats_board_slug,
            ats_board_region=ats_board_region,
        )

    def _set_status(self, job: models.Job, status: models.JobStatus) -> None:
        self._connection.execute(UPDATE_STATUS, (status, job.key))
        self._connection.commit()

    def _decide(self, job: models.Job, status: models.JobStatus, reason: str, score: int | None) -> None:
        self._connection.execute(UPDATE_DECISION, (status, reason, score, job.key))
        self._connection.commit()
