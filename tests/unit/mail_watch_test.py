import datetime
import logging
import urllib.parse

import pytest

from job_autoapply import __main__ as main_module
from job_autoapply import email_code, llm, mail_watch, run_lock, settings, store

NOW = datetime.datetime(2026, 12, 11, 12, 0, tzinfo=datetime.timezone.utc)
OWN_ADDRESS = 'me@example.com'


class FakeLlm:
    """Answer with the planned entries for each batch; an error in the plan is raised."""

    def __init__(self, answers: list[dict | llm.LlmError]):
        self._answers = list(answers)
        self.prompts: list[str] = []

    def ask_json(self, prompt: str, schema: dict) -> dict:
        self.prompts.append(prompt)
        answer = self._answers.pop(0)
        if isinstance(answer, llm.LlmError):
            raise answer
        return answer


class FakeMailbox:
    """Hold mails and honour skip_ids, as the real mailbox does."""

    def __init__(self, messages: list[email_code.MailMessage]):
        self._messages = messages

    def inbox_since(self, since: datetime.datetime, skip_ids: set[str], limit: int) -> list[email_code.MailMessage]:
        return [message for message in self._messages if message.message_id not in skip_ids][:limit]


class FakeNotifier:
    def __init__(self, succeeds: bool = True):
        self.succeeds = succeeds
        self.texts: list[str] = []

    def __call__(self, text: str) -> bool:
        self.texts.append(text)
        return self.succeeds


class FakeConnection:
    """Serve headers and full mails by number, as an IMAP connection would."""

    def __init__(self, mails: dict[bytes, tuple[str, bytes]]):
        self._mails = mails
        self.full_fetches: list[bytes] = []

    def search(self, charset, *criteria):
        return 'OK', [b' '.join(self._mails)]

    def fetch(self, number, spec):
        date, raw = self._mails[number]
        if 'HEADER.FIELDS' in spec:
            lines = [line for line in raw.split(b'\r\n') if line.lower().startswith(b'message-id')]
            return 'OK', [(b'1 (BODY[HEADER.FIELDS (MESSAGE-ID)])', b'\r\n'.join(lines) + b'\r\n\r\n'), b')']
        self.full_fetches.append(number)
        return 'OK', [(f'1 (INTERNALDATE "{date}" BODY[] {{10}}'.encode(), raw), b')']


@pytest.fixture
def job_store(tmp_path):
    job_store = store.JobStore(path=tmp_path / 'state.sqlite3')
    yield job_store
    job_store.close()


@pytest.fixture
def make_message():
    def _make_message(
        message_id: str = '<one@mail.example>',
        sender: str = 'Anna Smith <anna@acme.example>',
        subject: str = 'Interview',
        text: str = 'Can we talk on Monday?',
    ) -> email_code.MailMessage:
        return email_code.MailMessage(sender=sender, received_at=NOW, text=text, message_id=message_id, subject=subject)

    return _make_message


@pytest.fixture
def gmail_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'DB_PATH', tmp_path / 'state.sqlite3')
    monkeypatch.setattr(settings, 'GMAIL_IMAP_USER', OWN_ADDRESS)
    monkeypatch.setattr(settings, 'GMAIL_APP_PASSWORD', 'password')


def answer(*entries: tuple[int, str]) -> dict:
    return {
        'messages': [
            {'number': number, 'kind': kind, 'company': 'Acme', 'summary': f'summary {number}'} for number, kind in entries
        ]
    }


def raw_mail(message_id: str | None) -> bytes:
    id_line = f'Message-ID: {message_id}\r\n' if message_id is not None else ''
    return f'From: a@acme.example\r\nSubject: Hi\r\n{id_line}\r\nbody'.encode()


def check(mailbox, job_store, fake_llm, notifier):
    return mail_watch.check_mail(
        mailbox=mailbox, job_store=job_store, llm_client=fake_llm, notify=notifier, own_address=OWN_ADDRESS, now=NOW
    )


def test_hr_message_gives_one_notification_with_company_summary_and_gmail_link_and_is_saved(job_store, make_message):
    """Checks that the person hears about a human mail once and can open it, and it is not sent again."""
    # given
    message = make_message(message_id='<a+b@mail.example>')
    notifier = FakeNotifier()

    # when
    result = check(FakeMailbox([message]), job_store, FakeLlm([answer((1, 'hr'))]), notifier)

    # then
    link = 'https://mail.google.com/mail/u/0/#search/rfc822msgid%3A' + urllib.parse.quote('a+b@mail.example', safe='')
    assert len(notifier.texts) == 1
    assert 'Acme' in notifier.texts[0]
    assert 'summary 1' in notifier.texts[0]
    assert notifier.texts[0].endswith(link)
    assert result.hr == 1
    assert job_store.checked_mail_ids() == {'<a+b@mail.example>'}


