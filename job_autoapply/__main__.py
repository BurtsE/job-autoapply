import argparse
import collections.abc
import datetime
import logging
import pathlib
import time

import attr
import httpx
import yaml

from . import application_transfer, board_discovery, browser, cv_latex, email_code, extension_build, form_browser, llm, mail_watch, models, pdf, phone_server, profile, run_command, run_deadline, run_lock, seed_boards, settings, stats, store, submit_command, teamtailor_boards, telegram

HTTP_TIMEOUT_SECONDS = 30
HTTP_LOGGERS = ('httpx', 'httpcore')
LOCK_SUFFIX = '.lock'
MAIL_LOCK_SUFFIX = '.mail.lock'
DEFAULT_SUBMIT_LIMIT = 3
BUSY_EXIT_MESSAGE = "another run is active"
SUBMIT_ONLY_MODES = (models.SubmitMode.DRY_RUN, models.SubmitMode.AUTO)

log = logging.getLogger(__name__)


@attr.s(kw_only=True, auto_attribs=True)
class PipelineInputs:
    profile: models.Profile
    cv_text: str
    answers_text: str
    form_answers_text: str


def load_inputs() -> PipelineInputs:
    """Read the profile, the CV and the saved answers from the data directory."""
    inputs_dir = settings.INPUTS_DIR if settings.INPUTS_DIR is not None else settings.DATA_DIR
    answers_path = inputs_dir / 'answers.md'
    # Longer project descriptions: one more source of facts for the letter and the form answers
    projects_path = inputs_dir / 'projects.md'
    form_answers_path = inputs_dir / 'form_answers.yaml'
    form_answers = yaml.safe_load(form_answers_path.read_text(encoding='utf-8')) if form_answers_path.exists() else {}
    return PipelineInputs(
        profile=profile.load_profile(path=inputs_dir / 'profile.yaml'),
        cv_text=(inputs_dir / 'cv.md').read_text(encoding='utf-8'),
        answers_text='\n\n'.join(path.read_text(encoding='utf-8') for path in (answers_path, projects_path) if path.exists()),
        form_answers_text=yaml.safe_dump(form_answers or {}, allow_unicode=True),
    )


def run_pipeline() -> None:
    inputs = load_inputs()
    job_store = store.JobStore(path=settings.DB_PATH)
    deadline = run_deadline.RunDeadline(seconds=settings.RUN_DEADLINE_SECONDS)
    lazy_browser = browser.LazyBrowser()
    letter_renderer = pdf.ChromiumCvRenderer(browser=lazy_browser)
    cv_renderer = cv_latex.LatexCvRenderer(
        template_dir=settings.CV_LATEX_DIR,
        command=settings.CV_LATEX_COMMAND,
        timeout_seconds=settings.CV_LATEX_TIMEOUT_SECONDS,
        fallback=letter_renderer,
    )
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT_SECONDS) as client:

            def run(summary: run_command.RunSummary) -> None:
                run_command.run(
                    profile=inputs.profile,
                    cv_text=inputs.cv_text,
                    answers_text=inputs.answers_text,
                    form_answers_text=inputs.form_answers_text,
                    job_store=job_store,
                    client=client,
                    llm_client=llm.make_client(model=settings.LLM_MODEL),
                    score_llm_client=llm.make_client(model=settings.LLM_SCORE_MODEL),
                    cv_renderer=cv_renderer,
                    letter_renderer=letter_renderer,
                    form_opener=form_browser.ChromiumFormOpener(browser=lazy_browser),
                    sleep=time.sleep,
                    summary=summary,
                    deadline=deadline,
                    code_source=email_code.code_source_from_settings(),
                )

            def report(summary: run_command.RunSummary) -> None:
                telegram.send_run_report(
                    client=client,
                    summary=summary,
                    run_stats=stats.compute(
                        applications=job_store.applications(), now=datetime.datetime.now(tz=datetime.timezone.utc),
                        challenges=job_store.challenge_counts(),
                    ),
                )

            run_and_report(run=run, report=report)
    finally:
        lazy_browser.close()
        job_store.close()


