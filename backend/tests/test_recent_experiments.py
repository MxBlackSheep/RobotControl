"""Recent HxRun reads distinguish service failure from an empty history and match by identity."""
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api import experiments
from backend.services import pyhsl_monitor
from backend.services.auth import get_current_user
from backend.services.database import DatabaseConnectionError
from backend.services.scheduling import sqlite_database
from backend.services.scheduling.run_log_store import RunLogStore


@pytest.fixture
def history(tmp_path, monkeypatch):
    monkeypatch.setattr(sqlite_database, "get_data_path", lambda: tmp_path)
    store = RunLogStore(sqlite_database.SQLiteSchedulingDatabase())
    monkeypatch.setattr(experiments, "get_run_log_store", lambda: store)
    app = FastAPI()
    app.include_router(experiments.router)
    return app, store


def test_recent_is_signed_in_capped_and_returns_empty(history, monkeypatch):
    app, _ = history
    calls = []

    def query(sql, params):
        calls.append((sql, params))
        return {"rows": []}

    monkeypatch.setattr(experiments, "get_database_service", lambda: SimpleNamespace(execute_query=query))
    with TestClient(app, client=("192.0.2.1", 5000)) as client:
        assert client.get("/api/experiments/recent").status_code == 401
        for role in ("user", "admin", "viewer"):
            app.dependency_overrides[get_current_user] = lambda: {"role": role}
            response = client.get("/api/experiments/recent?limit=500")
            assert response.status_code == 200
            assert response.json()["data"] == []
        assert client.get("/api/experiments/recent?limit=0").status_code == 422
    assert [params for _, params in calls] == [(50,)] * 3
    assert all("ORDER BY StartTime DESC" in sql for sql, _ in calls)


def test_latest_preserves_dashboard_response(history, monkeypatch):
    app, _ = history
    row = dict(RunGUID="a" * 32, MethodName=r"C:\Methods\fixture.med",
               StartTime="2026-12-02T10:00:00", EndTime=None, RunState=128)
    rows = [row]

    def query(sql, params):
        assert params == (1,)
        return {"rows": rows}

    monkeypatch.setattr(experiments, "get_database_service", lambda: SimpleNamespace(execute_query=query))
    with TestClient(app) as client:
        assert client.get("/api/experiments/latest").status_code == 401
        app.dependency_overrides[get_current_user] = lambda: {"role": "viewer"}
        response = client.get("/api/experiments/latest")
        assert response.status_code == 200
        assert response.json()["data"] == dict(
            run_guid=row["RunGUID"], method_name=row["MethodName"], runner="venus", started_by="venus",
            start_time=row["StartTime"], end_time=None, run_state=128,
        )
        rows.clear()
        empty = client.get("/api/experiments/latest")
        assert empty.status_code == 200
        assert empty.json()["data"] is None


def test_recent_unavailable(history, monkeypatch):
    app, _ = history
    app.dependency_overrides[get_current_user] = lambda: {"role": "user"}

    def unavailable():
        raise DatabaseConnectionError("offline")

    monkeypatch.setattr(experiments, "get_database_service", unavailable)
    with TestClient(app) as client:
        response = client.get("/api/experiments/recent")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert response.json()["data"] is None


