"""Scheduled machine runs. Run Control owns execution; RobotControl only follows.

The JSON receipt distinguishes these runs from legacy VENUS observations. It is
written before POST, and recovery never repeats preparation. A resend after a
failed Start or a restart first reads Run Control's runs and adopts a match. If
there is no match, it rechecks the launch guard before POST, as every Start does.
"""
from datetime import datetime, timedelta
import json
import logging
import time
from urllib.parse import quote

from backend.models import JobExecution
from backend.services.pyhsl_client import (PyHslError, PyHslUnavailable, PyHslTimeout,
                                           PyHslRefusal, deck_clear_mark, pyhsl_data_directory,
                                           pyhsl_install_directory)
from backend.services.pyhsl_monitor import TERMINAL_STATUSES, run_rows
from backend.services.scheduling.pre_execution import PreExecutionPipeline
from backend.services.sqlite_safety import SafetyConflict, StorageUnavailable
from backend.utils.datetime import parse_iso_datetime_to_local

logger = logging.getLogger(__name__)
UNAVAILABLE_REASON = 'PyHSL is not running'
DECK_NOT_CLEAR = 'PyHSL deck is not clear'
DECK_UNKNOWN = 'PyHSL deck clearance is unknown'


def validate_protocol(protocol_id, parameters, mode):
    from backend.services.pyhsl_client import PyHslClient
    if not isinstance(protocol_id, str) or not protocol_id.strip():
        raise PyHslError('Choose a PyHSL protocol')
    if not isinstance(parameters, dict):
        raise PyHslError('PyHSL parameters must be a JSON object')
    result = PyHslClient().post('/validate', dict(protocol_id=protocol_id, parameters=parameters, mode=mode))
    return _validate_protocol_reply(result)


def _validate_protocol_reply(result):
    if not isinstance(result, dict) or not isinstance(result.get('protocol'), dict) or not result['protocol'].get('revision'):
        raise PyHslError('PyHSL returned an invalid protocol revision')
    return result


def dispatch_reason():
    from backend.services.pyhsl_monitor import get_pyhsl_monitor
    reading = get_pyhsl_monitor().status()
    if reading['state'] == 'not_running':
        return UNAVAILABLE_REASON
    if reading['state'] != 'running':
        return reading.get('reason') or 'PyHSL state is unknown'
    if reading['run']:
        return 'A PyHSL run is active'
    clear = reading['deck_clear']['clear']
    if clear is None:
        return DECK_UNKNOWN
    if clear is False:
        return DECK_NOT_CLEAR
    return None


def venus_dispatch_reason():
    """Read the saved PyHSL deck mark while the worker holds the VENUS start mutex."""
    try:
        directory = pyhsl_data_directory()
    except FileNotFoundError:
        try:
            pyhsl_install_directory().stat()
        except FileNotFoundError:
            return None
        except OSError:
            pass
        return 'PyHSL install record cannot be read'
    except (OSError, ValueError, AttributeError, RecursionError):
        return 'PyHSL install record cannot be read'
    try:
        path = directory / 'sessions' / 'app' / 'deck_clear.json'
        clear = deck_clear_mark(json.loads(path.read_text(encoding='utf-8')))['clear']
    except (OSError, ValueError, RecursionError):
        clear = None
    if clear is None:
        return 'PyHSL deck-clear mark cannot be read'
    return None if clear else DECK_NOT_CLEAR


def require_no_active_run():
    from backend.services.pyhsl_monitor import get_pyhsl_monitor
    reading = get_pyhsl_monitor().status()
    if reading['state'] == 'not_running':
        return
    if reading['state'] == 'running' and reading['deck_clear']['clear'] is not None and not reading['run']:
        return
    raise SafetyConflict('A PyHSL run is active' if reading['run'] else 'PyHSL state is unknown')


