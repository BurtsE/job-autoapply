import json
import pathlib

import httpx
import pytest

from job_autoapply import llm, models, settings

DATA_DIR = pathlib.Path(__file__).parent.parent / 'data'


@pytest.fixture(autouse=True)
def no_jobspy_sites(monkeypatch):
    """Keep tests away from the real scraping library."""
    monkeypatch.setattr(settings, 'JOBSPY_SITES', [])


def _greenhouse_response(request: httpx.Request) -> httpx.Response:
    """Serve the list without content and each job with content, as the real API does."""
    raw_jobs = json.loads((DATA_DIR / 'greenhouse_jobs.json').read_text())['jobs']
    if request.url.path.endswith('/jobs'):
        return httpx.Response(200, json={'jobs': [{**raw_job, 'content': None} for raw_job in raw_jobs]})
    job_id = int(request.url.path.rsplit('/', maxsplit=1)[-1])
    return httpx.Response(200, json=next(raw_job for raw_job in raw_jobs if raw_job['id'] == job_id))


@pytest.fixture
def make_client():
    """Build a client served by saved JSON; slugs in `failing_slugs` answer 500."""

    def _make_client(failing_slugs: tuple[str, ...] = ()) -> httpx.Client:
        def handler(request: httpx.Request) -> httpx.Response:
            if any(f'/{slug}' in request.url.path for slug in failing_slugs):
                return httpx.Response(500, text='server error')
            if request.url.host == 'boards-api.greenhouse.io':
                return _greenhouse_response(request=request)
            if request.url.host == 'api.ashbyhq.com':
                return httpx.Response(200, json=json.loads((DATA_DIR / 'ashby_jobs.json').read_text()))
            if request.url.host == 'api.lever.co':
                return httpx.Response(200, json=json.loads((DATA_DIR / 'lever_jobs.json').read_text()))
            return httpx.Response(404)

        return httpx.Client(transport=httpx.MockTransport(handler))

    return _make_client


SCHEMA_KEYS = ('score', 'cv_markdown', 'unsupported_claims', 'companies')


class FakeLlm:
    """Answer with canned results; the schema picks the list: scoring, tailoring, claim check or company size.

    A canned LlmError is raised instead of returned.
    """

    def __init__(
        self,
        answers: list[dict | llm.LlmError],
        tailoring: list[dict | llm.LlmError],
        claims: list[dict | llm.LlmError],
        company_sizes: list[dict | llm.LlmError] = (),
    ):
        self._answers = {
            'score': list(answers),
            'cv_markdown': list(tailoring),
            'unsupported_claims': list(claims),
            'companies': list(company_sizes),
        }
        self.prompts: list[str] = []

    def ask_json(self, prompt: str, schema: dict) -> dict:
        self.prompts.append(prompt)
        key = next(key for key in SCHEMA_KEYS if key in schema['properties'])
        answer = self._answers[key].pop(0)
        if isinstance(answer, llm.LlmError):
            raise answer
        return answer


@pytest.fixture
def make_fake_llm():
    def _make_fake_llm(
        answers: list[dict | llm.LlmError],
        tailoring: list[dict | llm.LlmError] = (),
        claims: list[dict | llm.LlmError] = (),
        company_sizes: list[dict | llm.LlmError] = (),
    ) -> FakeLlm:
        return FakeLlm(answers=answers, tailoring=tailoring, claims=claims, company_sizes=company_sizes)

    return _make_fake_llm


class FakeRenderer:
    def render(self, cv_markdown: str, output_path: pathlib.Path) -> None:
        output_path.write_bytes(b'%PDF fake')


@pytest.fixture
def fake_renderer() -> FakeRenderer:
    return FakeRenderer()


class FakeFormLlm:
    """Answer every form question with one canned plan and every claim check with canned claims; remember the prompts."""

    def __init__(self, answer: dict | llm.LlmError, unsupported_claims: list[str]):
        self._answer = answer
        self._unsupported_claims = unsupported_claims
        self.prompts: list[str] = []
        self.claim_prompts: list[str] = []

    def ask_json(self, prompt: str, schema: dict) -> dict:
        if 'unsupported_claims' in schema['properties']:
            self.claim_prompts.append(prompt)
            return {'unsupported_claims': self._unsupported_claims}
        self.prompts.append(prompt)
        if isinstance(self._answer, llm.LlmError):
            raise self._answer
        return self._answer


@pytest.fixture
def make_fake_form_llm():
    def _make_fake_form_llm(
        actions: list[dict] = (),
        unanswerable_required: list[str] = (),
        error: llm.LlmError | None = None,
        unsupported_claims: list[str] = (),
    ) -> FakeFormLlm:
        if error is not None:
            return FakeFormLlm(answer=error, unsupported_claims=[])
        return FakeFormLlm(
            answer={'actions': list(actions), 'unanswerable_required': list(unanswerable_required)},
            unsupported_claims=list(unsupported_claims),
        )

    return _make_fake_form_llm


@pytest.fixture(autouse=True)
def submit_is_off(monkeypatch):
    """Keep tests away from forms unless a test turns submitting on."""
    monkeypatch.setattr(settings, 'SUBMIT_MODE', models.SubmitMode.OFF)


class FailingFormOpener:
    """Fail when used: with submitting off, no test may open a form."""

    def open_form(self, url: str):
        raise AssertionError(f'form opened: {url}')


@pytest.fixture
def failing_form_opener() -> FailingFormOpener:
    return FailingFormOpener()

