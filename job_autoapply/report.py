import html

from . import models, phone_link, run_command, settings, stats

MESSAGE_LIMIT = 4096
MAX_MANUAL_LINES = 10
MAX_REASON_CHARACTERS = 30
MAX_TITLE_CHARACTERS = 50
MAX_URL_CHARACTERS = 300
SEPARATOR = ' · '
AUTOFILL_LINK_TEXT = '✍️ autofill'

LLM_LIMIT_REASON = 'LLM limit reached'
LLM_ERRORS_REASON = 'LLM errors'
DAILY_CAP_REASON = 'daily cap reached'
BELOW_THRESHOLD_REASON = 'no jobs above the score threshold'
NO_MATCHES_REASON = 'no new matches'

# Keyword in the long internal reason -> short phrase for the report; the first match wins
SHORT_REASONS = (
    ('captcha', 'captcha'),
    ('e-mail code', 'e-mail code'),
    ('no answer for', 'unknown question'),
    ('unknown question', 'unknown question'),
    ('fact check', 'fact check'),
    ('apply on the site', 'apply on site'),
    ('no confirmation', 'no confirmation'),
    ('submit started', 'no confirmation'),
    ('cannot click submit', 'submit failed'),
    ('needs corrections', 'form incomplete'),
    ('failed:', 'form failed'),
)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else f'{text[: limit - 1]}…'


def short_reason(reason: str | None) -> str:
    """Map a long manual-queue reason to a short phrase."""
    if reason is None:
        return ''
    for keyword, phrase in SHORT_REASONS:
        if keyword in reason.lower():
            return phrase
    return _clip(text=reason, limit=MAX_REASON_CHARACTERS)


def _job_line(company: str, title: str, url: str) -> str:
    link = f'<a href="{html.escape(_clip(text=url, limit=MAX_URL_CHARACTERS))}">{html.escape(company)}</a>'
    return f'• {link} — {html.escape(_clip(text=title, limit=MAX_TITLE_CHARACTERS))}'


def _hand_over_line(item: run_command.ManualJob) -> str:
    line = _job_line(company=item.company, title=item.title, url=item.apply_url)
    if item.signed_link is None:
        return line
    # The server sends the person on to the form, as only it knows the form link of each career site
    autofill_url = f'{item.signed_link}/{phone_link.AUTOFILL_START_NAME}'
    autofill_anchor = f'<a href="{html.escape(autofill_url)}">{AUTOFILL_LINK_TEXT}</a>'
    return f'{line}{SEPARATOR}{autofill_anchor}'


def _manual_line(item: run_command.ManualJob) -> str:
    line = _job_line(company=item.company, title=item.title, url=item.apply_url)
    reason = short_reason(reason=item.reason)
    return f'{line}{SEPARATOR}<i>{html.escape(reason)}</i>' if reason else line


def _nothing_sent_reason(summary: run_command.RunSummary) -> str:
    if summary.llm_limit_reached:
        return LLM_LIMIT_REASON
    if summary.llm_stopped:
        return LLM_ERRORS_REASON
    if summary.daily_cap_reached:
        return DAILY_CAP_REASON
    if summary.scored and not summary.prepared:
        return BELOW_THRESHOLD_REASON
    return NO_MATCHES_REASON


def _failed_form_count(summary: run_command.RunSummary) -> int:
    """Count the forms that were tried and not sent: a refusal, a captcha, an error or no confirmation."""
    failed_statuses = (models.ApplicationStatus.FAILED, models.ApplicationStatus.UNCONFIRMED)
    handed_over = {item.job_key for item in summary.hand_overs}
    return sum(item.status in failed_statuses and item.job_key not in handed_over for item in summary.applications)


def _extra_counts(summary: run_command.RunSummary) -> list[str]:
    """Count the jobs that wait for the person: those to apply by hand first, then those that need a look."""
    hand_over_count = len(summary.hand_overs)
    manual_count = len(summary.manual)
    return [
        *([f'{hand_over_count} to apply by hand'] if hand_over_count else []),
        *([f'{manual_count} need a look' if manual_count != 1 else '1 needs a look'] if manual_count else []),
    ]