def test_noise_and_rejection_give_no_notification_and_are_saved(job_store, make_message):
    """Checks that junk and rejections are silent but never asked about again."""
    # given
    messages = [make_message(message_id='<n@x>'), make_message(message_id='<r@x>')]
    notifier = FakeNotifier()

    # when
    result = check(FakeMailbox(messages), job_store, FakeLlm([answer((1, 'noise'), (2, 'rejection'))]), notifier)

    # then
    assert notifier.texts == []
    assert (result.noise, result.rejection, result.hr) == (1, 1, 0)
    assert job_store.checked_mail_ids() == {'<n@x>', '<r@x>'}


def test_message_that_is_already_saved_is_not_given_to_the_model_again(job_store, make_message):
    """Checks that a decided mail costs nothing on the next check."""
    # given
    message = make_message()
    job_store.save_mail_check(message_id=message.message_id, received_at=NOW, kind='noise')
    fake_llm = FakeLlm([])

    # when
    check(FakeMailbox([message]), job_store, fake_llm, FakeNotifier())

    # then
    assert fake_llm.prompts == []


def test_llm_error_saves_nothing_so_the_batch_is_asked_again(job_store, make_message):
    """Checks that a failed model call loses no mail."""
    # given
    message = make_message()

    # when
    check(FakeMailbox([message]), job_store, FakeLlm([llm.LlmError('down')]), FakeNotifier())

    # then
    assert job_store.checked_mail_ids() == set()


def test_failed_notification_leaves_the_hr_message_unsaved(job_store, make_message):
    """Checks that an hr mail is retried when Telegram did not take the message."""
    # given
    message = make_message()

    # when
    result = check(FakeMailbox([message]), job_store, FakeLlm([answer((1, 'hr'))]), FakeNotifier(succeeds=False))

    # then
    assert job_store.checked_mail_ids() == set()
    assert result.hr == 0


def test_message_from_own_address_is_saved_as_noise_without_a_prompt(job_store, make_message):
    """Checks that the person's own mail, such as a sent copy, is never sorted by the model."""
    # given
    message = make_message(sender='Me <ME@Example.com>')
    fake_llm = FakeLlm([])

    # when
    result = check(FakeMailbox([message]), job_store, fake_llm, FakeNotifier())

    # then
    assert fake_llm.prompts == []
    assert result.noise == 1
    assert job_store.checked_mail_ids() == {message.message_id}


def test_prompt_lists_sender_subject_and_cut_text_and_an_invented_number_is_ignored(job_store, make_message):
    """Checks what the model sees, and that a number it made up does not save or notify anything."""
    # given
    message = make_message(sender='Anna <anna@acme.example>', subject='Hello there', text='word   ' * 1000)
    fake_llm = FakeLlm([answer((1, 'noise'), (7, 'hr'))])
    notifier = FakeNotifier()

    # when
    check(FakeMailbox([message]), job_store, fake_llm, notifier)

    # then
    prompt = fake_llm.prompts[0]
    assert 'From: Anna <anna@acme.example>' in prompt
    assert 'Subject: Hello there' in prompt
    assert 'Text: ' + ('word ' * 400).strip() in prompt
    assert 'word ' * 401 not in prompt
    assert notifier.texts == []
    assert job_store.checked_mail_ids() == {message.message_id}


def test_prompt_says_mail_not_about_a_job_is_noise_even_from_a_real_person(job_store, make_message):
    """Checks that friends, banks and shops are never reported, and that unsure applies only to job mail."""
    # given
    fake_llm = FakeLlm([answer((1, 'noise'))])

    # when
    check(FakeMailbox([make_message()]), job_store, fake_llm, FakeNotifier())

    # then
    prompt = ' '.join(fake_llm.prompts[0].split())
    assert 'Mail that is not about a job is always noise, even when a real person wrote it' in prompt
    assert 'A message that is not about a job is never hr.' in prompt
    assert 'If a message is about a job and you are not sure' in prompt


def test_message_the_model_skipped_is_not_saved(job_store, make_message):
    """Checks that a mail without an answer is asked again next time."""
    # given
    messages = [make_message(message_id='<a@x>'), make_message(message_id='<b@x>')]

    # when
    check(FakeMailbox(messages), job_store, FakeLlm([answer((2, 'noise'))]), FakeNotifier())

    # then
    assert job_store.checked_mail_ids() == {'<b@x>'}


def test_failure_of_a_later_batch_keeps_the_decisions_of_the_earlier_batch(job_store, make_message):
    """Checks that mail is sorted in batches and an error stops only the rest."""
    # given
    messages = [make_message(message_id=f'<{number}@x>') for number in range(mail_watch.BATCH_SIZE + 1)]
    first_batch = answer(*[(number, 'noise') for number in range(1, mail_watch.BATCH_SIZE + 1)])

    # when
    check(FakeMailbox(messages), job_store, FakeLlm([first_batch, llm.LlmError('down')]), FakeNotifier())

    # then
    assert len(job_store.checked_mail_ids()) == mail_watch.BATCH_SIZE


