import pytest

from job_autoapply import __main__ as main_module
from job_autoapply import run_command


def test_report_is_sent_with_the_failure_class_when_the_run_raises():
    """Checks that a crash in the middle of a run still reaches Telegram, with what was done so far."""
    # given
    reported = []

    def run(summary: run_command.RunSummary) -> None:
        summary.new_count = 3
        raise KeyError('secret detail')

    # when
    with pytest.raises(KeyError):
        main_module.run_and_report(run=run, report=reported.append)

    # then
    [summary] = reported
    assert (summary.new_count, summary.failure) == (3, 'KeyError')


def test_report_is_sent_without_failure_when_the_run_succeeds():
    """Checks the normal path of the report wrapper."""
    # given
    reported = []

    # when
    main_module.run_and_report(run=lambda summary: None, report=reported.append)

    # then
    assert [summary.failure for summary in reported] == [None]
