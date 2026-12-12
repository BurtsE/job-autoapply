import datetime
import json
import pathlib

from . import models, store

RECORDS_KEY = 'applications'
# The server may already have sent the job by itself; the record from the laptop must not undo that
FINAL_JOB_STATUSES = (models.JobStatus.SENT,)


def export_applications(job_store: store.JobStore, since: datetime.datetime) -> list[dict]:
    """Describe the applications recorded at or after the given time, with the state of their jobs.

    The screenshot path is left out: it is a path on this machine, and the file is not copied.
    """
    records = []
    for application in job_store.applications():
        job_state = job_store.job_state(job_key=application.job_key)
        if application.attempted_at < since or job_state is None:
            continue
        job_status, job_reason = job_state
        records.append(
            {
                'job_key': application.job_key,
                'company': application.company,
                'title': application.title,
                'source': str(application.source),
                'apply_url': application.apply_url,
                'mode': str(application.mode),
                'channel': application.channel,
                'status': str(application.status),
                'reason': application.reason,
                'attempted_at': application.attempted_at.isoformat(),
                'job_status': str(job_status),
                'job_reason': job_reason if job_status == models.JobStatus.MANUAL else None,
            }
        )
    return records


def write_export(path: pathlib.Path, records: list[dict]) -> None:
    path.write_text(json.dumps({RECORDS_KEY: records}, indent=2, ensure_ascii=False), encoding='utf-8')


def read_export(path: pathlib.Path) -> list[dict]:
    return json.loads(path.read_text(encoding='utf-8'))[RECORDS_KEY]


def import_applications(job_store: store.JobStore, records: list[dict]) -> int:
    """Store the exported applications and set their job states; return how many were new.

    A record is skipped when the job is unknown, was already sent, or the store has an attempt of the same time or later,
    so importing the same file again changes nothing.
    """
    parsed = [(_to_application(record=record), models.JobStatus(record['job_status']), record['job_reason']) for record in records]
    latest_attempt = {application.job_key: application.attempted_at for application in job_store.applications()}
    imported = 0
    for application, job_status, job_reason in parsed:
        job_state = job_store.job_state(job_key=application.job_key)
        if job_state is None or job_state[0] in FINAL_JOB_STATUSES:
            continue
        latest = latest_attempt.get(application.job_key)
        if latest is not None and latest >= application.attempted_at:
            continue
        job_store.save_application(application=application)
        job_store.set_job_state(job_key=application.job_key, status=job_status, reason=job_reason)
        imported += 1
    return imported


def _to_application(record: dict) -> models.Application:
    return models.Application(
        job_key=record['job_key'],
        company=record['company'],
        title=record['title'],
        source=models.SourceKind(record['source']),
        apply_url=record['apply_url'],
        mode=models.ApplicationMode(record['mode']),
        channel=models.Channel(record['channel']) if record.get('channel') else None,
        status=models.ApplicationStatus(record['status']),
        reason=record['reason'],
        attempted_at=datetime.datetime.fromisoformat(record['attempted_at']),
    )
