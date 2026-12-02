from pathlib import Path
import threading
from types import SimpleNamespace
import time
from datetime import datetime, timedelta
from typing import List, Optional
from unittest.mock import Mock

import pytest

from backend.models import JobExecution, ManualRecoveryState, NotificationContact, ScheduledExperiment, TimeoutConfig
from backend.services.notifications import ScheduleAlertResult
from backend.services.scheduling import scheduler_engine
from backend.services.scheduling.database_manager import SchedulingDatabaseManager
from backend.services.scheduling.run_log_monitor import RunLogMonitor
from backend.services.scheduling.sqlite_database import SQLiteSchedulingDatabase
from backend.tests.test_hxrun_maintenance_executor import StubPreExecutionPipeline
from backend.services.scheduling.scheduler_engine import SchedulerConfig, SchedulerEngine
import backend.services.scheduling.experiment_executor as executor_module


class StubMonitor:
    def get_hamilton_processes(self):
        return [object()] if self.is_hamilton_running() else []

    def start_monitoring(self) -> bool:
        return True

    def stop_monitoring(self) -> None:
        return None

    def is_hamilton_running(self) -> bool:
        return False


class ToggleBusyMonitor(StubMonitor):
    def __init__(self, busy: bool = True):
        self.busy = busy

    def is_hamilton_running(self) -> bool:
        return self.busy


class StubHxRunMaintenanceService:
    class _State:
        enabled = False
        reason = None

        def to_dict(self):
            return {
                "enabled": False,
                "reason": None,
                "updated_by": None,
                "updated_at": None,
            }

    def is_enabled(self) -> bool:
        return False

    def get_state(self, force_refresh: bool = False):
        return self._State()


class StubDBManager:
    def __init__(self):
        self.manual_state = ManualRecoveryState()
        self.schedules = {}
        self.sqlite_db = SimpleNamespace(_connection_lock=threading.RLock())

    def initialize_schema(self) -> bool:
        return True

    def get_active_schedules(self):
        return []

    def get_schedule_by_id(self, schedule_id: str) -> Optional[ScheduledExperiment]:
        return self.schedules.get(schedule_id)

    def get_hxrun_maintenance_state(self):
        return StubHxRunMaintenanceService._State()

    def get_manual_recovery_state(self) -> ManualRecoveryState:
        return self.manual_state

    def get_notification_contacts(self, include_inactive: bool = False):
        return []

    def finalize_job_execution(self, execution, schedule, *, touch_updated_at=False):
        self.store_job_execution(execution)
        self.update_scheduled_experiment(schedule, touch_updated_at=False)
        return True

    def store_job_execution(self, execution: JobExecution) -> bool:
        return True

    def update_scheduled_experiment(self, experiment: ScheduledExperiment, *, touch_updated_at: bool = True) -> bool:
        return True


    def notification_log_exists(self, execution_id: str, event_type: str) -> bool:
        return False


class FakeExecutor:
    lock = threading.Lock()
    active_count = 0
    max_active = 0
    call_order: List[str] = []

    def __init__(self, *args, **kwargs):
        return None

    def execute_experiment(
        self,
        experiment: ScheduledExperiment,
        execution: JobExecution,
        timeout_context=None,
    ) -> bool:
        with self.lock:
            FakeExecutor.active_count += 1
            FakeExecutor.max_active = max(FakeExecutor.max_active, FakeExecutor.active_count)
        try:
            time.sleep(0.05)
            FakeExecutor.call_order.append(experiment.schedule_id)
            return True
        finally:
            with self.lock:
                FakeExecutor.active_count -= 1


