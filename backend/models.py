"""
RobotControl Backend Types
Consolidated type definitions for camera service and API responses
"""

from typing import Optional, Any, Dict, List
from dataclasses import dataclass, field
from datetime import datetime
import uuid
import json

from backend.utils.record_check import CheckError

from backend.utils.datetime import (
    parse_iso_datetime_to_local,
    utc_now_as_local_naive,
)


@dataclass
class ApiResponse:
    """Standardized API response format"""
    success: bool
    message: str
    data: Optional[Any] = None
    metadata: Optional[Dict[str, Any]] = None
    
    def to_dict(self) -> Dict[str, Any]:
        response = {
            "success": self.success,
            "message": self.message
        }
        if self.data is not None:
            response["data"] = self.data
        if self.metadata is not None:
            response["metadata"] = self.metadata
        return response


@dataclass
class TimeoutConfig:
    """Configuration for overdue schedule handling."""
    timeout_minutes: Optional[int] = None
    action: str = "continue"  # 'continue' or 'run_cleanup_and_terminate'
    cleanup_experiment_path: Optional[str] = None
    cleanup_experiment_name: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "timeout_minutes": self.timeout_minutes,
            "action": self.action,
            "cleanup_experiment_path": self.cleanup_experiment_path,
            "cleanup_experiment_name": self.cleanup_experiment_name,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TimeoutConfig":
        """Create TimeoutConfig from dictionary data."""
        timeout_value = data.get("timeout_minutes")
        timeout_minutes: Optional[int]
        if timeout_value in (None, "", 0):
            timeout_minutes = None
        else:
            try:
                timeout_minutes = int(timeout_value)
            except (TypeError, ValueError):
                timeout_minutes = None
            if timeout_minutes is not None and timeout_minutes < 0:
                timeout_minutes = None

        action = str(data.get("action", "continue")).strip() or "continue"
        if action not in {"continue", "run_cleanup_and_terminate"}:
            action = "continue"

        cleanup_experiment_path = data.get("cleanup_experiment_path")
        if cleanup_experiment_path is not None:
            cleanup_experiment_path = str(cleanup_experiment_path).strip() or None

        cleanup_experiment_name = data.get("cleanup_experiment_name")
        if cleanup_experiment_name is not None:
            cleanup_experiment_name = str(cleanup_experiment_name).strip() or None

        return cls(
            timeout_minutes=timeout_minutes,
            action=action,
            cleanup_experiment_path=cleanup_experiment_path,
            cleanup_experiment_name=cleanup_experiment_name,
        )


