"""Read-only PyHSL boundary check: real HTTP socket, discovery files and SQLite.

Failure cases:
1. Missing folder/file or malformed discovery: reason, no email or crash.
2. Instance mismatch: unavailable, no token sent.
3. Non-loopback URL: refused, no token sent (including redirects).
4. Token/bootstrap never appear in logs, exceptions, replies or emails.
5. Hung Run Control: cached HTTP status responds immediately; reads unknown, not closed; stale at 60 seconds.
6. Failed run: one email across polls and restart with the same SQLite database.
7. The run that left the deck uncleared sends one alert. Failed clearance reads
   leave current/last run data and failure alerts available.
8. Completed/stopped with a clear deck: no email.
9. Unknown status: raw, non-terminal, no success or email.
10. Runs older than 24 hours: no email.
11. HTTP 401: unknown with a reason.
12. A deck confirmation is visible on the next poll even when run history is unchanged.
13. Monitor status exposes the optional error summary. Failure mail uses it when present,
    keeps a different full error for troubleshooting, and falls back to the older error field.

Run with PYTHONPATH set to the checkout. No installed PyHSL or Hamilton is used.
"""
import io
import json
import logging
import tempfile
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from backend.api import pyhsl
from backend.services.auth import get_current_user
from backend.services.pyhsl_client import PyHslClient, PyHslError, PyHslRefusal
from backend.services.pyhsl_monitor import PyHslMonitor
from backend.services.scheduling.sqlite_database import SQLiteSchedulingDatabase


