import collections.abc
import datetime
import email.utils
import enum
import logging
import re
import typing
import urllib.parse

import attr

from . import email_code, llm, settings, store

log = logging.getLogger(__name__)

# Long enough that mail from a few days without the model or the server is still sorted later
LOOKBACK = datetime.timedelta(days=14)
MAX_MESSAGES_PER_CHECK = 60
BATCH_SIZE = 15
TEXT_CHARACTERS = 2000
GMAIL_SEARCH_URL = 'https://mail.google.com/mail/u/0/#search/rfc822msgid%3A{message_id}'

PROMPT = """You sort the inbox of a software engineer who is looking for a job. For each message below choose one kind:
- hr: a message about a job or a job application from a person on the hiring side (HR, a recruiter, a hiring manager,
  a headhunter), or a hiring step they started: an invitation to an interview or a call, a scheduling link, a test
  task, questions to the candidate, an offer. This holds also when the message comes through an applicant tracking
  system or a job site.
- rejection: the company says it will not go on with the candidate.
- noise: everything else, for example "we received your application", job alerts, newsletters, ads, verification
  codes, social network notifications. Mail that is not about a job is always noise, even when a real person wrote it
  (friends, family, colleagues, banks, shops, services).
If a message is about a job and you are not sure whether a person on the hiring side wrote it, choose hr: a missed
message from a recruiter costs more than an extra one. A message that is not about a job is never hr.
For each message also give the company name (empty if unknown) and a summary: one short sentence in {language} that says
who wrote and what they want from the candidate.
Return one entry for every message, with its number.

Messages:
{messages}
"""


class MailKind(enum.StrEnum):
    HR = 'hr'
    REJECTION = 'rejection'
    NOISE = 'noise'


SCHEMA = {
    'type': 'object',
    'properties': {
        'messages': {
            'type': 'array',
            'items': {
                'type': 'object',
                'properties': {
                    'number': {'type': 'integer'},
                    'kind': {'type': 'string', 'enum': [str(kind) for kind in MailKind]},
                    'company': {'type': 'string'},
                    'summary': {'type': 'string'},
                },
                'required': ['number', 'kind', 'company', 'summary'],
                'additionalProperties': False,
            },
        }
    },
    'required': ['messages'],
    'additionalProperties': False,
}


class Inbox(typing.Protocol):
    def inbox_since(self, since: datetime.datetime, skip_ids: set[str], limit: int) -> list[email_code.MailMessage]: ...


@attr.s(kw_only=True, auto_attribs=True)
class Verdict:
    kind: MailKind
    company: str
    summary: str


@attr.s(kw_only=True, auto_attribs=True)
class CheckResult:
    hr: int = 0
    rejection: int = 0
    noise: int = 0


def _describe(number: int, message: email_code.MailMessage) -> str:
    text = re.sub(r'\s+', ' ', message.text).strip()[:TEXT_CHARACTERS]
    return (
        f'Message {number}:\n'
        f'From: {message.sender}\n'
        f'Subject: {message.subject}\n'
        f'Date: {message.received_at.isoformat()}\n'
        f'Text: {text}'
    )


def classify(messages: list[email_code.MailMessage], llm_client: llm.Llm) -> dict[str, Verdict]:
    """Ask the model about one batch; return verdicts by message id, without numbers it invented or skipped."""
    listing = '\n\n'.join(_describe(number=number, message=message) for number, message in enumerate(messages, start=1))
    answer = llm_client.ask_json(prompt=PROMPT.format(messages=listing, language=settings.MAIL_SUMMARY_LANGUAGE), schema=SCHEMA)
    verdicts = {}
    for entry in answer['messages']:
        number = entry['number']
        if not 1 <= number <= len(messages):
            continue
        verdicts[messages[number - 1].message_id] = Verdict(
            kind=MailKind(entry['kind']), company=entry['company'].strip(), summary=entry['summary'].strip()
        )
    return verdicts


def notification_text(message: email_code.MailMessage, verdict: Verdict) -> str:
    """Write the Telegram text for an hr mail, with a link that finds it in Gmail."""
    sender_name, _ = email.utils.parseaddr(message.sender)
    link = GMAIL_SEARCH_URL.format(message_id=urllib.parse.quote(message.message_id.strip('<>'), safe=''))
    lines = [
        f'📬 HR: {verdict.company or sender_name or message.sender}',
        f'From: {message.sender}',
        f'Subject: {message.subject}',
        verdict.summary,
        link,
    ]
    return '\n'.join(lines)


def _is_own(message: email_code.MailMessage, own_address: str) -> bool:
    _, address = email.utils.parseaddr(message.sender)
    return address.lower() == own_address.lower()


def check_mail(
    mailbox: Inbox,
    job_store: store.JobStore,
    llm_client: llm.Llm,
    notify: collections.abc.Callable[[str], bool],
    own_address: str,
    now: datetime.datetime,
) -> CheckResult:
    """Sort the new inbox mail and notify about each hr mail; a mail is saved only after its decision."""
    messages = mailbox.inbox_since(
        since=now - LOOKBACK, skip_ids=job_store.checked_mail_ids(), limit=MAX_MESSAGES_PER_CHECK
    )
    result = CheckResult()

    def save(message: email_code.MailMessage, kind: MailKind) -> None:
        job_store.save_mail_check(message_id=message.message_id, received_at=message.received_at, kind=str(kind))
        setattr(result, str(kind), getattr(result, str(kind)) + 1)

    others = []
    for message in messages:
        if _is_own(message=message, own_address=own_address):
            save(message=message, kind=MailKind.NOISE)
        else:
            others.append(message)
    for start in range(0, len(others), BATCH_SIZE):
        batch = others[start : start + BATCH_SIZE]
        try:
            verdicts = classify(messages=batch, llm_client=llm_client)
        except llm.LlmError as error:
            log.warning("mail sorting failed error=%s", type(error).__name__)
            break
        for message in batch:
            verdict = verdicts.get(message.message_id)
            if verdict is None:
                continue
            if verdict.kind == MailKind.HR:
                if not notify(notification_text(message=message, verdict=verdict)):
                    continue
            save(message=message, kind=verdict.kind)
    log.info(
        "mail checked hr=%s rejection=%s noise=%s", result.hr, result.rejection, result.noise
    )
    return result
