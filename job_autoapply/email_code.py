import collections.abc
import contextlib
import datetime
import email
import email.message
import email.policy
import email.utils
import hashlib
import html.parser
import imaplib
import logging
import re
import time
import typing

import attr

from . import settings

log = logging.getLogger(__name__)

IMAP_HOST = 'imap.gmail.com'
SENDER_KEYWORD = 'greenhouse'
CODE_LENGTH = 8
CODE_MAX_DISTANCE = 120
CODE_WORD = re.compile(r'code', re.IGNORECASE)
CODE_CANDIDATE = re.compile(rf'(?<![A-Za-z0-9])[A-Za-z0-9]{{{CODE_LENGTH}}}(?![A-Za-z0-9])')
POLL_SECONDS = 5
# A stalled connection must fail, so a mail check never hangs
IMAP_TIMEOUT_SECONDS = 60
# Text in these tags is page code, not words of the mail
SKIPPED_TAGS = ('style', 'script')
MAX_MESSAGES_PER_POLL = 10


class MailboxError(Exception):
    """The mailbox could not be read; the cause is not kept, it can hold the password."""


@attr.s(kw_only=True, auto_attribs=True)
class MailMessage:
    sender: str
    received_at: datetime.datetime
    text: str
    message_id: str = ''
    subject: str = ''


class Mailbox(typing.Protocol):
    def messages_since(self, since: datetime.datetime) -> list[MailMessage]: ...


class CodeSource(typing.Protocol):
    def wait_for_code(self, since: datetime.datetime) -> str | None: ...