def test_scheduler_uses_single_worker_queue(monkeypatch, simulation_config):
    FakeExecutor.call_order = []
    FakeExecutor.active_count = 0
    FakeExecutor.max_active = 0
    monkeypatch.setattr(scheduler_engine, "get_scheduling_database_manager", lambda: StubDBManager())
    monkeypatch.setattr(scheduler_engine, "get_hamilton_process_monitor", lambda: StubMonitor())
    monkeypatch.setattr(
        scheduler_engine,
        "get_hxrun_maintenance_service",
        lambda: StubHxRunMaintenanceService(),
    )
    monkeypatch.setattr(executor_module, "ExperimentExecutor", FakeExecutor)

    engine = SchedulerEngine(SchedulerConfig(enable_notifications=False, startup_delay_seconds=0, check_interval_seconds=1))
    monkeypatch.setattr(engine.pyhsl_runner, 'unfinished', lambda: [])
    engine.db_manager.schedules = engine._active_schedules
    current_time = datetime.now()

    schedule_a = ScheduledExperiment(
        schedule_id="sched-A",
        experiment_name="A",
        experiment_path=r"C:\\Hamilton\\Methods\\a.med",
        schedule_type="once",
        start_time=current_time,
        estimated_duration=1,
    )
    schedule_b = ScheduledExperiment(
        schedule_id="sched-B",
        experiment_name="B",
        experiment_path=r"C:\\Hamilton\\Methods\\b.med",
        schedule_type="once",
        start_time=current_time,
        estimated_duration=1,
    )

    engine._active_schedules[schedule_a.schedule_id] = schedule_a
    engine._active_schedules[schedule_b.schedule_id] = schedule_b

    engine._running = True
    worker = threading.Thread(target=engine._job_worker_loop, daemon=True)
    worker.start()

    engine._process_due_job(schedule_a, current_time)
    engine._process_due_job(schedule_b, current_time)

    deadline = time.time() + 3.0
    while time.time() < deadline:
        if engine._job_queue.empty() and not engine._running_jobs and not engine._queued_backlog:
            break
        time.sleep(0.02)

    engine._running = False
    engine._job_queue.put(None)
    worker.join(timeout=2.0)

    assert FakeExecutor.call_order == ["sched-A", "sched-B"]
    assert FakeExecutor.max_active == 1
    assert not engine._running_jobs
    assert not engine._queued_backlog


def test_busy_hamilton_keeps_job_queued_until_available(monkeypatch, simulation_config):
    FakeExecutor.call_order = []
    FakeExecutor.active_count = 0
    FakeExecutor.max_active = 0

    busy_monitor = ToggleBusyMonitor(busy=True)
    monkeypatch.setattr(scheduler_engine, "get_scheduling_database_manager", lambda: StubDBManager())
    monkeypatch.setattr(scheduler_engine, "get_hamilton_process_monitor", lambda: busy_monitor)
    monkeypatch.setattr(
        scheduler_engine,
        "get_hxrun_maintenance_service",
        lambda: StubHxRunMaintenanceService(),
    )
    monkeypatch.setattr(executor_module, "ExperimentExecutor", FakeExecutor)

    engine = SchedulerEngine(SchedulerConfig(enable_notifications=False, startup_delay_seconds=0, check_interval_seconds=1))
    monkeypatch.setattr(engine.pyhsl_runner, 'unfinished', lambda: [])
    engine.db_manager.schedules = engine._active_schedules
    now = datetime.now()
    schedule = ScheduledExperiment(
        schedule_id="sched-busy",
        experiment_name="BusyWait",
        experiment_path=r"C:\\Hamilton\\Methods\\busy.med",
        schedule_type="once",
        start_time=now,
        estimated_duration=1,
    )
    engine._active_schedules[schedule.schedule_id] = schedule

    engine._running = True
    worker = threading.Thread(target=engine._job_worker_loop, daemon=True)
    worker.start()

    engine._process_due_job(schedule, now)
    time.sleep(0.2)

    assert schedule.schedule_id in engine._queued_backlog
    assert schedule.schedule_id not in engine._running_jobs
    assert FakeExecutor.call_order == []

    queue_status = engine.get_runtime_queue_status()
    queued = [item for item in queue_status["queued_job_details"] if item["schedule_id"] == schedule.schedule_id]
    assert queued
    assert "busy" in (queued[0].get("waiting_reason") or "").lower()

    busy_monitor.busy = False

    deadline = time.time() + 3.0
    while time.time() < deadline:
        if FakeExecutor.call_order == [schedule.schedule_id]:
            break
        time.sleep(0.02)

    engine._running = False
    engine._job_queue.put(None)
    worker.join(timeout=2.0)

    assert FakeExecutor.call_order == [schedule.schedule_id]
    assert schedule.schedule_id not in engine._queued_backlog
    assert schedule.schedule_id not in engine._running_jobs


@pytest.fixture
def timeout_cleanup_job(monkeypatch, tmp_path):
    manager = SchedulingDatabaseManager.__new__(SchedulingDatabaseManager)
    manager.sqlite_db = SQLiteSchedulingDatabase(str(tmp_path / "scheduling.db"))
    manager.main_db_service = None
    monkeypatch.setattr(scheduler_engine, "get_scheduling_database_manager", lambda: manager)
    monkeypatch.setattr(scheduler_engine, "get_hamilton_process_monitor", StubMonitor)
    monkeypatch.setattr(scheduler_engine, "get_hxrun_maintenance_service", StubHxRunMaintenanceService)
    engine = SchedulerEngine(SchedulerConfig(enable_notifications=False))
    now = datetime.now()
    schedule = ScheduledExperiment(
        schedule_id="sched-timeout",
        experiment_name="PrimaryMethod",
        experiment_path=r"C:\\Hamilton\\Methods\\primary.med",
        schedule_type="interval",
        interval_hours=6,
        start_time=now - timedelta(minutes=45),
        estimated_duration=5,
        timeout_config=TimeoutConfig(
            timeout_minutes=5,
            action="run_cleanup_and_terminate",
            cleanup_experiment_name="CleanupMethod",
            cleanup_experiment_path=str(tmp_path / "cleanup.med"),
        ),
    )
    execution = JobExecution(
        execution_id="exec-timeout",
        schedule_id=schedule.schedule_id,
        status="running",
        start_time=now,
    )

    assert manager.sqlite_db.create_schedule(schedule)
    assert manager.store_job_execution(execution)
    return engine, schedule, execution


