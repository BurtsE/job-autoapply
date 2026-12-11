import http.server
import threading

import httpx
import pytest

from job_autoapply import models, phone_link, phone_server, settings

PREFIX = '/apply'
JOB = models.Job(
    source=models.SourceKind.ASHBY,
    company='Globex',
    external_id='1',
    title='Engineer',
    location='Berlin',
    description='text',
    apply_url='https://jobs.ashbyhq.com/globex/1',
)
FORM_LINK = 'https://jobs.ashbyhq.com/globex/1/application'
FILL_PAYLOAD = {'fields': []}


class FakeAutofill:
    """Know one job: give its data, and remember the jobs that were recorded as sent."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def fill_payload(self, job_key: str) -> dict | None:
        return FILL_PAYLOAD if job_key == JOB.key else None

    def form_link(self, job_key: str) -> str | None:
        return FORM_LINK if job_key == JOB.key else None

    def record_sent(self, job_key: str) -> bool:
        if job_key != JOB.key:
            return False
        self.sent.append(job_key)
        return True


@pytest.fixture
def autofill_service() -> FakeAutofill:
    return FakeAutofill()


@pytest.fixture
def start_server(autofill_service):
    servers = []

    def _start_server(prefix: str) -> str:
        handler = phone_server.make_handler(autofill_service=autofill_service, prefix=prefix)
        httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        servers.append(httpd)
        return f'http://127.0.0.1:{httpd.server_port}'

    yield _start_server
    for httpd in servers:
        httpd.shutdown()
        httpd.server_close()


def _link_path(base_url: str) -> str:
    return phone_link.link_for(job_key=JOB.key).removeprefix(base_url)


@pytest.fixture
def server(start_server, monkeypatch):
    monkeypatch.setattr(settings, 'PHONE_ASSIST_BASE_URL', f'https://example.org{PREFIX}')
    monkeypatch.setattr(settings, 'PHONE_ASSIST_SECRET', 'top-secret')
    return start_server(prefix=PREFIX)


def test_old_start_link_is_a_not_found_page_for_get_and_post(server):
    """Checks that the removed phone session page is gone, because the link of a job now serves only the extension."""
    # given
    path = _link_path('https://example.org')

    # then
    assert httpx.get(f'{server}{path}').status_code == 404
    assert httpx.post(f'{server}{path}').status_code == 404


@pytest.mark.parametrize('route', ['view', 'status', 'vnc/vnc_lite.html'])
def test_removed_session_routes_are_not_found(server, route):
    """Checks that the routes of the removed phone session give the not found page."""
    # then
    assert httpx.get(f'{server}{_link_path("https://example.org")}/{route}').status_code == 404


@pytest.mark.parametrize('route', ['fill.json', 'go'])
@pytest.mark.parametrize('change', ['bad signature', 'outside the prefix'])
def test_bad_link_is_not_found_on_the_autofill_routes(server, route, change):
    """Checks that a link that we did not sign, or that is outside the prefix, opens nothing."""
    # given
    path = _link_path('https://example.org')
    path = path[:-4] + '0000' if change == 'bad signature' else path.removeprefix(PREFIX)

    # then
    assert httpx.get(f'{server}{path}/{route}', follow_redirects=False).status_code == 404


def test_autofill_routes_work_for_a_signed_link(server, autofill_service):
    """Checks the three routes that the extension uses."""
    # given
    path = _link_path('https://example.org')

    # when
    fill = httpx.get(f'{server}{path}/fill.json')
    go = httpx.get(f'{server}{path}/go', follow_redirects=False)
    sent = httpx.post(f'{server}{path}/sent')

    # then
    assert fill.json() == FILL_PAYLOAD
    assert (go.status_code, go.headers['location']) == (303, FORM_LINK)
    assert sent.status_code == 200
    assert autofill_service.sent == [JOB.key]


def test_every_route_works_when_the_public_address_has_no_path(start_server, autofill_service, monkeypatch):
    """Checks the empty prefix: the kept routes have no extra slash."""
    # given
    monkeypatch.setattr(settings, 'PHONE_ASSIST_BASE_URL', 'https://apply.example.org')
    monkeypatch.setattr(settings, 'PHONE_ASSIST_SECRET', 'top-secret')
    assert phone_server.url_prefix() == ''
    path = _link_path('https://apply.example.org')
    base = start_server(prefix='')

    # when
    go = httpx.get(f'{base}{path}/go', follow_redirects=False)
    fill = httpx.get(f'{base}{path}/fill.json')
    sent = httpx.post(f'{base}{path}/sent')

    # then
    assert (go.status_code, go.headers['location']) == (303, FORM_LINK)
    assert fill.json() == FILL_PAYLOAD
    assert sent.status_code == 200
    assert autofill_service.sent == [JOB.key]