@dataclass
class ScheduledExperiment:
    """Model for scheduled experiment configuration"""
    schedule_id: str
    experiment_name: str
    experiment_path: str
    schedule_type: str  # 'interval', 'once', 'daily', 'weekly'
    interval_hours: Optional[int] = None  # 6, 8, 24 for interval schedules
    start_time: Optional[datetime] = None  # Next execution time
    estimated_duration: int = 60  # Duration in minutes
    log_inactivity_threshold_minutes: int = 3
    mode: str = 'real'
    created_by: str = "system"
    is_active: bool = True
    archived: bool = False
    timeout_config: Optional[TimeoutConfig] = None
    prerequisites: List[str] = None  # Database flags to set before execution
    # A database package's preparation step, pinned when a local administrator saved it:
    # {package_id, tool_id, package_version, sha256, source_id, inputs, attached_by, attached_at}.
    preparation: Optional[Dict[str, Any]] = None
    notification_contacts: List[str] = None  # Contact IDs to notify on issues
    recovery_required: bool = False
    recovery_note: Optional[str] = None
    recovery_marked_at: Optional[datetime] = None
    recovery_marked_by: Optional[str] = None
    recovery_resolved_at: Optional[datetime] = None
    recovery_resolved_by: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    runner: str = 'venus'
    protocol_id: Optional[str] = None
    parameters: Dict[str, Any] = None
    protocol_revision: Optional[str] = None
    inactive_reason: Optional[str] = None
    
    def __post_init__(self):
        """Initialize default values after creation"""
        if self.runner not in ('venus', 'pyhsl'):
            raise CheckError('Runner must be venus or pyhsl', "The schedule's runner is not VENUS or PyHSL")
        if self.parameters is None:
            self.parameters = {}
        modes = ('real', 'simulation', 'test') if self.runner == 'pyhsl' else ('real', 'simulation')
        if self.mode not in modes:
            raise CheckError('Mode must be ' + ' or '.join(modes), 'The run mode is not one this runner supports')
        if type(self.log_inactivity_threshold_minutes) is not int or self.log_inactivity_threshold_minutes <= 0:
            raise CheckError("Log inactivity threshold must be a positive whole number of minutes")
        if self.prerequisites is None:
            self.prerequisites = []
        if self.notification_contacts is None:
            self.notification_contacts = []
        if self.timeout_config is None:
            self.timeout_config = TimeoutConfig()
        if not self.schedule_id:
            self.schedule_id = str(uuid.uuid4())
        if self.created_at is None:
            self.created_at = utc_now_as_local_naive()
        if self.updated_at is None:
            self.updated_at = utc_now_as_local_naive()
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "schedule_id": self.schedule_id,
            "experiment_name": self.experiment_name,
            "experiment_path": self.experiment_path,
            "schedule_type": self.schedule_type,
            "interval_hours": self.interval_hours,
            "start_time": self.start_time.isoformat() if self.start_time else None,
            "estimated_duration": self.estimated_duration,
            "log_inactivity_threshold_minutes": self.log_inactivity_threshold_minutes,
            "mode": self.mode,
            "runner": self.runner,
            "protocol_id": self.protocol_id,
            "parameters": self.parameters,
            "protocol_revision": self.protocol_revision,
            "created_by": self.created_by,
            "is_active": self.is_active,
            "archived": self.archived,
            "timeout_config": self.timeout_config.to_dict() if self.timeout_config else None,
            "prerequisites": self.prerequisites,
            "preparation": self.preparation,
            "notification_contacts": self.notification_contacts,
            "inactive_reason": self.inactive_reason,
            "recovery_required": self.recovery_required,
            "recovery_note": self.recovery_note,
            "recovery_marked_at": self.recovery_marked_at.isoformat() if self.recovery_marked_at else None,
            "recovery_marked_by": self.recovery_marked_by,
            "recovery_resolved_at": self.recovery_resolved_at.isoformat() if self.recovery_resolved_at else None,
            "recovery_resolved_by": self.recovery_resolved_by,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'ScheduledExperiment':
        """Create ScheduledExperiment from dictionary data"""
        # Parse datetime fields, preserving local wall-clock time
        start_time = parse_iso_datetime_to_local(data.get("start_time"))
        created_at = parse_iso_datetime_to_local(data.get("created_at"))
        updated_at = parse_iso_datetime_to_local(data.get("updated_at"))
        recovery_marked_at = parse_iso_datetime_to_local(data.get("recovery_marked_at"))
        recovery_resolved_at = parse_iso_datetime_to_local(data.get("recovery_resolved_at"))

        # Parse timeout config
        timeout_config = None
        if data.get("timeout_config"):
            timeout_config = TimeoutConfig.from_dict(data["timeout_config"])
        elif any(
            key in data
            for key in (
                "timeout_minutes",
                "timeout_action",
                "timeout_cleanup_experiment_name",
                "timeout_cleanup_experiment_path",
            )
        ):
            timeout_config = TimeoutConfig.from_dict(
                {
                    "timeout_minutes": data.get("timeout_minutes"),
                    "action": data.get("timeout_action"),
                    "cleanup_experiment_name": data.get("timeout_cleanup_experiment_name"),
                    "cleanup_experiment_path": data.get("timeout_cleanup_experiment_path"),
                }
            )
        
        return cls(
            schedule_id=data.get("schedule_id", str(uuid.uuid4())),
            experiment_name=data["experiment_name"],
            experiment_path=data["experiment_path"],
            schedule_type=data["schedule_type"],
            interval_hours=data.get("interval_hours"),
            start_time=start_time,
            estimated_duration=data.get("estimated_duration", 60),
            log_inactivity_threshold_minutes=data.get("log_inactivity_threshold_minutes", 3),
            mode=data.get('mode', 'real'),
            runner=data.get('runner', 'venus'),
            protocol_id=data.get('protocol_id'),
            parameters=data.get('parameters', {}),
            protocol_revision=data.get('protocol_revision'),
            created_by=data.get("created_by", "system"),
            is_active=data.get("is_active", True),
            archived=data.get("archived", False),
            timeout_config=timeout_config,
            prerequisites=data.get("prerequisites", []),
            preparation=data.get("preparation"),
            notification_contacts=data.get("notification_contacts", []),
            inactive_reason=data.get("inactive_reason"),
            recovery_required=data.get("recovery_required", False),
            recovery_note=data.get("recovery_note"),
            recovery_marked_at=recovery_marked_at,
            recovery_marked_by=data.get("recovery_marked_by"),
            recovery_resolved_at=recovery_resolved_at,
            recovery_resolved_by=data.get("recovery_resolved_by"),
            created_at=created_at,
            updated_at=updated_at
        )


