"""Start a relocated packaged RobotControl on a port nobody else holds, and prove it answers.

Used by packaged_viewer_smoke.py, packaged_walkthrough.py, packaged_database_smoke.py and
packaged_shutdown_check.py.
PACKAGED_E2E_PORT overrides each check's port (default 8017; the database smoke 8018), so
two worktrees can run packaged checks at once, for example $env:PACKAGED_E2E_PORT='8027'.

The app is identified by the process that owns the listening socket: /health carries no
identity, and no production route is added for tests. Failure cases:
- the port is already in use (another worktree's app or any other program): refuse before
  starting, naming the PID and program, and send it nothing;
- another process starts listening on the port while ours starts: refuse;
- ours exits, or does not listen within the time limit: refuse with its exit code.
Each caller stops only the process it started (in its finally block); nothing here stops
or calls a shutdown route on a server it did not start.
"""
from contextlib import contextmanager
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request
from unittest.mock import patch

import psutil


@contextmanager
def isolated_install(candidate, prefix, folder_name):
    """Keep the test SQL port exclusively bound, without a listener, through shutdown."""
    output = Path(__file__).resolve().parents[2] / 'test-output'
    with tempfile.TemporaryDirectory(prefix=prefix, dir=output) as temp, socket.socket() as reservation:
        relocated = Path(temp) / folder_name
        shutil.copytree(candidate, relocated, ignore=shutil.ignore_patterns('data'))
        reservation.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        reservation.bind(('127.0.0.1', 0))
        target = dict(server=f'127.0.0.1,{reservation.getsockname()[1]}',
                      database='rc_packaged_' + secrets.token_hex(12))
        folder = relocated / 'data/config'
        folder.mkdir(parents=True)
        (folder / 'built-in-connection.json').write_text(json.dumps(target), encoding='utf-8')
        yield relocated, target


def disable_automation(relocated):
    config = relocated / "data/config"
    config.mkdir(parents=True, exist_ok=True)
    (config / "lab-settings.json").write_text(json.dumps({
        "automatic_recording": "Off", "scheduler_start_delay": "Off",
    }), encoding="utf-8")


def seed_auth_storage(relocated, username, password):
    from backend.e2e.auth_fixture import seed_admin
    from backend.services.auth import _key_file
    from backend.services.auth_database import AuthDatabase
    from backend.utils.data_paths import get_path_manager

    data = relocated / "data"
    with patch.multiple(get_path_manager(), data_path=data, config_path=data / "config"):
        seed_admin(AuthDatabase(), username, password)
        _key_file()


def check_sql_target(request, token, target):
    failure = "the app's built-in SQL target is not the test target"
    try:
        entry = request('/api/monitoring/databases', token=token)['data']['built_in']
        observed = {key: entry[key] for key in ('id', 'server', 'database', 'state')}
    except Exception as error:
        raise AssertionError(f'{failure}: {error}') from error
    if observed != dict(target, id='built-in', state='failed'):
        raise AssertionError(f'{failure}: expected {target} to be disconnected, got {observed}')


def port(default):
    value = os.environ.get('PACKAGED_E2E_PORT')
    if not value:
        return default
    if not value.isdigit() or not 1024 <= int(value) <= 65535:
        raise SystemExit(f'PACKAGED_E2E_PORT={value!r} is not a port number between 1024 and 65535.')
    return int(value)


def _listeners(number):
    return {c.pid for c in psutil.net_connections('tcp')
            if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == number}


def _describe(pids):
    names = []
    for pid in sorted(pids):
        try:
            names.append(f'PID {pid} ({psutil.Process(pid).exe()})')
        except (psutil.Error, OSError):
            names.append(f'PID {pid}')
    return ', '.join(names) or 'an unidentified process'


def _refuse(message, number):
    raise SystemExit(f'{message} This check tests only an app it started, so it stopped without '
                     f'sending that server anything. Stop that program, or choose a free port, '
                     f"for example $env:PACKAGED_E2E_PORT='{number + 10}'.")


def launch(relocated, environment, number):
    """Start the relocated executable after confirming nothing holds the port."""
    holders = _listeners(number)
    if not holders:
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind(('127.0.0.1', number))
            except OSError as error:
                _refuse(f'Port {number} is already in use ({error.strerror}).', number)
    else:
        _refuse(f'Port {number} is already in use by {_describe(holders)}.', number)
    return subprocess.Popen([str(relocated / 'RobotControl.exe'), '--host', '127.0.0.1', '--port', str(number)], cwd=relocated, env=environment, creationflags=subprocess.CREATE_NO_WINDOW)


def wait_until_serving(process, number, health, seconds=90):
    """Return once only `process` listens on the port and its /health answers.

    No request is sent until the listening socket is shown to be ours."""
    deadline = time.monotonic() + seconds
    while True:
        holders = _listeners(number)
        if holders - {process.pid}:
            _refuse(f'Port {number} was taken by {_describe(holders - {process.pid})} while RobotControl '
                    f'(PID {process.pid}) was starting.', number)
        if process.pid in holders:
            break
        if process.poll() is not None:
            raise SystemExit(f'RobotControl (PID {process.pid}) exited with code {process.returncode} '
                             f'before listening on port {number}.')
        if time.monotonic() > deadline:
            raise SystemExit(f'RobotControl (PID {process.pid}) did not listen on port {number} within {seconds} s.')
        time.sleep(.5)
    while True:
        try:
            return health()
        except Exception:
            if process.poll() is not None or time.monotonic() > deadline:
                raise
            time.sleep(.5)


def sign_in(number, username, password):
    """Sign in like the page (the request header) and return the rc_access cookie's token for Bearer use."""
    req = urllib.request.Request(f'http://127.0.0.1:{number}/api/auth/login',
                                 data=json.dumps(dict(username=username, password=password)).encode(),
                                 headers={'Content-Type': 'application/json', 'X-Requested-With': 'RobotControl'})
    cookies = SimpleCookie()
    with urllib.request.urlopen(req, timeout=30) as response:
        for header in response.headers.get_all('Set-Cookie') or []:
            cookies.load(header)
    return cookies['rc_access'].value