def _assert_next_interval(saved, before):
    interval = timedelta(hours=saved.interval_hours)
    assert (before + interval).replace(second=0, microsecond=0) <= saved.start_time <= datetime.now() + interval


@pytest.mark.parametrize("outcome", ["missing_method", "unreadable_method", "popen_error", "nonzero_exit"])
def test_timeout_cleanup_launch(refused_cleanup, monkeypatch, tmp_path, outcome):
    engine, schedule, execution, transport, popen = refused_cleanup
    cleanup = tmp_path / "cleanup.med"
    if outcome == "missing_method":
        cleanup = tmp_path / "Manual Abort Cleanup.med"
        schedule.timeout_config.cleanup_experiment_path = str(cleanup)
        assert engine.update_schedule(schedule)
    elif outcome == "unreadable_method":
        original_open = Path.open

        def open_method(path, *args, **kwargs):
            if path == cleanup:
                raise PermissionError("access denied")
            return original_open(path, *args, **kwargs)

        monkeypatch.setattr(Path, "open", open_method)
    elif outcome == "popen_error":
        popen.side_effect = OSError("launch failed")

    engine._execute_job(schedule, execution)
    saved = engine.db_manager.get_schedule_by_id(schedule.schedule_id)
    assert execution.status == "failed"
    assert not saved.is_active
    recovery = engine.db_manager.get_manual_recovery_state()
    assert not recovery.active and not recovery.resume_required
    if outcome == "nonzero_exit":
        assert saved.inactive_reason is None
        assert "return code 7" in execution.error_message
        popen.return_value.communicate.assert_called_once_with()
    else:
        if outcome == "popen_error":
            popen.assert_called_once()
            assert "launch failed" in execution.error_message
        else:
            popen.assert_not_called()
            assert str(cleanup) in execution.error_message
        assert saved.inactive_reason == f"Late start, Cleanup could not start: {execution.error_message}"
        transport.schedule_alert.assert_called_once()
        alert = transport.schedule_alert.call_args.kwargs
        assert [c.contact_id for c in alert["contacts"]] == schedule.notification_contacts
        assert alert["context"]["error_message"] == saved.inactive_reason


@pytest.mark.parametrize("launched", [False, True])
def test_recovery_after_timeout_cleanup(timeout_cleanup_job, tmp_path, launched):
    engine, schedule, execution = timeout_cleanup_job
    reader = Mock()
    reader.boundary.return_value = (None, "")
    monitor = RunLogMonitor(engine.db_manager, reader=reader, directory=tmp_path)
    monitor.prepare(schedule, execution, schedule.timeout_config.cleanup_experiment_path, True)
    if launched:
        monitor.launched(execution.execution_id, 123)
    execution.status = "failed"
    execution.end_time = datetime.now()
    monitor.process_finished(execution)

    engine.run_log_monitor = RunLogMonitor(engine.db_manager, reader=reader, directory=tmp_path)
    observation, = engine.run_log_monitor.restore()
    assert observation.launched is launched
    before = datetime.now()
    engine._evaluate_active_executions(before)

    assert engine.run_log_monitor.store.execution(execution.execution_id).status == "failed"
    saved = engine.db_manager.get_schedule_by_id(schedule.schedule_id)
    assert saved.is_active is (not launched)
    if launched:
        assert saved.start_time == schedule.start_time
    else:
        _assert_next_interval(saved, before)


@pytest.fixture
def refused_cleanup(timeout_cleanup_job, simulation_config, monkeypatch, tmp_path):
    engine, schedule, execution = timeout_cleanup_job
    manager = engine.db_manager
    contact = NotificationContact("lab", "Lab", "lab@example.org")
    assert manager.create_notification_contact(contact)
    schedule.notification_contacts = [contact.contact_id]
    assert engine.update_schedule(schedule)
    engine.refresh_notification_contacts()
    transport = Mock()
    transport.schedule_alert.return_value = ScheduleAlertResult(True, "Failed", "", [contact.email_address])
    engine.config.enable_notifications = True
    engine._notification_service = transport
    reader = Mock()
    reader.boundary.return_value = (None, "")
    engine.run_log_monitor = RunLogMonitor(manager, reader=reader, directory=tmp_path)
    monkeypatch.setattr(executor_module, "get_scheduling_database_manager", lambda: manager)
    monkeypatch.setattr(executor_module, "PreExecutionPipeline", StubPreExecutionPipeline)
    process = Mock(pid=123, returncode=7)
    process.communicate.return_value = ("", "")
    popen = Mock(return_value=process)
    monkeypatch.setattr(executor_module.subprocess, "Popen", popen)
    (tmp_path / "cleanup.med").touch()
    return engine, schedule, execution, transport, popen


