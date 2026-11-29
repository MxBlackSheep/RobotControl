"""Scheduled PyHSL boundary check: real SQLite, scheduler worker and HTTP socket.

Run with PYTHONPATH set to the worktree:
    uv run --locked python backend/e2e/pyhsl_runner_check.py

Failure cases (Run Control reply shapes recorded in Simulation, 9 November 2026):
1. Completed: once off, interval advances; request_id is execution ID, mode sent.
2. A real 20-second POST leaves edits and status reads responsive.
3. Lost reply: adopt the run without another POST or database preparation.
4. Every status/review/refusal outcome; error wording cannot classify an abort.
   When history and mail show the summary, the saved receipt keeps any distinct full error.
5. Acknowledge refuses review, an active or unreadable review list, then succeeds.
6. Unavailable waits in place and alerts once at 180 seconds; VENUS behind it waits
   until PyHSL finishes. Active/review/unknown gates and a locked store keep the worker alive.
7. Changed revision holds before preparation or POST.
8. Restart with run_id follows once, no legacy observation or duplicate email.
9. Restart without run_id adopts a match, resends within five minutes, otherwise
   holds; no second preparation, including a crash before the request was saved.
   A saved refusal survives interrupted finalization without resending the POST.
10. Changed instance_id is rediscovered; outcome_unknown holds the queue.
    An archived/unknown run fails, holds and alerts aborted instead of following forever.
    Preparation failure reports execution_failed immediately with a recovery hold.
11. Unknown status keeps following, never success; silence never means finished.
12. VENUS keeps its Simulation Mode gate; old SQLite rows migrate as venus.
13. Save refuses disallowed modes, cleanup, unimported or closed Run Control;
    updates keep omitted fields and revalidate; local admin/user Validate only.
14. Maintenance and database writes refuse while PyHSL is active.
15. Token absent from logs, execution rows, replies and emails; machine runs do
    not generate the monitor's independent alerts.
16. Remote admin/user reads preserve deck and run bodies; journal route is gone.
    Invalid IDs, viewers and unknown roles make no request. Monitor script is read
    without a token after instance verification, served as text/plain with nosniff,
    and bounded (502 on overflow). Reports remain sandboxed and bounded. Closed,
    refused and timed-out reads return 503, 404 and 504; no review list is read.
17. A timed-out Start adopts the run without another POST or preparation;
    review list reads use 30 seconds and a monitor timeout stays unknown.
18. Fresh Start expires after five minutes, adopting a match or holding even offline.
19. Validate losing Run Control waits without preparation or Start, then recovers or holds.
20. Catalog reads Run Control's `protocols` list and leaves out problem and unattended=false entries; closed gives 503 with its reason.
21. Test PyHSL saves and reloads, dispatch sends test; VENUS refuses test with 400.
22. ManagedHost paths identify PyHSL with/without a cached protocol; other paths are VENUS.
23. Start never reaches Run Control: maintenance during the outage blocks the
    resend, fails and holds with the existing alert, leaving maintenance on.
    A lost reply with a created run adopts, records run_id and follows despite
    maintenance or busy HxRun, without another POST or refusal.
24. Restart with maintenance adopts and follows a matching run; no match fails
    with a hold and alert without sending Start.
25. Maintenance during database preparation blocks the first Start with a hold
    and alert; the occurrence is consumed and maintenance stays on.
26. A failed receipt save keeps running ownership; resume finishes the same interval
    occurrence with one Start and preparation, without queuing another occurrence.
27. VENUS stays queued during a Run review, active run, unreadable or stale reading,
    or unknown review state. A clear live reading permits launch.
28. A review appearing immediately before HxRun prevents regular and late-start cleanup launches.

29. Closed with an open review waits, then starts once after clearance. Missing, empty,
    locked, malformed or wrong-shaped lists wait, including an entry without a reasons list.
30. Unknown install permits launch. Invalid install metadata or a missing data folder waits.
31. Answering with a mismatched identity or unreadable token waits even with a clear file.

Only the Run Control service, database package, process and email boundaries are
fixtures. No installed PyHSL, Hamilton, SQL Server or instrument is accessed.
"""
from contextlib import contextmanager, ExitStack
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import asyncio
import io
import json
import logging
import os
from pathlib import Path
import socket
import tempfile
from threading import Event, Thread
import time
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from backend.e2e.failed_occurrence_check import Fixture
from backend.models import JobExecution, TimeoutConfig
from backend.services.pyhsl_client import PyHslClient, PyHslTimeout, PyHslUnavailable
from backend.services.pyhsl_monitor import PyHslMonitor
from backend.services.scheduling import scheduler_engine as se
from backend.services.sqlite_safety import SafetyConflict


TOKEN = 'FIXTURE-MACHINE-TOKEN'


