import json
import os
import shlex
import subprocess
import typing

import httpx

from . import models, settings

# Without these the CLI uses the subscription; with any of them it bills an API or another provider.
BILLING_ENV_VARIABLES = frozenset(
    {
        'ANTHROPIC_API_KEY',
        'ANTHROPIC_AUTH_TOKEN',
        'ANTHROPIC_BASE_URL',
        'CLAUDE_CODE_USE_BEDROCK',
        'CLAUDE_CODE_USE_VERTEX',
    }
)


class LlmError(Exception):
    pass


class Llm(typing.Protocol):
    def ask_json(self, prompt: str, schema: dict) -> dict: ...


def make_client(model: str) -> Llm:
    """Return the client of the provider in the settings, for one model."""
    if settings.LLM_PROVIDER == models.LlmProvider.OPENAI_COMPATIBLE:
        return OpenAiCompatibleApi(
            model=model,
            base_url=settings.LLM_BASE_URL,
            api_key=settings.LLM_API_KEY,
            client=httpx.Client(timeout=settings.LLM_TIMEOUT_SECONDS),
        )
    return ClaudeCli(model=model)


class ClaudeCli:
    """Ask the Claude Code CLI in print mode; it has no tools and never waits for a permission."""

    def __init__(self, model: str):
        self._model = model

    def ask_json(self, prompt: str, schema: dict) -> dict:
        command = [
            *shlex.split(settings.LLM_COMMAND),
            '-p',
            '--model',
            self._model,
            '--output-format',
            'json',
            '--json-schema',
            json.dumps(schema),
            '--tools',
            '',
            '--permission-mode',
            'dontAsk',
            '--no-session-persistence',
            '--disable-slash-commands',
        ]
        environment = {key: value for key, value in os.environ.items() if key not in BILLING_ENV_VARIABLES}
        try:
            completed = subprocess.run(
                command,
                input=prompt,
                capture_output=True,
                text=True,
                env=environment,
                timeout=settings.LLM_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired as error:
            raise LlmError(f"claude timed out after {settings.LLM_TIMEOUT_SECONDS} seconds") from error
        except OSError as error:
            raise LlmError(f"cannot run claude: {error}") from error
        return self._parse_output(completed=completed)

    @staticmethod
    def _parse_output(completed: subprocess.CompletedProcess) -> dict:
        try:
            output = json.loads(completed.stdout)
        except json.JSONDecodeError:
            output = {}
        if not isinstance(output, dict):
            output = {}
        result_text = output.get('result')
        details = f": {result_text}" if result_text else ''
        if completed.returncode != 0:
            raise LlmError(f"claude exited with code {completed.returncode}{details}")
        if output.get('is_error'):
            raise LlmError(f"claude returned an error{details}")
        if 'structured_output' not in output:
            raise LlmError(f"claude gave no structured output{details}")
        return output['structured_output']


class OpenAiCompatibleApi:
    """Ask a chat completions API in the OpenAI format for an answer that follows a JSON schema."""

    def __init__(self, model: str, base_url: str, api_key: str, client: httpx.Client):
        self._model = model
        self._url = base_url.rstrip('/') + '/chat/completions'
        self._headers = {'Authorization': f'Bearer {api_key}'} if api_key else {}
        self._client = client

    def ask_json(self, prompt: str, schema: dict) -> dict:
        request = {
            'model': self._model,
            'messages': [{'role': 'user', 'content': prompt}],
            'response_format': {'type': 'json_schema', 'json_schema': {'name': 'answer', 'schema': schema}},
        }
        try:
            response = self._client.post(self._url, json=request, headers=self._headers)
        except httpx.HTTPError as error:
            raise LlmError(f"the LLM API cannot be reached: {type(error).__name__}") from error
        if response.status_code == httpx.codes.TOO_MANY_REQUESTS:
            raise LlmError("the LLM API rate limit is reached")
        if response.status_code != httpx.codes.OK:
            raise LlmError(f"the LLM API answered {response.status_code}: {response.text[:200]}")
        return self._parse_answer(response=response, schema=schema)

    @staticmethod
    def _parse_answer(response: httpx.Response, schema: dict) -> dict:
        try:
            content = response.json()['choices'][0]['message']['content']
            answer = json.loads(content)
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise LlmError("the LLM API gave no JSON answer") from error
        if not isinstance(answer, dict):
            raise LlmError("the LLM API answer is not a JSON object")
        # Not every API checks the schema, and the callers read the required keys directly
        missing_keys = [key for key in schema.get('required', []) if key not in answer]
        if missing_keys:
            raise LlmError(f"the LLM API answer has no {', '.join(missing_keys)}")
        return answer
