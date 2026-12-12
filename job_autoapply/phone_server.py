import datetime
import html
import http.server
import json
import logging
import typing
import urllib.parse

import httpx

from . import applications, ats_forms, autofill, models, phone_link, settings, store, submit_command, telegram

log = logging.getLogger(__name__)

LOCAL_HOST = '127.0.0.1'
TELEGRAM_TIMEOUT_SECONDS = 30
SENT_SEGMENT = 'sent'
# token, signature and the route name
ROUTE_SEGMENT_COUNT = 3

PAGE_TEMPLATE = """<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Apply</title>
<style>
body{{font:16px/1.5 system-ui;color:#172639;max-width:48rem;margin:4rem auto;padding:0 1rem}}
li{{padding:1rem 0;border-bottom:1px solid #ddd}} a{{color:#164ea3}}
button{{background:#164ea3;color:white;border:0;border-radius:.5rem;padding:.8rem 1.3rem;font:inherit;cursor:pointer}}
small{{display:block;color:#54657d}}
</style>
</head><body>{body}</body></html>
"""


class AutofillService(typing.Protocol):
    def fill_payload(self, job_key: str) -> dict | None: ...

    def form_link(self, job_key: str) -> str | None: ...

    def record_sent(self, job_key: str) -> bool: ...


def make_handler(autofill_service: AutofillService, prefix: str) -> type[http.server.BaseHTTPRequestHandler]:
    """Build the request handler of the server; `prefix` is the path in front of every route."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = urllib.parse.urlsplit(self.path).path
            segments = self._segments(path=path)
            if segments is None:
                self._send_not_found()
            elif segments[0] == 'queue' and phone_link.valid_queue_link(segments[1], segments[2]):
                self._send_page(status=200, body=dashboard())
            elif segments[2] == phone_link.FILL_DATA_NAME:
                self._send_fill_data(segments=segments)
            elif segments[2] == phone_link.AUTOFILL_START_NAME:
                self._redirect_to_form(segments=segments)
            else:
                self._send_not_found()

        def do_POST(self) -> None:
            segments = self._segments(path=urllib.parse.urlsplit(self.path).path)
            if segments is not None and segments[2] == SENT_SEGMENT:
                self._record_sent(segments=segments)
                return
            self._send_not_found()

        def _segments(self, path: str) -> list[str] | None:
            """Split a route address under the prefix into its parts; None for any other address."""
            if not path.startswith(f'{prefix}/'):
                return None
            segments = [urllib.parse.unquote(part) for part in path.removeprefix(prefix).split('/') if part]
            return segments if len(segments) == ROUTE_SEGMENT_COUNT else None

        def _send_fill_data(self, segments: list[str]) -> None:
            job_key = phone_link.job_key_from(token=segments[0], signature=segments[1])
            payload = autofill_service.fill_payload(job_key=job_key) if job_key is not None else None
            if payload is None:
                self._send_not_found()
                return
            self._send_bytes(status=200, content_type='application/json', body=json.dumps(payload).encode('utf-8'))

        def _redirect_to_form(self, segments: list[str]) -> None:
            job_key = phone_link.job_key_from(token=segments[0], signature=segments[1])
            location = autofill_service.form_link(job_key=job_key) if job_key is not None else None
            if location is None:
                self._send_page(status=404, body="<p>This job is not waiting any more: it was sent or it is too old.</p>")
                return
            self._send_redirect(location=location)

        def _record_sent(self, segments: list[str]) -> None:
            job_key = phone_link.job_key_from(token=segments[0], signature=segments[1])
            if job_key is None or not autofill_service.record_sent(job_key=job_key):
                self._send_not_found()
                return
            self._send_bytes(status=200, content_type='application/json', body=json.dumps({'ok': True}).encode('utf-8'))

        def _send_not_found(self) -> None:
            self._send_page(status=404, body='<p>Not found.</p>')

        def _send_page(self, status: int, body: str) -> None:
            text = PAGE_TEMPLATE.format(body=body)
            self._send_bytes(status=status, content_type='text/html; charset=utf-8', body=text.encode('utf-8'))

        def _send_redirect(self, location: str) -> None:
            self.send_response(http.HTTPStatus.SEE_OTHER)
            self.send_header('Location', location)
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', '0')
            self.end_headers()

        def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args) -> None:
            """Log nothing: the address holds the signature."""

    return Handler


def available_jobs(job_store: store.JobStore) -> list[models.Job]:
    """Recheck limits when opening a link, including links from older reports."""
    recorded = job_store.applications()
    now = datetime.datetime.now(datetime.timezone.utc)
    if submit_command.daily_cap_reached(recorded, now):
        return []
    cooled = submit_command.companies_in_cooldown(
        [item for item in recorded if not submit_command.is_hand_over(item)], now, submit_command.LIMIT_STATUSES
    )
    return [
        job for job in submit_command.assist_jobs(job_store)
        if submit_command.normalize_company(job.company) not in cooled
        and not submit_command.vacancy_already_applied(job, recorded)
    ]


def dashboard() -> str:
    job_store = open_store()
    try:
        jobs = available_jobs(job_store)
    finally:
        job_store.close()
    rows = []
    for job in jobs:
        directory = applications.files_dir(job.key)
        if (not ats_forms.autofill_url(job) or not (directory / applications.CV_PDF_NAME).is_file()
                or applications.load_form_plan(directory) is None or applications.load_form_fields(directory) is None):
            continue
        link = f'{phone_link.link_for(job.key)}/{phone_link.AUTOFILL_START_NAME}'
        rows.append(
            f'<li><a data-job href="{html.escape(link)}">{html.escape(job.company)} — {html.escape(job.title)}</a>'
            f'<small>{html.escape(job.source)} · {html.escape(job.location)}</small></li>'
        )
    heading = f'<h1>Pending applications ({len(rows)})</h1>'
    if not rows:
        return heading + '<p>No applications are ready within your current limits.</p>'
    return (
        heading + '<p>Review the highlighted fields, complete verification and submit each application. '
        'The queue opens the next form after confirmation. Close the tab to stop.</p>'
        '<button id="start-queue" hidden>Start queue</button><p id="queue-help">Open a job or load the Chrome extension to start the queue.</p>'
        '<ol>' + ''.join(rows) + '</ol>'
    )


def find_assist_job(job_key: str) -> models.Job | None:
    """Look the job up in the list for assisted apply; the store is opened per call, as it is bound to its thread."""
    job_store = store.JobStore(path=settings.DB_PATH)
    try:
        return next((job for job in available_jobs(job_store) if job.key == job_key), None)
    finally:
        job_store.close()


def send_telegram_message(text: str) -> None:
    """Send a short message to the owner; it never raises."""
    with httpx.Client(timeout=TELEGRAM_TIMEOUT_SECONDS) as client:
        telegram.send_message(client=client, text=text)


def open_store() -> store.JobStore:
    return store.JobStore(path=settings.DB_PATH)


def url_prefix() -> str:
    """Return the path of the public address; the tunnel passes it on unchanged."""
    return urllib.parse.urlsplit(settings.PHONE_ASSIST_BASE_URL).path.rstrip('/')


def serve() -> None:
    """Run the phone server until it is stopped."""
    if not phone_link.is_enabled():
        raise SystemExit("PHONE_ASSIST_BASE_URL and PHONE_ASSIST_SECRET must be set")
    autofill_service = autofill.Autofill(open_store=open_store, find_job=find_assist_job, notify=send_telegram_message)
    handler = make_handler(autofill_service=autofill_service, prefix=url_prefix())
    with http.server.ThreadingHTTPServer((LOCAL_HOST, settings.PHONE_ASSIST_PORT), handler) as server:
        log.info("phone server started port=%s", settings.PHONE_ASSIST_PORT)
        server.serve_forever()