@pytest.mark.parametrize("check", ["initial", "preparation", "final"])
def test_refused_cleanup_stays_off_until_reenabled(refused_cleanup, monkeypatch, check):
    engine, schedule, execution, transport, popen = refused_cleanup
    reason = "Simulation Mode changed before launch"
    if check == "preparation":
        reason = "The saved database preparation step needs review"
        monkeypatch.setattr(StubPreExecutionPipeline, "require_ready", Mock(side_effect=ValueError(reason)))
    checks = [reason] if check == "initial" else [None, reason]
    monkeypatch.setattr(engine, "_simulation_block_reason", Mock(side_effect=checks))
    engine._execute_job(schedule, execution)
    popen.assert_not_called()
    db = SQLiteSchedulingDatabase(str(engine.db_manager.sqlite_db.db_path))
    saved = db.get_schedule_by_id(schedule.schedule_id)
    assert not saved.is_active
    message = saved.to_dict()["inactive_reason"]
    assert "late start, cleanup could not start" in message.lower() and reason in message
    transport.schedule_alert.assert_called_once()
    alert = transport.schedule_alert.call_args.kwargs
    assert [c.contact_id for c in alert["contacts"]] == schedule.notification_contacts
    assert alert["context"]["error_message"] == message
    saved.is_active = True
    assert engine.update_schedule(saved)
    for row in [engine.get_schedule(saved.schedule_id), db.get_schedule_by_id(saved.schedule_id)]:
        assert row.is_active and row.to_dict()["inactive_reason"] is None


def test_other_due_schedule_dispatches_after_cleanup_refusal(refused_cleanup, monkeypatch, tmp_path):
    engine, schedule, execution, _, popen = refused_cleanup
    # A refusal can include an abort description without indicating a robot abort.
    monkeypatch.setattr(engine, "_simulation_block_reason", lambda row:
                        "Manual abort review" if row.schedule_id == schedule.schedule_id else None)
    engine._execute_job(schedule, execution)
    state = engine.db_manager.get_manual_recovery_state()
    assert not state.active and not state.resume_required
    other = ScheduledExperiment("other", "Other", str(tmp_path / "other.med"), "once", start_time=datetime.now())
    (tmp_path / "other.med").touch()
    assert engine.db_manager.sqlite_db.create_schedule(other)
    engine._active_schedules[other.schedule_id] = other
    engine._running = True
    engine._process_due_job(other, datetime.now())
    queued, occurrence = engine._job_queue.get_nowait()
    assert engine._resolve_dispatch_block_reason(queued) is None
    start_lock = Mock()
    start_lock.acquire.return_value = None
    ready = engine._wait_until_dispatch_ready(queued.schedule_id, start_lock, occurrence)
    engine._execute_job(ready, occurrence, start_lock)
    popen.assert_called_once()
    assert popen.call_args.args[0][1] == other.experiment_path


@pytest.mark.parametrize("after_commit", [False, True])
def test_restart_finishes_refused_cleanup(refused_cleanup, monkeypatch, tmp_path, after_commit):
    engine, schedule, execution, transport, popen = refused_cleanup
    reason = "Simulation Mode changed"
    monkeypatch.setattr(engine, "_simulation_block_reason", Mock(side_effect=[None, reason]))
    stage = "_notify_execution_event" if after_commit else "_finalize_execution"
    with monkeypatch.context() as crash:
        crash.setattr(engine, stage, Mock(side_effect=RuntimeError("interrupted")))
        engine._execute_job(schedule, execution)
    engine.run_log_monitor = RunLogMonitor(engine.db_manager, reader=Mock(), directory=tmp_path)
    engine.run_log_monitor.restore()
    engine._evaluate_active_executions(datetime.now())
    engine._evaluate_active_executions(datetime.now())
    saved = engine.db_manager.get_schedule_by_id(schedule.schedule_id)
    assert not saved.is_active and reason in saved.inactive_reason
    popen.assert_not_called()
    transport.schedule_alert.assert_called_once()

