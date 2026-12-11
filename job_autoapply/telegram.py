import collections.abc
import json
import logging
import time

import httpx

from . import applications, models, report, run_command, run_files, settings, stats

log = logging.getLogger(__name__)

API_URL = 'https://api.telegram.org/bot{token}/{method}'
MAX_ATTEMPTS = 3
RETRY_PAUSE_SECONDS = 2.0
SERVER_ERROR_STATUS = 500
ZIP_NAME = 'run_files.zip'


def _call(
    client: httpx.Client,
    method: str,
    payload: dict,
    sleep: collections.abc.Callable[[float], None],
    files: dict | None = None,
) -> httpx.Response | None:
    """Call the Bot API, retrying a network error or a 5xx answer; return the answer, or None if it failed.

    The token is in the URL, so log only the status or the error class. With files the call is multipart.
    """
    url = API_URL.format(token=settings.TELEGRAM_BOT_TOKEN, method=method)
    body = {'chat_id': settings.TELEGRAM_CHAT_ID, **payload}
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            if files is None:
                response = client.post(url, json=body)
            else:
                form = {key: value if isinstance(value, str) else json.dumps(value) for key, value in body.items()}
                response = client.post(url, data=form, files=files)
        except (httpx.HTTPError, httpx.InvalidURL) as error:
            log.warning("telegram call failed method=%s attempt=%s error=%s", method, attempt, type(error).__name__)
        else:
            if response.is_success:
                return response
            log.warning("telegram call failed method=%s attempt=%s status=%s", method, attempt, response.status_code)
            if response.status_code < SERVER_ERROR_STATUS:
                return None
        if attempt < MAX_ATTEMPTS:
            sleep(RETRY_PAUSE_SECONDS)
    return None


def send_run_report(
    client: httpx.Client,
    summary: run_command.RunSummary,
    run_stats: stats.Stats,
    sleep: collections.abc.Callable[[float], None] = time.sleep,
) -> None:
    """Send the report as one message; it never raises, because a Telegram failure must not fail the run."""
    if not settings.TELEGRAM_BOT_TOKEN or not settings.TELEGRAM_CHAT_ID:
        log.info("telegram is not configured, report is not sent")
        return
    response = _call(
        client=client,
        method='sendMessage',
        payload={
            'text': report.build_message(summary=summary, run_stats=run_stats),
            'parse_mode': 'HTML',
            'link_preview_options': {'is_disabled': True},
        },
        sleep=sleep,
    )
    if response is not None:
        _send_files(client=client, summary=summary, report_response=response, sleep=sleep)


def _message_id_of(response: httpx.Response) -> int | None:
    try:
        return response.json()['result']['message_id']
    except (ValueError, KeyError, TypeError):
        return None


def _send_files(
    client: httpx.Client,
    summary: run_command.RunSummary,
    report_response: httpx.Response,
    sleep: collections.abc.Callable[[float], None],
) -> None:
    """Send the files of the run as one zip, as a reply to the report. The report is out already, so nothing raises."""
    try:
        archive = run_files.build_zip(summary=summary)
        if archive is None:
            return
        payload = {}
        message_id = _message_id_of(response=report_response)
        if message_id is not None:
            payload['reply_parameters'] = {'message_id': message_id}
        response = _call(
            client=client,
            method='sendDocument',
            payload=payload,
            sleep=sleep,
            files={'document': (ZIP_NAME, archive, 'application/zip')},
        )
        if response is not None:
            # The person has the files in the zip now
            for application in summary.applications:
                if application.status == models.ApplicationStatus.SENT:
                    applications.delete_files(job_key=application.job_key)
    except Exception as error:  # noqa: BLE001 - the report is sent, a failed zip must not fail the run
        log.warning("files are not sent error=%s", type(error).__name__)


def send_message(
    client: httpx.Client, text: str, sleep: collections.abc.Callable[[float], None] = time.sleep
) -> bool:
    """Send a short plain-text message and tell if it went out; it never raises, because a Telegram failure must not hide a result."""
    if not settings.TELEGRAM_BOT_TOKEN or not settings.TELEGRAM_CHAT_ID:
        log.info("telegram is not configured, message is not sent")
        return False
    return _call(client=client, method='sendMessage', payload={'text': text}, sleep=sleep) is not None
