# Frontend browser checks

Choose checks for the behavior being changed; a full suite is not required for
every edit.

Each spec file and backend check starts with a comment listing the failure cases
for its area. Check the tests themselves before assuming a case is covered. For
work in progress, list new failure cases in [scenarios.md](scenarios.md), then move
them into the matching header once the checks exist.

## When to add a check

Keep a permanent check only for an essential behavior: a failure could cause unsafe
or unintended operations, lost/corrupt/incomplete data, a broken critical workflow,
or a regression at a demonstrated timing or layout boundary. Identify the concrete
failure and why another retained check cannot catch it. Do not keep checks solely for
wording, routine presentation, implementation details or recoverable read-only browsing.
Verify those changes in the running app and state the result in the PR.

Consolidate overlapping cases and redundant sizes. Keep a known breakpoint/short-height
boundary when it changes whether critical controls are usable. Do not set a quota per
screen: two cases can miss a destructive-action race, while several may prove the same
thing. A bug need not occur twice before an essential regression is worth keeping.

Specs sign in with `signIn(page)` from `sign-in.ts`: the HttpOnly `rc_access` cookie the app
uses, naming a fixture user that `backend/e2e/viewer_server.py` answers as.

`page.route` fixtures cover browser behavior, including request ordering, selection
and timeouts. They do not validate real SQL or hardware; use `backend/e2e` for that.
Keep fixtures aligned with the actual API envelope. Existing focused tests may remain
for uncovered data-integrity or method-confirmation behavior until a workflow check
replaces them; prefer E2E for new coverage. Runtime and pass counts alone do not prove
that the suite protects these essential behaviors.

## Routine work (PowerShell, repository root)

Install dependencies once using the root README. Rebuild when frontend inputs
changed; the fixture server serves `frontend/dist`, not the development source.

```powershell
npm --prefix frontend run build
Set-Location frontend
npx playwright test labware-layout-stability.spec.ts --grep "joined workbench"
Set-Location ..
```

This example checks Labware sizing. To pick the checks for a change, run this
from the repository root. It prints the commands and runs nothing; pass file
paths to preview a particular change:

```powershell
uv run --locked python build_scripts/part_test.py
```

The map of areas to specs, pytest files and backend checks is the table in
`build_scripts/part_test.py`; update it with the feature. A code path it does not
know selects the full source check.

Some passes only repeat a layout at another size or theme, so the night run is
enough for them unless the change is about styling or layout: the two all-route
theme sweeps in `appearance.spec.ts`, the other widths of "joined workbench fits"
in `labware-layout-stability.spec.ts`, the 3840px pass of "blocked armed
preparation" in `scheduling-lab.spec.ts` and the screenshot loop of "assigning
package connections" in `database-workspace.spec.ts`.

Use `--grep` for a specific case; use `npx playwright test --list --reporter=list`
to list cases without running them.

## Evidence and isolation

Playwright uses installed Microsoft Edge and starts its own fixture server on
port 8016. Do not run another harness on that port concurrently; when another
worktree is using it, set `E2E_PORT` (for example `$env:E2E_PORT='8026'`) and both
configs, the teardown and the fixture server use that port instead. The packaged
checks below have their own setting, `PACKAGED_E2E_PORT` (default 8017; 8018 for the
database smoke), used by each launcher and its browser script. They refuse a port that
is already in use, naming the program holding it, and send no request until the
listening socket belongs to the process they started; they stop only that process
(`backend/e2e/packaged_app.py`). The fixture uses
real log routes and disposable files; most other APIs, including Labware writes,
are synthetic. It starts no robot services and cleans its temporary files at exit.

`test-output/viewer-verification/report/index.html` is the latest run, which may be
focused rather than full. `results.json` identifies the cases actually run.
Successful screenshots requested by the config/specs remain available. Traces are
retained on failure by default; use `--trace on` for a release or investigation
that needs successful traces. Explicit screenshot matrices still run when selected.

