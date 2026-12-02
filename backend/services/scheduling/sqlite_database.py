"""
SQLite Database Manager for Scheduling System

Provides a lightweight SQLite-based database for scheduling data that:
- Auto-creates in the data directory
- Works in both development and compiled modes
- Stores scheduling metadata separately from Hamilton's read-only database
- Can be extended for user management and other RobotControl-specific data
"""

import sqlite3
import logging
import threading
import json
import uuid
from backend.utils.filesystem import method_path_key
from pathlib import Path
from typing import Dict, Any, List, Optional
from datetime import datetime
from contextlib import contextmanager
from backend.utils.data_paths import get_data_path
from backend.models import HxRunMaintenanceState, ScheduledExperiment, JobExecution, TimeoutConfig, NotificationContact, NotificationLogEntry, NotificationSettings

from backend.utils.datetime import (
    ensure_local_naive,
    parse_iso_datetime_to_local,
    utc_now_as_local_naive,
)

logger = logging.getLogger(__name__)


from backend.services.scheduling.earlier_start import equal_json
from backend.services.scheduling.safety_store import SchedulerSafetyStore
from backend.services.scheduling.schedule_check import check_schedule
from backend.services.scheduling.notification_check import check_contact, check_email_settings
from backend.utils.record_check import review_reason
from backend.services.scheduling.schedule_review import ScheduleReview
from backend.services.sqlite_safety import SafetyConflict, StorageUnavailable, configure_connection, check_timestamp


