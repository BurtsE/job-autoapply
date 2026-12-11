import json
import pathlib
import shlex
import sys

import httpx
import pytest

from job_autoapply import llm, models, run_command, settings

DATA_DIR = pathlib.Path(__file__).parent.parent / 'data'
SCHEMA = {'type': 'object'}


@pytest.fixture
def use_fake_claude(monkeypatch):
    def _use_fake_claude(script_name: str) -> None:
        command = shlex.join([sys.executable, str(DATA_DIR / script_name)])
        monkeypatch.setattr(settings, 'LLM_COMMAND', command)

    return _use_fake_claude


def test_answer_is_the_structured_output_of_the_cli(use_fake_claude):
    """Checks that the caller gets the parsed JSON and the prompt reaches the CLI through stdin."""
    # given
    use_fake_claude('fake_claude_ok.py')

    # when
    answer = llm.ClaudeCli(model=settings.LLM_MODEL).ask_json(prompt='hello', schema=SCHEMA)

    # then
    assert answer['prompt'] == 'hello'


def test_cli_runs_without_tools_or_permission_prompts_and_with_schema(use_fake_claude, monkeypatch):
    """Checks the flags that keep an unattended run from using tools or waiting for a person."""
    # given
    use_fake_claude('fake_claude_ok.py')
    monkeypatch.setattr(settings, 'LLM_MODEL', 'opus')

    # when
    args = llm.ClaudeCli(model=settings.LLM_MODEL).ask_json(prompt='hello', schema=SCHEMA)['args']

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
    answer = llm.ClaudeCli(model=settings.LLM_MODEL).ask_json(prompt='hello', schema=SCHEMA)

    # then
    assert answer[name] is False


def test_error_result_raises_with_the_cli_message(use_fake_claude):
    """Checks that a limit or auth error is reported with the text from the CLI."""
    # given
    use_fake_claude('fake_claude_error.py')

    # when / then
    with pytest.raises(llm.LlmError, match='You have hit your limit'):
        llm.ClaudeCli(model=settings.LLM_MODEL).ask_json(prompt='hello', schema=SCHEMA)


def test_answer_without_structured_output_raises(use_fake_claude):
    """Checks that a plain text answer is an error, as the caller needs data that fits the schema."""
    # given
    use_fake_claude('fake_claude_no_output.py')

    # when / then
    with pytest.raises(llm.LlmError, match='no structured output'):
        llm.ClaudeCli(model=settings.LLM_MODEL).ask_json(prompt='hello', schema=SCHEMA)


def test_non_zero_exit_code_raises(use_fake_claude):
    """Checks that a crashed CLI is an error even when it printed nothing."""
    # given
    use_fake_claude('fake_claude_crash.py')

    # when / then
    with pytest.raises(llm.LlmError, match='code 3'):
        llm.ClaudeCli(model=settings.LLM_MODEL).ask_json(prompt='hello', schema=SCHEMA)


def test_slow_cli_raises_on_timeout(use_fake_claude, monkeypatch):
    """Checks that a hanging CLI does not block the whole run."""
    # given
    use_fake_claude('fake_claude_slow.py')
    monkeypatch.setattr(settings, 'LLM_TIMEOUT_SECONDS', 0.5)

    # when / then
    with pytest.raises(llm.LlmError, match='timed out'):
        llm.ClaudeCli(model=settings.LLM_MODEL).ask_json(prompt='hello', schema=SCHEMA)


def test_missing_command_raises(monkeypatch):
    """Checks that a wrong LLM_COMMAND gives an LlmError, not a crash."""
    # given
    monkeypatch.setattr(settings, 'LLM_COMMAND', 'no-such-claude-command')

    # when / then
    with pytest.raises(llm.LlmError, match='cannot run claude'):
        llm.ClaudeCli(model=settings.LLM_MODEL).ask_json(prompt='hello', schema=SCHEMA)


def test_cli_uses_the_model_it_was_made_with(use_fake_claude):
    """Checks that the scoring client can run a cheaper model than the other steps."""
    # given
    use_fake_claude('fake_claude_ok.py')

    # when
    args = llm.ClaudeCli(model='haiku').ask_json(prompt='hello', schema=SCHEMA)['args']

    # then
    assert args[args.index('--model') + 1] == 'haiku'