Record the command, code/build identity and result beside the report. The fixture
manifest records log checksums; spec files define other fixtures. Preserve a report
referenced by a delivered candidate before overwriting it. Do not archive a full
copy after every passing local run. Evidence stays Git-ignored. Traces can contain
fixture credentials; these belong only to the disposable process.

## Broader verification and Windows delivery

Use the full suite when shared behavior is affected, uncertainty remains, or the
release acceptance requires it. After relevant checks pass, package only when a
Windows candidate is needed. Commands below use a **new** candidate directory;
replace `review-candidate` with the chosen name.

```powershell
# From frontend; for a justified full run with complete traces:
npx playwright test --trace on
# From the repository root; built frontend must be current:
uv run --locked python build_scripts/embed_resources.py
uv run --locked --group build python build_scripts/pyinstaller_build.py --output-dir dist/review-candidate
uv run --locked python backend/e2e/packaged_viewer_smoke.py dist/review-candidate/RobotControl
```

The packaged check runs a relocated copy on port 8017 (or `PACKAGED_E2E_PORT`) with automatic recording and
scheduler autostart disabled, disposable authentication and a nonproduction SQL
address. It checks embedded viewers, the relocated log root, complete archive
reading and reader cleanup. It removes its process/copy; the original candidate
is preserved. Results and trace are `packaged-smoke.json` and `packaged-trace.zip`.
Its real 1 MiB log-section assertions allow 20 seconds; investigate failures rather
than repeatedly raising that limit. Copy the whole candidate, including `_internal`.

To confirm every page still works against the real packaged backend (for example
after removing code or endpoints), run the walkthrough with the same isolation:

```powershell
uv run --locked python backend/e2e/packaged_walkthrough.py dist/review-candidate/RobotControl
```

It opens all 28 page/section URLs as a local admin and fails on any API 401/403/404/405,
missing asset, page error, lazy-load failure or blank page. Evidence (summary, per-page
requests and screenshots) is in `test-output/packaged-walkthrough/<candidate>/`. SQL
Server is deliberately unreachable, so it proves the app runs, not SQL behavior.

## Native zoom and practical limits

When zoom behavior is affected, run `node frontend/e2e/labware-native-zoom.cjs`
from the repository root with port 8016 free; set the dedicated Edge window to
200% within three minutes. `native-zoom.cjs` is the equivalent reader check.
These save screenshots/JSON/traces and stop their own processes. Reduced viewport
size or a device scale factor does not by itself prove native browser zoom works.

Synthetic browser checks do not certify real SQL writes, robot operations, camera
hardware, remote networking or an actual phone keyboard. Verify the affected real
boundary when required; do not claim it from screenshots or test totals.

Historical results and candidate paths belong in
[implementation notes](../../docs/implementation-notes.md) and the corresponding
release evidence, not in this current run guide. Existing reports are preserved.

## Database tools, packages and notifications

Browser checks for package authoring and tool authoring were
removed on 29 September 2026 because they no longer matched the screens; add cases to
the existing spec files when those screens next change. The HTTP and packaged checks
below remain. Run them from the repository root; each check's header lists its failure cases.

| Check | Data it uses | What it covers |
| --- | --- | --- |
| `backend.e2e.database_tools_check` | Disposable SQLite-backed SQL rows | Authoring from an existing script, rejecting an unfinished adapter, ZIP build, update review/activation, workbook parity with the original script |
| `backend.e2e.tool_authoring_check` | Disposable SQL Server databases and logins (`sql_server_fixture.py`) | Python-defined tool addition and editing; real SQL permission denial; lookup order |
| `backend.e2e.draft_replace_check` | A temporary data folder; no SQL Server | Draft saves while another program has the draft open (Windows); `--stress N` repeats saves |
| `backend.e2e.database_workspace_check` | The SQL Server fixture plus a reader created through the API | Provisioning rollback, existing-login rejection, write denial, schema-qualified browsing, operation target revision, rollback/deduplication, installed report edit, the zero-database example, report crash and timeout |
| `backend.e2e.notification_delivery_check` | Local mail sink, disposable storage | Notification email delivery and alert email layout |
| `database-tools.spec.ts`, `database-workspace.spec.ts` | Disposable package APIs, synthetic viewer data | Browser flows (the account flow stops at review) |
| `backend.e2e.packaged_database_smoke` | A relocated copy of the candidate, Python/UV removed from PATH; the SQL Server fixture holding the `DatabaseFixture` rows | Package upload, connection assignment and Excel output from the executable; `--authoring` adds DPAPI storage, a reader, browsing of the real SQL fixture and prepared Python tools |

