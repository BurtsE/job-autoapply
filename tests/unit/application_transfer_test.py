import datetime
import json
import pathlib

import pytest

from job_autoapply import application_transfer, models, store

NOW = datetime.datetime(2026, 12, 9, 12, 0, tzinfo=datetime.timezone.utc)


def _job(external_id: str = '1') -> models.Job:
    return models.Job(
        source=models.SourceKind.ASHBY,
        company='Globex',
        external_id=external_id,
        title='Engineer',
        location='Berlin',
        description='text',
        apply_url=f'https://jobs.ashbyhq.com/globex/{external_id}',
    )


def _application(
    job: models.Job, status: models.ApplicationStatus, attempted_at: datetime.datetime = NOW, reason: str | None = None
) -> models.Application:
    return models.Application(
        job_key=job.key,
        company=job.company,
        title=job.title,
        source=job.source,
        apply_url=job.apply_url,
        mode=models.ApplicationMode.AUTO,
        status=status,
        reason=reason,
        attempted_at=attempted_at,
    )


@pytest.fixture
def laptop_store(tmp_path) -> store.JobStore:
    return store.JobStore(path=tmp_path / 'laptop.sqlite3')


@pytest.fixture
def server_store(tmp_path) -> store.JobStore:
    return store.JobStore(path=tmp_path / 'server.sqlite3')


def test_export_has_only_applications_of_this_run_and_no_local_paths(laptop_store):
    """Checks that the old records of the copied database and the machine paths do not travel to the server."""
    # given
    old_job, new_job = _job('1'), _job('2')
    laptop_store.add(jobs=[old_job, new_job])
    laptop_store.save_application(
        application=_application(job=old_job, status=models.ApplicationStatus.SENT, attempted_at=NOW - datetime.timedelta(days=1))
    )
    application = _application(job=new_job, status=models.ApplicationStatus.SENT)
    application.screenshot_path = pathlib.Path('/home/me/data/assist/x.png')
    laptop_store.save_application(application=application)
    laptop_store.mark_sent(job=new_job)

    # when
    records = application_transfer.export_applications(job_store=laptop_store, since=NOW)

    # then
    assert [(record['job_key'], record['status'], record['job_status']) for record in records] == [
        (new_job.key, 'sent', 'sent')
    ]
    assert 'screenshot_path' not in records[0]
    assert '/home/me' not in json.dumps(records)


def test_sent_application_round_trip_records_it_and_marks_the_job_sent(laptop_store, server_store, tmp_path):
    """Checks the whole transfer through a file: the server gets the record and the job state."""
    # given
    job = _job()
    for job_store in (laptop_store, server_store):
        job_store.add(jobs=[job])
        job_store.mark_scored(job=job, score=80, reason='ok')
        job_store.mark_prepared(job=job, files_dir=tmp_path)
    laptop_store.save_application(application=_application(job=job, status=models.ApplicationStatus.SENT))
    laptop_store.mark_sent(job=job)
    export_path = tmp_path / 'export.json'

    # when
    application_transfer.write_export(
        path=export_path, records=application_transfer.export_applications(job_store=laptop_store, since=NOW)
    )
    imported = application_transfer.import_applications(
        job_store=server_store, records=application_transfer.read_export(path=export_path)
    )

    # then
    assert imported == 1
    assert server_store.applications() == laptop_store.applications()
    assert server_store.job_state(job_key=job.key) == (models.JobStatus.SENT, 'ok')


def test_importing_the_same_file_twice_inserts_nothing_the_second_time(laptop_store, server_store):
    """Checks idempotency: the same job and attempt time is not inserted twice."""
    # given
    job = _job()
    for job_store in (laptop_store, server_store):
        job_store.add(jobs=[job])
    laptop_store.save_application(
        application=_application(job=job, status=models.ApplicationStatus.FAILED, reason='no confirmation in the browser window')
    )
    records = application_transfer.export_applications(job_store=laptop_store, since=NOW)

    # when
    first = application_transfer.import_applications(job_store=server_store, records=records)
    second = application_transfer.import_applications(job_store=server_store, records=records)

    # then
    assert (first, second) == (1, 0)
    assert len(server_store.applications()) == 1


def test_manual_job_keeps_its_reason_on_the_server(laptop_store, server_store):
    """Checks that a job that waits for the person arrives with the reason that says why."""
    # given
    job = _job()
    for job_store in (laptop_store, server_store):
        job_store.add(jobs=[job])
    laptop_store.save_application(application=_application(job=job, status=models.ApplicationStatus.UNCONFIRMED))
    laptop_store.mark_manual(job=job, reason='submit started, no result recorded')

    # when
    application_transfer.import_applications(
        job_store=server_store, records=application_transfer.export_applications(job_store=laptop_store, since=NOW)
    )

    # then
    assert server_store.job_state(job_key=job.key) == (models.JobStatus.MANUAL, 'submit started, no result recorded')


def test_newer_application_on_the_server_is_not_replaced_by_an_older_one(laptop_store, server_store):
    """Checks that a late import cannot undo what the server recorded after the assist run."""
    # given
    job = _job()
    for job_store in (laptop_store, server_store):
        job_store.add(jobs=[job])
    laptop_store.save_application(application=_application(job=job, status=models.ApplicationStatus.FAILED))
    server_store.save_application(
        application=_application(job=job, status=models.ApplicationStatus.MANUAL, attempted_at=NOW + datetime.timedelta(hours=1))
    )

    # when
    imported = application_transfer.import_applications(
        job_store=server_store, records=application_transfer.export_applications(job_store=laptop_store, since=NOW)
    )

    # then
    assert (imported, server_store.applications()[0].status) == (0, models.ApplicationStatus.MANUAL)


def test_job_already_sent_on_the_server_is_not_changed_by_an_import(laptop_store, server_store):
    """Checks that a record cannot move a sent job back to the queue."""
    # given
    job = _job()
    for job_store in (laptop_store, server_store):
        job_store.add(jobs=[job])
    server_store.mark_sent(job=job)
    laptop_store.save_application(application=_application(job=job, status=models.ApplicationStatus.FAILED))
    laptop_store.mark_reopened(job=job)

    # when
    imported = application_transfer.import_applications(
        job_store=server_store, records=application_transfer.export_applications(job_store=laptop_store, since=NOW)
    )

    # then
    assert (imported, server_store.job_state(job_key=job.key)[0]) == (0, models.JobStatus.SENT)


def test_record_of_an_unknown_job_is_skipped(laptop_store, server_store):
    """Checks that a job missing on the server (a copy of an older database) does not create an orphan record."""
    # given
    job = _job()
    laptop_store.add(jobs=[job])
    laptop_store.save_application(application=_application(job=job, status=models.ApplicationStatus.SENT))
    laptop_store.mark_sent(job=job)

    # when
    imported = application_transfer.import_applications(
        job_store=server_store, records=application_transfer.export_applications(job_store=laptop_store, since=NOW)
    )

    # then
    assert (imported, server_store.applications()) == (0, [])
