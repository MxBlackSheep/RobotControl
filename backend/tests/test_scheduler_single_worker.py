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
from backend.services.scheduling import pyhsl_runner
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
    ready = engine._wait_until_dispatch_ready(queued.schedule_id, occurrence)
    engine._execute_job(ready, occurrence)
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


@pytest.mark.parametrize("cleanup", [False, True], ids=["one_off", "late_cleanup"])
def test_runner_edit_after_venus_launch(refused_cleanup, tmp_path, cleanup):
    engine, schedule, execution, _, popen = refused_cleanup
    if not cleanup:
        primary = tmp_path / "primary.med"
        primary.touch()
        schedule.experiment_path = str(primary)
        schedule.schedule_type = "once"
        schedule.interval_hours = None
        schedule.timeout_config = TimeoutConfig()
        assert engine.update_schedule(schedule)
    method = schedule.timeout_config.cleanup_experiment_path if cleanup else schedule.experiment_path

    def edit_during_run():
        edited = engine.db_manager.get_schedule_by_id(schedule.schedule_id)
        edited.runner = "pyhsl"
        edited.timeout_config = TimeoutConfig()
        assert engine.update_schedule(edited)
        return "", ""

    popen.return_value.communicate.side_effect = edit_during_run
    popen.return_value.returncode = 0
    engine.run_log_monitor.reader.find.return_value = {
        "guid": "fixture", "state": "Complete", "end_time": datetime.now().isoformat(),
    }
    engine._execute_job(schedule, execution)

    assert popen.call_args.args[0][1] == method
    assert execution.status == "completed"
    saved = engine.db_manager.get_schedule_by_id(schedule.schedule_id)
    assert saved.runner == "pyhsl"
    assert not saved.is_active


@pytest.mark.parametrize("cleanup", [False, True], ids=["one_off", "late_cleanup"])
def test_restart_after_venus_launch_and_runner_edit(refused_cleanup, tmp_path, cleanup):
    engine, schedule, execution, _, _ = refused_cleanup
    if not cleanup:
        schedule.schedule_type = "once"
        schedule.interval_hours = None
        schedule.timeout_config = TimeoutConfig()
        assert engine.update_schedule(schedule)
    method = schedule.timeout_config.cleanup_experiment_path if cleanup else schedule.experiment_path
    monitor = engine.run_log_monitor
    monitor.prepare(schedule, execution, method, terminate_schedule=cleanup)
    monitor.launched(execution.execution_id, 123)
    assert not monitor.store.execution(execution.execution_id).hamilton_command

    schedule.runner = "pyhsl"
    schedule.timeout_config = TimeoutConfig()
    assert engine.update_schedule(schedule)
    monitor.reader.find.return_value = {
        "guid": "fixture", "state": "Complete", "end_time": datetime.now().isoformat(),
    }
    engine.run_log_monitor = RunLogMonitor(engine.db_manager, reader=monitor.reader, directory=tmp_path)
    engine.run_log_monitor.restore()
    engine._evaluate_active_executions(datetime.now())

    assert monitor.store.execution(execution.execution_id).status == "completed"
    saved = engine.db_manager.get_schedule_by_id(schedule.schedule_id)
    assert saved.runner == "pyhsl" and not saved.is_active
    assert saved.schedule_id not in {s.schedule_id for s in engine.db_manager.get_active_schedules()}
    assert not monitor.store.restore()


def test_failed_venus_observation_finishes_with_invalid_start_time(refused_cleanup):
    engine, schedule, execution, transport, _ = refused_cleanup
    monitor = engine.run_log_monitor
    monitor.prepare(schedule, execution, schedule.experiment_path)
    monitor.launched(execution.execution_id, 123)
    execution.status = "failed"
    execution.error_message = "Process exited with return code 7"
    execution.end_time = datetime.now()
    monitor.process_finished(execution)
    with engine.db_manager.sqlite_db._get_connection() as conn:
        conn.execute("UPDATE ScheduledExperiments SET start_time = 'invalid' WHERE schedule_id = ?",
                     (schedule.schedule_id,))
        conn.commit()

    engine._evaluate_active_executions(datetime.now())
    assert monitor.store.execution(execution.execution_id).status == "failed"
    assert not monitor.store.restore()
    transport.schedule_alert.assert_called_once()
    assert "next_run_time" not in transport.schedule_alert.call_args.kwargs["context"]