```powershell
.venv/Scripts/python.exe -X utf8 -W ignore::UserWarning -m backend.e2e.database_tools_check --evidence test-output/database-verification
.venv/Scripts/python.exe -m backend.e2e.tool_authoring_check
.venv/Scripts/python.exe -m backend.e2e.draft_replace_check --stress 5000
.venv/Scripts/python.exe -m backend.e2e.database_workspace_check
.venv/Scripts/python.exe -W ignore::UserWarning -m backend.e2e.notification_delivery_check
Set-Location frontend
npx playwright test database-tools.spec.ts --trace on
$env:ROBOTCONTROL_E2E_EVIDENCE='../test-output/database-workspace-verification'
npx playwright test database-workspace.spec.ts --trace retain-on-failure
Set-Location ..
.venv/Scripts/python.exe -m backend.e2e.packaged_database_smoke dist/<candidate>/RobotControl --authoring --evidence test-output/database-verification
```

Run only the rows that match the change. The workbook comparison runs
`backend/e2e/culture_history_upstream.py`, the unmodified revision named in
`build/shoulab-rc-packages/culture-history/UPSTREAM.txt`. The ShouLab-RC-Packages sources and package-owned
checks live in `ShouLab-RC-Packages`. RobotControl stages the pinned copy with
`build_scripts/shoulab_rc_packages.py`. The workbook comparison checks selection and output against
that script with legacy pandas string inference, including culture 98500000 on plate
985. `--evidence` keeps an earlier release's results; `packaged_database_smoke
--report-package ZIP` checks a package-only correction against an existing executable
without recompiling.

The SQL Server checks use local `.\HAMILTON` with Windows administrator authentication
only to create and drop UUID-named databases and logins. No check reads laboratory rows,
changes production grants or adds a production test endpoint, and each removes the
processes, databases and logins it created (`sql_fixture` drops every login named
after its own, so a check's extra `_reader`/`_writer` login goes even when the check
fails). Real SQL Server procedures, the ODBC driver and
hardware remain a check on the VM; do not describe these fixtures as SQL Server validation.

## System Status stall check

A manual browser/HTTP check for the polling request deadline. It bundles the real
System Status page (`MonitoringPage`) against a simulated loopback API; no robot, SQL or
credentials are used.

```powershell
uv run --locked python frontend/e2e/status-stall-probe.py
```

Open the printed URL, then: Hold next health response → Refresh → Allow new
requests. Within about 20 seconds the page must show "Request timed out" with
Refresh enabled and the status chip showing "Stale data"; Refresh then reconnects. Release stalled response last.
It writes `test-output/status-stall-evidence.json`. For remote-path timing, run
`backend/scripts/network_probe.py` on both computers (see its header).

## Experiment registration fixtures

`experiments.spec.ts` reads the shipped Champions manifest (eight fields) and mocks
`/api/database/tools/experiments/types`. Registration uses `user_defined_id`, `type_id`,
version/hash and a returned numeric ExperimentID; auth fixtures still use `user_id`.
It also covers active lookup states and a draft-only Scheduling handoff with setup
failure recovery. The backend registration check owns binding/SQL validation.
`packaged_database_smoke.py` expects five packages from ShouLab-RC-Packages and checks the types route;
packaged/browser checks must run only after coordination with the PM.