class RunControl(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        s = self.server
        s.requests.append((self.path, self.headers.get('Authorization')))
        if self.path.endswith('/health'):
            code, body = 200, {'instance_id': s.instance_id}
        else:
            s.entered.set()
            s.release.wait(4)
            code = s.code
            if self.path == '/api/v1/runs':
                body = {'runs': s.runs}
            elif self.path == '/api/v1/deck-clear':
                code, body = s.deck_clear_code or code, s.deck_clear
            else:
                code, body = 404, {}
            if code != 200:
                body = {'error': s.refusal if code == 409 else 'Denied'}
        data = json.dumps(body).encode()
        self.send_response(code)
        if code == 302:
            self.send_header('Location', 'http://example.invalid/')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass


class Email:
    last_error = None

    def __init__(self):
        self.messages = []

    def get_manual_recovery_recipients(self):
        return ['recovery@example.invalid']

    def send(self, subject, body, **options):
        self.messages.append((subject, body, options))
        return True


def run():
    logs = io.StringIO()
    handler = logging.StreamHandler(logs)
    logging.getLogger().addHandler(handler)
    try:
        with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(('127.0.0.1', 0), RunControl) as server:
            server.instance_id, server.code = 'fixture-instance', 200
            server.refusal = 'Run refused'
            server.requests, server.runs = [], []
            clear_mark = dict(schema=1, clear=True, run_id=None, at='2026-12-01T12:00:00+00:00')
            server.deck_clear_code, server.deck_clear = None, clear_mark
            server.entered, server.release = threading.Event(), threading.Event()
            server.release.set()
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            root = Path(folder)
            app_dir = root / 'data' / 'sessions' / 'app'
            db = SQLiteSchedulingDatabase(str(root / 'notifications.db'))
            email = Email()
            client = PyHslClient(timeout=0.5)
            monitor = PyHslMonitor(client, email=email)
            def discover(**changes):
                app_dir.mkdir(parents=True, exist_ok=True)
                values = {'url': f'http://127.0.0.1:{server.server_port}',
                          'instance_id': 'fixture-instance', 'bootstrap': 'BOOTSTRAP-SECRET'}
                values.update(changes)
                (app_dir / 'instance.json').write_text(json.dumps(values))
                (app_dir / 'machine-token').write_text('MACHINE-SECRET')
            def row(status, run_id='run', days=0):
                return dict(run_id=run_id, protocol='Fixture', status=status, mode='simulation',
                            completed_count=0, error=None, origin='manual',
                            created_at=(datetime.now() - timedelta(days=days)).isoformat())
            (root / 'current.json').write_text(json.dumps({'data': str(root / 'data')}))
            with (patch('backend.services.pyhsl_client.PYHSL_INSTALL', root),
                  patch('backend.services.scheduling.get_scheduling_database_manager', return_value=db)):
                monitor.poll()
                assert monitor.status()['state'] == 'not_running'
                assert monitor.status()['last_run'] is None
                app_dir.mkdir(parents=True)
                monitor.poll()
                (app_dir / 'instance.json').write_text('{bad')
                monitor.poll()
                assert monitor.status()['state'] == 'unknown' and not email.messages
                discover(instance_id='stale')
                monitor.poll()
                assert monitor.status()['state'] == 'not_running'
                assert all(auth is None for _, auth in server.requests)
                before = len(server.requests)
                for url in ['http://example.invalid', 'https://127.0.0.1', 'http://127.0.0.1@evil.invalid']:
                    discover(url=url)
                    monitor.poll()
                    assert monitor.status()['state'] == 'unknown'
                assert len(server.requests) == before
                discover()
                monitor.poll()
                assert monitor.status()['state'] == 'running' and monitor.status()['last_run'] is None
                summary = 'The transfer failed.'
                error = 'Transfer failed\nTraceback detail'
                server.runs = [dict(row('failed'), error_summary=summary, error=error)]
                for _ in range(2):
                    monitor.poll()
                monitor = PyHslMonitor(client, email=email)
                monitor.poll()
                assert len(email.messages) == 1
                body = email.messages[0][1]
                assert any(line.split() == ['Error:', *summary.split()] for line in body.splitlines())
                assert body.count('Full error: ' + error) == 1
                assert db.get_notification_logs()[0].execution_id == 'run'
                for status in ['outcome_unknown', 'reconciliation_required']:
                    server.runs = [dict(row(status, status), error='Legacy failure')]
                    monitor.poll(); monitor.poll()
                    assert 'Legacy failure' in email.messages[-1][1] and 'Full error:' not in email.messages[-1][1]
                assert len(email.messages) == 3
                blocked_id = 'a' * 32
                blocked_mark = dict(clear_mark, clear=False, run_id=blocked_id)
                server.runs = [row('running', blocked_id)]
                server.deck_clear = blocked_mark
                monitor.poll()
                assert monitor.status()['run']['run_id'] == blocked_id and len(email.messages) == 3
                assert monitor.status()['deck_clear']['clear'] is False
                assert not monitor.status()['reviews']['blocked']
                server.runs = [row('failed', blocked_id)]
                monitor.poll(); monitor.poll()
                assert len(email.messages) == 5
                assert monitor.status()['deck_clear'] == dict(clear=False, run_id=blocked_id)
                assert monitor.status()['reviews'] == dict(known=True, blocked=True, run_ids=[blocked_id])
                assert 'confirm the deck is clear in Run Control' in email.messages[-1][1]
                server.deck_clear_code = 503
                server.runs = [row('running', 'b' * 32), row('failed', 'failure-without-mark')]
                monitor.poll()
                assert monitor.status()['deck_clear']['clear'] is None
                assert not monitor.status()['reviews']['known']
                assert monitor.status()['run']['run_id'] == 'b' * 32
                assert monitor.status()['last_run']['run_id'] == 'failure-without-mark'
                assert len(email.messages) == 6
                server.deck_clear_code, server.deck_clear = None, clear_mark
                server.runs = [row('completed', 'complete', 1), row('stopped', 'stop'), row('failed', 'old', 2)]
                monitor.poll()
                assert len(email.messages) == 6 and monitor.status()['run'] is None
                assert monitor.status()['last_run'] == dict(server.runs[1], error_summary=None)
                server.runs = [row('future_status', 'future')]
                monitor.poll()
                assert monitor.status()['run']['status'] == 'future_status'
                assert monitor.status()['run']['error_summary'] is None
                assert monitor.status()['state'] == 'running' and len(email.messages) == 6
                server.runs = [dict(row('running'), error='MACHINE-SECRET', error_summary=summary)]
                monitor.poll()
                assert monitor.status()['run']['error'] == '[redacted]'
                assert monitor.status()['run']['error_summary'] == summary
                server.code = 401
                monitor.poll()
                assert monitor.status()['state'] == 'unknown' and '401' in monitor.status()['reason']
                assert monitor.status()['last_run'] is None
                server.code = 409
                try:
                    client.get('/runs')
                    raise AssertionError('expected refusal')
                except PyHslRefusal as exc:
                    assert str(exc) == 'Run refused'
                server.refusal = 'Refused MACHINE-SECRET'
                try:
                    client.get('/runs')
                    raise AssertionError('expected refusal')
                except PyHslRefusal as exc:
                    assert str(exc) == 'Refused [redacted]'
                server.code = 302
                try:
                    client.get('/runs')
                    raise AssertionError('expected redirect refusal')
                except PyHslError:
                    pass
                server.code = 200
                for status in ['starting', 'paused', 'waiting_for_input', 'waiting_for_next', 'closing', 'finalizing']:
                    server.runs = [row(status)]
                    monitor.poll()
                    assert monitor.status()['state'] == 'running'
                server.runs = [row('running')]
                monitor.poll()
                assert monitor.status()['state'] == 'running'
                app = FastAPI()
                app.include_router(pyhsl.router)
                app.dependency_overrides[get_current_user] = lambda: {'role': 'viewer'}
                server.entered.clear(); server.release.clear()
                polling = threading.Thread(target=monitor.poll)
                polling.start()
                assert server.entered.wait(2)
                with patch.object(pyhsl, 'get_pyhsl_monitor', return_value=monitor), TestClient(app, client=('192.0.2.1', 1234)) as http:
                    started = time.monotonic()
                    response = http.get('/api/pyhsl/status')
                    assert response.status_code == 200 and time.monotonic() - started < 0.3
                    assert response.json()['last_run'] == response.json()['run'] == dict(server.runs[0], error_summary=None)
                    with patch('backend.services.pyhsl_monitor.time.monotonic', return_value=time.monotonic() + 61):
                        stale = http.get('/api/pyhsl/status').json()
                    assert stale['state'] != 'running' and stale['deck_clear']['clear'] is None
                    assert not stale['reviews']['known']
                    assert stale['last_run'] is None
                polling.join(2)
                assert not polling.is_alive() and monitor.status()['state'] == 'unknown'
                server.release.set()
                server.entered.clear()
                server.runs = [row('completed', run_id=blocked_id),
                               dict(run_id='c' * 32, status='unreadable', damaged=True, created_at=None)]
                server.deck_clear = blocked_mark
                monitor.poll()
                assert monitor.status()['deck_clear']['clear'] is False
                reads = sum(path == '/api/v1/deck-clear' for path, _ in server.requests)
                server.deck_clear = clear_mark
                monitor.poll()
                assert sum(path == '/api/v1/deck-clear' for path, _ in server.requests) == reads + 1
                assert monitor.status()['deck_clear']['clear'] is True
                assert monitor.status()['run'] is None and monitor.status()['last_run']['run_id'] == blocked_id
                monitor.start()
                assert server.entered.wait(2)
                monitor.stop()
                assert not monitor._thread.is_alive()
                exposed = logs.getvalue() + repr(email.messages) + repr(monitor.status()) + response.text
                assert 'MACHINE-SECRET' not in exposed and 'BOOTSTRAP-SECRET' not in exposed
            server.shutdown()
        print('PyHSL HTTP/SQLite check: all failure cases passed.')
    finally:
        logging.getLogger().removeHandler(handler)


if __name__ == '__main__':
    run()
