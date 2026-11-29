"""Windows VENUS start contention, using private mutexes, disposable SQLite and a renamed Python interpreter.

A held or abandoned mutex must preserve the pending ID until dispatch, with zero preparation.
Simultaneous launchers must start just one HxRun. A failed launch and a running method
must both leave the mutex available. No Hamilton executable or live database is used.
"""
import _winapi
from contextlib import ExitStack
import multiprocessing as mp
import os
from importlib.util import find_spec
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
from backend.e2e.simulation_mode_check import eventually
from backend.services.scheduling import experiment_executor as ex, scheduler_engine as se
from backend.services.scheduling.process_monitor import HamiltonProcessMonitor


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
    assert platform.system() == "Windows"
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
        # Run unchanged on the parent revision to demonstrate premature preparation.
        if find_spec('backend.services.scheduling.venus_start_lock'):
            stack.enter_context(patch('backend.services.scheduling.venus_start_lock.MUTEX_NAME', name))
        started = threading.Event()
        def launch(cmd, **kwargs):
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
        if case == 'race':
            process = mp.Process(target=peer, args=(name, executable, ready, release, peer_launched))
            def synchronize():
                if first != 'worker':
                    release.set()
                if first == 'peer':
                    assert peer_launched.wait(5)
                return None
            if first == 'worker':
                fixture.after_prepare = release.set
            stack.enter_context(patch.object(se, 'venus_dispatch_reason', synchronize))
        elif case in ('held', 'abandoned'):
            process = mp.Process(target=holder, args=(name, ready, release if case == 'held' else None))
        if process:
            process.start()
            assert ready.wait(10)
        # Keep the mutex object alive through holder death to exercise WAIT_ABANDONED.
        handle = _winapi.CreateMutexW(0, False, name)
        engine._running = True
        worker = threading.Thread(target=engine._job_worker_loop)
        worker.start()
        try:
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
                assert _winapi.WaitForSingleObject(handle, 1000) == 0, 'running method holds mutex'
                _winapi.ReleaseMutex(handle)
                assert monitor.is_hamilton_running()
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
    for case in ('held', 'abandoned', 'failed'):
        with tempfile.TemporaryDirectory() as folder:
            check(Path(folder), case)
    for first in ['worker', 'peer'] + [None] * 10:
        with tempfile.TemporaryDirectory() as folder:
            check(Path(folder), 'race', first)
    print('PASS held, abandoned, failed launch, early release and 12 two-process races')