def test_logs_hold_counts_but_no_mail_text(job_store, make_message, caplog):
    """Checks that senders, subjects and text never reach the logs."""
    # given
    message = make_message(sender='Secret Person <secret@acme.example>', subject='Secret subject', text='secret body')

    # when
    with caplog.at_level(logging.DEBUG):
        check(FakeMailbox([message]), job_store, FakeLlm([answer((1, 'hr'))]), FakeNotifier())

    # then
    assert 'secret' not in caplog.text.lower()
    assert 'hr=1' in caplog.text


def test_inbox_reading_fetches_the_body_only_for_mails_that_are_not_skipped():
    """Checks that decided mails cost one small header fetch, not a full download."""
    # given
    connection = FakeConnection(
        {
            b'1': ('10-Dec-2026 12:00:00 +0000', raw_mail('<old@x>')),
            b'2': ('10-Dec-2026 13:00:00 +0000', raw_mail('<new@x>')),
        }
    )
    since = datetime.datetime(2026, 12, 9, tzinfo=datetime.timezone.utc)

    # when
    messages = email_code.select_new_messages(connection=connection, since=since, skip_ids={'<old@x>'}, limit=10)

    # then
    assert [message.message_id for message in messages] == ['<new@x>']
    assert connection.full_fetches == [b'2']


def test_inbox_reading_drops_mails_older_than_the_exact_time_and_keeps_the_newest_up_to_the_limit():
    """Checks the time filter that the day-wide IMAP search cannot do, and the newest-first limit."""
    # given
    connection = FakeConnection(
        {
            b'1': ('01-Dec-2026 12:00:00 +0000', raw_mail('<ancient@x>')),
            b'2': ('10-Dec-2026 12:00:00 +0000', raw_mail('<middle@x>')),
            b'3': ('11-Dec-2026 12:00:00 +0000', raw_mail('<last@x>')),
        }
    )
    since = datetime.datetime(2026, 12, 5, tzinfo=datetime.timezone.utc)

    # when
    messages = email_code.select_new_messages(connection=connection, since=since, skip_ids=set(), limit=2)

    # then
    assert [message.message_id for message in messages] == ['<last@x>', '<middle@x>']


def test_mail_without_message_id_gets_the_same_stable_id_every_time():
    """Checks that a mail without a Message-ID is not treated as new on each check."""
    # given
    connection = FakeConnection({b'1': ('10-Dec-2026 12:00:00 +0000', raw_mail(None))})
    since = datetime.datetime(2026, 12, 9, tzinfo=datetime.timezone.utc)

    # when
    first = email_code.select_new_messages(connection=connection, since=since, skip_ids=set(), limit=10)
    second = email_code.select_new_messages(connection=connection, since=since, skip_ids=set(), limit=10)

    # then
    assert first[0].message_id == second[0].message_id
    assert len(first[0].message_id) == 64
    assert first[0].subject == 'Hi'


def test_check_mail_command_skips_while_the_main_run_lock_is_held(tmp_path, monkeypatch, caplog, gmail_settings):
    """Checks that the mail check never runs beside the night run."""
    # given
    monkeypatch.setattr(main_module, 'mail_pipeline', lambda: pytest.fail('must not run'))

    # when
    with run_lock.try_lock(path=tmp_path / 'state.lock'):
        with caplog.at_level(logging.INFO):
            main_module.main(argv=['check-mail'])

    # then
    assert 'a run is active, mail check skipped' in caplog.text


def test_check_mail_command_runs_when_the_main_run_lock_is_free_and_does_not_keep_it(tmp_path, monkeypatch, gmail_settings):
    """Checks the normal path, and that the peek at the main lock does not hold it."""
    # given
    main_lock_was_free = []

    def fake_pipeline() -> None:
        with run_lock.try_lock(path=tmp_path / 'state.lock') as free:
            main_lock_was_free.append(free)

    monkeypatch.setattr(main_module, 'mail_pipeline', fake_pipeline)

    # when
    main_module.main(argv=['check-mail'])

    # then
    assert main_lock_was_free == [True]


def test_check_mail_command_does_nothing_while_another_mail_check_runs(tmp_path, monkeypatch, gmail_settings):
    """Checks that two mail checks never overlap."""
    # given
    monkeypatch.setattr(main_module, 'mail_pipeline', lambda: pytest.fail('must not run'))

    # when / then
    with run_lock.try_lock(path=tmp_path / 'state.mail.lock'):
        main_module.main(argv=['check-mail'])


def test_check_mail_command_without_gmail_settings_stops(monkeypatch):
    """Checks the clear error when the mailbox is not set up."""
    # given
    monkeypatch.setattr(settings, 'GMAIL_IMAP_USER', '')

    # when / then
    with pytest.raises(SystemExit):
        main_module.main(argv=['check-mail'])
