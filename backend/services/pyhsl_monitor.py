"""One independent poller owns Run Control reads and run alert dispatch."""
import copy
import logging
import re
import threading
import time
from urllib.parse import quote
from datetime import datetime, timedelta

from backend.services.alert_email import pyhsl_alert_email
from backend.services.notification_delivery import send_recorded
from backend.services.pyhsl_client import PyHslClient, PyHslError, PyHslUnavailable, deck_clear_mark
from backend.utils.datetime import parse_iso_datetime_to_local

logger = logging.getLogger(__name__)
TERMINAL_STATUSES = {'completed', 'failed', 'stopped', 'outcome_unknown', 'reconciliation_required'}
FAILED_STATUSES = {'failed', 'outcome_unknown', 'reconciliation_required'}
RUN_FIELDS = ('run_id', 'protocol', 'status', 'mode', 'completed_count', 'error', 'error_summary', 'origin', 'created_at')


def run_rows(reading):
    rows = reading.get('runs') if isinstance(reading, dict) else None
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or not isinstance(row.get('run_id'), str) or not row['run_id']
        or not isinstance(row.get('status'), str) or not row['status'] for row in rows
    ):
        raise ValueError('PyHSL returned an invalid run list')
    # PyHSL can include a placeholder for a damaged retained journal with no run date.
    return [row for row in rows if not (row['status'] == 'unreadable' and row.get('damaged') is True
                                        and row.get('created_at') is None)]


def _newest_run(dated):
    newest = max(dated, key=lambda item: item[0], default=None)
    if newest is None:
        return None
    return {key: newest[1].get(key) for key in RUN_FIELDS}


class PyHslMonitor:
    def __init__(self, client=None, *, email=None):
        self.client = client or PyHslClient()
        self.email = email
        self._reading = self._unavailable('unknown', 'PyHSL has not been checked')
        self._checked = None
        self._sessions = {}
        self._read_results = set()
        self._stop = threading.Event()
        self._thread = None

    @staticmethod
    def _unavailable(state, reason):
        return dict(state=state, reason=reason, checked_at=None, run=None, last_run=None,
                    deck_clear=dict(clear=None, run_id=None))

    def status(self):
        reading, checked = self._reading, self._checked
        result = copy.deepcopy(reading)
        if checked is not None and time.monotonic() - checked > 60:
            result.update(state='unknown', reason='PyHSL reading is stale', run=None, last_run=None)
            result['deck_clear'] = dict(clear=None, run_id=None)
        # These consumers show the review badge before the running badge.
        mark = result['deck_clear']
        blocked = mark['clear'] is False and result['run'] is None
        result['reviews'] = dict(known=mark['clear'] is not None, blocked=blocked,
                                 run_ids=[mark['run_id']] if blocked and mark['run_id'] else [])
        return result

    def run_for_session(self, session_id):
        return self._sessions.get(session_id.lower(), {})

    def _deck_clear(self):
        try:
            return deck_clear_mark(self.client.get('/deck-clear'))
        except PyHslError:
            return dict(clear=None, run_id=None)

    def poll(self):
        try:
            runs = run_rows(self.client.get('/runs'))
            self._sessions = {
                row['session_id'].lower(): {key: row.get(key) for key in ('run_id', 'protocol', 'origin')}
                for row in runs if row.get('session_id')
            }
            # Parse dates once; invalid rows must not produce a healthy reading or alerts.
            dated = [(parse_iso_datetime_to_local(row['created_at']), row) for row in runs]
            if any(date is None for date, _ in dated):
                raise ValueError
            run = _newest_run((date, row) for date, row in dated if row['status'] not in TERMINAL_STATUSES)
            mark = self._deck_clear()
            reason = 'PyHSL deck clearance is unknown' if mark['clear'] is None else ''
            reading = dict(state='running', reason=reason, run=run, last_run=_newest_run(dated),
                           deck_clear=mark)
        except PyHslError as exc:
            reading = self._unavailable('not_running' if isinstance(exc, PyHslUnavailable) else 'unknown', str(exc))
            dated = []
        except (KeyError, TypeError, ValueError, AttributeError):
            reading = self._unavailable('unknown', 'PyHSL returned an invalid reading')
            dated = []
        reading['checked_at'] = datetime.now().astimezone().isoformat()
        self._reading, self._checked = reading, time.monotonic()
        for created, row in dated:
            if row.get('origin') == 'machine':
                continue
            if not timedelta(0) <= datetime.now() - created <= timedelta(hours=24):
                continue
            if row['status'] == 'completed' and row['run_id'] not in self._read_results:
                self._record_earlier_start(row['run_id'])
            if row['status'] in FAILED_STATUSES:
                self._alert(row, 'pyhsl_run_failed')
            mark = reading['deck_clear']
            if mark['clear'] is False and row['run_id'] == mark['run_id'] and row['status'] in TERMINAL_STATUSES:
                self._alert(row, 'pyhsl_review_required')

    def _record_earlier_start(self, run_id):
        from backend.services.scheduling.scheduler_engine import get_scheduler_engine
        try:
            run = self.client.get('/runs/' + quote(run_id, safe=''))
            if run.get('run_id') == run_id:
                get_scheduler_engine().record_earlier_start(run)
                self._read_results.add(run_id)
        except Exception:
            logger.warning('Could not read earlier_start for run %s', run_id)

    def _alert(self, run, trigger):
        from backend.services.scheduling import get_scheduling_database_manager
        from backend.services.notifications import EmailNotificationService
        manager = get_scheduling_database_manager()
        if manager.notification_log_exists(run['run_id'], trigger):
            return
        # Built per alert: saved recipient and mail settings take effect without a restart.
        email = self.email or EmailNotificationService()
        recipients = email.get_manual_recovery_recipients()
        if not recipients:
            return
        alert = pyhsl_alert_email(run=run, trigger=trigger)
        send_recorded(email, alert.subject, alert.text(), html=alert.html(), to=recipients,
                      event_type=trigger, execution_id=run['run_id'])

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name='pyhsl-monitor', daemon=True)
        self._thread.start()

    def _loop(self):
        while not self._stop.is_set():
            try:
                self.poll()
            except Exception:
                # Do not expose credentials or upstream payloads through exception text.
                logger.warning('PyHSL monitoring or notification delivery failed')
            self._stop.wait(15)

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=10)


_monitor = PyHslMonitor()


def get_pyhsl_monitor():
    return _monitor


def experiment_runner(method_name):
    """Identify ManagedHost methods using the monitor's last runs read, without I/O."""
    match = re.search(r'[\\/]sessions[\\/]([0-9a-f]{32})[\\/]host[\\/]ManagedHost\.hsl$',
                      method_name or '', re.IGNORECASE)
    if not match:
        return {'runner': 'venus', 'started_by': 'venus'}
    run = get_pyhsl_monitor().run_for_session(match.group(1))
    return {'runner': 'pyhsl', 'protocol': run.get('protocol'), 'run_id': run.get('run_id'),
            'started_by': 'pyhsl' if run.get('origin') == 'person' else None}