class RunControl(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_GET(self):
        s = self.server
        if self.path == '/api/v1/health':
            return self.reply(200, {'instance_id': s.instance_id})
        if s.unreachable:
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        if self.path == '/monitor.js':
            assert self.headers.get('Authorization') is None
            return self.reply(200, s.monitor_script)
        assert self.headers['Authorization'] == 'Bearer ' + TOKEN
        if self.path == '/api/v1/deck':
            return self.reply(200, s.deck)
        if self.path == '/api/v1/catalog':
            return self.reply(200, {'protocols': s.catalog, 'modes': ['simulation', 'test', 'real'], 'venus_simulator_mode': 1})
        if self.path == '/api/v1/runs':
            return self.reply(200, {'runs': [dict(run_id=k, session_id=v.get('session_id'), protocol='fixture',
                created_at=v['created_at'], status=v['status'], origin='machine', mode='simulation',
                error=v['error'], completed_count=0) for k, v in s.runs.items()]})
        if self.path == '/api/v1/reviews':
            if s.truncate_reviews:
                self.send_response(200)
                self.send_header('Content-Length', '100')
                self.end_headers()
                self.wfile.write(b'{"cases":')
                return
            return self.reply(200, s.reviews)
        if self.path.endswith('/report'):
            return self.reply(200, s.report)
        run_id = self.path.removeprefix('/api/v1/runs/')
        if run_id not in s.runs or s.run_refused:
            return self.reply(409, {'error': 'Run unavailable ' + TOKEN})
        return self.reply(200, s.runs[run_id])

    def do_POST(self):
        s = self.server
        assert self.headers['Authorization'] == 'Bearer ' + TOKEN
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/api/v1/validate':
            if s.validate_code != 200:
                return self.reply(s.validate_code, {'error': s.error})
            return self.reply(200, {'protocol': {'id': data['protocol_id'], 'revision': s.revision,
                'parameters': {'round': {'label': 'Round', 'type': 'choice', 'default': 'first',
                    'choices': ['first', 'second']}}}, 'mode': data['mode'], 'parameters': data['parameters']})
        assert self.path == '/api/v1/runs', 'No run controls are permitted'
        s.posts.append(data)
        s.entered.set()
        if s.delay:
            time.sleep(s.delay)
        if s.start_code != 200:
            return self.reply(s.start_code, {'error': s.error})
        run_id = 'fixture-run'
        if not s.runs:
            s.runs[run_id] = dict(run_id=run_id, status=s.outcome, host_status='closed',
                created_at=datetime.now().isoformat(), error=s.error, mode=data['mode'],
                configuration={'request_id': data['request_id']})
            if s.error_summary is not None:
                s.runs[run_id]['error_summary'] = s.error_summary
        if s.lose_reply:
            s.lose_reply = False
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        if s.timeout_reply:
            s.timeout_reply = False
            time.sleep(.2)
        self.reply(200, s.runs[run_id])


def until(predicate, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(.01)
    raise AssertionError('Boundary check did not reach the expected state')


@contextmanager
def fixture(*, allow_venus=False):
    with tempfile.TemporaryDirectory() as folder, ExitStack() as stack:
        root = Path(folder)
        f = Fixture(root, stack)
        server = ThreadingHTTPServer(('127.0.0.1', 0), RunControl)
        server.instance_id, server.revision = 'instance-one', 'revision-one'
        server.validate_code = server.start_code = 200
        server.error, server.outcome = 'abort; stopped by user ' + TOKEN, 'completed'
        server.error_summary = None
        server.runs, server.posts = {}, []
        server.catalog = []
        server.reviews = dict(cases=[], blocked=False, active=False)
        server.truncate_reviews = False
        server.delay, server.lose_reply, server.unreachable = 0, False, False
        server.timeout_reply = server.run_refused = False
        server.report = b'<html><script>alert(1)</script>FIXTURE-MACHINE-TOKEN</html>'
        server.monitor_script = b'window.PyHSLMonitor = {mount() {}};'
        server.deck = dict(slots=[dict(id='fixture', position=[1, 2, 3])], extra={'preserved': True})
        server.entered = Event()
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        # These are disposable stand-in discovery files, never the real sessions.
        app_dir = root / 'data' / 'sessions' / 'app'
        app_dir.mkdir(parents=True)
        def discover():
            (app_dir / 'instance.json').write_text(json.dumps(dict(
                url=f'http://127.0.0.1:{server.server_port}', instance_id=server.instance_id)))
            (app_dir / 'machine-token').write_text(TOKEN)
        discover()
        client = PyHslClient(root / 'data', timeout=.5)
        monitor = PyHslMonitor(client)
        stack.enter_context(patch('backend.services.pyhsl_monitor.get_pyhsl_monitor', return_value=monitor))
        stack.enter_context(patch('backend.services.pyhsl_client.PyHslClient', return_value=client))
        # Fixture always replaces Popen; most checks should not reach VENUS at all.
        if not allow_venus:
            stack.enter_context(patch('backend.services.scheduling.experiment_executor.ExperimentExecutor.execute_experiment',
                                      side_effect=AssertionError('VENUS must not run')))
        stack.enter_context(patch.object(monitor, '_alert', side_effect=AssertionError('Machine alert duplicated')))
        f.engine.pyhsl_runner.client = client
        f.server, f.client, f.monitor, f.discover, f.app_dir = server, client, monitor, discover, app_dir
        f.engine.config.check_interval_seconds = .05
        f.engine.pyhsl_runner.poll_seconds = .02
        monitor.poll()
        f.engine._running = True
        worker = Thread(target=f.engine._job_worker_loop, daemon=True)
        worker.start()
        f.worker = worker
        try:
            yield f
        finally:
            f.engine._running = False
            f.engine._stop_event.set()
            f.engine._job_queue.put(None)
            worker.join(25)
            if f.engine._scheduler_thread:
                f.engine._scheduler_thread.join(3)
            f.worker.join(3)
            server.shutdown()
            server.server_close()
            thread.join(2)
            assert not worker.is_alive()


def schedule(f, kind='once', **kwargs):
    return f.schedule(kind, runner='pyhsl', protocol_id='fixture', protocol_revision='revision-one',
        parameters={'round': 'first'}, mode='simulation', **kwargs)


def dispatch(f, s):
    f.engine._process_due_job(s, f.now)
    until(lambda: bool(f.storage.get_execution_history(s.schedule_id)))
    return f.storage.get_execution_history(s.schedule_id)[0]['execution_id']


def finished(f, execution_id):
    until(lambda: f.engine.run_log_monitor.store.execution(execution_id).status in {'completed', 'failed'})
    until(lambda: not f.engine._owned_execution_ids)
    return f.engine.run_log_monitor.store.execution(execution_id)


def outcomes():
    rows = [('completed', False, 'completed', False, None),
            ('completed', True, 'completed', True, 'pyhsl_review_required'),
            ('failed', False, 'failed', False, 'execution_failed'),
            ('stopped', False, 'failed', False, 'execution_failed'),
            ('failed', True, 'failed', True, 'pyhsl_review_required'),
            ('stopped', True, 'failed', True, 'pyhsl_review_required'),
            ('outcome_unknown', False, 'failed', True, 'aborted'),
            ('reconciliation_required', False, 'failed', True, 'aborted')]
    for outcome, review, status, hold, trigger in rows:
        with fixture() as f:
            s = schedule(f)
            f.server.outcome = outcome
            if outcome == 'failed':
                f.server.error_summary = 'The transfer failed.'
            if review:
                f.server.reviews = dict(active=False, blocked=True,
                    cases=[dict(run_id='fixture-run', requires_review=True)])
            # Gate reading is from before the scheduled run started.
            eid = dispatch(f, s)
            e = finished(f, eid)
            saved = f.storage.get_schedule_by_id(s.schedule_id)
            assert e.status == status and saved.recovery_required == hold and not saved.is_active
            assert [x[0] for x in f.sent] == ([trigger] if trigger else [])
            if trigger == 'execution_failed':
                full_error = f.server.error.replace(TOKEN, '[redacted]')
                expected = f.server.error_summary or full_error
                assert e.error_message == expected and expected in f.sent[0][2].text()
            if trigger == 'execution_failed' and expected != full_error:
                assert e.pyhsl['error'] == full_error
            else:
                assert 'error' not in e.pyhsl
            if review:
                assert e.error_message == 'PyHSL run fixture-run needs a Run review in Run Control'
            assert f.server.posts[0]['request_id'] == eid
            assert f.server.posts[0]['mode'] == 'simulation'
            assert f.prepared == [eid] and not f.launched
            f.monitor.poll()
            assert TOKEN not in json.dumps(e.to_dict()) + repr(f.sent)
    with fixture() as f:
        s = schedule(f, 'interval', interval_hours=6)
        finished(f, dispatch(f, s))
        saved = f.storage.get_schedule_by_id(s.schedule_id)
        assert saved.is_active and saved.start_time > f.now
    for code in (409, 422, 500):
        with fixture() as f:
            s = schedule(f)
            f.server.start_code = code
            e = finished(f, dispatch(f, s))
            assert e.status == 'failed' and f.storage.get_schedule_by_id(s.schedule_id).recovery_required
            assert f.sent[0][0] == 'execution_failed'
            if code == 409:
                assert e.error_message == f.server.error.replace(TOKEN, '[redacted]')
    for reviews in ({'active': True, 'blocked': False, 'cases': []}, {'active': False}):
        with fixture() as f:
            s = schedule(f)
            f.server.reviews = reviews
            f.engine.pyhsl_runner.review_seconds = .05
            e = finished(f, dispatch(f, s))
            assert e.status == 'failed' and f.sent[0][0] == 'aborted'
            assert f.storage.get_schedule_by_id(s.schedule_id).recovery_required


def slow_and_lost():
    with fixture() as f:
        s = schedule(f)
        f.server.delay = 20
        eid = dispatch(f, s)
        assert f.server.entered.wait(3)
        start = time.monotonic()
        f.engine.get_status()
        assert f.save(f.storage.get_schedule_by_id(s.schedule_id)) == 200
        assert time.monotonic() - start < 2, 'POST held a scheduler or SQLite lock'
        assert f.engine.run_log_monitor.store.execution(eid).status == 'running'
        e = finished_after_slow(f, eid)
        assert e.status == 'completed'
    with fixture() as f:
        s = schedule(f)
        f.server.lose_reply = True
        e = finished(f, dispatch(f, s))
        assert e.status == 'completed' and e.pyhsl['run_id'] == 'fixture-run'
        assert len(f.server.posts) == 1
        assert len(f.server.runs) == len(f.prepared) == 1


def finished_after_slow(f, eid):
    until(lambda: f.engine.run_log_monitor.store.execution(eid).status == 'completed', timeout=25)
    return finished(f, eid)


def runner_failures():
    with fixture() as f:
        s = schedule(f)
        f.server.timeout_reply = True
        post = f.client.post
        def short_start(path, data, **kwargs):
            return post(path, data, timeout=.05 if path == '/runs' else 60)
        with patch.object(f.client, 'post', side_effect=short_start), patch.object(f.client, 'get', wraps=f.client.get) as get:
            e = finished(f, dispatch(f, s))
            assert e.status == 'completed' and e.pyhsl['run_id'] == 'fixture-run'
            assert len(f.server.posts) == 1
            assert len(f.prepared) == len(f.server.runs) == 1
            f.engine.pyhsl_runner.acknowledge(s.schedule_id)
            assert all(c.kwargs.get('timeout') == 30 for c in get.call_args_list if c.args[0] == '/reviews')
        with patch.object(f.client, 'get', side_effect=PyHslTimeout('PyHSL did not answer in time')):
            f.monitor.poll()
            assert f.monitor.status()['state'] == 'unknown'
    with fixture() as f:
        s = schedule(f)
        f.server.run_refused = True
        e = finished(f, dispatch(f, s))
        assert e.status == 'failed' and f.sent[0][0] == 'aborted'
        assert f.storage.get_schedule_by_id(s.schedule_id).recovery_required
    for error in (RuntimeError('Preparation failed'), SafetyConflict('Safety changed')):
        with fixture() as f:
            s = schedule(f)
            with patch('backend.services.scheduling.pyhsl_runner.PreExecutionPipeline.prepare', side_effect=error):
                e = finished(f, dispatch(f, s))
            assert e.status == 'failed' and e.error_message == str(error)
            assert f.sent[0][0] == 'execution_failed' and not f.server.posts
            assert f.storage.get_schedule_by_id(s.schedule_id).recovery_required
            assert f.sent[0][1]['schedule_active'] is False


def maintenance_before_start():
    for during_preparation in (False, True):
        with fixture() as f:
            s = schedule(f)
            def enable_maintenance():
                f.storage.set_hxrun_maintenance_state(True, 'Fixture maintenance', 'fixture')
            if during_preparation:
                f.after_prepare = enable_maintenance
            post = f.client.post
            waits = []
            def start(path, data, **kwargs):
                if path == '/runs' and (not waits or f.server.unreachable):
                    raise PyHslUnavailable('Start never reached Run Control')
                return post(path, data, **kwargs)
            def wait():
                waits.append(True)
                if len(waits) == 1:
                    f.server.unreachable = True
                else:
                    enable_maintenance()
                    f.server.unreachable = False
                return False
            with patch.object(f.client, 'post', side_effect=start) as calls, \
                    patch.object(f.engine.pyhsl_runner, '_wait', side_effect=wait):
                e = finished(f, dispatch(f, s))
            assert not f.server.posts and not f.server.runs
            assert len([c for c in calls.call_args_list if c.args[0] == '/runs']) == int(not during_preparation)
            assert len(waits) == (0 if during_preparation else 2)
            assert f.prepared == [e.execution_id]
            assert e.status == 'failed' and e.error_message == 'HxRun maintenance is enabled'
            saved = f.storage.get_schedule_by_id(s.schedule_id)
            assert saved.recovery_required and not saved.is_active
            assert [x[0] for x in f.sent] == ['execution_failed']
            assert f.sent[0][1]['schedule_active'] is False
            assert f.storage.get_hxrun_maintenance_state().enabled

    for maintenance in (True, False):
        with fixture() as f:
            s = schedule(f)
            f.server.lose_reply = True
            f.server.outcome = 'running'
            waits = []
            def wait():
                waits.append(True)
                if len(waits) == 1:
                    f.server.unreachable = True
                elif len(waits) == 2:
                    if maintenance:
                        f.storage.set_hxrun_maintenance_state(True, 'Fixture maintenance', 'fixture')
                    else:
                        f.busy = True
                    f.server.unreachable = False
                else:
                    e = f.engine.run_log_monitor.store.execution(
                        f.server.runs['fixture-run']['configuration']['request_id'])
                    assert e.status == 'running' and e.pyhsl['run_id'] == 'fixture-run'
                    f.server.runs['fixture-run']['status'] = 'completed'
                return False
            with patch.object(f.engine.pyhsl_runner, '_wait', side_effect=wait):
                eid = dispatch(f, s)
                e = finished(f, eid)
            assert len(waits) == 3
            assert len(f.server.posts) == len(f.server.runs) == 1
            assert f.prepared == [eid]
            assert e.status == 'completed' and e.pyhsl['run_id'] == 'fixture-run'
            assert not f.storage.get_schedule_by_id(s.schedule_id).recovery_required
            assert not f.sent
            assert f.storage.get_hxrun_maintenance_state().enabled == maintenance


def bounded_waits():
    from backend.services.scheduling import pyhsl_runner as runner
    for recover in (True, False):
        with fixture() as f:
            s = schedule(f)
            elapsed = [0]
            post = f.client.post
            def validate(path, data, **kwargs):
                if path == '/validate' and (not recover or elapsed[0] == 0):
                    assert not f.prepared and not f.server.posts
                    raise PyHslUnavailable('Run Control closed after monitor poll')
                return post(path, data, **kwargs)
            def wait():
                elapsed[0] += 100
                return False
            with patch.object(runner, 'time', SimpleNamespace(monotonic=lambda: elapsed[0])), \
                    patch.object(f.engine.pyhsl_runner, '_wait', side_effect=wait), \
                    patch.object(f.client, 'post', side_effect=validate):
                e = finished(f, dispatch(f, s))
            assert e.status == ('completed' if recover else 'failed')
            assert len(f.prepared) == len(f.server.posts) == int(recover)
            assert f.storage.get_schedule_by_id(s.schedule_id).recovery_required == (not recover)
            assert [x[0] for x in f.sent].count('monitoring_unavailable') == int(not recover)
    for available, match in ((False, False), (True, False), (True, True)):
        with fixture() as f:
            s = schedule(f)
            elapsed = [0]
            class Clock(datetime):
                @classmethod
                def now(cls):
                    return datetime.now() + timedelta(seconds=elapsed[0])
            post = f.client.post
            def start(path, data, **kwargs):
                if path == '/runs':
                    if match:
                        post(path, data, **kwargs)
                    elapsed[0] = 301
                    f.server.unreachable = not available
                    raise PyHslUnavailable('Lost start reply')
                return post(path, data, **kwargs)
            with patch.object(runner, 'datetime', Clock), patch.object(f.client, 'post', side_effect=start) as calls:
                e = finished(f, dispatch(f, s))
            assert len([c for c in calls.call_args_list if c.args[0] == '/runs']) == 1
            assert len(f.prepared) == 1
            assert e.status == ('completed' if match else 'failed')
            assert f.storage.get_schedule_by_id(s.schedule_id).recovery_required == (not match)
            if not match:
                assert e.error_message.startswith('PyHSL start could not be confirmed;')


def relay_reads():
    from backend.api import pyhsl as api
    from backend.services.auth import get_current_user
    with fixture() as f:
        run_id = 'a' * 32
        f.server.runs[run_id] = dict(run_id=run_id, protocol='fixture', status='running', created_at=datetime.now().isoformat(), error=None,
            mode={'mode': 'simulation', 'source': 'private'}, configuration=dict(origin='machine',
                protocol={'revision': 'revision-one'}, path='private'), deck='private',
            current=dict(operation_id='op', operation='initialize', status='dispatched', positions={'deck': 'private'}),
            prompt=dict(message='Continue?', choices=['yes'], answered=False))
        app = FastAPI()
        app.include_router(api.router)
        with patch.object(api, 'PyHslClient', return_value=f.client), patch.object(api, 'get_pyhsl_monitor', return_value=f.monitor), TestClient(app, client=('198.51.100.5', 50000)) as http:
            url = f'/api/pyhsl/runs/{run_id}'
            for role in ('admin', 'user'):
                app.dependency_overrides[get_current_user] = lambda: {'role': role}
                with patch.object(f.client, 'get', wraps=f.client.get) as get:
                    response = http.get(url)
                    assert [c.args[0] for c in get.call_args_list] == [f'/runs/{run_id}']
                assert response.status_code == 200, response.text
                assert response.json() == f.server.runs[run_id]
                deck = http.get('/api/pyhsl/deck')
                assert deck.status_code == 200 and deck.json() == f.server.deck
                script = http.get('/api/pyhsl/monitor.js')
                assert script.status_code == 200 and script.content == f.server.monitor_script
                assert script.headers['content-type'] == 'text/plain; charset=utf-8'
                assert script.headers['x-content-type-options'] == 'nosniff'
            urls = (url, url + '/report', '/api/pyhsl/deck', '/api/pyhsl/monitor.js')
            with patch.object(f.client, '_discover', side_effect=AssertionError('Unexpected request')):
                assert http.get(url + '/journal').status_code == 404
            with patch.object(api, 'MONITOR_MAX_BYTES', len(f.server.monitor_script)):
                assert http.get('/api/pyhsl/monitor.js').status_code == 200
            with patch.object(api, 'MONITOR_MAX_BYTES', len(f.server.monitor_script) - 1):
                response = http.get('/api/pyhsl/monitor.js')
                assert response.status_code == 502 and 'too large' in response.text
            f.server.instance_id = 'different-instance'
            assert http.get('/api/pyhsl/monitor.js').status_code == 503
            f.server.instance_id = 'instance-one'
            report = http.get(url + '/report')
            assert report.status_code == 200 and report.headers['content-security-policy'] == 'sandbox'
            assert report.headers['content-type'].startswith('text/html') and TOKEN not in report.text
            with patch.object(api, 'REPORT_MAX_BYTES', 10):
                response = http.get(url + '/report')
                assert response.status_code == 502 and 'too large' in response.text
            with patch.object(f.client, '_discover', side_effect=AssertionError('Unexpected request')):
                for suffix in ('', '/report'):
                    for bad in ('bad', 'A' * 32, 'a' * 31, 'a' * 33):
                        assert http.get('/api/pyhsl/runs/' + bad + suffix).status_code == 400
                for role in ('viewer', 'unknown'):
                    app.dependency_overrides[get_current_user] = lambda: {'role': role}
                    for path in urls:
                        assert http.get(path).status_code == 403
            app.dependency_overrides[get_current_user] = lambda: {'role': 'user'}
            f.server.run_refused = True
            response = http.get(url)
            assert response.status_code == 404 and TOKEN not in response.text
            with patch.object(f.client, '_discover', side_effect=PyHslTimeout('PyHSL did not answer in time')):
                for path in urls:
                    assert http.get(path).status_code == 504
            f.server.unreachable = True
            for path in urls:
                assert http.get(path).status_code == 503
            f.app_dir.joinpath('instance.json').unlink()
            for path in urls:
                assert http.get(path).status_code == 503


def revision_and_acknowledge():
    with fixture() as f:
        s = schedule(f)
        f.server.revision = 'reimported'
        e = finished(f, dispatch(f, s))
        assert e.error_message == 'Protocol revision changed in PyHSL; save the schedule again'
        assert not f.prepared and not f.server.posts
    with fixture() as f:
        s = schedule(f)
        f.server.reviews = dict(active=False, blocked=True,
            cases=[dict(run_id='fixture-run', requires_review=True)])
        finished(f, dispatch(f, s))
        def acknowledge():
            state = f.engine.get_manual_recovery_state()
            return f.engine.resolve_manual_recovery(s.schedule_id, 'Reviewed', 'fixture', state.safety_revision)
        for active, unreachable, review in ((False, False, True), (True, False, False), (False, True, False)):
            f.server.reviews = dict(active=active, blocked=review,
                cases=[dict(run_id='fixture-run', requires_review=review)])
            f.server.unreachable = unreachable
            try:
                acknowledge()
                raise AssertionError('Unsafe acknowledgement accepted')
            except SafetyConflict:
                pass
        f.server.unreachable = False
        assert not acknowledge().recovery_required


def truncated_reviews():
    with fixture(allow_venus=True) as f, patch.dict(os.environ, ROBOTCONTROL_PYHSL_DATA_DIR=str(f.root / 'data')):
        (f.app_dir / 'requires_review.json').write_text('{"open": {}}')
        f.server.truncate_reviews = True
        f.monitor.refresh()
        venus = f.schedule(mode='real')
        assert f.engine._resolve_dispatch_block_reason(venus) == 'PyHSL response was interrupted'


def queue_review_timeout():
    with fixture(allow_venus=True) as f:
        venus = f.schedule(mode='real')
        get = f.client.get
        def slow_reviews(path, **kwargs):
            if path == '/reviews':
                raise PyHslTimeout('PyHSL did not answer in time')
            return get(path, **kwargs)
        with patch.object(f.client, 'get', side_effect=slow_reviews):
            eid = dispatch(f, venus)
            until(lambda: f.engine._get_queue_waiting_reason(venus.schedule_id) == 'PyHSL did not answer in time')
            assert f.engine.run_log_monitor.store.execution(eid).status == 'pending'
            assert f.storage.get_schedule_by_id(venus.schedule_id).is_active
            assert not f.prepared and not f.launched


def refused_discovery_port():
    with fixture(allow_venus=True) as f, socket.socket() as port, patch.dict(
            os.environ, ROBOTCONTROL_PYHSL_DATA_DIR=str(f.root / 'data')):
        port.bind(('127.0.0.1', 0))  # Reserved but never listening.
        (f.app_dir / 'instance.json').write_text(json.dumps(dict(
            url=f'http://127.0.0.1:{port.getsockname()[1]}', instance_id='closed')))
        (f.app_dir / 'requires_review.json').write_text('{"open": {}}')
        f.returncode, f.stderr, f.sql_state = 0, '', 'Complete'
        eid = dispatch(f, f.schedule(mode='real'))
        until(lambda: bool(f.launched), timeout=15)
        assert finished(f, eid).status == 'completed' and len(f.launched) == 1


def deny_read(denied_path):
    read = Path.read_text
    def read_text(path, *args, **kwargs):
        if path == denied_path:
            raise PermissionError
        return read(path, *args, **kwargs)
    return patch.object(Path, 'read_text', read_text)


def discovery_access_denied():
    with fixture(allow_venus=True) as f, patch.dict(
            os.environ, ROBOTCONTROL_PYHSL_DATA_DIR=str(f.root / 'data')):
        (f.app_dir / 'requires_review.json').write_text('{"open": {}}')
        with deny_read(f.app_dir / 'instance.json'):
            venus = f.schedule(mode='real')
            eid = dispatch(f, venus)
            until(lambda: f.engine._get_queue_waiting_reason(venus.schedule_id) == 'PyHSL discovery could not be read')
            assert f.engine.run_log_monitor.store.execution(eid).status == 'pending'
            assert not f.launched and not f.prepared


def change_during_queue_read(stop):
    with fixture(allow_venus=True) as f:
        venus = f.schedule(mode='real')
        entered, release = Event(), Event()
        get = f.client.get
        def hold_reviews(path, **kwargs):
            if path == '/reviews':
                entered.set()
                assert release.wait(10)
            return get(path, **kwargs)
        with patch.object(f.client, 'get', side_effect=hold_reviews):
            eid = dispatch(f, venus)
            try:
                assert entered.wait(5)
                if stop:
                    with patch.object(f.engine.process_monitor, 'stop_monitoring', create=True):
                        f.engine.stop()
                else:
                    edited = f.storage.get_schedule_by_id(venus.schedule_id)
                    edited.start_time = datetime.now() + timedelta(hours=2)
                    assert f.engine.update_schedule(edited)
            finally:
                release.set()
            until(lambda: f.engine._job_queue.unfinished_tasks == 0)
        assert not f.launched and not f.prepared
        if not stop:
            assert f.engine.run_log_monitor.store.execution(eid).status == 'cancelled'
            assert f.storage.get_schedule_by_id(venus.schedule_id).is_active


def venus_review_gate():
    with fixture(allow_venus=True) as f:
        venus = f.schedule(mode='real')
        f.returncode, f.stderr, f.sql_state = 0, '', 'Complete'
        f.server.runs['external'] = dict(created_at=datetime.now().isoformat(), status='completed', error=None)
        f.server.reviews['blocked'] = True
        f.monitor.poll()
        eid = dispatch(f, venus)
        def waiting(reason):
            until(lambda: f.engine._get_queue_waiting_reason(venus.schedule_id) == reason)
            assert f.engine.run_log_monitor.store.execution(eid).status == 'pending'
            assert not f.prepared and not f.launched
        waiting('Waiting for a PyHSL Run review')
        f.server.runs['external']['status'] = 'running'
        f.monitor.poll()
        waiting('A PyHSL run is active')
        f.server.runs.clear()
        f.server.reviews['active'] = True
        f.monitor.poll()
        waiting('PyHSL Run review state is unknown')
        f.server.reviews = b'unreadable'
        f.monitor.poll()
        waiting('PyHSL returned an invalid response')
        f.server.reviews = dict(cases=[], blocked=False, active=False)
        f.monitor.poll()
        f.monitor._checked -= 61
        waiting('PyHSL reading is stale')
        f.monitor.poll()
        assert finished(f, eid).status == 'completed' and len(f.launched) == 1
        f.app_dir.joinpath('instance.json').unlink()
        f.monitor.poll()
        review_file = f.app_dir / 'requires_review.json'
        open_review = {'open': {'a' * 32: {'reasons': ['Check run']}}}
        with patch.dict(os.environ, ROBOTCONTROL_PYHSL_DATA_DIR=str(f.root / 'data')):
            review_file.write_text(json.dumps(open_review))
            venus = f.schedule(mode='real')
            eid = dispatch(f, venus)
            reason = 'PyHSL is closed with a run to review. Open Run Control.'
            until(lambda: f.engine._get_queue_waiting_reason(venus.schedule_id) == reason)
            assert f.engine.run_log_monitor.store.execution(eid).status == 'pending'
            assert len(f.launched) == len(f.prepared) == 1
            review_file.write_text('{"open": {}}')
            assert finished(f, eid).status == 'completed'
            assert len(f.launched) == len(f.prepared) == 2

    for cleanup in (False, True):
        with fixture(allow_venus=True) as f:
            method, timeout = f.method, None
            if cleanup:
                method = f.root / 'cleanup.med'
                method.touch()
                timeout = TimeoutConfig(timeout_minutes=1, action='run_cleanup_and_terminate',
                    cleanup_experiment_name='Cleanup', cleanup_experiment_path=str(method))
            venus = f.schedule(mode='real', timeout_config=timeout)
            prepare = f.engine.run_log_monitor.prepare
            def review_before_launch(schedule, execution, method_path, terminate_schedule):
                prepare(schedule, execution, method_path, terminate_schedule)
                assert method_path == method
                f.server.reviews['blocked'] = True
            with patch.object(f.engine.run_log_monitor, 'prepare', side_effect=review_before_launch):
                eid = dispatch(f, venus)
                result = finished(f, eid)
            assert f.prepared == ([] if cleanup else [eid]) and not f.launched
            assert result.status == 'failed' and 'Waiting for a PyHSL Run review' in result.error_message


def closed_review_files():
    from backend.services.scheduling.pyhsl_runner import dispatch_reading
    unreadable = 'PyHSL is closed and its review list cannot be read. Open Run Control.'
    with fixture(allow_venus=True) as f:
        venus = f.schedule(mode='real')
        def reason():
            return f.engine._resolve_dispatch_block_reason(venus)

        install = f.root / 'install'
        install.mkdir()
        manifest = install / 'current.json'
        review_file = f.app_dir / 'requires_review.json'
        review_file.write_text('{"open": {}, "cleared": []}')
        manifest.write_text(json.dumps({'data': str(f.root / 'data')}))
        f.server.instance_id = 'another'
        f.monitor.poll()
        assert f.monitor.status()['state'] == 'not_running'
        assert reason() == 'PyHSL instance does not match discovery'
        assert dispatch_reading('venus') == ('unknown', 'PyHSL instance does not match discovery')
        f.discover()
        (f.app_dir / 'machine-token').unlink()
        f.monitor.poll()
        assert f.monitor.status()['state'] == 'not_running'
        assert reason() == 'PyHSL machine token is unavailable'
        (f.app_dir / 'instance.json').unlink()
        f.monitor.poll()
        assert reason() is None
        assert dispatch_reading('venus') == ('clear', None)
        with patch.dict(os.environ, ROBOTCONTROL_PYHSL_DATA_DIR=str(f.root / 'absent')):
            assert reason() == unreadable
        review_file.unlink()
        assert reason() == unreadable
        for raw in ('', '{bad', '[]', '{}', '{"open":[]}', '{"open":{"a":[]}}', '{"open":{"a":{}}}'):
            review_file.write_text(raw)
            assert reason() == unreadable, raw
        # Deny only the saved list. Missing discovery still establishes closure.
        review_file.write_text('{"open": {}}')
        with patch.dict(os.environ, ROBOTCONTROL_PYHSL_DATA_DIR=str(f.root / 'data')):
            with deny_read(review_file):
                assert reason() == unreadable
        for raw in ('{bad', '[]', '{}', '{"data":""}'):
            manifest.write_text(raw)
            assert reason() == unreadable
        manifest.unlink()
        manifest.mkdir()
        assert reason() == unreadable
        manifest.rmdir()
        # A bare fallback folder does not establish an install.
        (install / 'data').mkdir()
        assert reason() is None
        f.returncode, f.stderr, f.sql_state = 0, '', 'Complete'
        assert finished(f, dispatch(f, venus)).status == 'completed' and len(f.launched) == 1

        manifest.write_text(json.dumps({'data': str(f.root / 'data')}))
        prepare = f.engine.run_log_monitor.prepare
        def flag_after_prepare(*args):
            prepare(*args)
            review_file.write_text('{"open": {"run": {"reasons": ["Check run"]}}}')
        with patch.object(f.engine.run_log_monitor, 'prepare', side_effect=flag_after_prepare):
            result = finished(f, dispatch(f, f.schedule(mode='real')))
        assert result.status == 'failed' and len(f.launched) == 1
        assert 'PyHSL is closed with a run to review. Open Run Control.' in result.error_message
        assert dispatch_reading('venus') == ('wait', 'PyHSL is closed with a run to review. Open Run Control.')


def gates_and_following():
    with fixture(allow_venus=True) as f:
        s = schedule(f)
        for reading, expected in (
            (dict(state='not_running', run=None, reviews={}), 'PyHSL is not running'),
            (dict(state='running', run={'run_id': 'other'}, reviews={}), 'A PyHSL run is active'),
            (dict(state='running', run=None, reviews={'known': True, 'blocked': True}), 'PyHSL runs wait for a Run review'),
            (dict(state='unknown', reason='Unreadable', run=None, reviews={}), 'Unreadable')):
            with patch.object(f.monitor, 'status', return_value=reading):
                assert expected in f.engine._resolve_dispatch_block_reason(s)
        f.app_dir.joinpath('instance.json').unlink()
        f.monitor.poll()
        eid = dispatch(f, s)
        until(lambda: f.engine._get_queue_waiting_reason(s.schedule_id) == 'PyHSL is not running')
        venus = f.schedule(mode='real')
        f.returncode, f.stderr, f.sql_state = 0, '', 'Complete'
        venus_id = dispatch(f, venus)
        time.sleep(1.1)
        assert not f.launched and not f.server.posts and not f.prepared
        assert f.engine.run_log_monitor.store.execution(venus_id).status == 'pending'
        # The 180 seconds count from when Run Control went away, not from when the job was queued.
        until(lambda: s.schedule_id in f.engine._pyhsl_unavailable_since)
        import sqlite3
        with patch.object(f.engine.pyhsl_runner, 'unfinished', side_effect=sqlite3.OperationalError('fixture locked')):
            until(lambda: f.engine._get_queue_waiting_reason(s.schedule_id) == 'Scheduler safety state unavailable')
            assert f.worker.is_alive()
        until(lambda: s.schedule_id in f.engine._pyhsl_unavailable_since)
        f.engine._pyhsl_unavailable_since[s.schedule_id] -= 181
        until(lambda: any(x[0] == 'pyhsl_unavailable' for x in f.sent), timeout=3)
        time.sleep(1.1)
        assert [x[0] for x in f.sent].count('pyhsl_unavailable') == 1
        f.discover()
        f.monitor.poll()
        assert finished(f, eid).status == 'completed'
        assert finished(f, venus_id).status == 'completed'
        assert len(f.launched) == 1 and f.prepared == [eid, venus_id]
    with fixture() as f:
        s = schedule(f)
        f.server.outcome = 'future_status'
        eid = dispatch(f, s)
        until(lambda: bool(f.server.runs))
        time.sleep(.1)
        assert f.engine.run_log_monitor.store.execution(eid).status == 'running'
        f.server.unreachable = True
        f.engine.pyhsl_runner.unavailable_seconds = .05
        until(lambda: any(x[0] == 'monitoring_unavailable' for x in f.sent))
        assert f.engine.run_log_monitor.store.execution(eid).status == 'running'
        f.server.instance_id = 'instance-two'
        f.discover()
        f.server.runs['fixture-run']['status'] = 'outcome_unknown'
        f.server.unreachable = False
        assert finished(f, eid).status == 'failed'
        assert f.storage.get_schedule_by_id(s.schedule_id).recovery_required


def restarts():
    for saved_id, match, age, maintenance in (
            (True, True, 600, False), (False, True, 600, False),
            (False, False, 0, False), (False, False, 600, False), (False, False, None, False),
            (False, True, 0, True), (False, False, 0, True)):
        with fixture() as f:
            s = schedule(f)
            e = JobExecution('', s.schedule_id, 'running', start_time=datetime.now() - timedelta(minutes=10))
            request = dict(protocol_id=s.protocol_id, protocol_revision=s.protocol_revision,
                parameters=s.parameters, mode=s.mode, request_id=e.execution_id)
            e.pyhsl = dict(request=request, run_id='fixture-run' if saved_id else None,
                attempted_at=(datetime.now() - timedelta(seconds=age or 0)).isoformat()) if age is not None else {}
            assert f.manager.store_job_execution(e)
            from backend.services.scheduling.pre_execution import PreExecutionPipeline
            PreExecutionPipeline(f.manager).prepare(s, e.execution_id)
            if match:
                f.server.runs['fixture-run'] = dict(run_id='fixture-run', status='failed',
                    host_status='closed', error='stopped by user', created_at=datetime.now().isoformat(),
                    configuration={'request_id': e.execution_id})
            # A fresh engine on the same SQLite file is the restart boundary.
            f.engine._running = False
            f.engine._job_queue.put(None)
            f.worker.join(2)
            f.engine = f.new_engine()
            f.engine.pyhsl_runner.client = f.client
            f.engine.pyhsl_runner.poll_seconds = .02
            f.engine._notification_contacts[f.contact.contact_id] = f.contact
            f.engine._load_schedules_from_database()
            if maintenance:
                f.storage.set_hxrun_maintenance_state(True, 'Fixture maintenance', 'fixture')
            assert f.engine.run_log_monitor.restore() == []
            assert f.engine._resolve_dispatch_block_reason(s)
            f.engine._running = True
            f.engine.config.startup_delay_seconds = 0
            f.engine.config.check_interval_seconds = .05
            f.worker = Thread(target=f.engine._job_worker_loop, daemon=True)
            f.worker.start()
            f.engine._scheduler_thread = Thread(target=f.engine._scheduler_loop, daemon=True)
            f.engine._scheduler_thread.start()
            result = finished(f, e.execution_id)
            assert f.prepared == [e.execution_id]
            assert len(f.server.posts) == (1 if age == 0 and not match and not maintenance else 0)
            assert result.status == ('completed' if age == 0 and not match and not maintenance else 'failed')
            assert f.storage.get_schedule_by_id(s.schedule_id).recovery_required == (not match and (age != 0 or maintenance))
            if maintenance:
                assert f.storage.get_hxrun_maintenance_state().enabled
                assert [x[0] for x in f.sent] == ['execution_failed']
                if match:
                    assert result.pyhsl['run_id'] == 'fixture-run'
                    assert result.error_message == 'stopped by user'
                else:
                    assert result.error_message == 'HxRun maintenance is enabled'
                    assert not f.storage.get_schedule_by_id(s.schedule_id).is_active
            sent = len(f.sent)
            time.sleep(1.1)
            assert len(f.sent) == sent and f.engine._job_queue.empty()
    with fixture() as f:
        s = schedule(f)
        f.server.start_code = 409
        with patch.object(f.engine, '_apply_manual_recovery', side_effect=RuntimeError('Interrupted finalization')):
            eid = dispatch(f, s)
            until(lambda: bool(f.server.posts) and not f.engine._owned_execution_ids)
        assert f.engine.run_log_monitor.store.execution(eid).status == 'running'
        time.sleep(1.1)
        assert finished(f, eid).status == 'failed'
        assert len(f.server.posts) == len(f.prepared) == 1
        assert f.storage.get_schedule_by_id(s.schedule_id).recovery_required


def saves_and_guards():
    from backend.api import pyhsl as api
    from backend.services.auth import get_current_user
    from backend.services.hxrun_maintenance import HxRunMaintenanceService
    with fixture() as f:
        app = FastAPI()
        app.include_router(api.router)
        app.include_router(f.api.router)
        app.dependency_overrides[get_current_user] = lambda: {'role': 'user', 'username': 'fixture'}
        with TestClient(app, client=('127.0.0.1', 50000)) as http:
            response = http.post('/api/pyhsl/validate', json=dict(protocol_id='fixture', parameters={}, mode='simulation'))
            assert response.status_code == 200 and response.json()['protocol']['parameters']
            draft = dict(experiment_name='API fixture', runner='pyhsl', protocol_id='fixture', parameters={},
                mode='simulation', schedule_type='once', estimated_duration=10)
            created = http.post('/api/scheduling/create', json=draft)
            assert created.status_code == 200, created.text
            saved = f.storage.get_schedule_by_id(created.json()['data']['schedule_id'])
            assert saved.experiment_path == 'pyhsl:fixture' and saved.protocol_revision == 'revision-one'
            for mode in ('real', 'test'):
                created = http.post('/api/scheduling/create', json={**draft, 'mode': mode})
                assert created.status_code == 200, created.text
                saved = f.storage.get_schedule_by_id(created.json()['data']['schedule_id'])
                assert saved.mode == saved.to_dict()['mode'] == mode
                if mode == 'test':
                    assert finished(f, dispatch(f, saved)).status == 'completed'
                    assert f.server.posts[-1]['mode'] == 'test'
            assert http.post('/api/scheduling/create', json={**draft, 'runner': 'venus',
                'experiment_path': str(f.method), 'mode': 'test'}).status_code == 400
            assert http.post('/api/pyhsl/validate', json=draft,
                headers={'x-forwarded-for': '198.51.100.5'}).status_code == 403
            app.dependency_overrides[get_current_user] = lambda: {'role': 'viewer'}
            assert http.post('/api/pyhsl/validate', json={}).status_code == 403
        s = schedule(f)
        def update(**changes):
            draft = f.storage.get_schedule_by_id(s.schedule_id)
            return f.api.update_schedule(s.schedule_id, dict(expected_updated_at=draft.updated_at.isoformat(), **changes),
                current_user={'username': 'fixture', 'role': 'user'},
                connection=SimpleNamespace(client_ip='127.0.0.1'), if_unmodified_since=None)
        f.server.revision = 'revision-two'
        update(experiment_name='Edited')
        saved = f.storage.get_schedule_by_id(s.schedule_id)
        assert saved.protocol_id == s.protocol_id and saved.parameters == s.parameters
        assert saved.protocol_revision == 'revision-two' and saved.runner == 'pyhsl'
        update(mode='real')
        update(mode='test')
        assert f.storage.get_schedule_by_id(s.schedule_id).mode == 'test'
        for change in ({'mode': 'invalid'}, {'runner': 'venus', 'experiment_path': str(f.method)}, {'timeout_config': {'action': 'run_cleanup_and_terminate',
                        'cleanup_experiment_name': 'Fixture', 'cleanup_experiment_path': str(f.method)}}):
            try:
                update(**change)
                raise AssertionError('Invalid save accepted')
            except HTTPException as exc:
                assert exc.status_code == 400
        for absent in (False, True):
            f.server.validate_code = 409
            if absent:
                f.app_dir.joinpath('instance.json').unlink()
            try:
                update()
                raise AssertionError('Unavailable/unimported save accepted')
            except HTTPException as exc:
                assert exc.status_code == 400 and TOKEN not in exc.detail
        for reading in (dict(state='running', run={'run_id': 'external'}, reviews=dict(known=False)),
                        dict(state='unknown', run=None, reviews=dict(known=False))):
            with patch.object(f.monitor, 'status', return_value=reading):
                service = HxRunMaintenanceService.__new__(HxRunMaintenanceService)
                for action in (lambda: service.set_state(enabled=True, reason='fixture', actor='fixture'),
                               lambda: f.engine.database_change_guard().__enter__()):
                    try:
                        action()
                        raise AssertionError('Active PyHSL run not protected')
                    except SafetyConflict:
                        pass
        venus = f.schedule(mode='real')
        assert venus.runner == 'venus'
        assert f.engine._simulation_block_reason(venus) is None
        venus.mode = 'simulation'
        assert f.engine._simulation_block_reason(venus)

        # Reopen an old schema containing a real row, not only a newly created default.
        from backend.services.scheduling.sqlite_database import SQLiteSchedulingDatabase
        old = SQLiteSchedulingDatabase(str(f.root / 'old.db'))
        venus.notification_contacts = []
        assert old.create_schedule(venus)
        with old._get_connection() as conn:
            for name in ('runner', 'protocol_id', 'parameters', 'protocol_revision'):
                conn.execute(f'ALTER TABLE ScheduledExperiments DROP COLUMN {name}')
            for table in ('JobExecutions', 'JobExecutionsArchive'):
                conn.execute(f'ALTER TABLE {table} DROP COLUMN pyhsl')
            # The fixture represents a pre-upgrade store, including its version.
            conn.execute('DELETE FROM SchemaMigrations WHERE version > 1')
            conn.commit()
        migrated = SQLiteSchedulingDatabase(str(f.root / 'old.db')).get_schedule_by_id(venus.schedule_id)
        assert migrated.runner == 'venus' and migrated.parameters == {} and migrated.mode == 'simulation'


def catalog_and_experiments():
    from backend.api import pyhsl as api, experiments
    from backend.services.auth import get_current_user
    with fixture() as f:
        entry = dict(id='fixture', name='Fixture', revision='revision-one',
                     modes=['simulation', 'test', 'real'], unattended=True, category='Fixtures', description='Fixture',
                     parameters={'round': dict(label='Round', type='integer', min=1)})
        f.server.catalog = [entry, {**entry, 'unattended': False},
                            {**entry, 'problem': 'Unreadable', 'revision': None}]
        app = FastAPI()
        app.include_router(api.router)
        app.dependency_overrides[get_current_user] = lambda: {'role': 'user'}
        with patch.object(api, 'PyHslClient', return_value=f.client), TestClient(app, client=('127.0.0.1', 50000)) as http:
            assert http.get('/api/pyhsl/protocols').json() == [{k: v for k, v in entry.items() if k not in ('unattended', 'category')}]
            assert http.get('/api/pyhsl/protocols', headers={'x-forwarded-for': '198.51.100.5'}).status_code == 403
            app.dependency_overrides[get_current_user] = lambda: {'role': 'viewer'}
            assert http.get('/api/pyhsl/protocols').status_code == 403
            app.dependency_overrides[get_current_user] = lambda: {'role': 'admin'}
            with patch.object(f.client, 'get', side_effect=PyHslTimeout('PyHSL did not answer in time')):
                assert http.get('/api/pyhsl/protocols').status_code == 504
            f.server.unreachable = True
            response = http.get('/api/pyhsl/protocols')
            assert response.status_code == 503 and response.json()['detail'] == 'PyHSL response was interrupted'
            f.server.unreachable = False
        session_id = 'ab' * 16
        f.server.runs['fixture-run'] = dict(session_id=session_id, created_at=datetime.now().isoformat(), status='completed', error=None)
        f.monitor.poll()
        for path, expected in (
            (rf'C:\data\sessions\{session_id}\host\ManagedHost.hsl', dict(runner='pyhsl', protocol='fixture')),
            (f'C:/data/SESSIONS/{session_id.upper()}/HOST/MANAGEDHOST.HSL', dict(runner='pyhsl', protocol='fixture')),
            ('C:/data/sessions/' + 'c' * 32 + '/host/ManagedHost.hsl', dict(runner='pyhsl')),
            ('C:/methods/normal.hsl', dict(runner='venus')),
            ('C:/data/sessions/invalid/host/ManagedHost.hsl', dict(runner='venus'))):
            db = SimpleNamespace(execute_query=lambda _: {'rows': [{'MethodName': path}]})
            with patch.object(f.client, 'get', side_effect=AssertionError('Identity must use cached runs')), \
                    patch.object(experiments, 'get_database_service', return_value=db):
                latest = json.loads(asyncio.run(experiments.get_latest_experiment({})).body)['data']
                assert {k: latest[k] for k in ('runner', 'protocol') if k in latest} == expected


def interrupted_receipt():
    from backend.services.sqlite_safety import StorageUnavailable
    with fixture() as f:
        s = schedule(f, 'interval', interval_hours=6)
        failed, release = Event(), Event()
        save = f.engine.pyhsl_runner._save
        execute = f.engine._execute_job
        interrupted = False
        def fail_result(execution):
            nonlocal interrupted
            if execution.pyhsl.get('result') and not interrupted:
                interrupted = True
                raise StorageUnavailable('Fixture receipt save failure')
            return save(execution)
        def pause_after_failure(*args):
            execute(*args)
            if interrupted and not release.is_set():
                failed.set()
                assert release.wait(5), 'Check did not release the resume pass'
        with patch.object(f.engine.pyhsl_runner, '_save', side_effect=fail_result), \
                patch.object(f.engine, '_execute_job', side_effect=pause_after_failure):
            eid = dispatch(f, s)
            try:
                assert failed.wait(5)
                assert f.engine.run_log_monitor.store.execution(eid).status == 'running'
                assert s.schedule_id in f.engine._running_jobs, 'Unfinished PyHSL occurrence lost running ownership'
                assert not f.engine._find_due_jobs(f.now), 'Unfinished PyHSL occurrence became due again'
            finally:
                release.set()
            assert finished(f, eid).status == 'completed'
        assert len(f.server.posts) == len(f.prepared) == 1
        assert len(f.storage.get_execution_history(s.schedule_id)) == 1
        assert not f.engine._find_due_jobs(f.now) and f.engine._job_queue.empty()


def run():
    logs = io.StringIO()
    handler = logging.StreamHandler(logs)
    logging.getLogger().addHandler(handler)
    try:
        change_during_queue_read(stop=False)
        change_during_queue_read(stop=True)
        for check in (refused_discovery_port, discovery_access_denied, truncated_reviews, queue_review_timeout, venus_review_gate, closed_review_files, interrupted_receipt, catalog_and_experiments, outcomes, slow_and_lost, runner_failures, maintenance_before_start, bounded_waits, relay_reads, revision_and_acknowledge, gates_and_following, restarts, saves_and_guards):
            check()
            print(f'PASS {check.__name__}', flush=True)
        assert TOKEN not in logs.getvalue()
    finally:
        logging.getLogger().removeHandler(handler)
    print('PASS scheduled PyHSL boundary check')


if __name__ == '__main__':
    run()