def test_recent_matches_exact_native_and_pyhsl_execution_ids(history, monkeypatch):
    app, store = history
    app.dependency_overrides[get_current_user] = lambda: {"role": "viewer"}
    session_id = "c" * 32
    monitor = pyhsl_monitor.get_pyhsl_monitor()
    monkeypatch.setattr(monitor, "_sessions", {
        session_id: {"protocol": "Scheduled protocol", "run_id": "pyhsl-scheduled", "origin": "machine"},
        "d" * 32: {"protocol": "Manual protocol", "run_id": "pyhsl-manual", "origin": "person"},
    })
    with store.database._get_connection() as conn:
        conn.execute("""
            INSERT INTO JobExecutionsArchive (execution_id, schedule_id, status, created_at, pyhsl)
            VALUES ('pyhsl-archive', 'pyhsl-schedule', 'failed', '2026-12-02',
                    ?), ('native-archive', 'removed-native', 'failed', '2026-12-02', NULL)
        """, (json.dumps({"run_id": "pyhsl-scheduled", "result": {"hold": True}}),))
        conn.execute("""
            INSERT INTO ExecutionMonitoring (execution_id, schedule_id, finished, data)
            VALUES ('native-archive', 'removed-native', 1, ?)
        """, (json.dumps({"run_guid": "a" * 32}),))
        conn.execute("""
            INSERT INTO ScheduledExperiments (
                schedule_id, experiment_name, experiment_path, schedule_type,
                recovery_required, recovery_marked_by, recovery_marked_at, recovery_note
            ) VALUES ('held', 'Held method', 'held.med', 'once', 1, 'scheduler', '2026-12-02T10:05:00', ?),
                     ('pyhsl-schedule', 'PyHSL method', 'held.py', 'once', 0, NULL, NULL, NULL)
        """, ("Hamilton reported run " + "9" * 32 + " as Aborted",))
        conn.execute("""
            INSERT INTO JobExecutions (execution_id, schedule_id, status, end_time)
            VALUES ('native-held', 'held', 'failed', '2026-12-02T10:04:45')
        """)
        conn.execute("""
            INSERT INTO ExecutionMonitoring (execution_id, schedule_id, finished, data)
            VALUES ('native-held', 'held', 1, ?)
        """, (json.dumps({"run_guid": "9" * 32}),))
        conn.commit()
    store.database.mark_recovery_atomic("pyhsl-schedule", "PyHSL recovery required", "scheduler")

    def row(guid, method, end_time="2026-12-02T10:04:45"):
        return dict(RunGUID=guid, MethodName=method, StartTime="2026-12-02T10:00:00",
                    EndTime=end_time, RunState=128)

    rows = [
        row("b" * 32, f"C:/PyHSL/sessions/{session_id}/host/ManagedHost.hsl"),
        row("A" * 32, r"C:\Methods\same.med"),
        row("e" * 32, r"C:\Methods\same.med"),
        row("9" * 32, r"C:\Methods\held.med"),
        row("f" * 32, f"C:/PyHSL/sessions/{'d' * 32}/host/ManagedHost.hsl"),
        row("1" * 32, f"C:/PyHSL/sessions/{'e' * 32}/host/ManagedHost.hsl", None),
    ]
    monkeypatch.setattr(experiments, "get_database_service", lambda: SimpleNamespace(
        execute_query=lambda sql, params: {"rows": rows}
    ))
    with TestClient(app, client=("127.0.0.1", 5000)) as client:
        response = client.get("/api/experiments/recent?limit=6")
        revision = store.database.get_manual_recovery_state().safety_revision
        store.database.resolve_recovery_atomic("pyhsl-schedule", "Recovered", "admin", revision)
        resolved = client.get("/api/experiments/recent?limit=6")
    assert response.status_code == 200
    actual = response.json()["data"]
    assert actual[0] == dict(run_guid="b" * 32, name="Scheduled protocol", runner="pyhsl",
                             started_by="schedule", start_time="2026-12-02T10:00:00",
                             duration_minutes=4, status="recovery_required", pyhsl_run_id="pyhsl-scheduled")
    assert [(run["started_by"], run["status"]) for run in actual[1:]] == [
        ("schedule", "failed"), ("venus", "completed"), ("schedule", "recovery_required"),
        ("pyhsl", "completed"), (None, "completed"),
    ]
    assert actual[-1]["duration_minutes"] is None
    assert actual[-1]["pyhsl_run_id"] is None
    assert resolved.status_code == 200
    assert resolved.json()["data"] == [dict(actual[0], status="failed"), *actual[1:]]


def test_recent_does_not_latch_scheduler_when_history_is_unavailable(history, monkeypatch):
    app, store = history
    app.dependency_overrides[get_current_user] = lambda: {"role": "user"}
    with store.database._get_connection() as conn:
        conn.execute("DROP TABLE ExecutionMonitoring")
        conn.commit()
    monkeypatch.setattr(experiments, "get_database_service", lambda: SimpleNamespace(
        execute_query=lambda sql, params: {"rows": [dict(
            RunGUID="a" * 32, MethodName="Fixture", StartTime=None, EndTime=None, RunState=128,
        )]},
    ))
    with TestClient(app) as client:
        assert client.get("/api/experiments/recent").status_code == 503
    assert not store.database._safety_fault
