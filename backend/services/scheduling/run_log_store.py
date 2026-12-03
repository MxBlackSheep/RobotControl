"""Transactional storage for run observation and its notification outbox."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from typing import Any, Dict, Optional

from backend.models import JobExecution, ScheduledExperiment
from backend.services.scheduling.schedule_review import ScheduleReview
from backend.utils.datetime import parse_iso_datetime_to_local, utc_now_as_local_naive

MONITOR_EVENTS = ("log_inactive", "monitoring_unavailable")


class RunLogStore:
    def __init__(self, database):
        self.database = database

    def restore(self):
        with self.database._get_connection() as conn:
            rows = conn.execute("SELECT data FROM ExecutionMonitoring WHERE finished = 0").fetchall()
            # A crash may have happened between SMTP acceptance and recording success.
            conn.execute("UPDATE NotificationLog SET status = 'unknown', error_message = 'Delivery was interrupted; check recipients before resending.' WHERE status = 'sending' AND event_type IN (?, ?, 'execution_failed')", MONITOR_EVENTS)
            conn.execute("""
                UPDATE NotificationLog SET status = 'cancelled', processed_at = ?
                WHERE event_type IN (?, ?) AND status IN ('pending', 'error')
                  AND execution_id IN (SELECT execution_id FROM ExecutionMonitoring WHERE finished = 1)
            """, (datetime.now().isoformat(), *MONITOR_EVENTS))
            conn.commit()
            return [json.loads(row["data"]) for row in rows]

    def unfinished_executions(self):
        with self.database._get_connection() as conn:
            return [JobExecution.from_dict(dict(row)) for row in conn.execute(
                "SELECT * FROM JobExecutions WHERE status = 'running' AND pyhsl IS NULL"
            )]

    def save(self, data: Dict[str, Any], alert: Optional[Dict[str, Any]] = None):
        """Save observation and enqueue/cancel alerts in the same transaction."""
        with self.database._get_connection() as conn:
            conn.execute("""
                INSERT INTO ExecutionMonitoring (execution_id, schedule_id, finished, data)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(execution_id) DO UPDATE SET finished = excluded.finished, data = excluded.data
            """, (data["execution_id"], data["schedule_id"], int(data["finished"]), json.dumps(data)))
            active_id = data.get("active_alert_id") or ""
            conn.execute("""
                UPDATE NotificationLog SET status = 'cancelled', processed_at = ?
                WHERE execution_id = ? AND event_type IN (?, ?)
                  AND status IN ('pending', 'error') AND log_id != ?
            """, (datetime.now().isoformat(), data["execution_id"], *MONITOR_EVENTS, active_id))
            if alert:
                schedule_id = data['schedule_id'] if conn.execute('SELECT 1 FROM ScheduledExperiments WHERE schedule_id = ?', (data['schedule_id'],)).fetchone() else None
                alert = {**alert, 'original_schedule_id': data['schedule_id']}
                conn.execute("""
                    INSERT OR IGNORE INTO NotificationLog
                    (log_id, schedule_id, execution_id, event_type, status, recipients, triggered_at, metadata)
                    VALUES (?, ?, ?, ?, 'pending', '[]', ?, ?)
                """, (active_id, schedule_id, data["execution_id"], alert["event_type"],
                      datetime.now().isoformat(), json.dumps(alert)))
                # The episode may have been briefly unobservable, but has not resumed writing.
                conn.execute("UPDATE NotificationLog SET status = 'pending' WHERE log_id = ? AND status = 'cancelled'", (active_id,))
            conn.commit()

    def due_alerts(self):
        with self.database._get_connection() as conn:
            rows = conn.execute("""
                SELECT * FROM NotificationLog WHERE event_type IN (?, ?)
                AND status IN ('pending', 'error') ORDER BY triggered_at
            """, MONITOR_EVENTS).fetchall()
            return [dict(row) for row in rows]

    def pending_alert_id(self, execution_id, event_type):
        with self.database._get_connection() as conn:
            row = conn.execute("""
                SELECT log_id FROM NotificationLog
                WHERE execution_id = ? AND event_type = ? AND status = 'pending'
            """, (execution_id, event_type)).fetchone()
            return row["log_id"] if row else None

    def claim_alert(self, log_id):
        with self.database._get_connection() as conn:
            count = conn.execute("""
                UPDATE NotificationLog SET status = 'sending'
                WHERE log_id = ? AND status IN ('pending', 'error')
            """, (log_id,)).rowcount
            conn.commit()
            return count == 1

    def finalize(self, execution: JobExecution, schedule: ScheduledExperiment, *, touch_updated_at=False) -> bool:
        """Commit execution outcome and schedule advancement exactly once."""
        with self.database._get_connection() as conn:
            count = 0
            for table in ("JobExecutions", "JobExecutionsArchive"):
                count = conn.execute(f"""
                    UPDATE {table} SET status = ?, end_time = ?, duration_minutes = ?,
                        error_message = ?, hamilton_command = ?
                    WHERE execution_id = ? AND status IN ('running', 'pending')
                """, (execution.status, execution.end_time.isoformat() if execution.end_time else None,
                      execution.duration_minutes, execution.error_message, execution.hamilton_command,
                      execution.execution_id)).rowcount
                if count:
                    break
            if not count:
                return False
            # Do not overwrite settings or contacts edited while the method was running.
            if not isinstance(schedule, ScheduleReview):
                updated_at = utc_now_as_local_naive() if touch_updated_at else schedule.updated_at
                # The execution UPDATE already holds the write lock. Compare parsed revisions
                # so SQLite defaults and editor timestamps retain their full precision.
                row = conn.execute("SELECT updated_at FROM ScheduledExperiments WHERE schedule_id = ?",
                                   (schedule.schedule_id,)).fetchone()
                expected_revision = None
                if row and self.database._parse_timestamp(row["updated_at"]) == schedule.updated_at:
                    expected_revision = row["updated_at"]
                updated = conn.execute("""
                    UPDATE ScheduledExperiments SET
                        is_active = CASE WHEN is_active = 0 OR recovery_required = 1 OR archived = 1 THEN 0 ELSE ? END,
                        inactive_reason = ?, start_time = ?, updated_at = ?
                    WHERE schedule_id = ? AND updated_at = ?
                """,
                             (int(schedule.is_active), schedule.inactive_reason, schedule.start_time.isoformat() if schedule.start_time else None,
                              self.database._serialize_timestamp(updated_at), schedule.schedule_id,
                              expected_revision))
                if schedule.inactive_reason and not updated.rowcount:
                    raise RuntimeError("Schedule changed during finalization; retry with its latest state")
            conn.commit()
            if not isinstance(schedule, ScheduleReview):
                schedule.updated_at = updated_at
            return True

    def match_recent_runs(self, native_guids, pyhsl_ids):
        """Find unambiguous ownership without latching a scheduler fault on a reporting read."""
        uri = self.database.db_path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=2)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute("""
                WITH history AS (
                    SELECT execution_id, schedule_id, status, end_time, error_message, pyhsl FROM JobExecutions
                    UNION ALL
                    SELECT execution_id, schedule_id, status, end_time, error_message, pyhsl FROM JobExecutionsArchive
                ),
                linked AS (
                    SELECT h.*, 'venus' AS runner,
                           CASE WHEN json_valid(m.data) THEN replace(lower(json_extract(m.data, '$.run_guid')), '-', '') END AS run_key
                    FROM ExecutionMonitoring AS m JOIN history AS h USING (execution_id)
                    UNION ALL
                    SELECT h.*, 'pyhsl', CASE WHEN json_valid(h.pyhsl) THEN json_extract(h.pyhsl, '$.run_id') END
                    FROM history AS h
                )
                SELECT linked.*,
                       CASE WHEN json_valid(linked.pyhsl) THEN json_extract(linked.pyhsl, '$.result.hold') END AS pyhsl_held,
                       s.recovery_marked_at, s.recovery_note
                FROM linked LEFT JOIN ScheduledExperiments AS s
                    ON s.schedule_id = linked.schedule_id AND s.recovery_required = 1 AND s.recovery_marked_by = 'scheduler'
                WHERE (linked.runner = 'venus' AND run_key IN (SELECT value FROM json_each(?)))
                   OR (linked.runner = 'pyhsl' AND run_key IN (SELECT value FROM json_each(?)))
            """, (json.dumps(native_guids), json.dumps(pyhsl_ids))).fetchall()
        matched = {}
        for row in rows:
            key = row["runner"], row["run_key"]
            if key in matched:
                matched[key] = None
                continue
            status = row["status"]
            if (row["pyhsl_held"] == 1 and row["recovery_marked_at"]) or _held_native_execution(row):
                status = "recovery_required"
            matched[key] = status
        return matched

    def execution(self, execution_id):
        with self.database._get_connection() as conn:
            row = conn.execute("SELECT * FROM JobExecutions WHERE execution_id = ?", (execution_id,)).fetchone()
            if not row:
                row = conn.execute("SELECT * FROM JobExecutionsArchive WHERE execution_id = ?", (execution_id,)).fetchone()
            return JobExecution.from_dict(dict(row)) if row else None


def _held_native_execution(row):
    # Native recovery records have no execution ID. The scheduler marks an abort
    # immediately after recording its end; exclude older runs and manual holds.
    if row["runner"] != "venus" or row["status"] != "failed" or not row["recovery_marked_at"]:
        return False
    note = row["recovery_note"] or ""
    if row["run_key"] in note.lower():
        return True
    if not note or note != row["error_message"]:
        return False
    marked = parse_iso_datetime_to_local(row["recovery_marked_at"])
    end = parse_iso_datetime_to_local(row["end_time"])
    return bool(end and 0 <= (marked - end).total_seconds() <= 60)
