import json
import os
import shlex
import subprocess
import typing

from . import settings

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


class ClaudeCli:
    """Ask the Claude Code CLI in print mode; it has no tools and never waits for a permission."""

    def __init__(self, model: str):
        self._model = model

    def ask_json(self, prompt: str, schema: dict) -> dict:
        command = [
            *shlex.split(settings.CLAUDE_COMMAND),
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