class PyHslRunner:
    poll_seconds = 5
    unavailable_seconds = 180

    def __init__(self, engine):
        from backend.services.pyhsl_client import PyHslClient
        self.engine = engine
        self.client = PyHslClient()

    def unfinished(self):
        with self.engine.db_manager.sqlite_db._get_connection() as conn:
            return [JobExecution.from_dict(dict(row)) for row in conn.execute(
                "SELECT * FROM JobExecutions WHERE status = 'running' AND pyhsl IS NOT NULL")]

    def _save(self, execution):
        # Updating a running receipt is not a new launch: schedule edits or recovery
        # must not prevent recording the identity of a run that already exists.
        with self.engine.db_manager.sqlite_db._get_connection() as conn:
            changed = conn.execute("UPDATE JobExecutions SET pyhsl = ? WHERE execution_id = ? AND status = 'running'",
                (json.dumps(execution.pyhsl), execution.execution_id)).rowcount
            if changed != 1:
                raise StorageUnavailable('Could not persist the PyHSL execution receipt')
            conn.commit()

    def acknowledge(self):
        try:
            runs = run_rows(self.client.get('/runs'))
            clear = deck_clear_mark(self.client.get('/deck-clear'))['clear']
        except PyHslError:
            raise SafetyConflict('Cannot read PyHSL for recovery acknowledgement') from None
        except ValueError:
            raise SafetyConflict('PyHSL run state is unknown') from None
        if any(row['status'] not in TERMINAL_STATUSES for row in runs):
            raise SafetyConflict('A PyHSL run is active')
        if clear is None:
            raise SafetyConflict(DECK_UNKNOWN)
        if clear is False:
            raise SafetyConflict('Confirm the deck is clear in PyHSL Run Control first')

    def execute(self, schedule, execution):
        engine = self.engine
        try:
            resumed = execution.status == 'running'
            if resumed and execution.pyhsl.get('result'):
                return self._finish(schedule, execution, **execution.pyhsl['result'])
            if not resumed:
                execution.pyhsl = {}
                with engine.launch_guard(schedule, execution):
                    pass
                unavailable = None
                while engine._running:
                    try:
                        result = self.client.post('/validate', dict(protocol_id=schedule.protocol_id,
                            parameters=schedule.parameters, mode=schedule.mode))
                        validated = _validate_protocol_reply(result)
                        break
                    except (PyHslUnavailable, PyHslTimeout):
                        unavailable = self._unavailable(schedule, execution, unavailable)
                        if time.monotonic() - unavailable >= 300:
                            return self._finish(schedule, execution, 'failed',
                                'PyHSL validation unavailable; check Run Control', 'execution_failed', hold=True)
                        if self._wait():
                            return
                else:
                    return
                if unavailable is not None:
                    with engine.launch_guard(schedule, execution):
                        pass
                if validated['protocol']['revision'] != schedule.protocol_revision:
                    return self._finish(schedule, execution, 'failed',
                        'Protocol revision changed in PyHSL; save the schedule again', 'execution_failed', hold=True)
                try:
                    PreExecutionPipeline(engine.db_manager).prepare(schedule, execution.execution_id)
                except SafetyConflict:
                    raise
                except Exception as exc:
                    return self._finish(schedule, execution, 'failed', str(exc), 'execution_failed', hold=True)
                execution.pyhsl = dict(request=dict(protocol_id=schedule.protocol_id, parameters=schedule.parameters,
                    mode=schedule.mode, protocol_revision=schedule.protocol_revision, request_id=execution.execution_id),
                    run_id=None, attempted_at=datetime.now().isoformat())
                self._save(execution)
            if not execution.pyhsl.get('run_id'):
                if not execution.pyhsl.get('request'):
                    return self._finish(schedule, execution, 'failed',
                        'PyHSL start was interrupted before its request was saved; check Before this run', 'aborted', hold=True)
                if not self._start(schedule, execution, resumed):
                    return
            logger.info("%s PyHSL run: %s | pyhsl_run=%s", "Following" if resumed else "Starting",
                        schedule.experiment_name, execution.pyhsl["run_id"])
            self._follow(schedule, execution)
        except (PyHslError, SafetyConflict) as exc:
            self._finish(schedule, execution, 'failed', str(exc), 'execution_failed', hold=True)

    def _wait(self):
        return self.engine._stop_event.wait(self.poll_seconds)

    def _unavailable(self, schedule, execution, since):
        since = time.monotonic() if since is None else since
        if time.monotonic() - since >= self.unavailable_seconds:
            try:
                self.engine._notify_execution_event(schedule, execution, 'monitoring_unavailable',
                    {'note': 'Cannot reach PyHSL; RobotControl keeps trying'})
            except Exception:
                logger.exception('PyHSL monitoring notification failed')
        return since

    def _start(self, schedule, execution, resumed):
        receipt = execution.pyhsl
        unavailable = None
        while self.engine._running:
            attempted = parse_iso_datetime_to_local(receipt.get('attempted_at'))
            expired = attempted is None or not timedelta(0) <= datetime.now() - attempted <= timedelta(minutes=5)
            try:
                if resumed or expired:
                    # Read first even after the resend window: an existing run must
                    # still be adopted. Do not use the current schedule's definition.
                    rows = self.client.get('/runs')['runs']
                    for row in rows:
                        if row.get('origin') != 'machine' or row.get('protocol') != receipt['request']['protocol_id']:
                            continue
                        run = self.client.get('/runs/' + quote(row['run_id'], safe=''))
                        if run.get('configuration', {}).get('request_id') == execution.execution_id:
                            receipt['run_id'] = row['run_id']
                            self._save(execution)
                            return True
                if attempted is None or not timedelta(0) <= datetime.now() - attempted <= timedelta(minutes=5):
                    break
                with self.engine.launch_guard(schedule, execution):
                    pass
                PreExecutionPipeline.require_ready(schedule)
                run = self.client.post('/runs', receipt['request'], timeout=60)
                if not isinstance(run, dict) or not isinstance(run.get('run_id'), str) or not run['run_id']:
                    self._finish(schedule, execution, 'failed', 'PyHSL start returned no run ID', 'aborted', hold=True)
                    return False
                receipt['run_id'] = run['run_id']
                self._save(execution)
                return True
            except (PyHslUnavailable, PyHslTimeout):
                resumed = True
                if expired:
                    break
                unavailable = self._unavailable(schedule, execution, unavailable)
            if self._wait():
                return False
        if self.engine._running:
            self._finish(schedule, execution, 'failed',
                'PyHSL start could not be confirmed; the saved attempt is too old to resend', 'aborted', hold=True)
        return False

    def _follow(self, schedule, execution):
        run_id = execution.pyhsl['run_id']
        path = '/runs/' + quote(run_id, safe='')
        unavailable = None
        while self.engine._running:
            try:
                run = self.client.get(path)
            except PyHslRefusal:
                return self._finish(schedule, execution, 'failed',
                    'PyHSL run is unavailable; check Run Control', 'aborted', hold=True)
            except PyHslError:
                unavailable = self._unavailable(schedule, execution, unavailable)
            else:
                unavailable = None
                if (not isinstance(run, dict) or run.get('run_id') != run_id
                        or not isinstance(run.get('status'), str) or not run['status']):
                    return self._finish(schedule, execution, 'failed',
                        'PyHSL returned an invalid run record. Check Run Control.', 'aborted', hold=True)
                outcome = run['status']
                if outcome in TERMINAL_STATUSES:
                    self.engine.record_earlier_start(run)
                    if outcome in {'outcome_unknown', 'reconciliation_required'}:
                        return self._finish(schedule, execution, 'failed',
                            'PyHSL run outcome is unknown. Check Run Control.', 'aborted', hold=True)
                    if outcome == 'completed':
                        return self._finish(schedule, execution, 'completed', None, None)
                    full_error = run.get('error')
                    note = run.get('error_summary') or full_error
                    if full_error and full_error != note:
                        execution.pyhsl['error'] = full_error
                    return self._finish(schedule, execution, 'failed', note, 'execution_failed')
            if self._wait():
                return

    def _finish(self, schedule, execution, status, note, trigger, *, hold=False, end_time=None):
        ended = parse_iso_datetime_to_local(end_time) if end_time else datetime.now()
        if execution.status == 'running':
            # A refusal must not become a new POST if finalization is interrupted.
            execution.pyhsl['result'] = dict(status=status, note=note, trigger=trigger,
                                            hold=hold, end_time=ended.isoformat())
            self._save(execution)
        execution.status, execution.error_message = status, note
        execution.end_time = ended
        # Hold and deduplicated notification precede the terminal write, so a crash
        # cannot leave a finished row whose required recovery was never persisted.
        if hold:
            current = self.engine.db_manager.get_schedule_by_id(schedule.schedule_id)
            if not current or not current.recovery_required:
                self.engine._apply_manual_recovery(schedule, note, actor='scheduler')
        if trigger:
            context = {'error_message': note, 'schedule_active': False if hold else bool(self.engine._resolve_interval_hours(schedule))}
            if hold:
                context['note'] = note
            self.engine._notify_execution_event(schedule, execution, trigger, context)
        self.engine._finalize_execution(schedule, execution)