@dataclass
class NotificationContact:
    """Contact to notify about scheduling events."""
    contact_id: str
    display_name: str
    email_address: str
    is_active: bool = True
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    review_reason: Optional[str] = None  # set by the reader for a stored row that fails check_contact

    def __post_init__(self):
        if not self.contact_id:
            self.contact_id = str(uuid.uuid4())
        if self.created_at is None:
            self.created_at = datetime.now()
        if self.updated_at is None:
            self.updated_at = datetime.now()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "contact_id": self.contact_id,
            "display_name": self.display_name,
            "email_address": self.email_address,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "review_reason": self.review_reason,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "NotificationContact":
        return cls(
            contact_id=data.get("contact_id", str(uuid.uuid4())),
            display_name=data["display_name"],
            email_address=data["email_address"],
            is_active=bool(data.get("is_active", True)),
            created_at=parse_iso_datetime_to_local(data.get("created_at")),
            updated_at=parse_iso_datetime_to_local(data.get("updated_at")),
            review_reason=data.get("review_reason"),
        )


@dataclass
class NotificationLogEntry:
    """Notification attempt record for auditing purposes."""
    log_id: str
    schedule_id: Optional[str]
    execution_id: Optional[str]
    event_type: str
    status: str  # pending, sending, sent, error, partial, cancelled, unknown
    recipients: List[str] = field(default_factory=list)
    subject: Optional[str] = None
    message: Optional[str] = None
    attachments: List[str] = field(default_factory=list)
    error_message: Optional[str] = None
    triggered_at: Optional[datetime] = None
    processed_at: Optional[datetime] = None
    metadata: Optional[Dict[str, Any]] = None

    def __post_init__(self) -> None:
        if not self.log_id:
            self.log_id = str(uuid.uuid4())
        if self.triggered_at is None:
            self.triggered_at = datetime.now()
        if self.recipients is None:
            self.recipients = []
        if self.attachments is None:
            self.attachments = []

    def to_dict(self) -> Dict[str, Any]:
        return {
            "log_id": self.log_id,
            "schedule_id": self.schedule_id,
            "execution_id": self.execution_id,
            "event_type": self.event_type,
            "status": self.status,
            "subject": self.subject,
            "message": self.message,
            "recipients": list(self.recipients),
            "attachments": list(self.attachments),
            "error_message": self.error_message,
            "triggered_at": self.triggered_at.isoformat() if self.triggered_at else None,
            "processed_at": self.processed_at.isoformat() if self.processed_at else None,
            "metadata": self.metadata or {},
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "NotificationLogEntry":
        return cls(
            log_id=data.get("log_id", str(uuid.uuid4())),
            schedule_id=data.get("schedule_id"),
            execution_id=data.get("execution_id"),
            event_type=data.get("event_type", "unknown"),
            status=data.get("status", "pending"),
            subject=data.get("subject"),
            message=data.get("message"),
            recipients=list(data.get("recipients", []) or []),
            attachments=list(data.get("attachments", []) or []),
            error_message=data.get("error_message"),
            triggered_at=parse_iso_datetime_to_local(data.get("triggered_at")),
            processed_at=parse_iso_datetime_to_local(data.get("processed_at")),
            metadata=data.get("metadata"),
        )


@dataclass
class NotificationSettings:
    """Global SMTP configuration for scheduling alerts."""

    host: Optional[str] = None
    port: int = 587
    username: Optional[str] = None
    sender: Optional[str] = None
    password_encrypted: Optional[str] = None
    use_tls: bool = True
    use_ssl: bool = False
    updated_at: Optional[datetime] = None
    updated_by: Optional[str] = None
    manual_recovery_recipients: Optional[List[str]] = None
    review_reason: Optional[str] = None  # set by the reader for a stored row that fails check_email_settings

    def to_public_dict(self) -> Dict[str, Any]:
        """Serialize without exposing the encrypted password."""
        return {
            "host": self.host,
            "port": self.port,
            "username": self.username,
            "sender": self.sender,
            "use_tls": self.use_tls,
            "use_ssl": self.use_ssl,
            "has_password": bool(self.password_encrypted),
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
            "updated_by": self.updated_by,
            "manual_recovery_recipients": self.manual_recovery_recipients or [],
            "review_reason": self.review_reason,
        }

    @classmethod
    def from_row(cls, row: Any) -> "NotificationSettings":
        data = dict(row)
        recipients_raw = data.get("manual_recovery_recipients")
        # A column that is not text reads as no recipients here; check_email_settings reports it.
        recipients = [email.strip() for email in recipients_raw.split(",") if email.strip()] if isinstance(recipients_raw, str) else []
        return cls(
            host=data.get("smtp_host"),
            port=data.get("smtp_port", 587),
            username=data.get("smtp_username"),
            sender=data.get("smtp_sender"),
            password_encrypted=data.get("smtp_password_encrypted"),
            use_tls=bool(data.get("use_tls", 1)),
            use_ssl=bool(data.get("use_ssl", 0)),
            updated_at=parse_iso_datetime_to_local(data.get("updated_at")),
            updated_by=data.get("updated_by"),
            manual_recovery_recipients=recipients or None,
        )


@dataclass
class ManualRecoveryState:
    """Global manual recovery state for the scheduler."""
    active: bool = False
    note: Optional[str] = None
    schedule_id: Optional[str] = None
    experiment_name: Optional[str] = None
    triggered_by: Optional[str] = None
    triggered_at: Optional[datetime] = None
    resolved_by: Optional[str] = None
    resolved_at: Optional[datetime] = None

    safety_revision: int = 0
    resume_required: bool = False
    pending_recoveries: List[Dict[str, Any]] = field(default_factory=list)
    schedule_missing: bool = False
    storage_healthy: bool = True
    storage_error: Optional[str] = None
    resume_block_reason: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "active": self.active,
            "safety_revision": self.safety_revision,
            "resume_required": self.resume_required,
            "pending_recoveries": self.pending_recoveries,
            "schedule_missing": self.schedule_missing,
            "storage_healthy": self.storage_healthy,
            "storage_error": self.storage_error,
            "resume_block_reason": self.resume_block_reason,

            "note": self.note,
            "schedule_id": self.schedule_id,
            "experiment_name": self.experiment_name,
            "triggered_by": self.triggered_by,
            "triggered_at": self.triggered_at.isoformat() if self.triggered_at else None,
            "resolved_by": self.resolved_by,
            "resolved_at": self.resolved_at.isoformat() if self.resolved_at else None,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ManualRecoveryState":
        return cls(
            active=bool(data.get("active", False)),
            safety_revision=data.get("safety_revision", 0),
            resume_required=data.get("resume_required", False),
            pending_recoveries=data.get("pending_recoveries", []),
            schedule_missing=data.get("schedule_missing", False),
            storage_healthy=data.get("storage_healthy", True),
            storage_error=data.get("storage_error", None),
            resume_block_reason=data.get("resume_block_reason"),

            note=data.get("note"),
            schedule_id=data.get("schedule_id"),
            experiment_name=data.get("experiment_name"),
            triggered_by=data.get("triggered_by"),
            triggered_at=parse_iso_datetime_to_local(data.get("triggered_at")),
            resolved_by=data.get("resolved_by"),
            resolved_at=parse_iso_datetime_to_local(data.get("resolved_at")),
        )


@dataclass
class HxRunMaintenanceState:
    """Global maintenance switch that blocks any HxRun launch attempts."""

    enabled: bool = False
    reason: Optional[str] = None
    updated_by: Optional[str] = None
    updated_at: Optional[datetime] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "reason": self.reason,
            "updated_by": self.updated_by,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "HxRunMaintenanceState":
        return cls(
            enabled=bool(data.get("enabled", False)),
            reason=data.get("reason"),
            updated_by=data.get("updated_by"),
            updated_at=parse_iso_datetime_to_local(data.get("updated_at")),
        )


@dataclass
class JobExecution:
    """Model for tracking individual job execution instances"""
    execution_id: str
    schedule_id: str
    status: str  # 'pending', 'running', 'completed', 'failed', 'cancelled'
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    duration_minutes: Optional[int] = None
    retry_count: int = 0
    error_message: Optional[str] = None
    hamilton_command: Optional[str] = None
    created_at: Optional[datetime] = None
    pyhsl: Optional[Dict[str, Any]] = None
    due_time: Optional[datetime] = None
    cancelled_by: Optional[str] = None
    schedule_snapshot: Optional[Dict[str, Any]] = None
    
    def __post_init__(self):
        """Initialize default values after creation"""
        if not self.execution_id:
            self.execution_id = str(uuid.uuid4())
        if self.created_at is None:
            self.created_at = datetime.now()
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "execution_id": self.execution_id,
            "schedule_id": self.schedule_id,
            "status": self.status,
            "start_time": self.start_time.isoformat() if self.start_time else None,
            "end_time": self.end_time.isoformat() if self.end_time else None,
            "duration_minutes": self.duration_minutes,
            "retry_count": self.retry_count,
            "error_message": self.error_message,
            "hamilton_command": self.hamilton_command,
            "pyhsl": self.pyhsl,
            "due_time": self.due_time.isoformat() if self.due_time else None,
            "cancelled_by": self.cancelled_by,
            "schedule_snapshot": self.schedule_snapshot,
            "created_at": self.created_at.isoformat() if self.created_at else None
        }
    
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> 'JobExecution':
        """Create JobExecution from dictionary data"""
        return cls(
            execution_id=data.get("execution_id", str(uuid.uuid4())),
            schedule_id=data["schedule_id"],
            status=data["status"],
            start_time=parse_iso_datetime_to_local(data.get("start_time")),
            end_time=parse_iso_datetime_to_local(data.get("end_time")),
            duration_minutes=data.get("duration_minutes"),
            retry_count=data.get("retry_count", 0),
            error_message=data.get("error_message"),
            hamilton_command=data.get("hamilton_command"),
            pyhsl=json.loads(data['pyhsl']) if isinstance(data.get('pyhsl'), str) else data.get('pyhsl'),
            due_time=parse_iso_datetime_to_local(data.get('due_time')),
            cancelled_by=data.get('cancelled_by'),
            schedule_snapshot=(json.loads(data['schedule_snapshot']) if isinstance(data.get('schedule_snapshot'), str)
                               else data.get('schedule_snapshot')),
            created_at=parse_iso_datetime_to_local(data.get("created_at"))
        )