def assert_runner_edit_refusal(refused_cleanup, runner, saved_start, message):
    engine, schedule, execution, transport, _ = refused_cleanup
    saved = engine.db_manager.get_schedule_by_id(schedule.schedule_id)
    assert saved.runner == runner and saved.is_active and saved.inactive_reason is None
    assert saved.start_time == saved_start
    recorded = engine.run_log_monitor.store.execution(execution.execution_id)
    assert recorded.status == "failed" and recorded.error_message == message
    recovery = engine.db_manager.get_manual_recovery_state()
    assert not saved.recovery_required and not recovery.active and not recovery.resume_required
    transport.schedule_alert.assert_called_once()
    context = transport.schedule_alert.call_args.kwargs["context"]
    assert context["schedule_active"] and context["next_run_time"] == saved_start.isoformat()


@pytest.mark.parametrize("schedule_type", ["once", "interval"])
def test_cleanup_refusal_after_runner_edit(refused_cleanup, monkeypatch, schedule_type):
    engine, schedule, execution, _, popen = refused_cleanup
    saved_start = schedule.start_time + timedelta(minutes=1)

    def edit_runner(*args):
        edited = engine.db_manager.get_schedule_by_id(schedule.schedule_id)
        edited.runner = "pyhsl"
        edited.schedule_type = schedule_type
        edited.interval_hours = 6 if schedule_type == "interval" else None
        edited.start_time = saved_start
        edited.timeout_config = TimeoutConfig()
        assert engine.update_schedule(edited)

    monkeypatch.setattr(StubPreExecutionPipeline, "require_ready", edit_runner)
    engine._execute_job(schedule, execution)
    popen.assert_not_called()
    assert_runner_edit_refusal(refused_cleanup, "pyhsl", saved_start,
                              "The schedule was changed to PyHSL while it was starting; it did not run")


@pytest.mark.parametrize("schedule_type", ["once", "interval"])
def test_pyhsl_refusal_after_runner_edit(refused_cleanup, monkeypatch, schedule_type):
    engine, schedule, execution, _, _ = refused_cleanup
    schedule.schedule_type = schedule_type
    schedule.interval_hours = 6 if schedule_type == "interval" else None
    saved_start = schedule.start_time + timedelta(minutes=1)
    schedule.runner = "pyhsl"
    schedule.timeout_config = TimeoutConfig()
    assert engine.update_schedule(schedule)
    execution.status = "pending"
    engine._running = True
    pipeline = Mock()

    def edit_runner(*args):
        edited = engine.db_manager.get_schedule_by_id(schedule.schedule_id)
        edited.runner = "venus"
        edited.start_time = saved_start
        assert engine.update_schedule(edited)

    pipeline.return_value.prepare.side_effect = edit_runner
    monkeypatch.setattr(pyhsl_runner, "PreExecutionPipeline", pipeline)
    client = Mock()
    client.post.side_effect = [{"protocol": {"revision": schedule.protocol_revision}}, {"run_id": "fixture"}]
    monkeypatch.setattr(engine.pyhsl_runner, "client", client)
    monkeypatch.setattr(engine.pyhsl_runner, "_follow", Mock())
    engine._execute_job(schedule, execution)

    assert [call.args[0] for call in client.post.call_args_list] == ["/validate"]
    assert_runner_edit_refusal(refused_cleanup, "venus", saved_start,
                              "The schedule was changed to VENUS while it was starting; it did not run")


def test_interval_tick_preserves_cleanup_selection(refused_cleanup):
    engine, schedule, execution, _, popen = refused_cleanup
    engine._running = True
    occurrence = engine._wait_until_dispatch_ready(schedule.schedule_id, execution)
    engine._running_jobs.add(schedule.schedule_id)
    engine._update_interval_schedules(datetime.now())
    engine._execute_job(occurrence, execution)
    popen.assert_called_once()
    assert popen.call_args.args[0][1] == schedule.timeout_config.cleanup_experiment_path