def format_submit_result(application: models.Application) -> str:
    """Write one line per job for the submit command."""
    screenshot = application.screenshot_path if application.screenshot_path is not None else '-'
    return f'{application.company} | {application.title} | {application.status} | {application.reason or "-"} | {screenshot}'


def submit_pipeline(limit: int, job_keys: list[str], mode: models.SubmitMode) -> None:
    """Run only the submit stage for the prepared jobs and print the result of each; nothing is reported to Telegram."""
    inputs = load_inputs()
    job_store = store.JobStore(path=settings.DB_PATH)
    lazy_browser = browser.LazyBrowser()
    try:
        submitter = submit_command.Submitter(
            profile=inputs.profile,
            cv_text=inputs.cv_text,
            answers_text=inputs.answers_text,
            form_answers_text=inputs.form_answers_text,
            job_store=job_store,
            llm_client=llm.make_client(model=settings.LLM_MODEL),
            opener=form_browser.ChromiumFormOpener(browser=lazy_browser),
            mode=mode,
            deadline=run_deadline.RunDeadline(seconds=settings.RUN_DEADLINE_SECONDS),
            job_keys=job_keys,
            max_forms=limit,
            code_source=email_code.code_source_from_settings(),
        )
        for application in submitter.run():
            print(format_submit_result(application=application))
    finally:
        lazy_browser.close()
        job_store.close()


def assist_pipeline(limit: int, export_path: pathlib.Path | None) -> None:
    """Fill the forms of the jobs that need a person in a visible window, and export the new records for the server."""
    inputs = load_inputs()
    job_store = store.JobStore(path=settings.DB_PATH)
    lazy_browser = browser.LazyBrowser(headless=False)
    started_at = datetime.datetime.now(tz=datetime.timezone.utc)
    try:
        submitter = submit_command.Submitter(
            profile=inputs.profile,
            cv_text=inputs.cv_text,
            answers_text=inputs.answers_text,
            form_answers_text=inputs.form_answers_text,
            job_store=job_store,
            llm_client=llm.make_client(model=settings.LLM_MODEL),
            opener=form_browser.ChromiumFormOpener(browser=lazy_browser, viewport=None),
            mode=models.SubmitMode.AUTO,
            deadline=run_deadline.RunDeadline(seconds=settings.RUN_DEADLINE_SECONDS),
            max_forms=limit,
            code_source=email_code.code_source_from_settings(),
            assisted=True,
            announce=print,
        )
        for application in submitter.run():
            print(format_submit_result(application=application))
    finally:
        lazy_browser.close()
        # Written even after an interrupt: a form may have been sent, and the server must hear of it
        if export_path is not None:
            records = application_transfer.export_applications(job_store=job_store, since=started_at)
            application_transfer.write_export(path=export_path, records=records)
        job_store.close()


def import_pipeline(path: pathlib.Path) -> None:
    """Store the applications that the assist exported, and print how many were new."""
    records = application_transfer.read_export(path=path)
    job_store = store.JobStore(path=settings.DB_PATH)
    try:
        print(f'Imported {application_transfer.import_applications(job_store=job_store, records=records)} of {len(records)} applications')
    finally:
        job_store.close()


def discover_pipeline(slugs_path: pathlib.Path | None) -> None:
    """Add boards that have a fitting job, from Common Crawl, Hacker News or a slug file, and print them."""
    inputs = load_inputs()
    job_store = store.JobStore(path=settings.DB_PATH)
    try:
        with httpx.Client(timeout=board_discovery.HTTP_TIMEOUT_SECONDS) as client:
            result = board_discovery.discover(
                client=client,
                sleep=time.sleep,
                profile=inputs.profile,
                job_store=job_store,
                checked_path=settings.DATA_DIR / board_discovery.CHECKED_FILE_NAME,
                teamtailor_checked_path=settings.DATA_DIR / board_discovery.TEAMTAILOR_CHECKED_FILE_NAME,
                now=datetime.datetime.now(tz=datetime.timezone.utc),
                slugs_path=slugs_path,
            )
    finally:
        job_store.close()
    for line in board_discovery.format_summary(result=result):
        print(line)