def test_cleanup_refusal_with_default_timestamp(refused_cleanup, monkeypatch):
    engine, schedule, execution, transport, _ = refused_cleanup
    with engine.db_manager.sqlite_db._get_connection() as conn:
        conn.execute("UPDATE ScheduledExperiments SET updated_at = CURRENT_TIMESTAMP")
        conn.commit()
    monkeypatch.setattr(engine, "_simulation_block_reason", lambda row: "Simulation Mode changed")
    engine._execute_job(schedule, execution)
    saved = engine.db_manager.get_schedule_by_id(schedule.schedule_id)
    assert not saved.is_active and "Simulation Mode changed" in saved.inactive_reason
    assert engine.run_log_monitor.store.execution(execution.execution_id).status == "failed"
    assert not engine.run_log_monitor.store.restore()
    transport.schedule_alert.assert_called_once()


@pytest.mark.parametrize("stage", ["pending", "sent"])
def test_restart_between_notification_writes(refused_cleanup, monkeypatch, tmp_path, stage):
    engine, schedule, execution, transport, _ = refused_cleanup
    monkeypatch.setattr(engine, "_simulation_block_reason", lambda row: "Simulation Mode changed")
    with monkeypatch.context() as crash:
        if stage == "pending":
            create = engine.db_manager.create_notification_log

            def stop_after_pending(entry):
                assert create(entry)
                raise RuntimeError("stopped before transport")

            crash.setattr(engine.db_manager, "create_notification_log", stop_after_pending)
        else:
            crash.setattr(engine.run_log_monitor, "finish", Mock(side_effect=RuntimeError("stopped after send")))
        engine._execute_job(schedule, execution)
    row, = engine.db_manager.get_notification_logs()
    assert row.status == stage
    if stage == "pending":
        transport.schedule_alert.assert_not_called()
    engine.run_log_monitor = RunLogMonitor(engine.db_manager, reader=Mock(), directory=tmp_path)
    engine.run_log_monitor.restore()
    engine._evaluate_active_executions(datetime.now())
    engine._evaluate_active_executions(datetime.now())
    transport.schedule_alert.assert_called_once()
    sent, = engine.db_manager.get_notification_logs()
    assert sent.log_id == row.log_id and sent.status == "sent"


def test_cleanup_refusal_after_runner_edit(refused_cleanup, monkeypatch):
    engine, schedule, execution, transport, popen = refused_cleanup

    def edit_runner(*args):
        edited = engine.db_manager.get_schedule_by_id(schedule.schedule_id)
        edited.runner = "pyhsl"
        edited.timeout_config = TimeoutConfig()
        assert engine.update_schedule(edited)

    monkeypatch.setattr(engine, "_simulation_block_reason", Mock(side_effect=[None, "Simulation Mode changed"]))
    monkeypatch.setattr(StubPreExecutionPipeline, "require_ready", edit_runner)
    engine._execute_job(schedule, execution)
    saved = engine.db_manager.get_schedule_by_id(schedule.schedule_id)
    assert saved.runner == "pyhsl" and saved.is_active and saved.inactive_reason is None
    assert engine.run_log_monitor.store.execution(execution.execution_id).status == "failed"
    transport.schedule_alert.assert_called_once()
    assert transport.schedule_alert.call_args.kwargs["context"]["schedule_active"]
    popen.assert_not_called()


def test_interval_tick_preserves_cleanup_selection(refused_cleanup):
    engine, schedule, execution, _, popen = refused_cleanup
    engine._running = True
    start_lock = Mock()
    start_lock.acquire.return_value = None
    occurrence = engine._wait_until_dispatch_ready(schedule.schedule_id, start_lock, execution)
    engine._running_jobs.add(schedule.schedule_id)
    engine._update_interval_schedules(datetime.now())
    engine._execute_job(occurrence, execution, start_lock)
    popen.assert_called_once()
    assert popen.call_args.args[0][1] == schedule.timeout_config.cleanup_experiment_path


# An occurrence can be cancelled on either side of enqueue, but only before start.
# Cancellation ends a once schedule and moves a recurring schedule to its next time.
# A stale request or a failed write must leave the current occurrence intact. Moving
# the time keeps its queue identity across restart. A runner edit during start must
# not change the command, preparation, history, or next start of the picked run.
@pytest.fixture
def schedule_edit_engine(monkeypatch, tmp_path, request):
    manager = SchedulingDatabaseManager.__new__(SchedulingDatabaseManager)
    monkeypatch.setattr('backend.services.scheduling.sqlite_database.get_data_path', lambda: tmp_path)
    manager.sqlite_db = SQLiteSchedulingDatabase()
    manager.main_db_service = None
    monkeypatch.setattr(scheduler_engine, 'get_scheduling_database_manager', lambda: manager)
    monkeypatch.setattr(scheduler_engine, 'get_hamilton_process_monitor', StubMonitor)
    monkeypatch.setattr(scheduler_engine, 'get_hxrun_maintenance_service', StubHxRunMaintenanceService)
    monkeypatch.setattr(scheduler_engine, 'venus_dispatch_reason', lambda: None)
    from backend.services.scheduling.venus_start_lock import VenusStartLock
    monkeypatch.setattr(VenusStartLock, 'acquire', lambda self: None)
    config = SchedulerConfig(enable_notifications=False)
    engine = SchedulerEngine(config)
    engine._running = True
    due = datetime.now().replace(second=0, microsecond=0) - timedelta(minutes=2)
    method = tmp_path / 'old.med'
    method.touch()
    schedule_type = getattr(request, 'param', 'daily')
    schedule = ScheduledExperiment('wash', 'Daily tip wash', str(method), schedule_type, start_time=due)
    assert engine.add_schedule(schedule)
    return engine, schedule


