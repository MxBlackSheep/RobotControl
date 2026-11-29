"""Windows VENUS start contention, using private mutexes, disposable SQLite and a renamed Python interpreter.

A held or abandoned mutex must preserve the pending ID until dispatch, with zero preparation.
Simultaneous launchers must start just one HxRun. A failed launch and a running method
must both leave the mutex available. No Hamilton executable or live database is used.
An omitted HxRun must keep ownership until its exact PID is visible, even when
per-process details are inaccessible. A PyHSL run
or review appearing during acquisition must leave the same occurrence pending.
"""
import _winapi
from contextlib import ExitStack
import multiprocessing as mp
import os
from pathlib import Path
import platform
import sys
import shutil
import subprocess
import tempfile
import threading
import time

import psutil
from uuid import uuid4
from unittest.mock import patch

from backend.e2e.failed_occurrence_check import Fixture
from backend.e2e.pyhsl_runner_check import dispatch, finished, fixture as run_control, until
from backend.e2e.simulation_mode_check import eventually
from backend.services.scheduling import experiment_executor as ex, scheduler_engine as se
from backend.services.scheduling.process_monitor import HamiltonProcessMonitor
from backend.services.scheduling import venus_start_lock
from backend.services.pyhsl_client import PyHslClient


def slow_flags():
    name = 'Local\\RobotControl-test-' + uuid4().hex
    with patch.object(venus_start_lock, 'MUTEX_NAME', name), run_control(allow_venus=True) as f:
        f.server.health_delay = f.server.flags_delay = .8
        f.returncode, f.stderr, f.sql_state = 0, '', 'Complete'
        schedule = f.schedule(mode='real')
        detail_reads = f.server.review_reads
        handle = _winapi.CreateMutexW(0, False, name)
        try:
            started = time.monotonic()
            eid = dispatch(f, schedule)
            until(lambda: f.server.flags_reads == 1)
            assert _winapi.WaitForSingleObject(handle, 0) == _winapi.WAIT_TIMEOUT
            until(lambda: f.engine._get_queue_waiting_reason(schedule.schedule_id) == 'PyHSL did not answer in time')
            assert time.monotonic() - started < 1.5, 'discovery and flags exceeded their shared deadline'
            assert not f.prepared and not f.launched
            assert f.engine.run_log_monitor.store.execution(eid).status == 'pending'
            assert _winapi.WaitForSingleObject(handle, 0) == 0
            _winapi.ReleaseMutex(handle)
            f.server.health_delay = f.server.flags_delay = 0
            assert finished(f, eid).status == 'completed'
            assert f.server.flags_reads == 2 and f.server.review_reads == detail_reads
        finally:
            _winapi.CloseHandle(handle)


def slow_discovery():
    name = 'Local\\RobotControl-test-' + uuid4().hex
    with patch.object(venus_start_lock, 'MUTEX_NAME', name), run_control(allow_venus=True) as f:
        schedule = f.schedule(mode='real')
        f.returncode, f.stderr, f.sql_state = 0, '', 'Complete'
        entered, release = threading.Event(), threading.Event()
        read_text = Path.read_text
        reads = 0

        def delayed_read(path, *args, **kwargs):
            nonlocal reads
            if path == f.app_dir / 'instance.json':
                reads += 1
                if reads == 1:
                    entered.set()
                    assert release.wait(10)
                elif reads == 2:
                    f.server.flags['blocked'] = True
            return read_text(path, *args, **kwargs)

        handle = _winapi.CreateMutexW(0, False, name)
        with patch.object(Path, 'read_text', delayed_read):
            try:
                eid = dispatch(f, schedule)
                assert entered.wait(5)
                assert _winapi.WaitForSingleObject(handle, 1500) == 0, 'discovery held the mutex past the deadline'
                _winapi.ReleaseMutex(handle)
                until(lambda: f.engine._get_queue_waiting_reason(schedule.schedule_id) == 'PyHSL did not answer in time')
                time.sleep(1.3)  # Let the worker retry while the first read is still held.
                assert reads == 1 and not f.prepared and not f.launched
                assert f.engine.run_log_monitor.store.execution(eid).status == 'pending'
                release.set()
                until(lambda: f.engine._get_queue_waiting_reason(schedule.schedule_id) == 'Waiting for a PyHSL Run review')
                assert not f.prepared and not f.launched, 'late clear result allowed dispatch'
                f.server.flags['blocked'] = False
                assert finished(f, eid).status == 'completed'
                assert f.prepared == [eid] and len(f.launched) == 1
            finally:
                release.set()
                _winapi.CloseHandle(handle)


