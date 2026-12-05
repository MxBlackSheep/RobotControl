# PyHSL status, schedules and alerts

`services/pyhsl_client.py` discovers the local PyHSL service. `services/pyhsl_monitor.py` owns
the background poll every 15 seconds. The app starts and stops that worker.
`GET /api/pyhsl/status` is available remotely to every signed-in role and reads
only its stored result. It never waits for the service or takes a scheduler lock.
Scheduled runs use `scheduling/pyhsl_runner.py`. No Stop, Pause or
Resume route is called, and RobotControl never opens Run Control itself.

Run Control discovery uses the `data` field in `C:\PyHSL\current.json`.

Before starting a scheduled VENUS method, RobotControl holds the shared VENUS start
mutex while it reads `sessions/app/requires_review.json` from that data folder.
PyHSL creates the list during installation, opens an entry before starting each run,
and keeps it open while the run needs review. An empty `open` object permits dispatch.
Any open entry, a missing or unreadable list, or a damaged manifest holds the occurrence.
Only an absent install folder permits dispatch without a readable install record.

Each request rereads discovery, verifies the health response's instance ID, then
reads the machine token. Use only that token; never access or use the bootstrap
value. HTTP is restricted to `127.0.0.1` or `localhost`, with connections pinned
to IPv4 loopback and no proxy or redirect handling. Monitor reads time out after two
seconds. Each poll reads the run list (`/runs`) and the deck-clear mark
(`/deck-clear`). This client requires PyHSL commit `d168577b` or later for the run
list, and a PyHSL that serves `/deck-clear` for the mark. See the
[PyHSL API reference](https://github.com/MxBlackSheep/pyhsl/blob/main/docs/API_REFERENCE.md)
and [machine-token permissions](https://github.com/MxBlackSheep/pyhsl/blob/main/docs/OPERATOR_GUIDE.md#what-the-schedulers-machine-token-can-do).

`state` describes the service. A `running` reading means the service answered.
It can answer with the Run Control operator window closed. `run` is the
newest row without a terminal status, shown with its raw status, so an unfamiliar
status never reads as finished. `last_run` has the same fields and selects the newest
row by `created_at` across all statuses. When the last run ends, `run` becomes null
and `last_run` still identifies it. Run Control rebuilds its default History list
from retained journals after a restart. A recorded run counts even if it ended
before its first operation. Validation alone and Start requests refused before a
run record exists add no row. An empty list, an unavailable or invalid reading,
or a reading older than 60 seconds gives `last_run: null`.

The monitor reports `not_running` if the connection
or discovery file is unavailable, the client cannot open or read the machine-token
file, or the health response fails to match the instance ID in the discovery file.
Timeouts, rejected credentials and other invalid responses produce `unknown`.
`deck_clear` is PyHSL's mark: `clear` is true, false (a person must check the deck
after run `run_id`) or null when it cannot be read. Unreachable or
older-than-60-second readings never report running and always give `clear: null`.
The Overview shows "Deck not clear" only while `clear` is false and no run is active,
scheduled runs included (`deckNotClear` in `frontend/src/hooks/usePyHslStatus.ts`).

`pyhsl_run_failed` covers failed, unknown-outcome and reconciliation-required
terminal statuses. `pyhsl_deck_not_clear` asks a person to check the deck and
confirm it is clear in Run Control. Both use recovery recipients and the shared alert
email format. Log rows written before the rename keep the old key `pyhsl_review_required`.
Only non-machine runs created within the last 24 hours qualify. Machine runs are
owned by the scheduler runner, which sends execution alerts to schedule contacts.
Where scheduled execution history and email show PyHSL's error, they use
`error_summary` when supplied and fall back to `error`. Deck alerts
and unknown outcomes keep their own notes. When the summary is shown, the
execution receipt keeps any distinct full error in `pyhsl.error`.
Independent run alerts use the same fallback in the Error row and include a
different full error under “Full error” for troubleshooting.
For independently monitored runs, NotificationLog stores the
PyHSL run ID as `execution_id`; any existing record for that run and trigger,
including pending or unsuccessful delivery, suppresses automatic resending.
This avoids duplicate mail after an uncertain send. Inspect the notification log
for delivery failures. With no recipients configured, no record is created.

Local admin and user sessions can validate a protocol's parameters and selected mode
through `POST /api/pyhsl/validate`. On refusal RobotControl returns HTTP 400 with
the service's reason. If the service is unavailable, RobotControl reports that.
The schedule picker uses `GET /api/pyhsl/protocols` with the same access. It lists
unattended protocols from the catalogue and omits entries with a reported problem.

Hamilton's run table names a PyHSL run's method
`<data>\sessions\<session_id>\host\ManagedHost.hsl`. `experiment_runner()` in
`pyhsl_monitor.py` turns that into `runner: 'pyhsl'` plus the protocol ID from the
monitor's last run list with that bridge session ID, or no protocol when none
matches; any other method is `runner: 'venus'`. The path layout is not a PyHSL
contract; if it changes, Overview falls back to showing the method file name.

Remote admin and user sessions can read `/api/pyhsl/deck`,
`/api/pyhsl/monitor.js`, `/api/pyhsl/runs/{run_id}/monitor` and
`/api/pyhsl/runs/{run_id}/report`. Run IDs must
be 32 lowercase hex characters. Unavailable, refused and timed-out reads return 503, 404
and 504; other upstream errors return 502.

Deck and run responses relay the complete upstream JSON bodies unchanged, subject
to the client's machine-token redaction, for PyHSL's Monitoring API view on the Run
page. The run monitor accepts an integer `after` of zero or greater (default zero,
HTTP 422 for invalid values). When discovery health reports `monitor_reading: 1`,
the relay reads `/api/v1/runs/{run_id}/monitor?after=n` with that cursor.
Otherwise it reads `/api/v1/runs/{run_id}` for the whole run. Only the monitor
reading has `operation_count`. Each poll relays one fresh response without merging,
caching, filtering or requesting the review list.
RobotControl passes `current.requested_at`, `wait.remaining_seconds` and `server_time`
through to PyHSL's monitor bundle without using them itself.

RobotControl never opens PyHSL's `/api/v1/runs/{id}/events`. Opening it registers
a watcher. With a watcher, a Simulation run holds each completed step until a page
reports that it has drawn the step or the pacing time expires. RobotControl never
sends that acknowledgement.

RobotControl fetches the monitor script from the PyHSL service
after the same discovery and instance verification, without sending the machine
token. It is limited to 5 MiB during the upstream read (502 if exceeded) and served
as `text/plain; charset=utf-8` with `X-Content-Type-Options: nosniff`. The page
inlines it into a sandboxed frame; it cannot be loaded as a script in RobotControl's
origin. The default two-second read timeout also applies to deck and script reads.

HTML reports are limited to 5 MiB during the upstream read (502 if exceeded) and
served with `Content-Security-Policy: sandbox` to disable scripts and isolate origin.

See [PyHSL schedules](scheduling-maintenance-guide.md#pyhsl-schedules) for validation
on save and at dispatch, execution receipts, recovery holds and restart behavior.
The [PyHSL glossary](https://github.com/MxBlackSheep/pyhsl/blob/main/docs/GLOSSARY.md)
defines runs, bridge sessions and Run Control.

Failure cases are listed in the headers of `backend/e2e/pyhsl_client_check.py` and
`backend/e2e/pyhsl_runner_check.py`.

## Bringing a booking forward

A PyHSL protocol can return an `earlier_start` request from `run`. PyHSL exposes
the return value as `protocol_result`. If the protocol defines `finalize`, return
the request from `finalize` because its return value replaces `run`'s result.

```python
return {
    "earlier_start": {
        "protocol_id": "reading",
        "parameters": {"batch": 42},
        "start_time": "2026-12-02T14:00:00+00:00",
        "note": "Next reading due",
    },
}
```

Supply a protocol ID and at least one booking parameter. Every listed value must
match its saved JSON type and value. The optional note is one line of up to 200
characters. Supply an ISO 8601 start with a UTC offset, or `None` to record the
note without proposing a time.

Exactly one active, unarchived PyHSL booking must match in the source run's mode.
The new start must still be in the future and earlier than the saved start.
Scheduler holds, concurrent edits, validation failures, either occurrence of a
repeated local hour, and due, queued or running bookings prevent the move.
RobotControl checks the booked protocol revision while applying the request and
again when the booking starts.

The runner reads the terminal result, including when it resumes after a restart.
The monitor reads completed hand runs created in the past 24 hours and may read
them again after a restart. Each source run can produce one record and move a
booking at most once. RobotControl saves the record and the move together. A
missing field produces no record. A malformed request is recorded as
`unreadable`. The record includes the source run, matched booking, target
protocol, mode, requested time, note, outcome, reason, old and new start, and
recording time.
Every record, including an unreadable request, stores `source_protocol_name` from
the run detail's non-empty `configuration.protocol.name`, falling back to the run's
`protocol` ID or `null` when neither is available.
The booking shows the latest request matched to it. The schedule list exposes
that record as `earlier_start`, or `null` when there is no associated record.
