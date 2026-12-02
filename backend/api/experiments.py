"""Read recent native runs from HamiltonVectorDB."""
import logging
import sqlite3
import time
from pathlib import PureWindowsPath

from fastapi import APIRouter, Depends, Query
from pyodbc import Error as OdbcError

from backend.api.response_formatter import ResponseFormatter, ResponseMetadata
from backend.constants import HAMILTON_STATE_MAPPING
from backend.services.auth import get_current_user
from backend.services.database import DatabaseConnectionError, get_database_service
from backend.services.experiment_monitor import query_latest_experiment
from backend.services.pyhsl_monitor import experiment_runner
from backend.services.scheduling import get_scheduling_database_manager
from backend.services.scheduling.run_log_store import RunLogStore
from backend.services.sqlite_safety import StorageUnavailable
from backend.utils.datetime import parse_iso_datetime_to_local

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/experiments", tags=["experiments"])


def get_run_log_store():
    return RunLogStore(get_scheduling_database_manager().sqlite_db)


def _run_record(row, runner, started_by, schedule_status):
    guid = str(row["RunGUID"])
    started_at = parse_iso_datetime_to_local(row["StartTime"])
    ended_at = parse_iso_datetime_to_local(row["EndTime"])
    minutes = ((ended_at - started_at).total_seconds() / 60 if started_at and ended_at else None)
    status = HAMILTON_STATE_MAPPING.get(str(row["RunState"]), "Unknown").lower()
    status = {"complete": "completed", "error": "failed"}.get(status, status)
    return {
        "run_guid": guid,
        "name": runner.get("protocol") or PureWindowsPath(row["MethodName"] or "").stem,
        "runner": runner["runner"],
        "started_by": started_by,
        "start_time": row["StartTime"],
        "duration_minutes": int(minutes) if minutes is not None and minutes >= 0 else None,
        "status": schedule_status or status,
        "pyhsl_run_id": runner.get("run_id"),
    }


@router.get("/recent")
def get_recent_experiments(limit: int = Query(10, ge=1), current_user=Depends(get_current_user)):
    start_time = time.time()
    try:
        result = query_latest_experiment(get_database_service(), limit)
    except (DatabaseConnectionError, OdbcError):
        logger.exception("Could not read recent Hamilton runs")
        return ResponseFormatter.service_unavailable("Database unavailable")
    if result.get("error"):
        logger.warning("Database query failed: %s", result["error"])
        return ResponseFormatter.service_unavailable("Database unavailable", details=result["error"])

    rows = result["rows"]
    runners = [experiment_runner(row["MethodName"]) for row in rows]
    native_keys = [str(row["RunGUID"]).replace("-", "").lower() for row in rows]
    pyhsl_ids = [runner.get("run_id") for runner in runners]
    try:
        matches = get_run_log_store().match_recent_runs(native_keys, pyhsl_ids) if rows else {}
    except (sqlite3.Error, StorageUnavailable):
        logger.exception("Could not match recent runs to scheduler history")
        return ResponseFormatter.service_unavailable("Scheduler history unavailable")

    data = []
    for row, runner, guid, run_id in zip(rows, runners, native_keys, pyhsl_ids):
        key = ("venus", guid) if ("venus", guid) in matches else ("pyhsl", run_id)
        status = matches.get(key)
        started_by = "schedule" if status else None if key in matches else runner.get("started_by")
        data.append(_run_record(row, runner, started_by, status))
    metadata = ResponseMetadata()
    metadata.set_execution_time(start_time)
    metadata.add_metadata("operation", "get_recent_experiments")
    metadata.add_metadata("user_id", current_user.get("user_id"))
    return ResponseFormatter.success(data=data, metadata=metadata, message="Recent experiments retrieved successfully")


# Remove once Overview migrates to /api/experiments/recent.
@router.get("/latest")
def get_latest_experiment(current_user=Depends(get_current_user)):
    start_time = time.time()
    try:
        result = query_latest_experiment(get_database_service())
    except (DatabaseConnectionError, OdbcError):
        logger.exception("Could not read the latest Hamilton run")
        return ResponseFormatter.service_unavailable("Database unavailable")
    if result.get("error"):
        logger.warning("Database query failed: %s", result["error"])
        return ResponseFormatter.service_unavailable("Database unavailable", details=result["error"])

    metadata = ResponseMetadata()
    metadata.set_execution_time(start_time)
    metadata.add_metadata("operation", "get_latest_experiment")
    metadata.add_metadata("user_id", current_user.get("user_id"))
    rows = result.get("rows") or []
    metadata.add_metadata("experiment_found", bool(rows))
    if not rows:
        return ResponseFormatter.success(data=None, metadata=metadata, message="No experiments found")

    row = rows[0]
    data = {
        "run_guid": row.get("RunGUID"),
        "method_name": row.get("MethodName"),
        **experiment_runner(row.get("MethodName")),
        "start_time": row.get("StartTime"),
        "end_time": row.get("EndTime"),
        "run_state": row.get("RunState"),
    }
    if data.get("protocol") is None:
        data.pop("protocol", None)
    metadata.add_metadata("method_name", data["method_name"])
    metadata.add_metadata("run_state", data["run_state"])
    return ResponseFormatter.success(data=data, metadata=metadata, message="Latest experiment retrieved successfully")