API_SCHEMA = {'type': 'object', 'properties': {'score': {'type': 'integer'}}, 'required': ['score']}


@pytest.fixture
def make_api():
    def _make_api(answer: httpx.Response | Exception, api_key: str = 'key-1'):
        requests: list[httpx.Request] = []

        def handle(request: httpx.Request) -> httpx.Response:
            requests.append(request)
            if isinstance(answer, Exception):
                raise answer
            return answer

        api = llm.OpenAiCompatibleApi(
            model='some-model',
            base_url='http://llm.example/v1/',
            api_key=api_key,
            client=httpx.Client(transport=httpx.MockTransport(handle)),
        )
        return api, requests

    return _make_api


def _chat_answer(content: str) -> httpx.Response:
    return httpx.Response(200, json={'choices': [{'message': {'role': 'assistant', 'content': content}}]})


def test_api_answer_is_the_parsed_json_of_the_message(make_api):
    """Checks the request shape: the model, the prompt, the schema as the response format and the key."""
    # given
    api, requests = make_api(answer=_chat_answer('{"score": 72}'))

    # when
    answer = api.ask_json(prompt='hello', schema=API_SCHEMA)

    # then
    assert answer == {'score': 72}
    [request] = requests
    body = json.loads(request.content)
    assert str(request.url) == 'http://llm.example/v1/chat/completions'
    assert request.headers['authorization'] == 'Bearer key-1'
    assert body['model'] == 'some-model'
    assert body['messages'] == [{'role': 'user', 'content': 'hello'}]
    assert body['response_format']['json_schema']['schema'] == API_SCHEMA


def test_api_without_a_key_sends_no_authorization_header(make_api):
    """Checks that a local model server without keys gets no empty bearer token."""
    # given
    api, requests = make_api(answer=_chat_answer('{"score": 1}'), api_key='')

    # when
    api.ask_json(prompt='hello', schema=API_SCHEMA)

    # then
    assert 'authorization' not in requests[0].headers


def test_api_rate_limit_counts_as_an_llm_limit(make_api):
    """Checks that a 429 stops the LLM work of the run like the CLI limit does."""
    # given
    api, _ = make_api(answer=httpx.Response(429, text='slow down'))

    # when
    with pytest.raises(llm.LlmError) as raised:
        api.ask_json(prompt='hello', schema=API_SCHEMA)

    # then
    assert run_command.is_llm_limit_error(error=raised.value) is True


@pytest.mark.parametrize(
    ('answer', 'message'),
    [
        (httpx.Response(500, text='server error'), 'answered 500'),
        (_chat_answer('not json'), 'no JSON answer'),
        (httpx.Response(200, json={'error': 'odd'}), 'no JSON answer'),
        (_chat_answer('[1, 2]'), 'not a JSON object'),
        (_chat_answer('{"reason": "fits"}'), 'has no score'),
        (httpx.ConnectError('refused'), 'cannot be reached'),
    ],
)
def test_api_failure_is_an_llm_error(make_api, answer, message):
    """Checks that a bad answer fails like a failed CLI call, so the caller keeps the job for the next run."""
    # given
    api, _ = make_api(answer=answer)

    # when / then
    with pytest.raises(llm.LlmError, match=message):
        api.ask_json(prompt='hello', schema=API_SCHEMA)


def test_make_client_picks_the_api_when_the_settings_name_it(monkeypatch):
    """Checks that the provider setting decides which client every step gets."""
    # given
    monkeypatch.setattr(settings, 'LLM_PROVIDER', models.LlmProvider.OPENAI_COMPATIBLE)
    monkeypatch.setattr(settings, 'LLM_BASE_URL', 'http://llm.example/v1')

    # when
    client = llm.make_client(model='some-model')

    # then
    assert isinstance(client, llm.OpenAiCompatibleApi)


def test_make_client_gives_the_claude_cli_by_default():
    """Checks that the default setup keeps the claude CLI."""
    # when
    client = llm.make_client(model='opus')

    # then
    assert isinstance(client, llm.ClaudeCli)
