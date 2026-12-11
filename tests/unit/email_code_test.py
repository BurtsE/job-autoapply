import datetime
import email.message

import pytest

from job_autoapply import email_code, settings

CLICKED_AT = datetime.datetime(2026, 12, 9, 12, 0, tzinfo=datetime.timezone.utc)
GREENHOUSE_SENDER = 'Greenhouse <no-reply@us.greenhouse-mail.io>'
CODE_MAIL = 'Copy and paste this code into the security code field on your application: Ab3dE9fG'


class FakeMailbox:
    """Give a list of mails per poll; the last list repeats. An error in the list is raised."""

    def __init__(self, polls: list[list[email_code.MailMessage] | email_code.MailboxError]):
        self._polls = list(polls)
        self.poll_count = 0

    def messages_since(self, since: datetime.datetime) -> list[email_code.MailMessage]:
        self.poll_count += 1
        poll = self._polls.pop(0) if len(self._polls) > 1 else self._polls[0]
        if isinstance(poll, email_code.MailboxError):
            raise poll
        return poll


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _mail(text: str = CODE_MAIL, sender: str = GREENHOUSE_SENDER, seconds_after_click: int = 10) -> email_code.MailMessage:
    return email_code.MailMessage(
        sender=sender, received_at=CLICKED_AT + datetime.timedelta(seconds=seconds_after_click), text=text
    )


def _wait(polls: list, timeout_seconds: float = 30) -> tuple[str | None, FakeMailbox]:
    clock = FakeClock()
    mailbox = FakeMailbox(polls=polls)
    code = email_code.wait_for_code(
        mailbox=mailbox,
        since=CLICKED_AT,
        timeout_seconds=timeout_seconds,
        poll_seconds=5,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )
    return code, mailbox


@pytest.mark.parametrize(
    ('text', 'expected'),
    [
        (CODE_MAIL, 'Ab3dE9fG'),
        ('Your verification code: 12345678', '12345678'),
        ('Security code\nXKCDQWER\nIt expires soon', 'XKCDQWER'),
        ('Use this code to complete your application: aBcDeFgH. Thanks', 'aBcDeFgH'),
        ('Please complete verification with the code below', None),
        ('No digits here', None),
        ('The code is 1234567', None),
        ('The code is 123456789', None),
    ],
)
def test_extract_code_takes_the_eight_character_code_after_the_word_code(text, expected):
    """Checks that a code is found by its place and shape, and that plain eight-letter words are not taken."""
    # when
    code = email_code.extract_code(text=text)

    # then
    assert code == expected


def test_extract_code_reads_a_code_from_an_html_mail():
    """Checks that tags and entities do not hide the code of an HTML mail."""
    # given
    markup = (
        '<html><body><p>Copy and paste this code into the <b>security&nbsp;code</b> field:</p>'
        '<h1 style="x">Zq7Lm2Pd</h1><p>Thanks &amp; bye</p></body></html>'
    )

    # when
    code = email_code.extract_code(text=email_code.html_to_text(markup=markup))

    # then
    assert code == 'Zq7Lm2Pd'


def test_html_text_leaves_out_styles_and_scripts():
    """Checks that a long style block does not push the words of a mail out of what the model reads."""
    # given
    markup = (
        '<html><head><style>p { color: red; }</style><script>var x = 1;</script></head>'
        '<body><p>We would like to invite you to an interview.</p></body></html>'
    )

    # when
    text = email_code.html_to_text(markup=markup)

    # then
    assert text.split() == ['We', 'would', 'like', 'to', 'invite', 'you', 'to', 'an', 'interview.']


def test_extract_code_reads_a_code_in_html_with_each_tag_on_its_own():
    """Checks that a code in its own tag is found even when the tags have no spaces between them."""
    # given
    markup = '<p>Enter this security code:</p><div><span>Zq7Lm2Pd</span></div>'

    # when
    code = email_code.extract_code(text=email_code.html_to_text(markup=markup))

    # then
    assert code == 'Zq7Lm2Pd'


def test_new_mail_gives_the_code():
    """Checks that a Greenhouse mail that arrived after the click gives its code."""
    # when
    code, _ = _wait(polls=[[_mail()]])

    # then
    assert code == 'Ab3dE9fG'


def test_old_mail_is_ignored_and_waiting_ends_without_a_code():
    """Checks that a code from before the click is never used, because it would be for another application."""
    # when
    code, _ = _wait(polls=[[_mail(seconds_after_click=-60)]])

    # then
    assert code is None


def test_mail_from_another_sender_is_ignored():
    """Checks that a code-like mail from someone else is not taken."""
    # when
    code, _ = _wait(polls=[[_mail(sender='Mallory <mallory@example.com>')]])

    # then
    assert code is None


def test_mail_that_arrives_later_is_found_by_polling():
    """Checks that the waiting goes on until the mail comes."""
    # when
    code, mailbox = _wait(polls=[[], [], [_mail()]])

    # then
    assert (code, mailbox.poll_count) == ('Ab3dE9fG', 3)


def test_waiting_stops_at_the_timeout():
    """Checks that an empty mailbox ends the waiting at the time limit, not later."""
    # when
    code, mailbox = _wait(polls=[[]], timeout_seconds=20)

    # then
    assert (code, mailbox.poll_count) == (None, 4)


def test_newest_mail_wins_when_several_arrived():
    """Checks that the latest code is used, as an older one may have expired."""
    # given
    old = _mail(text='Your security code: Old1Code', seconds_after_click=5)
    new = _mail(text='Your security code: New2Code', seconds_after_click=50)

    # when
    code, _ = _wait(polls=[[old, new]])

    # then
    assert code == 'New2Code'


def test_failing_mailbox_ends_the_waiting_at_once_without_a_code():
    """Checks that a wrong password does not keep the run waiting for the whole time."""
    # when
    code, mailbox = _wait(polls=[email_code.MailboxError('IMAP4Error')])

    # then
    assert (code, mailbox.poll_count) == (None, 1)


def test_code_source_is_off_without_the_gmail_settings(monkeypatch):
    """Checks that the feature is off unless both the user and the app password are set."""
    # given
    monkeypatch.setattr(settings, 'GMAIL_IMAP_USER', 'me@example.com')
    monkeypatch.setattr(settings, 'GMAIL_APP_PASSWORD', '')

    # then
    assert email_code.code_source_from_settings() is None


def test_code_source_is_on_with_the_gmail_settings(monkeypatch):
    """Checks that the source is built from the settings and gets the timeout."""
    # given
    monkeypatch.setattr(settings, 'GMAIL_IMAP_USER', 'me@example.com')
    monkeypatch.setattr(settings, 'GMAIL_APP_PASSWORD', 'secret')
    monkeypatch.setattr(settings, 'EMAIL_CODE_TIMEOUT_SECONDS', 42)

    # when
    source = email_code.code_source_from_settings()

    # then
    assert source.timeout_seconds == 42


def test_message_text_of_an_html_only_mail_gives_a_readable_code():
    """Checks that a real multipart mail with only an HTML part is turned into text that holds the code."""
    # given
    message = email.message.EmailMessage()
    message['From'] = GREENHOUSE_SENDER
    message.set_content('<p>Your security code:</p><p><b>Qw3rTy9U</b></p>', subtype='html')

    # when
    code = email_code.extract_code(text=email_code.message_text(message=message))

    # then
    assert code == 'Qw3rTy9U'