def add_teamtailor_boards_pipeline(extra_names: list[str]) -> None:
    """Add the seed Teamtailor career sites and the given account names as boards, and print the new ones."""
    job_store = store.JobStore(path=settings.DB_PATH)
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT_SECONDS) as client:
            names = [*teamtailor_boards.SEED_NAMES, *extra_names]
            added = teamtailor_boards.add_seed_boards(names=names, job_store=job_store, client=client)
    finally:
        job_store.close()
    print(f"Added {len(added)} of {len(names)} Teamtailor boards: {', '.join(added)}")


def add_boards_pipeline(source: models.SourceKind, names: list[str]) -> None:
    """Add the boards of the given names of one source and print the new ones."""
    job_store = store.JobStore(path=settings.DB_PATH)
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT_SECONDS) as client:
            added = seed_boards.add_seed_boards(source=source, names=names, job_store=job_store, client=client)
    finally:
        job_store.close()
    print(f"Added {len(added)} of {len(names)} {source} boards: {', '.join(added)}")


def run_and_report(
    run: collections.abc.Callable[[run_command.RunSummary], None], report: collections.abc.Callable[[run_command.RunSummary], None]
) -> None:
    """Run the pipeline and always report, with the failure class if the run raised, so a crash is not silent."""
    summary = run_command.RunSummary()
    try:
        run(summary)
    except Exception as error:
        summary.failure = type(error).__name__
        raise
    finally:
        report(summary)


def run_exclusively(pipeline: collections.abc.Callable[[], None], fail_if_busy: bool = False) -> None:
    """Run the pipeline unless another run is active, so one job is never sent twice.

    A busy lock ends the run quietly, or with an error exit when the caller must know the pipeline did not run.
    """
    with run_lock.try_lock(path=settings.DB_PATH.with_suffix(LOCK_SUFFIX)) as acquired:
        if not acquired:
            log.info("another run is active, nothing to do")
            if fail_if_busy:
                raise SystemExit(BUSY_EXIT_MESSAGE)
            return
        pipeline()


def mail_pipeline() -> None:
    """Sort the new inbox mail and send a Telegram message for each mail from a person or about the next step."""
    job_store = store.JobStore(path=settings.DB_PATH)
    try:
        with httpx.Client(timeout=HTTP_TIMEOUT_SECONDS) as client:
            mail_watch.check_mail(
                mailbox=email_code.ImapMailbox(user=settings.GMAIL_IMAP_USER, password=settings.GMAIL_APP_PASSWORD),
                job_store=job_store,
                llm_client=llm.make_client(model=settings.LLM_MAIL_MODEL),
                notify=lambda text: telegram.send_message(client=client, text=text),
                own_address=settings.GMAIL_IMAP_USER,
                now=datetime.datetime.now(tz=datetime.timezone.utc),
            )
    finally:
        job_store.close()


def check_mail_unless_run_active() -> None:
    """Check the mail under its own lock, and skip while the night run is active; the night run never waits for it."""
    if not settings.GMAIL_IMAP_USER or not settings.GMAIL_APP_PASSWORD:
        raise SystemExit("check-mail needs GMAIL_IMAP_USER and GMAIL_APP_PASSWORD")
    with run_lock.try_lock(path=settings.DB_PATH.with_suffix(MAIL_LOCK_SUFFIX)) as mail_acquired:
        if not mail_acquired:
            log.info("another mail check is active, nothing to do")
            return
        with run_lock.try_lock(path=settings.DB_PATH.with_suffix(LOCK_SUFFIX)) as run_free:
            pass
        if not run_free:
            log.info("a run is active, mail check skipped")
            return
        try:
            mail_pipeline()
        except email_code.MailboxError as error:
            raise SystemExit(f"mail check failed: {type(error).__name__}") from None


