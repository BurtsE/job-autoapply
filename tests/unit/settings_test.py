import importlib
import pathlib

import pytest

from job_autoapply import models, settings


@pytest.fixture
def reload_settings(monkeypatch):
    """Reload the settings module under the test environment, and again with the original one afterwards."""

    def _reload_settings(**environment: str):
        for name, value in environment.items():
            monkeypatch.setenv(name, value)
        return importlib.reload(settings)

    yield _reload_settings
    monkeypatch.undo()
    importlib.reload(settings)


def test_empty_values_fall_back_to_the_defaults(reload_settings):
    """Checks that an empty line in an env file does not crash a run or point the data folder at the current one."""
    # when
    loaded = reload_settings(
        DATA_DIR='', CLAUDE_COMMAND='  ', LLM_TIMEOUT_SECONDS='', MAX_SCORES_PER_RUN='', SUBMIT_MODE=''
    )

    # then
    assert loaded.DATA_DIR == pathlib.Path('data')
    assert loaded.CLAUDE_COMMAND == 'claude'
    assert loaded.LLM_TIMEOUT_SECONDS == 300.0
    assert loaded.MAX_SCORES_PER_RUN == 100
    assert loaded.SCORE_THRESHOLD == 50
    assert loaded.CLAUDE_SCORE_MODEL == 'haiku'
    assert loaded.CLAUDE_MODEL == 'opus'
    assert loaded.SUBMIT_MODE == models.SubmitMode.DRY_RUN


def test_submit_mode_is_parsed_into_the_enum(reload_settings):
    """Checks that the mode is a known value from the start."""
    # when
    loaded = reload_settings(SUBMIT_MODE='auto')

    # then
    assert loaded.SUBMIT_MODE is models.SubmitMode.AUTO


def test_unknown_submit_mode_stops_the_start(reload_settings):
    """Checks that a typo in the mode fails at once instead of sending forms in an unexpected mode."""
    # when / then
    with pytest.raises(ValueError):
        reload_settings(SUBMIT_MODE='atuo')
