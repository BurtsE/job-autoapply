import datetime
import pathlib
import shutil

import pytest

from job_autoapply import __main__ as main_module
from job_autoapply import application_transfer, models, run_lock, settings


def test_submit_arguments_have_defaults():
    """Checks the defaults of the submit command: three forms, every prepared job, the mode of the settings."""
    # when
    args = main_module.parse_args(['submit'])

    # then
    assert (args.command, args.limit, args.jobs, args.mode) == ('submit', 3, [], None)


def test_submit_arguments_are_parsed():
    """Checks that the limit, the repeated job keys and the mode are read."""
    # when
    args = main_module.parse_args(['submit', '--limit', '1', '--job', 'a:1', '--job', 'b:2', '--mode', 'auto'])

    # then
    assert (args.limit, args.jobs, args.mode) == (1, ['a:1', 'b:2'], models.SubmitMode.AUTO)


def test_submit_mode_off_is_refused():
    """Checks that the submit command cannot be asked to do nothing."""
    # when / then
    with pytest.raises(SystemExit):
        main_module.parse_args(['submit', '--mode', 'off'])


def test_submit_command_runs_only_the_submit_stage_in_the_mode_of_the_settings(tmp_path, monkeypatch):
    """Checks that the full pipeline and the report are not started by the submit command."""
    # given
    monkeypatch.setattr(settings, 'DB_PATH', tmp_path / 'state.sqlite3')
    monkeypatch.setattr(settings, 'SUBMIT_MODE', models.SubmitMode.DRY_RUN)
    calls = []

    def fail_if_called() -> None:
        raise AssertionError('the full pipeline must not run')

    monkeypatch.setattr(main_module, 'run_pipeline', fail_if_called)
    monkeypatch.setattr(main_module, 'submit_pipeline', lambda **kwargs: calls.append(kwargs))

    # when
    main_module.main(argv=['submit', '--limit', '2', '--job', 'a:1'])

    # then
    assert calls == [{'limit': 2, 'job_keys': ['a:1'], 'mode': models.SubmitMode.DRY_RUN}]


def test_assist_arguments_are_parsed():
    """Checks the assist command: the form limit and the export file."""
    # when
    args = main_module.parse_args(['assist', '--limit', '4', '--export', '/tmp/out.json'])

    # then
    assert (args.command, args.limit, args.export.as_posix()) == ('assist', 4, '/tmp/out.json')


def test_import_command_takes_the_json_file_and_runs_under_the_lock_that_fails_when_busy(tmp_path, monkeypatch):
    """Checks that the import, which the laptop script waits for, is never silently skipped when a run is active."""
    # given
    monkeypatch.setattr(settings, 'DB_PATH', tmp_path / 'state.sqlite3')
    calls = []
    monkeypatch.setattr(main_module, 'import_pipeline', lambda path: calls.append(path))

    # when
    main_module.main(argv=['import-applications', str(tmp_path / 'in.json')])

    # then
    assert [str(path) for path in calls] == [str(tmp_path / 'in.json')]


def test_import_command_fails_when_another_run_holds_the_lock(tmp_path, monkeypatch):
    """Checks the error exit that tells the script the import did not happen."""
    # given
    monkeypatch.setattr(settings, 'DB_PATH', tmp_path / 'state.sqlite3')
    monkeypatch.setattr(main_module, 'import_pipeline', lambda path: pytest.fail('must not run'))

    # when / then
    with run_lock.try_lock(path=settings.DB_PATH.with_suffix('.lock')):
        with pytest.raises(SystemExit):
            main_module.main(argv=['import-applications', str(tmp_path / 'in.json')])