def _headline(summary: run_command.RunSummary, sent_count: int, filled_count: int) -> str:
    if summary.failure is not None:
        return f'⚠️ <b>Run failed</b>{SEPARATOR}{html.escape(summary.failure)}'
    extra_counts = _extra_counts(summary=summary)
    if settings.SUBMIT_MODE == models.SubmitMode.DRY_RUN and filled_count:
        return SEPARATOR.join([f'🧪 <b>{filled_count} filled</b>', *extra_counts])
    if sent_count:
        return SEPARATOR.join([f'✅ <b>{sent_count} sent</b>', *extra_counts])
    failed_count = _failed_form_count(summary=summary)
    if failed_count:
        forms = f'{failed_count} forms' if failed_count != 1 else '1 form'
        return f'⚠️ <b>0 sent</b>{SEPARATOR}{forms} failed'
    if summary.hand_overs:
        return SEPARATOR.join([f'🖐 <b>{extra_counts[0]}</b>', *extra_counts[1:]])
    return f'💤 <b>Nothing sent</b>{SEPARATOR}{_nothing_sent_reason(summary=summary)}'


def _list_section(title: str, lines: list[str], limit: int) -> str:
    """Write a titled list cut to the limit, with a "+N more" line for the rest; empty when there are no lines."""
    if not lines:
        return ''
    hidden = len(lines) - limit
    return '\n'.join([f'<b>{title}</b>', *lines[:limit], *([f'+{hidden} more'] if hidden > 0 else [])])


def _footer(summary: run_command.RunSummary, run_stats: stats.Stats) -> str:
    numbers = SEPARATOR.join(
        [
            f'today {run_stats.sent_today}',
            f'week {run_stats.sent_last_week}',
            f'total {run_stats.total_sent}',
            f'new {summary.new_count}',
            f'companies +{summary.new_company_count}',
        ]
    )
    return f'<i>📊 {numbers}</i>'


def _coverage(run_stats: stats.Stats) -> str:
    if not run_stats.platforms:
        return ''
    lines = [
        f'{html.escape(name)}: {item.summary()}' for name, item in sorted(run_stats.platforms.items())
    ]
    return '\n'.join(['<b>Auto-mode outcomes by platform</b>', *lines])


def _render(summary: run_command.RunSummary, run_stats: stats.Stats, line_limit: int) -> str:
    sent = [item for item in summary.applications if item.status == models.ApplicationStatus.SENT]
    filled = [item for item in summary.applications if item.status == models.ApplicationStatus.FILLED]
    applied = sent or filled
    queue = phone_link.queue_link()
    sections = [
        _headline(summary=summary, sent_count=len(sent), filled_count=len(filled)),
        f'<a href="{html.escape(queue)}">Pending applications</a>' if queue else '',
        _list_section(
            title='Sent' if sent else 'Filled',
            lines=[_job_line(company=item.company, title=item.title, url=item.apply_url) for item in applied],
            limit=line_limit,
        ),
        _list_section(
            title='Apply by hand',
            lines=[_hand_over_line(item=item) for item in summary.hand_overs],
            limit=min(line_limit, settings.MAX_HAND_OVERS_PER_RUN),
        ),
        _list_section(
            title='Needs a look',
            lines=[_manual_line(item=item) for item in summary.manual],
            limit=min(line_limit, MAX_MANUAL_LINES),
        ),
        _coverage(run_stats),
        _footer(summary=summary, run_stats=run_stats),
    ]
    return '\n\n'.join(section for section in sections if section)


def build_message(summary: run_command.RunSummary, run_stats: stats.Stats) -> str:
    """Write the run report as one HTML message; the lists are cut until it fits the Telegram limit."""
    longest_list = max(len(summary.applications), len(summary.hand_overs), len(summary.manual))
    for line_limit in range(longest_list, -1, -1):
        message = _render(summary=summary, run_stats=run_stats, line_limit=line_limit)
        if len(message) <= MESSAGE_LIMIT:
            return message
    return message
