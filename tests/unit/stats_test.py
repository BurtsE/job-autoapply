import datetime
import pathlib

from job_autoapply import __main__ as main_module
from job_autoapply import models, settings, stats, store

NOW = datetime.datetime(2026, 12, 9, 12, 0, tzinfo=datetime.timezone.utc)


def _application(
    company: str,
    attempted_at: datetime.datetime,
    status: models.ApplicationStatus = models.ApplicationStatus.SENT,
    job_key: str | None = None,
) -> models.Application:
    return models.Application(
        job_key=job_key or f'greenhouse:{company}:{attempted_at.isoformat()}',
        company=company,
        title='Engineer',
        source=models.SourceKind.GREENHOUSE,
        apply_url='https://example.com',
        mode=models.ApplicationMode.AUTO,
        status=status,
        attempted_at=attempted_at,
    )


def test_totals_count_only_sent_applications_in_their_periods():
    """Checks the three sent counters: total, the current UTC day and the last 7 days."""
    # given
    applications = [
        _application('Acme', NOW - datetime.timedelta(hours=1)),
        _application('Acme', NOW - datetime.timedelta(days=3)),
        _application('Globex', NOW - datetime.timedelta(days=30)),
        _application('Globex', NOW - datetime.timedelta(hours=2), status=models.ApplicationStatus.FILLED),
    ]

    # when
    result = stats.compute(applications=applications, now=NOW)

    # then
    assert (result.total_sent, result.sent_today, result.sent_last_week) == (3, 1, 2)


def test_application_before_utc_midnight_is_not_sent_today():
    """Checks that the day is the UTC day, not a rolling 24 hours."""
    # given
    applications = [_application('Acme', datetime.datetime(2026, 12, 8, 23, 59, tzinfo=datetime.timezone.utc))]

    # when
    result = stats.compute(applications=applications, now=NOW)

    # then
    assert result.sent_today == 0


def test_sent_applications_are_listed_newest_first_and_other_statuses_are_left_out():
    """Checks the list of sent applications that the report prints with company, title and link."""
    # given
    applications = [
        _application('Acme', NOW - datetime.timedelta(days=10)),
        _application('Globex', NOW - datetime.timedelta(days=1)),
        _application('Initech', NOW, status=models.ApplicationStatus.FILLED),
    ]

    # when
    lines = stats.format_lines(stats=stats.compute(applications=applications, now=NOW))

    # then
    assert lines[2:4] == [
        '  2026-12-08 Globex / Engineer: https://example.com',
        '  2026-11-29 Acme / Engineer: https://example.com',
    ]
    assert lines[4] == 'greenhouse: 2/3 sent (67%), 0 automatic, 0 assisted, 0 challenged'


def test_statuses_are_counted_with_zero_for_unused_ones():
    """Checks that every status is listed, so the report shape does not change from run to run."""
    # given
    applications = [_application('Acme', NOW, status=models.ApplicationStatus.MANUAL)]

    # when
    result = stats.compute(applications=applications, now=NOW)

    # then
    assert result.status_counts == {'sent': 0, 'filled': 0, 'manual': 1, 'failed': 0, 'unconfirmed': 0}


def test_stats_command_prints_the_stats_of_the_database(tmp_path: pathlib.Path, monkeypatch, capsys):
    """Checks the stats command end to end: it reads the database and prints the lines."""
    # given
    monkeypatch.setattr(settings, 'DB_PATH', tmp_path / 'state.sqlite3')
    job_store = store.JobStore(path=settings.DB_PATH)
    job_store.save_application(application=_application('Acme', datetime.datetime.now(tz=datetime.timezone.utc)))
    job_store.close()

    # when
    main_module.print_stats()

    # then
    output = capsys.readouterr().out.splitlines()
    assert output[0] == 'Sent: 1 in total, 1 today, 1 in the last 7 days'
    assert output[2].endswith(' Acme / Engineer: https://example.com')
