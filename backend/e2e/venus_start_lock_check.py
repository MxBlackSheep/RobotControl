"""Windows VENUS start contention, using private mutexes, disposable SQLite and a renamed Python interpreter.

A held or abandoned mutex must preserve the pending ID until dispatch, with zero preparation.
Simultaneous launchers must start just one HxRun. A failed launch and a running method
must both leave the mutex available. No Hamilton executable or live database is used.
An omitted HxRun must keep ownership until its exact PID is visible, even when
per-process details are inaccessible. A PyHSL run
or review appearing during acquisition must leave the same occurrence pending.
A peer must be able to open and wait on the mutex even if the creator's default DACL
grants no access; the mutex's DACL is exactly PyHSL's one entry.
"""
import _winapi
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import json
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
import win32api
import win32con
import win32event
import win32security
from uuid import uuid4
from unittest.mock import patch

from backend.e2e.failed_occurrence_check import Fixture
from backend.e2e.simulation_mode_check import eventually
from backend.services.scheduling import experiment_executor as ex, scheduler_engine as se
from backend.services.scheduling.process_monitor import HamiltonProcessMonitor
from backend.services.scheduling import venus_start_lock


@contextmanager
def impersonate(token):
    win32security.ImpersonateLoggedOnUser(token)
    try:
        yield
    finally:
        win32security.RevertToSelf()


