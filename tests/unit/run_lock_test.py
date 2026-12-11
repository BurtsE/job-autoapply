import logging

from job_autoapply import __main__ as main_module
from job_autoapply import run_lock, settings


def test_second_lock_on_the_same_file_is_refused_until_the_first_is_released(tmp_path):
    """Checks that two runs cannot hold the lock together, and the lock is free again after the first ends."""
    # given
    path = tmp_path / 'state.lock'

    # when
    with run_lock.try_lock(path=path) as first:
        with run_lock.try_lock(path=path) as second:
            while_held = (first, second)
    with run_lock.try_lock(path=path) as third:
        after_release = third

    # then
    assert while_held == (True, False)
    assert after_release is True


def test_run_does_nothing_and_logs_when_another_run_holds_the_lock(tmp_path, monkeypatch, caplog):
    """Checks that a second run exits quietly instead of sending the same jobs again."""
    # given
    monkeypatch.setattr(settings, 'DB_PATH', tmp_path / 'state.sqlite3')
    calls = []

    # when
    with run_lock.try_lock(path=tmp_path / 'state.lock'):
        with caplog.at_level(logging.INFO):
            main_module.run_exclusively(pipeline=lambda: calls.append('run'))

    # then
    assert calls == []
    assert 'another run is active' in caplog.text


def test_run_starts_when_the_lock_is_free(tmp_path, monkeypatch):
    """Checks the normal path."""
    # given
    monkeypatch.setattr(settings, 'DB_PATH', tmp_path / 'state.sqlite3')
    calls = []

    # when
    main_module.run_exclusively(pipeline=lambda: calls.append('run'))

    # then
    assert calls == ['run']