def print_stats() -> None:
    job_store = store.JobStore(path=settings.DB_PATH)
    try:
        result = stats.compute(
            job_store.applications(), datetime.datetime.now(tz=datetime.timezone.utc), job_store.challenge_counts()
        )
    finally:
        job_store.close()
    for line in stats.format_lines(stats=result):
        print(line)


def configure_logging() -> None:
    """Log at INFO, but keep the HTTP libraries quiet: they log full URLs, which can hold keys."""
    logging.basicConfig(level=logging.INFO)
    for http_logger in HTTP_LOGGERS:
        logging.getLogger(http_logger).setLevel(logging.WARNING)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog='job_autoapply')
    parser.add_argument(
        'command',
        choices=['run', 'stats', 'submit', 'assist', 'import-applications', 'phone-server', 'discover-boards', 'add-teamtailor-boards', 'add-boards', 'build-extension', 'check-mail'],
    )
    parser.add_argument('--limit', type=int, default=DEFAULT_SUBMIT_LIMIT, help="submit, assist: most forms to open")
    parser.add_argument('--export', type=pathlib.Path, default=None, help="assist: write the new records to this JSON file")
    parser.add_argument('path', nargs='?', type=pathlib.Path, default=None, help="import-applications: the JSON file; discover-boards, add-boards: a file of board slugs or names; build-extension: the output folder")
    parser.add_argument('--job', action='append', default=[], dest='jobs', help="submit: job key, can repeat")
    parser.add_argument('--base-url', default=settings.PHONE_ASSIST_BASE_URL, help="build-extension: the public address of the phone server")
    parser.add_argument('--name', action='append', default=[], dest='names', help="add-teamtailor-boards, add-boards: one more account name, can repeat")
    parser.add_argument('--source', choices=list(seed_boards.FINDERS), type=models.SourceKind, default=None, help="add-boards: the job system of the names")
    parser.add_argument('--mode', choices=SUBMIT_ONLY_MODES, type=models.SubmitMode, default=None, help="submit: dry_run or auto")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    configure_logging()
    if args.command == 'run':
        run_exclusively(pipeline=run_pipeline)
    elif args.command == 'check-mail':
        check_mail_unless_run_active()
    elif args.command == 'submit':
        mode = args.mode if args.mode is not None else settings.SUBMIT_MODE
        run_exclusively(pipeline=lambda: submit_pipeline(limit=args.limit, job_keys=args.jobs, mode=mode))
    elif args.command == 'assist':
        run_exclusively(pipeline=lambda: assist_pipeline(limit=args.limit, export_path=args.export))
    elif args.command == 'discover-boards':
        run_exclusively(pipeline=lambda: discover_pipeline(slugs_path=args.path))
    elif args.command == 'phone-server':
        phone_server.serve()
    elif args.command == 'build-extension':
        if not args.base_url:
            raise SystemExit("build-extension needs --base-url or PHONE_ASSIST_BASE_URL")
        out_dir = args.path if args.path is not None else extension_build.DEFAULT_OUT_DIR
        extension_build.build_extension(out_dir=out_dir, base_url=args.base_url)
        print(f"Extension written to {out_dir}")
    elif args.command == 'add-teamtailor-boards':
        run_exclusively(pipeline=lambda: add_teamtailor_boards_pipeline(extra_names=args.names), fail_if_busy=True)
    elif args.command == 'add-boards':
        names = [*(seed_boards.read_names(path=args.path) if args.path is not None else []), *args.names]
        if args.source is None or not names:
            raise SystemExit("add-boards needs --source and a names file or --name")
        run_exclusively(pipeline=lambda: add_boards_pipeline(source=args.source, names=names), fail_if_busy=True)
    elif args.command == 'import-applications':
        if args.path is None:
            raise SystemExit("import-applications needs the JSON file")
        run_exclusively(pipeline=lambda: import_pipeline(path=args.path), fail_if_busy=True)
    else:
        print_stats()


if __name__ == '__main__':
    main()