def fixture_processes(executable):
    # A live workstation may already have VENUS open. Expose only our disposable
    # image to the production psutil detector in both launcher processes.
    process_iter = psutil.process_iter
    def matching(attrs):
        for process in process_iter(attrs):
            if (process.info.get('name') or '').lower() == 'hxrun.exe':
                try:
                    if Path(process.exe()) == executable:
                        yield process
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
    return patch.object(psutil, 'process_iter', matching)


def holder(name, ready, release):
    handle = _winapi.CreateMutexW(0, True, name)
    ready.set()
    try:
        if release is None:
            time.sleep(30)
        else:
            release.wait(20)
    finally:
        _winapi.ReleaseMutex(handle)
        _winapi.CloseHandle(handle)


def peer(name, executable, ready, start, launched):
    with fixture_processes(executable):
        peer_start(name, executable, ready, start, launched)


def peer_start(name, executable, ready, start, launched):
    handle = _winapi.CreateMutexW(0, False, name)
    ready.set()
    try:
        assert start.wait(10)
        assert _winapi.WaitForSingleObject(handle, 3000) in (0, 128)
        try:
            if HamiltonProcessMonitor().is_hamilton_running():
                return
            child = subprocess.Popen([executable, '-c', 'import time; time.sleep(1.5)'], stdout=subprocess.DEVNULL)
            launched.set()
            assert child.pid in [p.process_id for p in HamiltonProcessMonitor().get_hamilton_processes()]
        finally:
            _winapi.ReleaseMutex(handle)
        child.wait(10)
    finally:
        _winapi.CloseHandle(handle)