@pytest.mark.parametrize('schedule_edit_engine', ['once', 'daily'], indirect=True)
@pytest.mark.parametrize('queued', [False, True])
def test_cancel_run_http(schedule_edit_engine, monkeypatch, queued):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from backend.api import scheduling as api

    engine, schedule = schedule_edit_engine
    storage = engine.db_manager.sqlite_db
    monkeypatch.setattr(api, 'get_services', lambda: (engine, engine.db_manager, None))
    monkeypatch.setattr(api, 'log_action', lambda **kwargs: None)
    app = FastAPI()
    app.include_router(api.router)
    user = {'role': 'user', 'username': 'operator'}
    app.dependency_overrides[api.get_current_user] = lambda: user
    client = TestClient(app, client=('127.0.0.1', 50000))
    route = '/api/scheduling/wash/cancel-run'
    due = schedule.start_time
    body = {'due_time': due.isoformat()}
    if queued:
        engine._process_due_job(schedule, datetime.now())
        before, = storage.get_execution_history('wash')
    assert client.post(route, json=body, headers={'x-forwarded-for': '8.8.8.8'}).status_code == 403
    user['role'] = 'viewer'
    assert client.post(route, json=body).status_code == 403
    user['role'] = 'user'
    assert client.post(route, json={'due_time': (due - timedelta(days=1)).isoformat()}).status_code == 409
    with storage._get_connection() as conn:
        conn.execute("CREATE TRIGGER reject_cancellation BEFORE INSERT ON JobExecutions "
                     "WHEN NEW.status = 'cancelled' BEGIN SELECT RAISE(ABORT, 'fixture failure'); END")
        conn.commit()
    assert client.post(route, json=body).status_code == 503
    unchanged = storage.get_schedule_by_id('wash')
    assert unchanged.is_active and unchanged.start_time == due
    assert [row['status'] for row in storage.get_execution_history('wash')] == (['pending'] if queued else [])
    with storage._get_connection() as conn:
        conn.execute('DROP TRIGGER reject_cancellation')
        conn.commit()

    response = client.post(route, json=body)
    assert response.status_code == 200, response.text
    assert client.post(route, json=body).status_code == 409
    engine._process_due_job(schedule, datetime.now())  # A scheduler tick may have read it before cancellation.
    assert not engine.get_runtime_queue_status()['queued_jobs']
    restarted = SchedulerEngine(engine.config)
    restarted._load_schedules_from_database()
    restarted._restore_queued_jobs()
    assert not restarted._find_due_jobs(datetime.now())
    assert not restarted.get_runtime_queue_status()['queued_jobs']
    saved = storage.get_schedule_by_id('wash')
    recurring = schedule.schedule_type == 'daily'
    next_run = due + timedelta(days=1) if recurring else None
    assert saved.is_active == recurring
    assert saved.start_time == next_run
    expected_next_runs = {'wash': next_run.isoformat()} if next_run else {}
    assert engine.get_next_run_times() == expected_next_runs
    assert restarted.get_next_run_times() == expected_next_runs
    row, = client.get('/api/scheduling/executions/history?schedule_id=wash').json()['data']
    assert row['status'] == 'cancelled' and row['start_time'] is None and row['end_time']
    assert row['due_time'] == due.isoformat() and row['cancelled_by'] == 'operator'
    assert row['execution_id'] == response.json()['data']['execution_id']
    if queued:
        assert row['execution_id'] == before['execution_id']
    assert engine.remove_schedule('wash')
    archived, = storage.get_execution_history('wash')
    assert archived['due_time'] == row['due_time'] and archived['cancelled_by'] == 'operator'


