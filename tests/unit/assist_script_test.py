import os
import pathlib
import stat
import subprocess

import pytest

SCRIPT = pathlib.Path(__file__).parent.parent.parent / 'scripts' / 'assist.sh'

STUB = """#!/usr/bin/env bash
echo "$(basename "$0") $*" >> "$STUB_LOG"
if [ "$(basename "$0")" = ssh ] && [[ "$*" == *systemctl* ]]; then
  echo "$STUB_STATE"
fi
if [ "$(basename "$0")" = uv ]; then
  while [ $# -gt 0 ]; do
    if [ "$1" = --export ]; then echo '{"applications": []}' > "$2"; fi
    shift
  done
  echo "DATA_DIR=$DATA_DIR INPUTS_DIR=$INPUTS_DIR" >> "$STUB_LOG"
  exit "${STUB_UV_STATUS:-0}"
fi
"""


@pytest.fixture
def run_script(tmp_path):
    """Run a copy of the script with stub commands, so no server is reached and the real data folder is not touched."""
    (tmp_path / 'scripts').mkdir()
    (tmp_path / 'scripts' / 'assist.sh').write_text(SCRIPT.read_text(encoding='utf-8'), newline='\n', encoding='utf-8')
    stub_dir = tmp_path / 'stubs'
    stub_dir.mkdir()
    for name in ('ssh', 'scp', 'rsync', 'uv'):
        stub = stub_dir / name
        stub.write_text(STUB, newline='\n')
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / 'calls.log'

    def _run_script(server_state: str, uv_status: int = 0, server: str | None = 'my-server'):
        environment = {
            **os.environ,
            'STUB_LOG': 'calls.log',
            'STUB_STATE': server_state,
            'STUB_UV_STATUS': str(uv_status),
        }
        environment.pop('ASSIST_SERVER', None)
        if server is not None:
            environment['ASSIST_SERVER'] = server
        # Git Bash prepends its own utilities on startup. Put stubs first inside the shell and fail closed.
        command = """
export PATH="$PWD/stubs:$PATH"
for tool in ssh scp rsync uv; do
  [[ "$(command -v "$tool")" == "$PWD/stubs/$tool" ]] || exit 99
done
exec bash scripts/assist.sh --limit 2
"""
        result = subprocess.run(['bash', '-c', command], cwd=tmp_path, env=environment, capture_output=True, text=True)
        calls = log.read_text().splitlines() if log.exists() else []
        return result, calls

    return _run_script


@pytest.mark.parametrize('state', ['active', 'activating'])
def test_script_stops_without_copying_while_the_server_run_is_active(run_script, state):
    """Checks that the laptop never copies a database that the server is writing."""
    # when
    result, calls = run_script(server_state=state)

    # then
    assert result.returncode == 1
    assert [call for call in calls if call.startswith(('rsync', 'uv', 'scp'))] == []


def test_script_copies_down_runs_the_assist_on_the_copy_and_sends_the_records_up(run_script):
    """Checks the order of the steps and the folders that the assist command gets."""
    # when
    result, calls = run_script(server_state='inactive')

    # then
    assert result.returncode == 0, result.stderr
    kinds = [call.split()[0] for call in calls if not call.startswith('DATA_DIR')]
    assert kinds == ['ssh', 'rsync', 'rsync', 'uv', 'scp', 'ssh']
    assert 'DATA_DIR=data/assist INPUTS_DIR=data' in calls
    assert 'uv run python -m job_autoapply assist --export data/assist/export.json --limit 2' in calls
    assert 'sudo -u jobs .venv/bin/python -m job_autoapply import-applications' in calls[-1]
    assert 'my-server:/opt/job-autoapply/data/state.sqlite3' in calls[1]


def test_script_stops_without_a_server_setting(run_script):
    """Checks that the script names no default host and does nothing until the host is set."""
    # when
    result, calls = run_script(server_state='inactive', server=None)

    # then
    assert result.returncode != 0
    assert 'ASSIST_SERVER' in result.stderr
    assert calls == []


def test_script_uses_the_server_from_the_environment(run_script):
    """Checks that the host is a setting."""
    # when
    _, calls = run_script(server_state='inactive', server='my-host')

    # then
    assert calls[0].startswith('ssh my-host systemctl')


def test_script_sends_the_records_up_even_when_the_assist_ends_with_an_error(run_script):
    """Checks that a form sent before a crash or Ctrl-C is still reported to the server."""
    # when
    result, calls = run_script(server_state='inactive', uv_status=130)

    # then
    assert result.returncode == 130
    assert calls[-1].startswith('ssh') and 'import-applications' in calls[-1]
