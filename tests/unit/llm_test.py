import json
import pathlib
import shlex
import sys

import pytest

from job_autoapply import llm, settings

DATA_DIR = pathlib.Path(__file__).parent.parent / 'data'
SCHEMA = {'type': 'object'}


@pytest.fixture
def use_fake_claude(monkeypatch):
    def _use_fake_claude(script_name: str) -> None:
        command = shlex.join([sys.executable, str(DATA_DIR / script_name)])
        monkeypatch.setattr(settings, 'CLAUDE_COMMAND', command)

    return _use_fake_claude


def test_answer_is_the_structured_output_of_the_cli(use_fake_claude):
    """Checks that the caller gets the parsed JSON and the prompt reaches the CLI through stdin."""
    # given
    use_fake_claude('fake_claude_ok.py')

    # when
    answer = llm.ClaudeCli(model=settings.CLAUDE_MODEL).ask_json(prompt='hello', schema=SCHEMA)

    # then
    assert answer['prompt'] == 'hello'


def test_cli_runs_without_tools_or_permission_prompts_and_with_schema(use_fake_claude, monkeypatch):
    """Checks the flags that keep an unattended run from using tools or waiting for a person."""
    # given
    use_fake_claude('fake_claude_ok.py')
    monkeypatch.setattr(settings, 'CLAUDE_MODEL', 'opus')

    # when
    args = llm.ClaudeCli(model=settings.CLAUDE_MODEL).ask_json(prompt='hello', schema=SCHEMA)['args']

    # then
    assert args == [
        '-p',
        '--model',
        'opus',
        '--output-format',
        'json',
        '--json-schema',
        json.dumps(SCHEMA),
        '--tools',
        '',
        '--permission-mode',
        'dontAsk',
        '--no-session-persistence',
        '--disable-slash-commands',
    ]


@pytest.mark.parametrize('name', sorted(llm.BILLING_ENV_VARIABLES))
def test_billing_variables_are_not_passed_to_the_cli(use_fake_claude, monkeypatch, name):
    """Checks that the CLI cannot bill an API or another provider instead of the subscription."""
    # given
    use_fake_claude('fake_claude_env.py')
    monkeypatch.setenv(name, 'secret')

    # when
    answer = llm.ClaudeCli(model=settings.CLAUDE_MODEL).ask_json(prompt='hello', schema=SCHEMA)

    # then
    assert answer[name] is False


def test_error_result_raises_with_the_cli_message(use_fake_claude):
    """Checks that a limit or auth error is reported with the text from the CLI."""
    # given
    use_fake_claude('fake_claude_error.py')

    # when / then
    with pytest.raises(llm.LlmError, match='You have hit your limit'):
        llm.ClaudeCli(model=settings.CLAUDE_MODEL).ask_json(prompt='hello', schema=SCHEMA)


def test_answer_without_structured_output_raises(use_fake_claude):
    """Checks that a plain text answer is an error, as the caller needs data that fits the schema."""
    # given
    use_fake_claude('fake_claude_no_output.py')

    # when / then
    with pytest.raises(llm.LlmError, match='no structured output'):
        llm.ClaudeCli(model=settings.CLAUDE_MODEL).ask_json(prompt='hello', schema=SCHEMA)


def test_non_zero_exit_code_raises(use_fake_claude):
    """Checks that a crashed CLI is an error even when it printed nothing."""
    # given
    use_fake_claude('fake_claude_crash.py')

    # when / then
    with pytest.raises(llm.LlmError, match='code 3'):
        llm.ClaudeCli(model=settings.CLAUDE_MODEL).ask_json(prompt='hello', schema=SCHEMA)


def test_slow_cli_raises_on_timeout(use_fake_claude, monkeypatch):
    """Checks that a hanging CLI does not block the whole run."""
    # given
    use_fake_claude('fake_claude_slow.py')
    monkeypatch.setattr(settings, 'LLM_TIMEOUT_SECONDS', 0.5)

    # when / then
    with pytest.raises(llm.LlmError, match='timed out'):
        llm.ClaudeCli(model=settings.CLAUDE_MODEL).ask_json(prompt='hello', schema=SCHEMA)


def test_missing_command_raises(monkeypatch):
    """Checks that a wrong CLAUDE_COMMAND gives an LlmError, not a crash."""
    # given
    monkeypatch.setattr(settings, 'CLAUDE_COMMAND', 'no-such-claude-command')

    # when / then
    with pytest.raises(llm.LlmError, match='cannot run claude'):
        llm.ClaudeCli(model=settings.CLAUDE_MODEL).ask_json(prompt='hello', schema=SCHEMA)


def test_cli_uses_the_model_it_was_made_with(use_fake_claude):
    """Checks that the scoring client can run a cheaper model than the other steps."""
    # given
    use_fake_claude('fake_claude_ok.py')

    # when
    args = llm.ClaudeCli(model='haiku').ask_json(prompt='hello', schema=SCHEMA)['args']

    # then
    assert args[args.index('--model') + 1] == 'haiku'