class SQLiteSchedulingDatabase(SchedulerSafetyStore):
    """SQLite database manager for scheduling system"""

    def __init__(self, db_name: str = "robotcontrol_scheduling.db"):
        """
        Initialize SQLite database for scheduling

        Args:
            db_name: Name of the SQLite database file
        """
        self.db_path = get_data_path() / db_name
        self._connection_lock = threading.RLock()
        self._schema_initialized = False
        self._safety_fault = False
        self._integrity_error = None

        logger.info(f"SQLite scheduling database: {self.db_path}")
        self._initialize_database()

    def _initialize_database(self):
        """Upgrade before any reader runs; a failed upgrade leaves the app available."""
        from backend.services.stored_data import UpgradeStopped, upgrade_sqlite
        from backend.services.sqlite_health import SQLiteHealthService
        self._upgrade_error = None
        health = SQLiteHealthService(self.db_path, 'scheduling', self.db_path.parent / 'backups/sqlite-safety')
        try:
            upgrade_sqlite(self._get_connection, [
                self._upgrade_recovery,
                self._upgrade_schema,
                self._upgrade_hourly,
                self._upgrade_preparation_tokens,
                self._upgrade_inactive_reason,
                self._upgrade_earlier_starts,
                self._upgrade_execution_occurrences,
            ], health._backup)
            with self._get_connection() as conn:
                checks = [row[0] for row in conn.execute('PRAGMA quick_check')]
                self._integrity_error = None if checks == ['ok'] else 'SQLite integrity check failed; restore a verified backup'
            self._schema_initialized = True
        except UpgradeStopped as exc:
            self._upgrade_error = str(exc)
            self._safety_fault = True
            logger.error('%s', exc)

    @staticmethod
    def _upgrade_earlier_starts(conn):
        conn.execute("""CREATE TABLE IF NOT EXISTS EarlierStarts (
            source_run_id TEXT PRIMARY KEY, source_protocol_name TEXT, schedule_id TEXT, protocol_id TEXT, mode TEXT,
            start_time TEXT, note TEXT, outcome TEXT NOT NULL, reason TEXT NOT NULL, old_start TEXT, new_start TEXT,
            recorded_at TEXT NOT NULL)""")
        conn.execute("CREATE INDEX IF NOT EXISTS earlier_starts_by_schedule ON EarlierStarts(schedule_id, recorded_at DESC)")

    def get_earlier_start(self, run_id, conn=None):
        if conn is None:
            with self._get_connection() as reader:
                return self.get_earlier_start(run_id, reader)
        row = conn.execute("SELECT * FROM EarlierStarts WHERE source_run_id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def latest_earlier_starts(self):
        with self._get_connection() as conn:
            rows = conn.execute("""SELECT * FROM EarlierStarts WHERE rowid IN (
                SELECT MAX(rowid) FROM EarlierStarts WHERE schedule_id IS NOT NULL GROUP BY schedule_id)""")
            return {row['schedule_id']: dict(row) for row in rows}

    @contextmanager
    def earlier_start_transaction(self, run_id):
        with self._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            yield None if self.get_earlier_start(run_id, conn) else conn
            conn.commit()

    def earlier_start_booking_blocked(self, schedule_id, conn=None):
        if conn is None:
            with self._get_connection() as reader:
                return self.earlier_start_booking_blocked(schedule_id, reader)
        state = self._safety_row(conn)
        if (self._safety_fault or state['recovery_required'] or state['resume_required']
                or state['hxrun_maintenance_enabled'] or not self._storage_healthy(conn)):
            return 'scheduler_hold'
        if conn.execute("""SELECT 1 FROM JobExecutions WHERE schedule_id=? AND status IN ('pending','queued','running')
                           LIMIT 1""", (schedule_id,)).fetchone():
            return 'already_picked'
        return None

    def earlier_start_matches(self, row, parameters, conn=None):
        if not parameters or not row['mode']:
            return []
        if conn is None:
            with self._get_connection() as reader:
                return self.earlier_start_matches(row, parameters, reader)
        schedules = conn.execute("""SELECT * FROM ScheduledExperiments
            WHERE is_active=1 AND archived=0 AND runner='pyhsl' AND protocol_id=? AND mode=?""",
            (row['protocol_id'], row['mode']))
        matches = []
        for item in schedules:
            try:
                saved = json.loads(item['parameters'])
            except (TypeError, ValueError):
                continue
            if isinstance(saved, dict) and all(key in saved and equal_json(value, saved[key])
                                               for key, value in parameters.items()):
                matches.append(self._row_to_scheduled_experiment(item, conn))
        return matches

    @staticmethod
    def insert_earlier_start(conn, row):
        columns = ', '.join(row)
        placeholders = ', '.join('?' for _ in row)
        conn.execute(f'INSERT INTO EarlierStarts ({columns}) VALUES ({placeholders})', tuple(row.values()))

    @staticmethod
    def _upgrade_execution_occurrences(conn):
        for table in ('JobExecutions', 'JobExecutionsArchive'):
            present = {row[1] for row in conn.execute(f'PRAGMA table_info({table})')}
            for column in ('due_time', 'cancelled_by', 'schedule_snapshot'):
                if column not in present:
                    conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} TEXT')

    @staticmethod
    def _upgrade_inactive_reason(conn):
        if not any(row[1] == "inactive_reason" for row in conn.execute("PRAGMA table_info(ScheduledExperiments)")):
            conn.execute("ALTER TABLE ScheduledExperiments ADD COLUMN inactive_reason TEXT")

    @staticmethod
    def _upgrade_hourly(conn):
        conn.execute("UPDATE ScheduledExperiments SET schedule_type='interval', interval_hours=1 WHERE schedule_type='hourly'")

    @staticmethod
    def _upgrade_preparation_tokens(conn):
        for row in conn.execute('SELECT schedule_id, prerequisites FROM ScheduledExperiments WHERE prerequisites IS NOT NULL'):
            try:
                tokens = json.loads(row['prerequisites'])
            except (TypeError, ValueError):
                continue  # Unreadable data remains available for review.
            if not isinstance(tokens, list):
                continue
            def no_write(token):
                name, _, payload = str(token).partition(':')
                name = ''.join(c for c in name.lower() if c.isalnum())
                return name == 'evoyeastexperiment' and payload.partition('|')[2].strip().lower() in {'none', 'noop', 'skip'}
            kept = [token for token in tokens if not no_write(token)]
            if kept != tokens:
                conn.execute('UPDATE ScheduledExperiments SET prerequisites=? WHERE schedule_id=?', (json.dumps(kept), row['schedule_id']))

    @staticmethod
    def _upgrade_recovery(conn):
        """Version 1: existing recovery flags also require explicit Resume."""
        state_columns = {row[1] for row in conn.execute('PRAGMA table_info(SchedulerState)')}
        if not state_columns:
            return
        if 'resume_required' not in state_columns:
            conn.execute('ALTER TABLE SchedulerState ADD COLUMN resume_required INTEGER NOT NULL DEFAULT 0')
        conditions = []
        if 'recovery_required' in state_columns:
            conditions.append('recovery_required = 1')
        schedule_columns = {row[1] for row in conn.execute('PRAGMA table_info(ScheduledExperiments)')}
        if 'recovery_required' in schedule_columns:
            conditions.append('EXISTS(SELECT 1 FROM ScheduledExperiments WHERE recovery_required = 1)')
        if conditions:
            conn.execute('UPDATE SchedulerState SET resume_required = 1 WHERE ' + ' OR '.join(conditions))

    @staticmethod
    def _upgrade_schema(conn):
        """Version 2: all tables and columns used by the scheduling store."""
        state_table_existed = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'SchedulerState'").fetchone() is not None
        cursor = conn.cursor()
        cursor.execute('''CREATE TABLE IF NOT EXISTS LabPreparation (
            execution_id TEXT PRIMARY KEY, identity TEXT NOT NULL, steps TEXT NOT NULL,
            status TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        preparation_columns = {row[1] for row in cursor.execute('PRAGMA table_info(LabPreparation)')}
        # package: the pinned database package step; message: its outcome text.
        for column in ('package', 'message'):
            if column not in preparation_columns:
                cursor.execute(f'ALTER TABLE LabPreparation ADD COLUMN {column} TEXT')

        # Create ExperimentMethods table to track all discovered .med files
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS ExperimentMethods (
                method_id TEXT PRIMARY KEY,
                method_name TEXT NOT NULL,
                file_path TEXT NOT NULL UNIQUE,
                category TEXT,
                description TEXT,
                file_size INTEGER,
                file_modified TEXT,
                imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                imported_by TEXT,
                source_folder TEXT,
                is_valid INTEGER DEFAULT 1,
                last_used TEXT,
                use_count INTEGER DEFAULT 0,
                metadata TEXT
            )
        """)

        # Create indexes for ExperimentMethods
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_method_name ON ExperimentMethods(method_name)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_method_category ON ExperimentMethods(category)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_method_valid ON ExperimentMethods(is_valid)")
        method_columns = {row[1] for row in cursor.execute('PRAGMA table_info(ExperimentMethods)')}
        for name, definition in (
            ('archived', 'INTEGER NOT NULL DEFAULT 0'),
            ('revision', 'INTEGER NOT NULL DEFAULT 1'),
            ('path_status', "TEXT NOT NULL DEFAULT 'not_checked'"),
            ('last_checked_at', 'TEXT'),
            ('validation_reason', 'TEXT'),
        ):
            if name not in method_columns:
                cursor.execute(f'ALTER TABLE ExperimentMethods ADD COLUMN {name} {definition}')

        # Create ScheduledExperiments table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS ScheduledExperiments (
                schedule_id TEXT PRIMARY KEY,
                experiment_name TEXT NOT NULL,
                experiment_path TEXT NOT NULL,
                schedule_type TEXT NOT NULL,
                interval_hours INTEGER,
                start_time TEXT,
                estimated_duration INTEGER NOT NULL DEFAULT 60,
                created_by TEXT NOT NULL DEFAULT 'system',
                is_active INTEGER NOT NULL DEFAULT 1,
                timeout_minutes INTEGER,
                timeout_action TEXT NOT NULL DEFAULT 'continue',
                timeout_cleanup_experiment_name TEXT,
                timeout_cleanup_experiment_path TEXT,
                prerequisites TEXT,
                archived INTEGER NOT NULL DEFAULT 0,
                recovery_required INTEGER NOT NULL DEFAULT 0,
                recovery_note TEXT,
                recovery_marked_at TEXT,
                recovery_marked_by TEXT,
                recovery_resolved_at TEXT,
                recovery_resolved_by TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Create JobExecutions table
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS JobExecutions (
                execution_id TEXT PRIMARY KEY,
                schedule_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                start_time TEXT,
                end_time TEXT,
                duration_minutes INTEGER,
                retry_count INTEGER NOT NULL DEFAULT 0,
                error_message TEXT,
                hamilton_command TEXT,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (schedule_id) REFERENCES ScheduledExperiments(schedule_id) ON DELETE CASCADE
            )
        """)

        cursor.execute("""
            CREATE TABLE IF NOT EXISTS JobExecutionsArchive (
                execution_id TEXT PRIMARY KEY,
                schedule_id TEXT NOT NULL,
                experiment_name_snapshot TEXT,
                experiment_path_snapshot TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                start_time TEXT,
                end_time TEXT,
                duration_minutes INTEGER,
                retry_count INTEGER NOT NULL DEFAULT 0,
                error_message TEXT,
                hamilton_command TEXT,
                created_at TEXT NOT NULL,
                archived_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)

        # Scheduler state table for global recovery management
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS SchedulerState (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                recovery_required INTEGER NOT NULL DEFAULT 0,
                recovery_note TEXT,
                recovery_schedule_id TEXT,
                recovery_experiment_name TEXT,
                recovery_triggered_by TEXT,
                recovery_triggered_at TEXT,
                recovery_resolved_by TEXT,
                recovery_resolved_at TEXT,
                hxrun_maintenance_enabled INTEGER NOT NULL DEFAULT 0,
                hxrun_maintenance_reason TEXT,
                hxrun_maintenance_updated_by TEXT,
                hxrun_maintenance_updated_at TEXT
            )
        """)
        if not state_table_existed:
            cursor.execute("INSERT INTO SchedulerState (id) VALUES (1)")


        # Create indexes for performance
        # No execution foreign key: legacy execution writes use INSERT OR REPLACE.
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS ExecutionMonitoring (
                execution_id TEXT PRIMARY KEY,
                schedule_id TEXT NOT NULL,
                finished INTEGER NOT NULL DEFAULT 0,
                data TEXT NOT NULL
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_scheduled_start_time ON ScheduledExperiments(start_time)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_scheduled_active ON ScheduledExperiments(is_active)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_executions_status ON JobExecutions(status)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_executions_schedule_id ON JobExecutions(schedule_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_exec_archive_schedule_id ON JobExecutionsArchive(schedule_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_exec_archive_created_at ON JobExecutionsArchive(created_at)")
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS NotificationContacts (
                contact_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                email_address TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS ScheduleNotificationContacts (
                schedule_id TEXT NOT NULL,
                contact_id TEXT NOT NULL,
                added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (schedule_id, contact_id),
                FOREIGN KEY (schedule_id) REFERENCES ScheduledExperiments(schedule_id) ON DELETE CASCADE,
                FOREIGN KEY (contact_id) REFERENCES NotificationContacts(contact_id) ON DELETE CASCADE
            )
        """)
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_notification_contacts_active ON NotificationContacts(is_active)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_schedule_contacts_schedule ON ScheduleNotificationContacts(schedule_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_schedule_contacts_contact ON ScheduleNotificationContacts(contact_id)")
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS NotificationLog (
                log_id TEXT PRIMARY KEY,
                schedule_id TEXT,
                execution_id TEXT,
                event_type TEXT NOT NULL,
                status TEXT NOT NULL,
                subject TEXT,
                message TEXT,
                recipients TEXT NOT NULL,
                attachments TEXT,
                error_message TEXT,
                triggered_at TEXT NOT NULL,
                processed_at TEXT,
                metadata TEXT,
                FOREIGN KEY (schedule_id) REFERENCES ScheduledExperiments(schedule_id) ON DELETE SET NULL
            )
            """
        )
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_notification_log_schedule ON NotificationLog(schedule_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_notification_log_execution ON NotificationLog(execution_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_notification_log_event ON NotificationLog(event_type)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_notification_log_status ON NotificationLog(status)")

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS NotificationSettings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                smtp_host TEXT,
                smtp_port INTEGER NOT NULL DEFAULT 587,
                smtp_username TEXT,
                smtp_sender TEXT,
                smtp_password_encrypted TEXT,
                use_tls INTEGER NOT NULL DEFAULT 1,
                use_ssl INTEGER NOT NULL DEFAULT 0,
                manual_recovery_recipients TEXT,
                updated_at TEXT,
                updated_by TEXT
            )
            """
        )
        # Ensure manual_recovery_recipients column exists for legacy databases
        settings_columns = {
            column["name"]
            for column in cursor.execute("PRAGMA table_info(NotificationSettings)")
        }
        if "manual_recovery_recipients" not in settings_columns:
            cursor.execute(
                "ALTER TABLE NotificationSettings ADD COLUMN manual_recovery_recipients TEXT DEFAULT ''"
            )
            logger.info("SQLite scheduling database: added manual_recovery_recipients column to NotificationSettings")
        cursor.execute(
            """
            INSERT OR IGNORE INTO NotificationSettings (
                id, smtp_port, use_tls, use_ssl, manual_recovery_recipients
            ) VALUES (1, 587, 1, 0, '')
            """
        )


        existing_columns = {col['name'] for col in cursor.execute("PRAGMA table_info(ScheduledExperiments)")}
        column_alterations = [
            ('log_inactivity_threshold_minutes', "ALTER TABLE ScheduledExperiments ADD COLUMN log_inactivity_threshold_minutes INTEGER NOT NULL DEFAULT 3"),
            ('preparation', "ALTER TABLE ScheduledExperiments ADD COLUMN preparation TEXT"),
            ('runner', "ALTER TABLE ScheduledExperiments ADD COLUMN runner TEXT NOT NULL DEFAULT 'venus'"),
            ('protocol_id', 'ALTER TABLE ScheduledExperiments ADD COLUMN protocol_id TEXT'),
            ('parameters', "ALTER TABLE ScheduledExperiments ADD COLUMN parameters TEXT NOT NULL DEFAULT '{}'"),
            ('protocol_revision', 'ALTER TABLE ScheduledExperiments ADD COLUMN protocol_revision TEXT'),
            ('mode', "ALTER TABLE ScheduledExperiments ADD COLUMN mode TEXT NOT NULL DEFAULT 'real'"),
            ('recovery_required', "ALTER TABLE ScheduledExperiments ADD COLUMN recovery_required INTEGER NOT NULL DEFAULT 0"),
            ('recovery_note', "ALTER TABLE ScheduledExperiments ADD COLUMN recovery_note TEXT"),
            ('recovery_marked_at', "ALTER TABLE ScheduledExperiments ADD COLUMN recovery_marked_at TEXT"),
            ('recovery_marked_by', "ALTER TABLE ScheduledExperiments ADD COLUMN recovery_marked_by TEXT"),
            ('recovery_resolved_at', "ALTER TABLE ScheduledExperiments ADD COLUMN recovery_resolved_at TEXT"),
            ('recovery_resolved_by', "ALTER TABLE ScheduledExperiments ADD COLUMN recovery_resolved_by TEXT"),
            ('archived', "ALTER TABLE ScheduledExperiments ADD COLUMN archived INTEGER NOT NULL DEFAULT 0"),
            ('timeout_minutes', "ALTER TABLE ScheduledExperiments ADD COLUMN timeout_minutes INTEGER"),
            ('timeout_action', "ALTER TABLE ScheduledExperiments ADD COLUMN timeout_action TEXT NOT NULL DEFAULT 'continue'"),
            ('timeout_cleanup_experiment_name', "ALTER TABLE ScheduledExperiments ADD COLUMN timeout_cleanup_experiment_name TEXT"),
            ('timeout_cleanup_experiment_path', "ALTER TABLE ScheduledExperiments ADD COLUMN timeout_cleanup_experiment_path TEXT"),
        ]
        for column_name, alter_sql in column_alterations:
            if column_name not in existing_columns:
                try:
                    cursor.execute(alter_sql)
                    logger.info("SQLite scheduling database: added column %s", column_name)
                except Exception as alter_exc:
                    raise StorageUnavailable(f"Unable to migrate scheduling column {column_name}") from alter_exc

        cursor.execute("CREATE INDEX IF NOT EXISTS idx_scheduled_recovery_required ON ScheduledExperiments(recovery_required)")
        for table in ('JobExecutions', 'JobExecutionsArchive'):
            if 'pyhsl' not in {col['name'] for col in cursor.execute(f'PRAGMA table_info({table})')}:
                cursor.execute(f'ALTER TABLE {table} ADD COLUMN pyhsl TEXT')

        scheduler_state_columns = {col["name"] for col in cursor.execute("PRAGMA table_info(SchedulerState)")}
        scheduler_state_alterations = [
            ('safety_revision', 'ALTER TABLE SchedulerState ADD COLUMN safety_revision INTEGER NOT NULL DEFAULT 0'),
            ('resume_required', 'ALTER TABLE SchedulerState ADD COLUMN resume_required INTEGER NOT NULL DEFAULT 0'),
            (
                "hxrun_maintenance_enabled",
                "ALTER TABLE SchedulerState ADD COLUMN hxrun_maintenance_enabled INTEGER NOT NULL DEFAULT 0",
            ),
            ("hxrun_maintenance_reason", "ALTER TABLE SchedulerState ADD COLUMN hxrun_maintenance_reason TEXT"),
            ("hxrun_maintenance_updated_by", "ALTER TABLE SchedulerState ADD COLUMN hxrun_maintenance_updated_by TEXT"),
            ("hxrun_maintenance_updated_at", "ALTER TABLE SchedulerState ADD COLUMN hxrun_maintenance_updated_at TEXT"),
        ]
        for column_name, alter_sql in scheduler_state_alterations:
            if column_name not in scheduler_state_columns:
                try:
                    cursor.execute(alter_sql)
                    logger.info("SQLite scheduling database: added SchedulerState column %s", column_name)
                except Exception as alter_exc:
                    raise StorageUnavailable(f"Unable to migrate scheduler state {column_name}") from alter_exc
        cursor.execute("CREATE TABLE IF NOT EXISTS SchedulerSafetyEvents (revision INTEGER PRIMARY KEY, action TEXT NOT NULL, actor TEXT NOT NULL, note TEXT, state TEXT NOT NULL, created_at TEXT NOT NULL)")
        if not state_table_existed:
            cursor.execute('UPDATE SchedulerState SET resume_required = 1 WHERE EXISTS(SELECT 1 FROM ScheduledExperiments WHERE recovery_required = 1)')

    @contextmanager
    def _get_connection(self):
        """Bounded connections; storage failures latch a scheduler hold."""
        with self._connection_lock:
            if self._upgrade_error:
                raise StorageUnavailable(self._upgrade_error)
            conn = None
            try:
                conn = sqlite3.connect(str(self.db_path), timeout=2.0)
                configure_connection(conn)
                yield conn
            except (sqlite3.Error, StorageUnavailable):
                self._safety_fault = True
                if conn:
                    conn.rollback()
                raise
            finally:
                if conn:
                    conn.close()

    @staticmethod
    def _parse_timestamp(value: Optional[str]) -> Optional[datetime]:
        if not value:
            return None
        try:
            return parse_iso_datetime_to_local(value)
        except (ValueError, TypeError):
            return None

    @staticmethod
    def _serialize_timestamp(value: Optional[datetime]) -> Optional[str]:
        """Serialize a datetime to ISO string using local wall-clock semantics."""
        if value is None:
            return None
        return ensure_local_naive(value).isoformat()

    def create_schedule(self, schedule: ScheduledExperiment) -> bool:
        """
        Create a new scheduled experiment
        
        Args:
            schedule: ScheduledExperiment to create
            
        Returns:
            bool: True if created successfully
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                
                cursor.execute("""
                    INSERT INTO ScheduledExperiments (
                        schedule_id, experiment_name, experiment_path, schedule_type,
                        interval_hours, start_time, estimated_duration, created_by,
                        is_active, archived, timeout_minutes, timeout_action,
                        timeout_cleanup_experiment_name, timeout_cleanup_experiment_path, prerequisites,
                        recovery_required, recovery_note, recovery_marked_at, recovery_marked_by,
                        recovery_resolved_at, recovery_resolved_by, created_at, updated_at,
                        log_inactivity_threshold_minutes, preparation, mode,
                        runner, protocol_id, parameters, protocol_revision
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    schedule.schedule_id,
                    schedule.experiment_name,
                    schedule.experiment_path,
                    schedule.schedule_type,
                    schedule.interval_hours,
                    self._serialize_timestamp(schedule.start_time),
                    schedule.estimated_duration,
                    schedule.created_by,
                    1 if schedule.is_active else 0,
                    1 if getattr(schedule, "archived", False) else 0,
                    schedule.timeout_config.timeout_minutes if schedule.timeout_config else None,
                    schedule.timeout_config.action if schedule.timeout_config else "continue",
                    schedule.timeout_config.cleanup_experiment_name if schedule.timeout_config else None,
                    schedule.timeout_config.cleanup_experiment_path if schedule.timeout_config else None,
                    json.dumps(schedule.prerequisites) if schedule.prerequisites else None,
                    1 if schedule.recovery_required else 0,
                    schedule.recovery_note,
                    self._serialize_timestamp(schedule.recovery_marked_at),
                    schedule.recovery_marked_by,
                    self._serialize_timestamp(schedule.recovery_resolved_at),
                    schedule.recovery_resolved_by,
                    self._serialize_timestamp(schedule.created_at),
                    self._serialize_timestamp(schedule.updated_at),
                    schedule.log_inactivity_threshold_minutes,
                    json.dumps(schedule.preparation) if schedule.preparation else None,
                    schedule.mode,
                    schedule.runner, schedule.protocol_id, json.dumps(schedule.parameters), schedule.protocol_revision,
                ))
                self._replace_schedule_contacts(conn, schedule.schedule_id, schedule.notification_contacts or [])
                conn.commit()
                logger.info(f"Created schedule in SQLite: {schedule.experiment_name}")
                return True
                
        except Exception as e:
            logger.error(f"Failed to create schedule in SQLite: {e}")
            return False
    
    def get_active_schedules(self) -> List[ScheduledExperiment]:
        """Only checked schedules are eligible for the engine and calendar."""
        return [schedule for schedule in self.get_schedules(active_only=True, archived_only=False)
                if not isinstance(schedule, ScheduleReview)]

    def get_schedules(self, *, active_only: bool, archived_only: bool) -> List[ScheduledExperiment | ScheduleReview]:
        """Fetch schedules filtered by active/archive state."""
        schedules: List[ScheduledExperiment | ScheduleReview] = []
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                clauses: List[str] = []

                if archived_only:
                    clauses.append("archived = 1")
                else:
                    clauses.append("archived = 0")
                    if active_only:
                        clauses.append("is_active = 1")

                where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
                query = f"""
                    SELECT * FROM ScheduledExperiments
                    {where}
                    ORDER BY start_time ASC
                """

                cursor.execute(query)
                rows = cursor.fetchall()
                for row in rows:
                    schedule = self._row_to_scheduled_experiment(row, conn)
                    if schedule:
                        schedules.append(schedule)
        except (sqlite3.Error, StorageUnavailable):
            raise
        except Exception as exc:
            logger.error("Failed to get schedules: %s", exc)
        return schedules

    def get_schedule_by_id(self, schedule_id: str) -> Optional[ScheduledExperiment | ScheduleReview]:
        """
        Get a specific schedule by ID
        
        Args:
            schedule_id: Schedule identifier
            
        Returns:
            ScheduledExperiment or None if not found
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                
                cursor.execute("SELECT * FROM ScheduledExperiments WHERE schedule_id = ?", (schedule_id,))
                row = cursor.fetchone()
                
                if row:
                    return self._row_to_scheduled_experiment(row, conn)
                    
        except (sqlite3.Error, StorageUnavailable):
            raise
        except Exception as e:
            logger.error(f"Failed to get schedule {schedule_id} from SQLite: {e}")
        
        return None

    def check_schedule_update(self, conn, schedule, expected_updated_at):
        current = conn.execute('SELECT * FROM ScheduledExperiments WHERE schedule_id = ?', (schedule.schedule_id,)).fetchone()
        if not current:
            raise SafetyConflict('Schedule no longer exists')
        check_timestamp(expected_updated_at, current['updated_at'])
        if schedule.archived and not current['archived']:
            self._guard_schedule_removal(conn, schedule.schedule_id)
        if schedule.is_active and current['recovery_required']:
            raise SafetyConflict('Resolve manual recovery before activating this schedule.')
        return current

    def update_schedule(
        self,
        schedule: ScheduledExperiment,
        *,
        touch_updated_at: bool = True,
        expected_updated_at: Optional[str] = None,
    ) -> bool:
        """
        Update an existing scheduled experiment
        
        Args:
            schedule: Updated ScheduledExperiment
            
        Returns:
            bool: True if updated successfully
        """
        try:
            with self._get_connection() as conn:
                conn.execute('BEGIN IMMEDIATE')
                current = self.check_schedule_update(conn, schedule, expected_updated_at)
                cursor = conn.cursor()
                
                set_clauses = [
                    "experiment_name = ?",
                    "experiment_path = ?",
                    "schedule_type = ?",
                    "interval_hours = ?",
                    "start_time = ?",
                    "estimated_duration = ?",
                    "log_inactivity_threshold_minutes = ?",
                    "mode = ?",
                    "runner = ?", "protocol_id = ?", "parameters = ?", "protocol_revision = ?",
                    "is_active = CASE WHEN recovery_required = 1 OR archived = 1 THEN 0 ELSE ? END",
                    "archived = ?",
                    "timeout_minutes = ?",
                    "timeout_action = ?",
                    "timeout_cleanup_experiment_name = ?",
                    "timeout_cleanup_experiment_path = ?",
                    "prerequisites = ?",
                    "preparation = ?",
                ]
                params: List[Any] = [
                    schedule.experiment_name,
                    schedule.experiment_path,
                    schedule.schedule_type,
                    schedule.interval_hours,
                    self._serialize_timestamp(schedule.start_time),
                    schedule.estimated_duration,
                    schedule.log_inactivity_threshold_minutes,
                    schedule.mode,
                    schedule.runner, schedule.protocol_id, json.dumps(schedule.parameters), schedule.protocol_revision,
                    1 if schedule.is_active else 0,
                    1 if getattr(schedule, "archived", False) else 0,
                    schedule.timeout_config.timeout_minutes if schedule.timeout_config else None,
                    schedule.timeout_config.action if schedule.timeout_config else "continue",
                    schedule.timeout_config.cleanup_experiment_name if schedule.timeout_config else None,
                    schedule.timeout_config.cleanup_experiment_path if schedule.timeout_config else None,
                    json.dumps(schedule.prerequisites) if schedule.prerequisites else None,
                    json.dumps(schedule.preparation) if schedule.preparation else None,
                ]

                if schedule.is_active and not current['archived']:
                    set_clauses.append("inactive_reason = NULL")

                if touch_updated_at:
                    updated_value = self._serialize_timestamp(schedule.updated_at)
                    if not updated_value:
                        updated_value = utc_now_as_local_naive().isoformat()
                    set_clauses.append("updated_at = ?")
                    params.append(updated_value)

                params.append(schedule.schedule_id)

                sql = f"""
                    UPDATE ScheduledExperiments SET
                        {', '.join(set_clauses)}
                    WHERE schedule_id = ?
                """

                cursor.execute(sql, params)
                
                self._replace_schedule_contacts(conn, schedule.schedule_id, schedule.notification_contacts or [])
                conn.commit()
                
                if cursor.rowcount > 0:
                    schedule.inactive_reason = None if schedule.is_active and not current['archived'] else current['inactive_reason']
                    logger.info(f"Updated schedule in SQLite: {schedule.experiment_name}")
                    return True
                else:
                    logger.warning(f"No schedule found to update: {schedule.schedule_id}")
                    return False
                    
        except (SafetyConflict, StorageUnavailable, sqlite3.Error):
            raise
        except Exception as e:
            logger.error(f"Failed to update schedule in SQLite: {e}")
            return False

    # ------------------------------------------------------------------
    # Notification settings (global SMTP)
    # ------------------------------------------------------------------

    def get_notification_settings(self) -> NotificationSettings:
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT * FROM NotificationSettings WHERE id = 1")
                row = cursor.fetchone()
                if row:
                    return self._row_to_notification_settings(row)
        except Exception as exc:
            logger.error("Failed to load notification settings: %s", exc)
        return NotificationSettings()

    @staticmethod
    def _row_to_notification_settings(row) -> NotificationSettings:
        """The stored row; one that fails check_email_settings keeps its values with review_reason."""
        settings = NotificationSettings.from_row(row)
        if not (settings.host or settings.username or settings.sender or settings.manual_recovery_recipients):
            return settings  # the row every database starts with: not set, not under review
        try:
            return check_email_settings({**vars(settings), 'manual_recovery_recipients': row['manual_recovery_recipients']})
        except ValueError as exc:
            settings.review_reason = review_reason(exc, 'The email settings cannot be read')
            return settings

    def update_notification_settings(
        self,
        settings: NotificationSettings,
        *,
        update_password: bool,
        password_encrypted: Optional[str],
    ) -> NotificationSettings:
        timestamp = datetime.utcnow().isoformat()
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                set_clauses = [
                    "smtp_host = :smtp_host",
                    "smtp_port = :smtp_port",
                    "smtp_username = :smtp_username",
                    "smtp_sender = :smtp_sender",
                    "use_tls = :use_tls",
                    "use_ssl = :use_ssl",
                    "manual_recovery_recipients = :manual_recovery_recipients",
                    "updated_at = :updated_at",
                    "updated_by = :updated_by",
                ]
                params = {
                    "smtp_host": settings.host,
                    "smtp_port": settings.port,
                    "smtp_username": settings.username,
                    "smtp_sender": settings.sender,
                    "use_tls": 1 if settings.use_tls else 0,
                    "use_ssl": 1 if settings.use_ssl else 0,
                    "manual_recovery_recipients": ",".join(settings.manual_recovery_recipients or []),
                    "updated_at": timestamp,
                    "updated_by": settings.updated_by,
                }
                if update_password:
                    set_clauses.append("smtp_password_encrypted = :smtp_password_encrypted")
                    params["smtp_password_encrypted"] = password_encrypted
                query = f"""
                    UPDATE NotificationSettings
                    SET {", ".join(set_clauses)}
                    WHERE id = 1
                """
                cursor.execute(query, params)
                if cursor.rowcount == 0:
                    # Ensure the row exists, then retry (initialization resilience)
                    cursor.execute(
                        """
                        INSERT OR IGNORE INTO NotificationSettings (
                            id, smtp_host, smtp_port, smtp_username, smtp_sender,
                            smtp_password_encrypted, use_tls, use_ssl, manual_recovery_recipients, updated_at, updated_by
                        ) VALUES (
                            1, :smtp_host, :smtp_port, :smtp_username, :smtp_sender,
                            :smtp_password_encrypted, :use_tls, :use_ssl, :manual_recovery_recipients, :updated_at, :updated_by
                        )
                        """,
                        {
                            **params,
                            "smtp_password_encrypted": password_encrypted if update_password else None,
                        },
                    )
                conn.commit()

                cursor.execute("SELECT * FROM NotificationSettings WHERE id = 1")
                row = cursor.fetchone()
                if row:
                    return self._row_to_notification_settings(row)
        except Exception as exc:
            logger.error("Failed to update notification settings: %s", exc)
        return NotificationSettings()

    # ------------------------------------------------------------------
    # Notification contacts
    # ------------------------------------------------------------------

    def get_notification_contacts(self, include_inactive: bool = False, include_review: bool = False) -> List[NotificationContact]:
        """Checked contacts; a row that fails check_contact only with include_review, never for mail."""
        contacts: List[NotificationContact] = []
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                if include_inactive:
                    cursor.execute(
                        "SELECT * FROM NotificationContacts ORDER BY is_active DESC, display_name ASC"
                    )
                else:
                    cursor.execute(
                        "SELECT * FROM NotificationContacts WHERE is_active = 1 ORDER BY display_name ASC"
                    )
                for row in cursor.fetchall():
                    fields = {**dict(row), "is_active": bool(row["is_active"])}
                    try:
                        contacts.append(check_contact(fields))
                    except ValueError as exc:
                        if include_review:
                            # Only a saved date can fail outside check_contact's own wording.
                            review = {**fields, "review_reason": review_reason(exc, "The contact's saved date cannot be read")}
                            try:
                                contacts.append(NotificationContact.from_dict(review))
                            except ValueError:  # its timestamps do not parse; list it without them
                                contacts.append(NotificationContact.from_dict({**review, "created_at": None, "updated_at": None}))
        except Exception as exc:
            logger.error(f"Failed to load notification contacts: {exc}")
        return contacts

    def create_notification_contact(self, contact: NotificationContact) -> Optional[NotificationContact]:
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    INSERT INTO NotificationContacts (
                        contact_id, display_name, email_address, is_active, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        contact.contact_id,
                        contact.display_name,
                        contact.email_address,
                        1 if contact.is_active else 0,
                        contact.created_at.isoformat() if contact.created_at else datetime.now().isoformat(),
                        contact.updated_at.isoformat() if contact.updated_at else datetime.now().isoformat(),
                    ),
                )
                conn.commit()
                return contact
        except Exception as exc:
            logger.error(f"Failed to create notification contact: {exc}")
            return None

    def update_notification_contact(self, contact: NotificationContact) -> bool:
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    UPDATE NotificationContacts
                    SET display_name = ?, email_address = ?, is_active = ?, updated_at = ?
                    WHERE contact_id = ?
                    """,
                    (
                        contact.display_name,
                        contact.email_address,
                        1 if contact.is_active else 0,
                        datetime.now().isoformat(),
                        contact.contact_id,
                    ),
                )
                conn.commit()
                return cursor.rowcount > 0
        except Exception as exc:
            logger.error(f"Failed to update notification contact {contact.contact_id}: {exc}")
            return False

    def delete_notification_contact(self, contact_id: str) -> bool:
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                # Remove schedule associations first (cascade should handle, but ensure manual fallback)
                cursor.execute(
                    "DELETE FROM ScheduleNotificationContacts WHERE contact_id = ?", (contact_id,)
                )
                cursor.execute(
                    "DELETE FROM NotificationContacts WHERE contact_id = ?", (contact_id,)
                )
                conn.commit()
                return cursor.rowcount > 0
        except Exception as exc:
            logger.error(f"Failed to delete notification contact {contact_id}: {exc}")
            return False

    # ------------------------------------------------------------------
    # Notification logging
    # ------------------------------------------------------------------

    def create_notification_log(self, entry: NotificationLogEntry) -> Optional[NotificationLogEntry]:
        """Persist a new notification log entry."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                if entry.schedule_id and not conn.execute('SELECT 1 FROM ScheduledExperiments WHERE schedule_id = ?', (entry.schedule_id,)).fetchone():
                    entry.metadata = {**(entry.metadata or {}), 'original_schedule_id': entry.schedule_id}
                    entry.schedule_id = None
                cursor.execute(
                    """
                    INSERT INTO NotificationLog (
                        log_id, schedule_id, execution_id, event_type, status,
                        subject, message, recipients, attachments, error_message,
                        triggered_at, processed_at, metadata
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry.log_id,
                        entry.schedule_id,
                        entry.execution_id,
                        entry.event_type,
                        entry.status,
                        entry.subject,
                        entry.message,
                        json.dumps(entry.recipients or []),
                        json.dumps(entry.attachments or []),
                        entry.error_message,
                        entry.triggered_at.isoformat() if entry.triggered_at else datetime.now().isoformat(),
                        entry.processed_at.isoformat() if entry.processed_at else None,
                        json.dumps(entry.metadata or {}),
                    ),
                )
                conn.commit()
                return entry
        except Exception as exc:
            logger.error("Failed to create notification log %s: %s", entry.log_id, exc)
            return None

    def update_notification_log(
        self,
        log_id: str,
        *,
        status: Optional[str] = None,
        error_message: Optional[str] = None,
        processed_at: Optional[datetime] = None,
        recipients: Optional[List[str]] = None,
        attachments: Optional[List[str]] = None,
        subject: Optional[str] = None,
        message: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Update fields of a notification log entry."""
        fields: List[str] = []
        params: List[Any] = []
        if status is not None:
            fields.append("status = ?")
            params.append(status)
        if error_message is not None:
            fields.append("error_message = ?")
            params.append(error_message)
        if processed_at is not None:
            fields.append("processed_at = ?")
            params.append(processed_at.isoformat())
        if recipients is not None:
            fields.append("recipients = ?")
            params.append(json.dumps(recipients))
        if attachments is not None:
            fields.append("attachments = ?")
            params.append(json.dumps(attachments))
        if subject is not None:
            fields.append("subject = ?")
            params.append(subject)
        if message is not None:
            fields.append("message = ?")
            params.append(message)
        if metadata is not None:
            fields.append("metadata = ?")
            params.append(json.dumps(metadata))

        if not fields:
            return True

        params.append(log_id)
        query = f"UPDATE NotificationLog SET {', '.join(fields)} WHERE log_id = ?"

        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(query, params)
                conn.commit()
                return cursor.rowcount > 0
        except Exception as exc:
            logger.error("Failed to update notification log %s: %s", log_id, exc)
            return False

    def notification_log_exists(self, execution_id: str, event_type: str) -> bool:
        """Check if a notification log already exists for an execution/event pair."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT 1 FROM NotificationLog
                    WHERE execution_id = ? AND event_type = ?
                    LIMIT 1
                    """,
                    (execution_id, event_type),
                )
                return cursor.fetchone() is not None
        except Exception as exc:
            logger.error("Failed to query notification log existence for %s/%s: %s", execution_id, event_type, exc)
            return False

    def get_notification_logs(
        self,
        limit: int = 50,
        *,
        schedule_id: Optional[str] = None,
        event_type: Optional[str] = None,
        status: Optional[str] = None,
    ) -> List[NotificationLogEntry]:
        """Return notification log entries ordered by trigger time descending."""
        logs: List[NotificationLogEntry] = []
        clauses: List[str] = []
        params: List[Any] = []
        if schedule_id:
            clauses.append("schedule_id = ?")
            params.append(schedule_id)
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        if status:
            clauses.append("status = ?")
            params.append(status)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        query = f"""
            SELECT *
            FROM NotificationLog
            {where}
            ORDER BY datetime(triggered_at) DESC
            LIMIT ?
        """
        params.append(max(1, limit))

        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(query, params)
                rows = cursor.fetchall()
                for row in rows:
                    logs.append(self._row_to_notification_log(row))
        except Exception as exc:
            logger.error("Failed to load notification logs: %s", exc)
        return logs
    
    def get_hxrun_maintenance_state(self) -> HxRunMaintenanceState:
        """Return the persisted HxRun maintenance mode flag and metadata."""
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT hxrun_maintenance_enabled, hxrun_maintenance_reason, "
                    "hxrun_maintenance_updated_by, hxrun_maintenance_updated_at "
                    "FROM SchedulerState WHERE id = 1"
                )
                row = cursor.fetchone()
        except (sqlite3.Error, StorageUnavailable):
            raise
        except Exception as exc:
            logger.error(f"Failed to load HxRun maintenance state: {exc}")
            row = None

        if not row:
            raise StorageUnavailable("Scheduler maintenance state is missing; review SQLite storage health")

        return HxRunMaintenanceState(
            enabled=bool(row["hxrun_maintenance_enabled"]),
            reason=row["hxrun_maintenance_reason"],
            updated_by=row["hxrun_maintenance_updated_by"],
            updated_at=self._parse_timestamp(row["hxrun_maintenance_updated_at"]),
        )

    def set_hxrun_maintenance_state(
        self,
        enabled: bool,
        reason: Optional[str],
        user: str,
    ) -> HxRunMaintenanceState:
        """Persist HxRun maintenance mode flag updates."""
        timestamp = datetime.now().isoformat()
        normalized_reason = reason.strip() if isinstance(reason, str) and reason.strip() else None

        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    UPDATE SchedulerState SET
                        hxrun_maintenance_enabled = ?,
                        hxrun_maintenance_reason = ?,
                        hxrun_maintenance_updated_by = ?,
                        hxrun_maintenance_updated_at = ?
                    WHERE id = 1
                    """,
                    (1 if enabled else 0, normalized_reason, user, timestamp),
                )
                conn.commit()
        except (sqlite3.Error, StorageUnavailable):
            raise
        except Exception as exc:
            logger.error(f"Failed to persist HxRun maintenance state: {exc}")

        return self.get_hxrun_maintenance_state()

    def _archive_job_executions(
        self,
        cursor: sqlite3.Cursor,
        schedule_id: str,
        *,
        name_snapshot: Optional[str] = None,
        path_snapshot: Optional[str] = None,
    ) -> None:
        """Persist historical job executions before their schedule is removed."""
        cursor.execute(
            """
            INSERT OR IGNORE INTO JobExecutionsArchive (
                execution_id,
                schedule_id,
                experiment_name_snapshot,
                experiment_path_snapshot,
                status,
                start_time,
                end_time,
                duration_minutes,
                retry_count,
                error_message,
                hamilton_command,
                pyhsl,
                due_time,
                cancelled_by,
                schedule_snapshot,
                created_at,
                archived_at
            )
            SELECT
                je.execution_id,
                je.schedule_id,
                COALESCE(se.experiment_name, ?),
                COALESCE(se.experiment_path, ?),
                je.status,
                je.start_time,
                je.end_time,
                je.duration_minutes,
                je.retry_count,
                je.error_message,
                je.hamilton_command,
                je.pyhsl,
                je.due_time,
                je.cancelled_by,
                je.schedule_snapshot,
                je.created_at,
                CURRENT_TIMESTAMP
            FROM JobExecutions je
            LEFT JOIN ScheduledExperiments se ON je.schedule_id = se.schedule_id
            WHERE je.schedule_id = ?
            """,
            (name_snapshot, path_snapshot, schedule_id),
        )

        logger.debug(
            "Archived executions for %s using name=%r path=%r",
            schedule_id,
            name_snapshot,
            path_snapshot,
        )

    def delete_schedule(
        self,
        schedule_id: str,
        *,
        name_snapshot: Optional[str] = None,
        path_snapshot: Optional[str] = None,
        expected_updated_at: Optional[str] = None,
    ) -> bool:
        """
        Delete a scheduled experiment
        
        Args:
            schedule_id: Schedule identifier to delete
            
        Returns:
            bool: True if deleted successfully
        """
        try:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                self._guard_schedule_removal(conn, schedule_id)
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT experiment_name, experiment_path, updated_at FROM ScheduledExperiments WHERE schedule_id = ?",
                    (schedule_id,)
                )
                schedule_row = cursor.fetchone()
                if not schedule_row:
                    logger.warning(f"No schedule found to delete: {schedule_id}")
                    return False

                check_timestamp(expected_updated_at, schedule_row['updated_at'])
                cursor.execute("UPDATE JobExecutions SET status = 'cancelled', end_time = ?, error_message = 'Schedule deleted before dispatch' WHERE schedule_id = ? AND status IN ('pending', 'queued')", (utc_now_as_local_naive().isoformat(), schedule_id))
                if not name_snapshot:
                    name_snapshot = schedule_row["experiment_name"]
                if not path_snapshot:
                    path_snapshot = schedule_row["experiment_path"]

                cursor.execute(
                    "SELECT COUNT(*) FROM JobExecutions WHERE schedule_id = ?",
                    (schedule_id,)
                )
                execution_count = cursor.fetchone()[0]

                if execution_count:
                    logger.debug(
                        "Archiving %d execution(s) for %s using name=%r path=%r",
                        execution_count,
                        schedule_id,
                        name_snapshot,
                        path_snapshot,
                    )
                    self._archive_job_executions(
                        cursor,
                        schedule_id,
                        name_snapshot=name_snapshot,
                        path_snapshot=path_snapshot,
                    )

                cursor.execute(
                    "DELETE FROM ScheduledExperiments WHERE schedule_id = ?",
                    (schedule_id,)
                )

                conn.commit()
                
                if cursor.rowcount > 0:
                    if execution_count:
                        logger.info(
                            "Archived %d execution(s) before deleting schedule %s",
                            execution_count,
                            schedule_id
                        )
                    logger.info(f"Deleted schedule from SQLite: {schedule_id}")
                    return True
                else:
                    logger.warning(f"No schedule found to delete: {schedule_id}")
                    return False
                    
        except (SafetyConflict, StorageUnavailable, sqlite3.Error):
            raise
        except Exception as e:
            logger.error(f"Failed to delete schedule from SQLite: {e}")
            return False
    
    def pending_job_executions(self) -> List[JobExecution]:
        """Rebuild the queue from each schedule's latest occurrence after restart."""
        with self._get_connection() as conn:
            rows = conn.execute("""SELECT * FROM JobExecutions WHERE rowid IN (
                SELECT MAX(rowid) FROM JobExecutions GROUP BY schedule_id)
                AND status IN ('pending', 'queued') ORDER BY rowid""")
            return [JobExecution.from_dict(dict(row)) for row in rows]

    def cancel_job_execution(self, execution: JobExecution, schedule: ScheduledExperiment,
                             next_run: Optional[datetime]) -> None:
        """Commit the cancellation and schedule state together."""
        with self._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if conn.execute("SELECT 1 FROM JobExecutions WHERE schedule_id = ? AND status = 'running'",
                            (schedule.schedule_id,)).fetchone():
                raise SafetyConflict('This run has already started')
            changed = conn.execute("""UPDATE ScheduledExperiments
                SET start_time = ?, is_active = (schedule_type <> 'once'), updated_at = ?
                WHERE schedule_id = ? AND is_active = 1 AND archived = 0 AND recovery_required = 0
                  AND start_time = ?""", (self._serialize_timestamp(next_run),
                    self._serialize_timestamp(execution.end_time), schedule.schedule_id,
                    self._serialize_timestamp(execution.due_time))).rowcount
            if not changed:
                raise SafetyConflict('This run is no longer queued or due')
            changed = conn.execute("""INSERT INTO JobExecutions (execution_id, schedule_id, status,
                end_time, due_time, cancelled_by, error_message, schedule_snapshot)
                VALUES (?, ?, 'cancelled', ?, ?, ?, ?, ?)
                ON CONFLICT(execution_id) DO UPDATE SET status = excluded.status, end_time = excluded.end_time,
                due_time = excluded.due_time, cancelled_by = excluded.cancelled_by,
                error_message = excluded.error_message, schedule_snapshot = excluded.schedule_snapshot
                WHERE JobExecutions.status IN ('pending', 'queued')""", (
                    execution.execution_id, execution.schedule_id, self._serialize_timestamp(execution.end_time),
                    self._serialize_timestamp(execution.due_time), execution.cancelled_by, execution.error_message,
                    json.dumps(execution.schedule_snapshot))).rowcount
            if not changed:
                raise SafetyConflict('This run is no longer queued or due')
            conn.commit()

    def create_job_execution(self, execution: JobExecution) -> bool:
        """Upsert live runs; late callbacks only update existing archived history."""
        with self._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            schedule_exists = conn.execute('SELECT 1 FROM ScheduledExperiments WHERE schedule_id = ?', (execution.schedule_id,)).fetchone()
            if execution.status == 'running':
                state = self._safety_row(conn)
                current = conn.execute('SELECT is_active, archived, recovery_required FROM ScheduledExperiments WHERE schedule_id = ?', (execution.schedule_id,)).fetchone()
                if not current or not current['is_active'] or current['archived'] or current['recovery_required'] or state['recovery_required'] or state['resume_required'] or state['hxrun_maintenance_enabled']:
                    raise SafetyConflict('Scheduler safety state blocks this execution from starting')
                if self._safety_fault or self._integrity_error or conn.execute('PRAGMA foreign_key_check').fetchone():
                    raise StorageUnavailable('Scheduler safety state unavailable; execution was not started')
            values = (execution.status, self._serialize_timestamp(execution.start_time), self._serialize_timestamp(execution.end_time),
                      execution.duration_minutes, execution.retry_count, execution.error_message, execution.hamilton_command,
                      json.dumps(execution.pyhsl) if execution.pyhsl is not None else None,
                      self._serialize_timestamp(execution.due_time), execution.cancelled_by,
                      json.dumps(execution.schedule_snapshot) if execution.schedule_snapshot is not None else None)
            if not schedule_exists:
                if execution.status in ('pending', 'queued', 'running'):
                    raise SafetyConflict('Cannot start an execution for a deleted schedule')
                count = conn.execute("""UPDATE JobExecutionsArchive SET status = ?, start_time = ?, end_time = ?,
                    duration_minutes = ?, retry_count = ?, error_message = ?, hamilton_command = ?, pyhsl = ?,
                    due_time = COALESCE(?, due_time), cancelled_by = COALESCE(?, cancelled_by),
                    schedule_snapshot = COALESCE(schedule_snapshot, ?)
                    WHERE execution_id = ? AND status IN ('pending', 'queued', 'running')""", (*values, execution.execution_id)).rowcount
                conn.commit()
                return bool(count) or conn.execute('SELECT 1 FROM JobExecutionsArchive WHERE execution_id = ?', (execution.execution_id,)).fetchone() is not None
            changed = conn.execute("""INSERT INTO JobExecutions (execution_id, schedule_id, status, start_time, end_time,
                duration_minutes, retry_count, error_message, hamilton_command, pyhsl, due_time, cancelled_by,
                schedule_snapshot) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(execution_id) DO UPDATE SET status = excluded.status, start_time = excluded.start_time,
                end_time = excluded.end_time, duration_minutes = excluded.duration_minutes, retry_count = excluded.retry_count,
                error_message = excluded.error_message, hamilton_command = excluded.hamilton_command, pyhsl = excluded.pyhsl,
                due_time = COALESCE(excluded.due_time, JobExecutions.due_time),
                cancelled_by = COALESCE(excluded.cancelled_by, JobExecutions.cancelled_by),
                schedule_snapshot = COALESCE(JobExecutions.schedule_snapshot, excluded.schedule_snapshot)
                WHERE JobExecutions.status IN ('pending', 'queued', 'running')""",
                (execution.execution_id, execution.schedule_id, *values)).rowcount
            conn.commit()
            return bool(changed) or execution.status != 'running'
    
    def import_experiment_methods(self, methods: List[Dict[str, Any]], imported_by: str) -> List[Dict[str, Any]]:
        """Write validated method metadata and report only committed per-file outcomes."""
        results = []
        try:
            with self._get_connection() as conn:
                conn.execute("BEGIN IMMEDIATE")
                existing_paths = {}
                for stored in conn.execute("SELECT method_id, file_path, archived FROM ExperimentMethods").fetchall():
                    try:
                        path = Path(stored["file_path"])
                        if path.is_absolute():
                            existing_paths.setdefault(method_path_key(str(path)), []).append(dict(stored))
                    except (OSError, ValueError):
                        continue
                for method in methods:
                    outcome = {"path": method["path"], "status": "failed", "reason": None}
                    try:
                        key = method_path_key(method["path"])
                        existing = existing_paths.get(key, [])
                        existing = [row for row in existing if not row['archived']] or existing
                        if len(existing) > 1:
                            raise ValueError("Multiple catalogue entries resolve to this method; review the existing records.")
                        values = (method["name"], method.get("category", "Custom"),
                                  method.get("description", ""), method.get("file_size", 0),
                                  method.get("last_modified"), json.dumps(method.get("metadata", {})))
                        if existing:
                            conn.execute("""
                                UPDATE ExperimentMethods SET method_name = ?, category = ?, description = ?,
                                    file_size = ?, file_modified = ?, metadata = ?, is_valid = 1,
                                    revision = revision + 1, path_status = 'available',
                                    last_checked_at = ?, validation_reason = NULL
                                WHERE method_id = ?
                            """, (*values, datetime.now().isoformat(), existing[0]['method_id']))
                            outcome["status"] = "updated"
                        else:
                            method_id = str(uuid.uuid4())
                            conn.execute("""
                                INSERT INTO ExperimentMethods
                                    (method_name, category, description, file_size, file_modified, metadata,
                                     method_id, file_path, imported_by, source_folder, is_valid, path_status, last_checked_at)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 'available', ?)
                            """, (*values, method_id, method["path"], imported_by, method.get("source_folder", ""), datetime.now().isoformat()))
                            existing_paths[key] = [{'method_id': method_id, 'archived': False}]
                            outcome["status"] = "added"
                    except Exception as exc:
                        if not conn.in_transaction:
                            # A trigger/driver may have rolled back earlier successful rows too.
                            raise
                        outcome["reason"] = f"Database write failed: {exc}"
                        logger.warning("Failed to import method %s: %s", method["path"], exc)
                    results.append(outcome)
                conn.commit()
        except Exception as exc:
            # A failed commit rolls back all rows; none may be reported as imported.
            logger.error("Method import transaction failed: %s", exc)
            return [{"path": method["path"], "status": "failed",
                     "reason": f"Database transaction failed: {exc}"} for method in methods]
        return results

    def get_method_references(self, path: str) -> List[Dict[str, Any]]:
        key = method_path_key(path)
        with self._get_connection() as conn:
            schedules = conn.execute('SELECT schedule_id, experiment_name, experiment_path, timeout_cleanup_experiment_path, is_active, archived, updated_at FROM ScheduledExperiments').fetchall()
            unfinished = {row[0] for row in conn.execute("SELECT DISTINCT schedule_id FROM JobExecutions WHERE status IN ('pending', 'queued', 'running')")}
        references = []
        for schedule in schedules:
            for field, role in (('experiment_path', 'primary'), ('timeout_cleanup_experiment_path', 'cleanup')):
                raw = schedule[field]
                if not raw:
                    continue
                try:
                    matches = method_path_key(raw) == key
                except (OSError, ValueError):
                    matches = raw == path
                if matches:
                    references.append({**dict(schedule), 'role': role, 'busy': schedule['schedule_id'] in unfinished})
        return references

    def apply_method_path_change(self, prepared: dict, expected_revision: int, selected: List[dict]):
        """Atomic catalogue/reference update. Caller holds scheduling locks; no filesystem work here."""
        method, target = prepared['method'], prepared['target']
        allowed = {(ref['schedule_id'], ref['role']): ref for ref in prepared['references']}
        with self._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            current = [tuple(row) for row in conn.execute('SELECT method_id, file_path, revision FROM ExperimentMethods')]
            if set(current) != set(prepared['catalogue_snapshot']) or method['revision'] != expected_revision:
                raise ValueError('The method library changed. Preview the path correction again.')
            by_schedule = {}
            for reference in selected:
                pair = (reference['schedule_id'], reference['role'])
                if pair not in allowed:
                    raise ValueError('A selected schedule no longer references this method. Preview again.')
                by_schedule.setdefault(reference['schedule_id'], []).append(reference)
            updated_schedules = []
            now = utc_now_as_local_naive().isoformat()
            for schedule_id, references in by_schedule.items():
                row = conn.execute('SELECT * FROM ScheduledExperiments WHERE schedule_id = ?', (schedule_id,)).fetchone()
                if not row or row['archived']:
                    raise ValueError('A selected schedule is archived or no longer exists. Preview again.')
                schedule = self._row_to_scheduled_experiment(row, conn)
                if isinstance(schedule, ScheduleReview):
                    raise ValueError(f'{schedule.experiment_name}: Needs review: {schedule.review_reason}')
                pending = conn.execute("SELECT 1 FROM JobExecutions WHERE schedule_id = ? AND status IN ('pending', 'queued', 'running') LIMIT 1", (schedule_id,)).fetchone()
                if pending:
                    raise ValueError('A selected schedule is queued, running or paused. Wait for it to finish.')
                assignments, values = [], []
                for reference in references:
                    field = 'experiment_path' if reference['role'] == 'primary' else 'timeout_cleanup_experiment_path'
                    snapshot = allowed[(schedule_id, reference['role'])]
                    if row['updated_at'] != reference['expected_updated_at'] or row[field] != snapshot[field]:
                        raise ValueError('A selected schedule changed. Preview the path correction again.')
                    if field not in assignments:
                        assignments.append(field); values.append(target['path'])
                conn.execute('UPDATE ScheduledExperiments SET ' + ', '.join(f'{field} = ?' for field in assignments) + ', updated_at = ? WHERE schedule_id = ?',
                             (*values, now, schedule_id))
                saved = conn.execute('SELECT * FROM ScheduledExperiments WHERE schedule_id = ?', (schedule_id,)).fetchone()
                restored = self._row_to_scheduled_experiment(saved, conn)
                if restored is None:
                    raise ValueError('Could not reload the selected schedule. No changes were saved.')
                updated_schedules.append(restored)
            conn.execute('''UPDATE ExperimentMethods SET file_path = ?, method_name = ?, file_size = ?, file_modified = ?,
                            path_status = 'available', is_valid = 1, validation_reason = NULL, last_checked_at = ?, revision = revision + 1
                            WHERE method_id = ?''',
                         (target['path'], target['method_name'], target['file_size'], target['file_modified'], target['last_checked_at'], method['method_id']))
            conn.commit()
        return updated_schedules

    def set_method_archived(self, method_id: str, archived: bool, expected_revision: int):
        with self._get_connection() as conn:
            changed = conn.execute('UPDATE ExperimentMethods SET archived = ?, revision = revision + 1 WHERE method_id = ? AND revision = ?',
                                   (int(archived), method_id, expected_revision)).rowcount
            if not changed:
                raise ValueError('Method changed or was removed. Refresh the library and review it again.')
            conn.commit()

    def save_method_validation(self, method_id: str, expected_revision: int, result: dict):
        with self._get_connection() as conn:
            changed = conn.execute('''UPDATE ExperimentMethods SET path_status = ?, last_checked_at = ?, validation_reason = ?,
                                     is_valid = ?, revision = revision + 1 WHERE method_id = ? AND revision = ?''',
                                   (result['path_status'], result['last_checked_at'], result['validation_reason'],
                                    int(result['path_status'] == 'available'), method_id, expected_revision)).rowcount
            if not changed:
                raise ValueError('Method changed during validation. Check its path again.')
            conn.commit()

    def get_experiment_methods(self, category: Optional[str] = None, valid_only: bool = True) -> List[Dict[str, Any]]:
        """
        Get experiment methods from the database
        
        Args:
            category: Optional category filter
            valid_only: Only return valid methods
            
        Returns:
            List of method dictionaries
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                
                query = "SELECT * FROM ExperimentMethods WHERE 1=1"
                params = []
                
                if valid_only:
                    query += " AND is_valid = 1 AND archived = 0"
                    
                if category:
                    query += " AND category = ?"
                    params.append(category)
                    
                query += " ORDER BY category, method_name"
                
                cursor.execute(query, params)
                columns = [col[0] for col in cursor.description]
                
                methods = []
                for row in cursor.fetchall():
                    method = dict(zip(columns, row))
                    # Parse JSON metadata
                    if method.get('metadata'):
                        try:
                            method['metadata'] = json.loads(method['metadata'])
                        except:
                            method['metadata'] = {}
                    methods.append(method)
                    
                return methods
                
        except Exception as e:
            logger.error(f"Failed to get experiment methods: {e}")
            return []
    
    def update_method_usage(self, file_path: str):
        """
        Update usage statistics when a method is used
        
        Args:
            file_path: Path to the method file
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                
                cursor.execute("""
                    UPDATE ExperimentMethods
                    SET use_count = use_count + 1,
                        last_used = CURRENT_TIMESTAMP
                    WHERE file_path = ?
                """, (file_path,))
                
                conn.commit()
                
        except Exception as e:
            logger.warning(f"Failed to update method usage: {e}")
    
    def get_database_info(self) -> Dict[str, Any]:
        """
        Get database status information
        
        Returns:
            Dictionary with database info
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                
                # Get table counts
                cursor.execute("SELECT COUNT(*) FROM ScheduledExperiments")
                schedule_count = cursor.fetchone()[0]
                
                cursor.execute("SELECT COUNT(*) FROM JobExecutions")
                execution_count = cursor.fetchone()[0]
                
                # Get database file size
                db_size_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
                db_size_mb = db_size_bytes / (1024 * 1024)
                
                return {
                    "database_path": str(self.db_path),
                    "database_exists": self.db_path.exists(),
                    "schema_initialized": self._schema_initialized,
                    "database_size_mb": round(db_size_mb, 2),
                    "scheduled_experiments": schedule_count,
                    "job_executions": execution_count
                }
                
        except Exception as e:
            logger.error(f"Failed to get database info: {e}")
            return {"error": str(e)}
    
    def _get_schedule_contact_ids(self, schedule_id: str, conn: Optional[sqlite3.Connection] = None) -> List[str]:
        if not schedule_id:
            return []
        if conn is None:
            with self._get_connection() as temp_conn:
                return self._get_schedule_contact_ids(schedule_id, temp_conn)
        cursor = conn.cursor()
        cursor.execute(
            "SELECT contact_id FROM ScheduleNotificationContacts WHERE schedule_id = ?",
            (schedule_id,)
        )
        rows = cursor.fetchall()
        return [row["contact_id"] for row in rows]

    def _replace_schedule_contacts(self, conn: sqlite3.Connection, schedule_id: str, contact_ids: List[str]) -> None:
        cursor = conn.cursor()
        for contact_id in set(contact_ids):
            if not conn.execute('SELECT 1 FROM NotificationContacts WHERE contact_id = ?', (contact_id,)).fetchone():
                raise SafetyConflict('A selected notification contact was deleted. Refresh the schedule and review its contacts.')
        cursor.execute("DELETE FROM ScheduleNotificationContacts WHERE schedule_id = ?", (schedule_id,))
        if contact_ids:
            timestamp = datetime.now().isoformat()
            cursor.executemany(
                "INSERT OR IGNORE INTO ScheduleNotificationContacts (schedule_id, contact_id, added_at) VALUES (?, ?, ?)",
                [(schedule_id, contact_id, timestamp) for contact_id in contact_ids]
            )

    def _row_to_scheduled_experiment(self, row, conn=None):
        """Check each row independently; retain rejected fields for Edit and Delete."""
        fields = dict(row)
        fields['timeout_config'] = {
            'timeout_minutes': fields.pop('timeout_minutes'),
            'action': fields.pop('timeout_action'),
            'cleanup_experiment_name': fields.pop('timeout_cleanup_experiment_name'),
            'cleanup_experiment_path': fields.pop('timeout_cleanup_experiment_path'),
        }
        fields['notification_contacts'] = self._get_schedule_contact_ids(fields['schedule_id'], conn)
        reason = None
        for name, unreadable in (('parameters', 'The protocol parameters cannot be read'),
                                 ('prerequisites', 'The old preparation steps cannot be read'),
                                 ('preparation', 'The database step cannot be read')):
            if fields[name] is not None:
                try:
                    fields[name] = json.loads(fields[name])
                except (TypeError, ValueError):
                    reason = reason or unreadable
        for name in ('is_active', 'archived', 'recovery_required'):
            fields[name] = bool(fields[name])
        if reason is None:
            try:
                schedule = check_schedule(fields)
                # Reading must retain saved cleanup references even while their action is inactive.
                schedule.timeout_config = TimeoutConfig.from_dict(fields['timeout_config'])
                return schedule
            except (ValueError, TypeError) as exc:
                reason = review_reason(exc, 'A saved value of the schedule cannot be read')
        return ScheduleReview(fields, reason)

    def _row_to_notification_log(self, row: sqlite3.Row) -> NotificationLogEntry:
        """Convert database row to NotificationLogEntry."""
        try:
            recipients = json.loads(row["recipients"]) if row["recipients"] else []
            attachments = json.loads(row["attachments"]) if row["attachments"] else []
            metadata = json.loads(row["metadata"]) if row["metadata"] else {}
        except Exception as exc:
            logger.debug("Failed to parse notification log json payloads: %s", exc)
            recipients = []
            attachments = []
            metadata = {}

        return NotificationLogEntry(
            log_id=row["log_id"],
            schedule_id=row["schedule_id"],
            execution_id=row["execution_id"],
            event_type=row["event_type"],
            status=row["status"],
            subject=row["subject"],
            message=row["message"],
            recipients=recipients,
            attachments=attachments,
            error_message=row["error_message"],
            triggered_at=parse_iso_datetime_to_local(row["triggered_at"]),
            processed_at=parse_iso_datetime_to_local(row["processed_at"]),
            metadata=metadata,
        )


    def get_last_run_times(self) -> Dict[str, str]:
        """Newest finished execution per schedule, independent of history paging."""
        with self._get_connection() as conn:
            rows = conn.execute("""
                SELECT schedule_id, MAX(end_time) AS last_run
                FROM JobExecutions
                WHERE end_time IS NOT NULL AND status NOT IN ('pending', 'queued', 'running')
                GROUP BY schedule_id
            """)
            return {row['schedule_id']: row['last_run'] for row in rows}

    def get_execution_history(self, schedule_id: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        """
        Get execution history for a specific schedule or all schedules
        
        Args:
            schedule_id: Optional schedule ID filter
            limit: Maximum number of results to return
            
        Returns:
            List of execution history dictionaries
        """
        try:
            with self._get_connection() as conn:
                cursor = conn.cursor()
                where_clause = ""
                params: List[Any] = []
                if schedule_id:
                    where_clause = "WHERE je.schedule_id = ?"
                    params.append(schedule_id)

                cursor.execute(
                    f"""
                    SELECT
                        je.execution_id,
                        je.schedule_id,
                        je.status,
                        je.start_time,
                        je.end_time,
                        je.duration_minutes,
                        je.retry_count,
                        je.error_message,
                        je.hamilton_command,
                        je.pyhsl,
                        CASE WHEN je.status IN ('pending', 'queued') THEN se.start_time ELSE je.due_time END AS due_time,
                        je.cancelled_by,
                        je.schedule_snapshot,
                        je.created_at,
                        se.experiment_name AS experiment_name,
                        se.experiment_path AS experiment_path,
                        NULL AS experiment_name_snapshot,
                        NULL AS experiment_path_snapshot,
                        NULL AS archived_at
                    FROM JobExecutions je
                    LEFT JOIN ScheduledExperiments se ON je.schedule_id = se.schedule_id
                    {where_clause}
                    """,
                    params,
                )
                current_rows = [dict(row) for row in cursor.fetchall()]

                archive_where = "WHERE schedule_id = ?" if schedule_id else ""
                archive_params = [schedule_id] if schedule_id else []

                cursor.execute(
                    f"""
                    SELECT
                        execution_id,
                        schedule_id,
                        status,
                        start_time,
                        end_time,
                        duration_minutes,
                        retry_count,
                        error_message,
                        hamilton_command,
                        pyhsl,
                        due_time,
                        cancelled_by,
                        schedule_snapshot,
                        created_at,
                        experiment_name_snapshot AS experiment_name,
                        experiment_path_snapshot AS experiment_path,
                        experiment_name_snapshot,
                        experiment_path_snapshot,
                        archived_at
                    FROM JobExecutionsArchive
                    {archive_where}
                    """,
                    archive_params,
                )
                archived_rows = [dict(row) for row in cursor.fetchall()]

                def select_preferred(existing: Dict[str, Any], candidate: Dict[str, Any]) -> Dict[str, Any]:
                    existing_archived = bool(existing.get("archived_at"))
                    candidate_archived = bool(candidate.get("archived_at"))
                    if candidate_archived and not existing_archived:
                        return candidate
                    if existing_archived and not candidate_archived:
                        return existing

                    existing_snapshot = bool(existing.get("experiment_name_snapshot"))
                    candidate_snapshot = bool(candidate.get("experiment_name_snapshot"))
                    if candidate_snapshot and not existing_snapshot:
                        return candidate
                    if existing_snapshot and not candidate_snapshot:
                        return existing

                    existing_name = (existing.get("experiment_name") or "").strip()
                    candidate_name = (candidate.get("experiment_name") or "").strip()
                    if candidate_name and not existing_name:
                        return candidate
                    if existing_name and not candidate_name:
                        return existing

                    return candidate

                merged: Dict[str, Dict[str, Any]] = {}
                for row in current_rows + archived_rows:
                    execution_id = row.get("execution_id")
                    if not execution_id:
                        continue
                    if execution_id in merged:
                        merged[execution_id] = select_preferred(merged[execution_id], row)
                    else:
                        merged[execution_id] = row

                executions = list(merged.values())
                executions.sort(key=lambda item: item.get("created_at") or "", reverse=True)

                if limit and len(executions) > limit:
                    executions = executions[:limit]

                for execution in executions:
                    execution['pyhsl'] = json.loads(execution['pyhsl']) if execution['pyhsl'] is not None else None
                    snapshot = json.loads(execution.pop('schedule_snapshot') or '{}')
                    execution['runner'] = snapshot.get('runner') or ('pyhsl' if execution['pyhsl'] is not None else 'venus')
                    if execution.get("start_time") and execution.get("end_time"):
                        try:
                            start = parse_iso_datetime_to_local(execution["start_time"])
                            end = parse_iso_datetime_to_local(execution["end_time"])
                            if start and end:
                                execution["calculated_duration_minutes"] = int((end - start).total_seconds() / 60)
                            else:
                                execution["calculated_duration_minutes"] = execution.get("duration_minutes")
                        except Exception:
                            execution["calculated_duration_minutes"] = execution.get("duration_minutes")
                    else:
                        execution["calculated_duration_minutes"] = execution.get("duration_minutes")

                    snapshot_name = snapshot.get('experiment_name') or execution.get('experiment_name_snapshot')
                    if snapshot_name:
                        execution["experiment_name"] = snapshot_name
                    elif not execution.get("experiment_name"):
                        execution["experiment_name"] = "Archived Schedule"
                    if snapshot.get('experiment_path'):
                        execution['experiment_path'] = snapshot['experiment_path']

                    execution["status_display"] = self._format_execution_status(execution["status"])
                
                return executions
                
        except Exception as e:
            logger.error(f"Failed to get execution history: {e}")
            return []
    
    def _format_execution_status(self, status: str) -> str:
        """Format execution status for display"""
        status_map = {
            'pending': 'Ready',
            'queued': 'Queued',
            'running': 'Running',
            'completed': 'Success',
            'failed': 'Failed',
            'blocked': 'Blocked',
            'cancelled': 'Cancelled'
        }
        return status_map.get(status, status.title())


# Singleton instance management
_sqlite_db_instance = None
_sqlite_db_lock = threading.Lock()


def get_sqlite_scheduling_database() -> SQLiteSchedulingDatabase:
    """
    Get the singleton SQLite scheduling database instance
    
    Returns:
        SQLiteSchedulingDatabase: The database instance
    """
    global _sqlite_db_instance
    
    with _sqlite_db_lock:
        if _sqlite_db_instance is None:
            _sqlite_db_instance = SQLiteSchedulingDatabase()
            
    return _sqlite_db_instance