def check_restrictive_creator():
    name = rf'Global\PyHSL.VenusStart.Test.{uuid4()}'
    token_access = win32con.TOKEN_IMPERSONATE | win32con.TOKEN_QUERY | win32con.TOKEN_ADJUST_DEFAULT
    mutex_access = win32con.SYNCHRONIZE | 0x0001  # MUTEX_MODIFY_STATE
    with ExitStack() as stack:
        process_token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_DUPLICATE)
        stack.callback(process_token.Close)

        def duplicate_token():
            token = win32security.DuplicateTokenEx(process_token, win32security.SecurityImpersonation,
                                                   token_access, win32security.TokenImpersonation)
            stack.callback(token.Close)
            return token

        creator, peer = duplicate_token(), duplicate_token()
        win32security.SetTokenInformation(creator, win32security.TokenDefaultDacl, win32security.ACL())

        lock = venus_start_lock.VenusStartLock()
        stack.callback(lock.close)
        with patch.object(venus_start_lock, 'MUTEX_NAME', name), impersonate(creator):
            reason = lock.acquire()
            assert reason is None, reason
            read_security = win32event.OpenMutex(win32con.READ_CONTROL, False, name)
            stack.callback(read_security.Close)
        with impersonate(peer):
            peer_handle = win32event.OpenMutex(mutex_access, False, name)
            stack.callback(peer_handle.Close)

        def wait_as_peer(timeout):
            with impersonate(peer):
                result = _winapi.WaitForSingleObject(int(peer_handle), timeout)
                if result == _winapi.WAIT_OBJECT_0:
                    win32event.ReleaseMutex(peer_handle)
                return result

        with ThreadPoolExecutor(max_workers=1) as worker:
            assert worker.submit(wait_as_peer, 0).result(5) == _winapi.WAIT_TIMEOUT, 'creator did not hold mutex'
            lock.close()
            assert worker.submit(wait_as_peer, 1000).result(5) == _winapi.WAIT_OBJECT_0, 'close did not release mutex'

        descriptor = win32security.GetSecurityInfo(read_security, win32security.SE_KERNEL_OBJECT,
                                                   win32security.DACL_SECURITY_INFORMATION)
        dacl = descriptor.GetSecurityDescriptorDacl()
        authenticated_users = win32security.CreateWellKnownSid(win32security.WinAuthenticatedUserSid, None)
        assert dacl is not None and dacl.GetAceCount() == 1, dacl
        assert dacl.GetAce(0) == ((win32security.ACCESS_ALLOWED_ACE_TYPE, 0), 0x00100001, authenticated_users)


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
    # Resolve Windows platform information before timing the short-lived child.
    assert platform.system() == 'Windows'
    handle = _winapi.CreateMutexW(0, False, name)
    ready.set()
    try:
        assert start.wait(10)
        assert _winapi.WaitForSingleObject(handle, 3000) in (0, 128)
        try:
            with fixture_processes(executable):
                monitor = HamiltonProcessMonitor()
                if monitor.is_hamilton_running():
                    return
                child = subprocess.Popen([executable, '-c', 'import time; time.sleep(1.5)'], stdout=subprocess.DEVNULL)
                launched.set()
                assert child.pid in [p.process_id for p in monitor.get_hamilton_processes()]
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
        if case in ('visibility', 'visibility_timeout', 'access_denied'):
            # The broad scan omits the child and per-process name lookups are denied.
            stack.enter_context(patch.object(HamiltonProcessMonitor, 'get_hamilton_processes', return_value=[]))
            stack.enter_context(patch.object(psutil.Process, 'name', side_effect=psutil.AccessDenied()))
            if case in ('visibility', 'visibility_timeout'):
                if case == 'visibility_timeout':
                    stack.enter_context(patch.object(venus_start_lock, 'VISIBILITY_TIMEOUT_SECONDS', .35, create=True))
                    warning = stack.enter_context(patch.object(venus_start_lock.logger, 'warning'))
                snapshot = venus_start_lock._kernel32.CreateToolhelp32Snapshot
                def delayed_snapshot(flags, pid):
                    return snapshot(flags, pid) if release.is_set() else _winapi.INVALID_HANDLE_VALUE
                stack.enter_context(patch.object(venus_start_lock._kernel32, 'CreateToolhelp32Snapshot', delayed_snapshot))
        elif case in ('review', 'unreadable'):
            review_file = root / 'sessions' / 'app' / 'requires_review.json'
            review_file.parent.mkdir(parents=True)
            review_file.write_text('{"open": {}, "cleared": []}')
            reason = 'PyHSL has a run or review open' if case == 'review' else 'PyHSL review list cannot be read'
            def acquiring(lock):
                ready.set()
                return acquire(lock)
            stack.enter_context(patch.object(se.VenusStartLock, 'acquire', acquiring))
            install = root / 'install'
            install.mkdir()
            (install / 'current.json').write_text(json.dumps({'data': str(root)}))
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
        handle = _winapi.CreateMutexW(0, case in ('review', 'unreadable'), name)
        engine._running = True
        worker = threading.Thread(target=engine._job_worker_loop)
        worker.start()
        try:
            if case in ('review', 'unreadable'):
                try:
                    assert ready.wait(5), 'worker did not reach mutex acquisition'
                    review_file.write_text('{"open": {"run": {}}, "cleared": []}' if case == 'review' else '{bad')
                finally:
                    _winapi.ReleaseMutex(handle)
                eventually(lambda: engine._get_queue_waiting_reason(schedule.schedule_id) == reason or started.is_set(),
                           'worker did not act on PyHSL readiness')
                assert not fixture.prepared and not started.is_set(), 'stale readiness allowed preparation'
                assert [(r['execution_id'], r['status']) for r in history()] == [(execution_id, 'pending')]
                assert _winapi.WaitForSingleObject(handle, 0) == 0, 'PyHSL wait still holds mutex'
                _winapi.ReleaseMutex(handle)
                review_file.write_text('{"open": {}, "cleared": []}')
            if case in ('held', 'abandoned'):
                eventually(lambda: started.is_set() or engine._get_queue_waiting_reason(schedule.schedule_id),
                           'worker did not check contention')
                assert not fixture.prepared and not started.is_set(), 'prepared or launched while peer held mutex'
                assert [(r['execution_id'], r['status']) for r in history()] == [(execution_id, 'pending')]
                if case == 'held':
                    assert engine._get_queue_waiting_reason(schedule.schedule_id) == 'PyHSL is starting a run'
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
                if case in ('visibility', 'visibility_timeout'):
                    assert _winapi.WaitForSingleObject(handle, 150) == _winapi.WAIT_TIMEOUT, 'released before visibility'
                    if case == 'visibility':
                        release.set()
                assert _winapi.WaitForSingleObject(handle, 1000) == 0, 'running method holds mutex'
                _winapi.ReleaseMutex(handle)
                assert child.poll() is None, 'mutex release waited for child exit'
                if case == 'visibility_timeout':
                    warning.assert_called_once()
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
    check_restrictive_creator()
    for case in ('access_denied', 'visibility', 'visibility_timeout', 'review', 'unreadable', 'held', 'abandoned', 'failed'):
        with tempfile.TemporaryDirectory() as folder:
            check(Path(folder), case)
    for first in ['worker', 'peer'] + [None] * 10:
        with tempfile.TemporaryDirectory() as folder:
            check(Path(folder), 'race', first)
    print('PASS restrictive creator, denied process details, child visibility, saved review list, '
          'held, abandoned, failed launch and 12 two-process races')