@dataclass
class CalendarEvent:
    """Frontend calendar event model for UI display"""
    id: str
    title: str
    start: datetime
    end: datetime
    status: str  # 'scheduled', 'running', 'completed', 'conflict'
    experiment_type: str
    duration_estimate: int  # Minutes
    can_edit: bool = True
    
    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "status": self.status,
            "experiment_type": self.experiment_type,
            "duration_estimate": self.duration_estimate,
            "can_edit": self.can_edit
        }
    
    @classmethod
    def from_scheduled_experiment(cls, scheduled_exp: ScheduledExperiment, 
                                  execution: Optional[JobExecution] = None) -> 'CalendarEvent':
        """Create CalendarEvent from ScheduledExperiment"""
        start_time = scheduled_exp.start_time or datetime.now()
        end_time = start_time
        if scheduled_exp.estimated_duration:
            from datetime import timedelta
            end_time = start_time + timedelta(minutes=scheduled_exp.estimated_duration)
        
        # Determine status from execution if available
        status = "scheduled"
        if execution:
            if execution.status == "running":
                status = "running"
            elif execution.status == "completed":
                status = "completed"
            elif execution.status == "failed":
                status = "conflict"  # Show failed as conflict for user attention
        
        return cls(
            id=scheduled_exp.schedule_id,
            title=scheduled_exp.experiment_name,
            start=start_time,
            end=end_time,
            status=status,
            experiment_type=scheduled_exp.experiment_name,
            duration_estimate=scheduled_exp.estimated_duration,
            can_edit=scheduled_exp.is_active
        )