def test_rescheduled_queue_keeps_execution_through_restart(schedule_edit_engine, monkeypatch):
    engine, schedule = schedule_edit_engine
    storage = engine.db_manager.sqlite_db
    engine._process_due_job(schedule, datetime.now())
    original, = storage.get_execution_history('wash')
    moved = storage.get_schedule_by_id('wash')
    moved.start_time = datetime.now() + timedelta(hours=1)
    moved.runner = 'pyhsl'
    moved.experiment_path = 'pyhsl:wash'
    moved.protocol_id = 'wash'
    moved.parameters = {'cycles': 2}
    assert engine.update_schedule(moved)
    with pytest.raises(scheduler_engine.SafetyConflict, match='no longer queued or due'):
        engine.cancel_run('wash', schedule.start_time, 'operator')
    running = ScheduledExperiment('feed', 'Cell feeding · stack 1', 'feed.med', 'once')
    engine._active_schedules['feed'] = running
    engine._running_jobs.add('feed')
    queued, = engine.get_runtime_queue_status()['queued_job_details']
    assert queued['due_time'] == moved.start_time.isoformat()
    assert queued['runner'] == 'pyhsl' and queued['waiting_reason'] == 'Behind Cell feeding · stack 1'

    restarted = SchedulerEngine(engine.config)
    restarted._running = True
    restarted._load_schedules_from_database()
    restarted._restore_queued_jobs()
    assert not restarted._find_due_jobs(datetime.now())
    assert restarted.get_runtime_queue_status()['queued_jobs'] == 1
    monkeypatch.setattr(restarted, '_resolve_dispatch_block_reason', lambda _: None)
    clock = Mock(wraps=datetime)
    clock.now.return_value = moved.start_time + timedelta(seconds=1)
    monkeypatch.setattr(scheduler_engine, 'datetime', clock)
    picked, = restarted._find_due_jobs(clock.now())
    restarted._process_due_job(picked, clock.now())

    def launch(snapshot, execution, start_lock):
        assert snapshot.start_time == moved.start_time and snapshot.parameters == {'cycles': 2}
        assert execution.execution_id == original['execution_id']
        restarted._running = False

    launch_job = Mock(side_effect=launch)
    monkeypatch.setattr(restarted, '_execute_job', launch_job)
    restarted._job_worker_loop()
    launch_job.assert_called_once()


def test_runner_switch_during_venus_start_keeps_picked_settings(schedule_edit_engine, monkeypatch):
    engine, schedule = schedule_edit_engine
    storage = engine.db_manager.sqlite_db
    engine._process_due_job(schedule, datetime.now())
    monkeypatch.setattr(engine, '_simulation_block_reason', lambda _: None)
    original = engine.run_log_monitor.prepare
    monkeypatch.setattr(engine.run_log_monitor.reader, 'boundary', lambda _: ('', ''))
    monkeypatch.setattr(engine.run_log_monitor, 'check', lambda _: SimpleNamespace(run_state='Complete'))
    popen = Mock(return_value=Mock(pid=42, returncode=0, communicate=lambda: ('', '')))
    monkeypatch.setattr(executor_module.subprocess, 'Popen', popen)
    following = schedule.start_time + timedelta(days=2)

    def edit_during_start(snapshot, execution, path, terminate_schedule):
        with pytest.raises(scheduler_engine.SafetyConflict, match='already started'):
            engine.cancel_run('wash', schedule.start_time, 'operator')
        edited = storage.get_schedule_by_id('wash')
        edited.experiment_name = 'New protocol'
        edited.runner = 'pyhsl'
        edited.protocol_id = 'wash'
        edited.experiment_path = 'pyhsl:wash'
        edited.parameters = {'cycles': 3}
        edited.start_time = following
        assert engine.update_schedule(edited)
        try:
            return original(snapshot, execution, path, terminate_schedule)
        finally:
            engine._job_queue.put(None)

    monkeypatch.setattr(engine.run_log_monitor, 'prepare', edit_during_start)
    launch = engine._execute_job

    def stop_after_launch(*args):
        launch(*args)
        engine._running = False

    monkeypatch.setattr(engine, '_execute_job', stop_after_launch)
    engine._job_worker_loop()
    popen.assert_called_once()
    assert popen.call_args.args[0][1] == schedule.experiment_path
    result, = storage.get_execution_history('wash')
    assert (result['status'], result['runner'], result['experiment_name'], result['experiment_path']) == (
        'completed', 'venus', schedule.experiment_name, schedule.experiment_path)
    assert result['due_time'] == schedule.start_time.isoformat()
    edited = storage.get_schedule_by_id('wash')
    assert edited.runner == 'pyhsl' and edited.parameters == {'cycles': 3} and edited.start_time == following


