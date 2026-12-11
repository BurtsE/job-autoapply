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
        DATA_DIR='', LLM_COMMAND='  ', LLM_TIMEOUT_SECONDS='', MAX_SCORES_PER_RUN='', SUBMIT_MODE=''
    )

    # then
    assert loaded.DATA_DIR == pathlib.Path('data')
    assert loaded.LLM_PROVIDER is models.LlmProvider.CLAUDE_CLI
    assert loaded.LLM_COMMAND == 'claude'
    assert loaded.LLM_TIMEOUT_SECONDS == 300.0
    assert loaded.MAX_SCORES_PER_RUN == 100
    assert loaded.SCORE_THRESHOLD == 50
    assert loaded.LLM_SCORE_MODEL == 'haiku'
    assert loaded.LLM_MODEL == 'opus'
    assert loaded.LLM_MAIL_MODEL == 'sonnet'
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


def test_api_provider_uses_its_one_model_for_every_step_when_no_other_is_set(reload_settings):
    """Checks that an API user sets one model, because the claude CLI model names mean nothing to an API."""
    # when
    loaded = reload_settings(LLM_PROVIDER='openai_compatible', LLM_MODEL='gpt-5-mini', LLM_BASE_URL='http://localhost:11434/v1')

    # then
    assert (loaded.LLM_MODEL, loaded.LLM_SCORE_MODEL, loaded.LLM_MAIL_MODEL) == ('gpt-5-mini', 'gpt-5-mini', 'gpt-5-mini')


@pytest.mark.parametrize('missing', ['LLM_MODEL', 'LLM_BASE_URL'])
def test_api_provider_without_a_model_or_an_address_stops_the_start(reload_settings, missing):
    """Checks that a half-set API provider fails at once instead of failing every LLM call of the night."""
    # given
    environment = {'LLM_PROVIDER': 'openai_compatible', 'LLM_MODEL': 'gpt-5-mini', 'LLM_BASE_URL': 'http://localhost:11434/v1'}
    environment[missing] = ''

    # when / then
    with pytest.raises(ValueError, match='LLM_MODEL and LLM_BASE_URL'):
        reload_settings(**environment)


def test_unknown_llm_provider_stops_the_start(reload_settings):
    """Checks that a typo in the provider fails at once."""
    # when / then
    with pytest.raises(ValueError):
        reload_settings(LLM_PROVIDER='openai')