def test_assist_writes_the_export_even_when_it_is_interrupted(tmp_path, monkeypatch):
    """Checks that a form sent before Ctrl-C still reaches the export file, so the server hears of it."""
    # given
    inputs_dir = tmp_path / 'inputs'
    inputs_dir.mkdir()
    (inputs_dir / 'profile.yaml').write_text((pathlib.Path(__file__).parent.parent / 'data' / 'profile.yaml').read_text())
    (inputs_dir / 'cv.md').write_text('# Jane Doe')
    monkeypatch.setattr(settings, 'INPUTS_DIR', inputs_dir)
    monkeypatch.setattr(settings, 'DATA_DIR', tmp_path / 'assist')
    monkeypatch.setattr(settings, 'DB_PATH', tmp_path / 'assist' / 'state.sqlite3')
    job = models.Job(
        source=models.SourceKind.ASHBY,
        company='Globex',
        external_id='1',
        title='Engineer',
        location='Berlin',
        description='text',
        apply_url='https://jobs.ashbyhq.com/globex/1',
    )

    class InterruptedSubmitter:
        def __init__(self, job_store, **kwargs) -> None:
            self._job_store = job_store

        def run(self):
            self._job_store.add(jobs=[job])
            self._job_store.save_application(
                application=models.Application(
                    job_key=job.key,
                    company=job.company,
                    title=job.title,
                    source=job.source,
                    apply_url=job.apply_url,
                    mode=models.ApplicationMode.AUTO,
                    status=models.ApplicationStatus.SENT,
                    attempted_at=datetime.datetime.now(tz=datetime.timezone.utc),
                )
            )
            raise KeyboardInterrupt

    monkeypatch.setattr(main_module.submit_command, 'Submitter', InterruptedSubmitter)
    export_path = tmp_path / 'export.json'

    # when
    with pytest.raises(KeyboardInterrupt):
        main_module.assist_pipeline(limit=1, export_path=export_path)

    # then
    assert [record['job_key'] for record in application_transfer.read_export(path=export_path)] == [job.key]


def test_add_teamtailor_boards_command_adds_the_seed_and_the_given_names(monkeypatch, tmp_path):
    """Checks that the command passes the seed names and the extra names to the board function."""
    # given
    monkeypatch.setattr(settings, 'DB_PATH', tmp_path / 'state.sqlite3')
    calls = []
    monkeypatch.setattr(
        main_module.teamtailor_boards, 'add_seed_boards', lambda names, job_store, client: calls.append(names) or []
    )

    # when
    main_module.main(['add-teamtailor-boards', '--name', 'extra'])

    # then
    assert calls == [[*main_module.teamtailor_boards.SEED_NAMES, 'extra']]


def test_add_boards_command_reads_the_names_file_and_the_given_names(monkeypatch, tmp_path):
    """Checks that the command passes the source and all names to the board function."""
    # given
    monkeypatch.setattr(settings, 'DB_PATH', tmp_path / 'state.sqlite3')
    names_path = tmp_path / 'names.txt'
    names_path.write_text('acme\n', encoding='utf-8')
    calls = []
    monkeypatch.setattr(
        main_module.seed_boards,
        'add_seed_boards',
        lambda source, names, job_store, client: calls.append((source, names)) or [],
    )

    # when
    main_module.main(['add-boards', '--source', 'factorial', '--name', 'extra', str(names_path)])

    # then
    assert calls == [(models.SourceKind.FACTORIAL, ['acme', 'extra'])]


def test_add_boards_command_without_a_source_stops():
    """Checks that a missing source is an error, not a silent empty run."""
    # when / then
    with pytest.raises(SystemExit):
        main_module.main(['add-boards', '--name', 'acme'])


def test_phone_server_command_starts_the_server(monkeypatch):
    """Checks that the long-running command goes to the server and does not take the run lock."""
    # given
    calls = []
    monkeypatch.setattr(main_module.phone_server, 'serve', lambda: calls.append('served'))

    # when
    main_module.main(['phone-server'])

    # then
    assert calls == ['served']


def test_project_descriptions_are_added_to_the_saved_answers(tmp_path, monkeypatch):
    """Checks that the projects file is a source of facts for the letter and the form answers, next to the answers."""
    # given
    shutil.copy(pathlib.Path(__file__).parent.parent / 'data' / 'profile.yaml', tmp_path / 'profile.yaml')
    (tmp_path / 'cv.md').write_text('# Jane', encoding='utf-8')
    (tmp_path / 'answers.md').write_text('# Application answers', encoding='utf-8')
    (tmp_path / 'projects.md').write_text('## Project details', encoding='utf-8')
    monkeypatch.setattr(settings, 'INPUTS_DIR', tmp_path)

    # when
    inputs = main_module.load_inputs()

    # then
    assert inputs.answers_text == '# Application answers\n\n## Project details'


def test_saved_answers_work_without_a_projects_file(tmp_path, monkeypatch):
    """Checks that the projects file is optional, so an older setup still runs."""
    # given
    shutil.copy(pathlib.Path(__file__).parent.parent / 'data' / 'profile.yaml', tmp_path / 'profile.yaml')
    (tmp_path / 'cv.md').write_text('# Jane', encoding='utf-8')
    (tmp_path / 'answers.md').write_text('# Application answers', encoding='utf-8')
    monkeypatch.setattr(settings, 'INPUTS_DIR', tmp_path)

    # when
    inputs = main_module.load_inputs()

    # then
    assert inputs.answers_text == '# Application answers'