# A later queued time must not block other due work. A one-off edit during start
# must remain available as a later run, and the reverse runner switch must use
# the original parameters even through restart recovery.
def test_future_queue_yields_to_other_due_work(schedule_edit_engine, monkeypatch):
    engine, schedule = schedule_edit_engine
    engine._process_due_job(schedule, datetime.now())
    moved = engine.db_manager.get_schedule_by_id('wash')
    moved.start_time = datetime.now() + timedelta(hours=1)
    assert engine.update_schedule(moved)
    other = ScheduledExperiment('feed', 'Feeding', schedule.experiment_path, 'once', start_time=schedule.start_time)
    assert engine.add_schedule(other)
    engine._process_due_job(other, datetime.now())
    monkeypatch.setattr(engine, '_resolve_dispatch_block_reason', lambda _: None)

    def launched(snapshot, execution, start_lock):
        assert snapshot.schedule_id == 'feed'
        engine._running = False

    launch = Mock(side_effect=launched)
    monkeypatch.setattr(engine, '_execute_job', launch)
    engine._job_worker_loop()
    launch.assert_called_once()
    pending = engine.db_manager.sqlite_db.get_execution_history('wash')
    assert len(pending) == 1 and pending[0]['status'] == 'pending'


def test_pyhsl_switch_during_start_keeps_snapshot(schedule_edit_engine, monkeypatch):
    from backend.services.scheduling import pyhsl_runner
    engine, schedule = schedule_edit_engine
    schedule.runner = 'pyhsl'
    schedule.protocol_id = 'wash'
    schedule.protocol_revision = 'revision-1'
    schedule.parameters = {'cycles': 2}
    schedule.experiment_path = 'pyhsl:wash'
    schedule.schedule_type = 'once'
    assert engine.update_schedule(schedule)
    engine._process_due_job(schedule, datetime.now())
    monkeypatch.setattr(engine, '_resolve_dispatch_block_reason', lambda _: None)
    later = schedule.start_time + timedelta(days=1)

    def edit(*args):
        edited = engine.db_manager.get_schedule_by_id('wash')
        edited.runner = 'venus'
        edited.experiment_path = 'later.med'
        edited.parameters = {}
        edited.start_time = later
        assert engine.update_schedule(edited)

    monkeypatch.setattr(pyhsl_runner, 'PreExecutionPipeline', Mock(return_value=Mock(prepare=edit)))
    client = Mock()
    client.post.side_effect = [{'protocol': {'revision': 'revision-1'}}, {'run_id': 'run-1'}]
    monkeypatch.setattr(engine.pyhsl_runner, 'client', client)

    def follow(snapshot, execution):
        assert snapshot.parameters == {'cycles': 2} and snapshot.runner == 'pyhsl'
        restored = SchedulerEngine(engine.config)
        resumed, = restored.pyhsl_runner.unfinished()
        assert resumed.schedule_snapshot['parameters'] == {'cycles': 2}
        assert resumed.schedule_snapshot['runner'] == 'pyhsl'
        execution.status = 'completed'
        execution.end_time = datetime.now()
        engine._finalize_execution(snapshot, execution)
        engine._running = False

    monkeypatch.setattr(engine.pyhsl_runner, '_follow', follow)
    engine._job_worker_loop()
    assert [call.args[0] for call in client.post.call_args_list] == ['/validate', '/runs']
    assert client.post.call_args_list[-1].args[1]['parameters'] == {'cycles': 2}
    row, = engine.db_manager.sqlite_db.get_execution_history('wash')
    assert row['runner'] == 'pyhsl' and row['status'] == 'completed'
    saved = engine.db_manager.get_schedule_by_id('wash')
    assert saved.runner == 'venus' and saved.start_time == later and saved.is_active


def test_venus_restart_completion_preserves_later_once_edit(schedule_edit_engine, monkeypatch, tmp_path):
    engine, schedule = schedule_edit_engine
    monkeypatch.setattr(engine, '_simulation_block_reason', lambda _: None)
    schedule.schedule_type = 'once'
    assert engine.update_schedule(schedule)
    execution = JobExecution('', 'wash', 'pending')
    with engine.launch_guard(schedule, execution):
        pass
    engine.run_log_monitor.prepare(schedule, execution, schedule.experiment_path)
    engine.run_log_monitor.launched(execution.execution_id, 123)
    later = schedule.start_time + timedelta(days=1)
    edited = engine.db_manager.get_schedule_by_id('wash')
    edited.start_time = later
    assert engine.update_schedule(edited)
    reader = Mock()
    reader.find.return_value = {'guid': 'fixture', 'state': 'Complete', 'end_time': datetime.now().isoformat()}
    engine.run_log_monitor = RunLogMonitor(engine.db_manager, reader=reader, directory=tmp_path)
    engine.run_log_monitor.restore()
    engine._evaluate_active_executions(datetime.now())
    saved = engine.db_manager.get_schedule_by_id('wash')
    assert saved.is_active and saved.start_time == later
    assert engine.run_log_monitor.store.execution(execution.execution_id).status == 'completed'