def check(root, case, first=None):
    name = 'Local\\RobotControl-test-' + uuid4().hex
    ready, release, peer_launched = mp.Event(), mp.Event(), mp.Event()
    assert platform.system() == 'Windows'  # Resolve before the fixture intercepts Popen.
    popen = subprocess.Popen
    with ExitStack() as stack:
        fixture = Fixture(root, stack)
        engine = fixture.engine
        monitor = HamiltonProcessMonitor()
        engine.process_monitor = monitor
        config = ex.ExecutionConfig()
        executable = Path(config.hxrun_path).with_name('HxRun.exe')
        shutil.copyfile(sys._base_executable, executable)
        stack.enter_context(patch.dict(os.environ, PYTHONHOME=sys.base_prefix,
                                      PATH=sys.base_prefix + os.pathsep + os.environ['PATH']))
        config.hxrun_path = str(executable)
        stack.enter_context(fixture_processes(executable))
        fixture.sql_state = 'Complete'
        stack.enter_context(patch.object(venus_start_lock, 'MUTEX_NAME', name))
        started = threading.Event()
        child = None
        def launch(cmd, **kwargs):
            nonlocal child
            assert Path(cmd[0]) == executable
            if case == 'failed':
                raise FileNotFoundError
            child = popen([cmd[0], '-c', 'import time; time.sleep(1.5)'], **kwargs)
            started.set()
            return child
        stack.enter_context(patch.object(ex.subprocess, 'Popen', side_effect=launch))
        engine.config.check_interval_seconds = 1
        schedule = fixture.schedule()
        engine._process_due_job(schedule, fixture.now)
        def history():
            return fixture.storage.get_execution_history(schedule.schedule_id)
        execution_id = history()[0]['execution_id']
        process = None
        acquire = se.VenusStartLock.acquire
        if case in ('visibility', 'access_denied'):
            # The broad scan omits the child and per-process name lookups are denied.
            stack.enter_context(patch.object(HamiltonProcessMonitor, 'get_hamilton_processes', return_value=[]))
            stack.enter_context(patch.object(psutil.Process, 'name', side_effect=psutil.AccessDenied()))
            if case == 'visibility':
                snapshot = venus_start_lock._kernel32.CreateToolhelp32Snapshot
                def delayed_snapshot(flags, pid):
                    return snapshot(flags, pid) if release.is_set() else _winapi.INVALID_HANDLE_VALUE
                stack.enter_context(patch.object(venus_start_lock._kernel32, 'CreateToolhelp32Snapshot', delayed_snapshot))
        elif case in ('active', 'review'):
            reason = 'A PyHSL run is active' if case == 'active' else 'Waiting for a PyHSL Run review'
            def acquiring(lock):
                ready.set()
                return acquire(lock)
            stack.enter_context(patch.object(se.VenusStartLock, 'acquire', acquiring))
            stack.enter_context(patch.dict(os.environ, ROBOTCONTROL_PYHSL_DATA_DIR=str(root)))
            reads = []
            def get_flags(client, path, **kwargs):
                reads.append(path)
                return dict(active=case == 'active' and release.is_set(), blocked=case == 'review' and release.is_set())
            stack.enter_context(patch.object(PyHslClient, 'get', get_flags))
        elif case == 'race':
            process = mp.Process(target=peer, args=(name, executable, ready, release, peer_launched))
            def synchronize(lock):
                if first != 'worker':
                    release.set()
                if first == 'peer':
                    assert peer_launched.wait(5)
                return acquire(lock)
            if first == 'worker':
                fixture.after_prepare = release.set
            stack.enter_context(patch.object(se.VenusStartLock, 'acquire', synchronize))
        elif case in ('held', 'abandoned'):
            process = mp.Process(target=holder, args=(name, ready, release if case == 'held' else None))
        if process:
            process.start()
            assert ready.wait(10)
        # Keep the mutex object alive through holder death to exercise WAIT_ABANDONED.
        handle = _winapi.CreateMutexW(0, case in ('active', 'review'), name)
        engine._running = True
        worker = threading.Thread(target=engine._job_worker_loop)
        worker.start()
        try:
            if case in ('active', 'review'):
                try:
                    assert ready.wait(5), 'worker did not reach mutex acquisition'
                    assert not reads, 'read PyHSL before acquiring the mutex'
                    release.set()
                finally:
                    _winapi.ReleaseMutex(handle)
                eventually(lambda: engine._get_queue_waiting_reason(schedule.schedule_id) == reason or started.is_set(),
                           'worker did not act on PyHSL readiness')
                assert not fixture.prepared and not started.is_set(), 'stale readiness allowed preparation'
                assert reads == ['/reviews/flags']
                assert [(r['execution_id'], r['status']) for r in history()] == [(execution_id, 'pending')]
                assert _winapi.WaitForSingleObject(handle, 0) == 0, 'PyHSL wait still holds mutex'
                _winapi.ReleaseMutex(handle)
                release.clear()
            if case in ('held', 'abandoned'):
                eventually(lambda: started.is_set() or engine._get_queue_waiting_reason(schedule.schedule_id),
                           'worker did not check contention')
                assert not fixture.prepared and not started.is_set(), 'prepared or launched while peer held mutex'
                assert [(r['execution_id'], r['status']) for r in history()] == [(execution_id, 'pending')]
                if case == 'held':
                    release.set()
                else:
                    process.kill()
                process.join(5)
            if case == 'race':
                eventually(lambda: started.is_set() or peer_launched.is_set(), 'neither launcher started')
                if peer_launched.is_set():
                    eventually(lambda: engine._get_queue_waiting_reason(schedule.schedule_id), 'missing queue wait')
                    assert not fixture.prepared
                    engine._running = False
                process.join(10)
                assert process.exitcode == 0
                assert started.is_set() != peer_launched.is_set(), 'both launchers started'
                if first:
                    assert started.is_set() == (first == 'worker')
            elif case != 'failed':
                assert started.wait(10)
                if case == 'visibility':
                    assert _winapi.WaitForSingleObject(handle, 150) == _winapi.WAIT_TIMEOUT, 'released before visibility'
                    release.set()
                assert _winapi.WaitForSingleObject(handle, 1000) == 0, 'running method holds mutex'
                _winapi.ReleaseMutex(handle)
                assert child.poll() is None, 'mutex release waited for child exit'
            if case != 'race' or started.is_set():
                eventually(lambda: history()[0]['status'] in ('completed', 'failed'), 'execution did not finish')
                assert history()[0]['status'] == ('failed' if case == 'failed' else 'completed')
                assert fixture.prepared == [execution_id] and len(history()) == 1
                assert _winapi.WaitForSingleObject(handle, 0) == 0, 'launch left mutex held'
                _winapi.ReleaseMutex(handle)
        finally:
            release.set()
            engine._running = False
            engine._job_queue.put(None)
            worker.join(10)
            _winapi.CloseHandle(handle)
            if process:
                process.join(10)
                if process.is_alive():
                    process.kill()
                    process.join()
        assert not worker.is_alive()


if __name__ == '__main__':
    slow_discovery()
    slow_flags()
    for case in ('access_denied', 'visibility', 'active', 'review', 'held', 'abandoned', 'failed'):
        with tempfile.TemporaryDirectory() as folder:
            check(Path(folder), case)
    for first in ['worker', 'peer'] + [None] * 10:
        with tempfile.TemporaryDirectory() as folder:
            check(Path(folder), 'race', first)
    print('PASS denied process details, child visibility, active run, Run review, held, abandoned, failed launch and 12 two-process races')