class _TextExtractor(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        # The parser reads style and script text as one block, so these tags never nest
        self._in_skipped_tag = False

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in SKIPPED_TAGS:
            self._in_skipped_tag = True

    def handle_endtag(self, tag: str) -> None:
        if tag in SKIPPED_TAGS:
            self._in_skipped_tag = False

    def handle_data(self, data: str) -> None:
        if not self._in_skipped_tag:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    """Remove the tags of an HTML mail and keep its words."""
    extractor = _TextExtractor()
    extractor.feed(markup)
    return ' '.join(extractor.parts)


def _looks_like_code(candidate: str) -> bool:
    """A plain word of eight letters is not a code; a digit or odd capitals make it one."""
    return any(character.isdigit() for character in candidate) or not (candidate.islower() or candidate.istitle())


def extract_code(text: str) -> str | None:
    """Find the code: the first code-like token of eight characters after the word "code"."""
    for word in CODE_WORD.finditer(text):
        nearby = text[word.end() : word.end() + CODE_MAX_DISTANCE]
        for candidate in CODE_CANDIDATE.findall(nearby):
            if _looks_like_code(candidate=candidate):
                return candidate
    return None


def wait_for_code(
    mailbox: Mailbox,
    since: datetime.datetime,
    timeout_seconds: float,
    poll_seconds: float,
    sleep: collections.abc.Callable[[float], None],
    monotonic: collections.abc.Callable[[], float],
) -> str | None:
    """Poll the mailbox for a new Greenhouse mail with a code; None when the time is over or the mailbox fails."""
    deadline = monotonic() + timeout_seconds
    while True:
        try:
            messages = mailbox.messages_since(since=since)
        except MailboxError as error:
            log.warning("no email code, mailbox failed error=%s", type(error).__name__)
            return None
        for message in sorted(messages, key=lambda item: item.received_at, reverse=True):
            if SENDER_KEYWORD not in message.sender.lower() or message.received_at < since:
                continue
            code = extract_code(text=message.text)
            if code is not None:
                log.info("email code found")
                return code
        if monotonic() + poll_seconds >= deadline:
            log.info("no email code")
            return None
        sleep(poll_seconds)


def message_text(message: email.message.EmailMessage) -> str:
    """Join the text parts of a mail; an HTML part is turned into text."""
    texts = []
    for part in message.walk():
        content_type = part.get_content_type()
        if content_type not in ('text/plain', 'text/html'):
            continue
        try:
            content = part.get_content()
        except (LookupError, UnicodeError):
            continue
        texts.append(html_to_text(markup=content) if content_type == 'text/html' else content)
    return '\n'.join(texts)


def _received_at(message_data: bytes) -> datetime.datetime:
    time_tuple = imaplib.Internaldate2tuple(message_data)
    if time_tuple is None:
        raise MailboxError
    return datetime.datetime.fromtimestamp(time.mktime(time_tuple), tz=datetime.timezone.utc)


def stable_message_id(sender: str, received_at: datetime.datetime, subject: str) -> str:
    """Make an id for a mail that has no Message-ID, from what does not change."""
    return hashlib.sha256(f'{sender}|{received_at.isoformat()}|{subject}'.encode()).hexdigest()


def _header_message_id(connection: imaplib.IMAP4_SSL, number: bytes) -> str | None:
    """Read only the Message-ID header; None when the mail has none."""
    _, data = connection.fetch(number, '(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])')
    header = email.message_from_bytes(data[0][1], policy=email.policy.default)
    return str(header.get('Message-ID', '')).strip() or None


def select_new_messages(
    connection: imaplib.IMAP4_SSL, since: datetime.datetime, skip_ids: set[str], limit: int
) -> list[MailMessage]:
    """Fetch the newest mails that are not in skip_ids; the full body is read only for them."""
    # IMAP searches by day; the exact time is checked on the message
    _, found = connection.search(None, 'SINCE', since.strftime('%d-%b-%Y'))
    messages = []
    for number in reversed(found[0].split()):
        if len(messages) >= limit:
            break
        header_id = _header_message_id(connection=connection, number=number)
        if header_id is not None and header_id in skip_ids:
            continue
        message = ImapMailbox._fetch(connection=connection, number=number)
        if message.received_at < since or message.message_id in skip_ids:
            continue
        messages.append(message)
    return messages


class ImapMailbox:
    """Read the inbox of a Gmail account with an app password; mail is only peeked, never changed."""

    def __init__(self, user: str, password: str, host: str = IMAP_HOST) -> None:
        self._user = user
        self._password = password
        self._host = host

    @contextlib.contextmanager
    def _inbox(self) -> collections.abc.Iterator[imaplib.IMAP4_SSL]:
        """Open the inbox read-only and log out at the end; any IMAP or network error becomes a MailboxError."""
        try:
            connection = imaplib.IMAP4_SSL(self._host, timeout=IMAP_TIMEOUT_SECONDS)
            try:
                connection.login(self._user, self._password)
                connection.select('INBOX', readonly=True)
                yield connection
            finally:
                try:
                    connection.logout()
                except (imaplib.IMAP4.error, OSError):
                    pass
        except (imaplib.IMAP4.error, OSError) as error:
            raise MailboxError(type(error).__name__) from None

    def messages_since(self, since: datetime.datetime) -> list[MailMessage]:
        with self._inbox() as connection:
            # IMAP searches by day; the exact time is checked on the message
            day = since.strftime('%d-%b-%Y')
            _, found = connection.search(None, 'SINCE', day, 'FROM', f'"{SENDER_KEYWORD}"')
            numbers = found[0].split()[-MAX_MESSAGES_PER_POLL:]
            return [self._fetch(connection=connection, number=number) for number in numbers]

    @staticmethod
    def _fetch(connection: imaplib.IMAP4_SSL, number: bytes) -> MailMessage:
        _, data = connection.fetch(number, '(INTERNALDATE BODY.PEEK[])')
        header, raw_mail = data[0]
        message = email.message_from_bytes(raw_mail, policy=email.policy.default)
        sender = str(message.get('From', ''))
        subject = str(message.get('Subject', ''))
        received_at = _received_at(message_data=header)
        return MailMessage(
            sender=sender,
            received_at=received_at,
            text=message_text(message=message),
            message_id=str(message.get('Message-ID', '')).strip()
            or stable_message_id(sender=sender, received_at=received_at, subject=subject),
            subject=subject,
        )

    def inbox_since(self, since: datetime.datetime, skip_ids: set[str], limit: int) -> list[MailMessage]:
        """Read the newest inbox mails since the time, without the mails whose id is in skip_ids."""
        with self._inbox() as connection:
            return select_new_messages(connection=connection, since=since, skip_ids=skip_ids, limit=limit)


@attr.s(kw_only=True, auto_attribs=True)
class GmailCodeSource:
    mailbox: Mailbox
    timeout_seconds: float
    poll_seconds: float = POLL_SECONDS
    sleep: collections.abc.Callable[[float], None] = time.sleep
    monotonic: collections.abc.Callable[[], float] = time.monotonic

    def wait_for_code(self, since: datetime.datetime) -> str | None:
        return wait_for_code(
            mailbox=self.mailbox,
            since=since,
            timeout_seconds=self.timeout_seconds,
            poll_seconds=self.poll_seconds,
            sleep=self.sleep,
            monotonic=self.monotonic,
        )


def code_source_from_settings() -> CodeSource | None:
    """Build the mail code source; None when the Gmail user or the app password is not set."""
    if not settings.GMAIL_IMAP_USER or not settings.GMAIL_APP_PASSWORD:
        return None
    return GmailCodeSource(
        mailbox=ImapMailbox(user=settings.GMAIL_IMAP_USER, password=settings.GMAIL_APP_PASSWORD),
        timeout_seconds=settings.EMAIL_CODE_TIMEOUT_SECONDS,
    )
