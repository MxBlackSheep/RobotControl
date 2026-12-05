import { test, expect } from '@playwright/test';
import { signIn } from './sign-in';

// System status (instrument strip, CPU/Memory/Disk/Live view tiles, then one row per database):
// - Process CPU or cached JPEG throughput is presented as live-view utilization/health.
// - A missing or non-integer session count prints a number, or a readable count still gets a chip.
// - RobotControl's own CPU share reads 0 % or disappears while it is unknown (first sample).
// - Incomplete database/size fields imply disconnection or print undefined capacity; an
//   incomplete connection reply looks like an empty, healthy list.
// - The Databases card shows only the built-in connection (once "EvoYeast, mode primary"), or a
//   failing or unknown connection reads as connected; a failure message cannot be opened from
//   its own connection's Details.
// - Showing details creates another polling owner or loses the retained stale reading.
// - Connection identifiers or session counts overflow a 320px screen or trap keyboard focus.
// - On a 390x844 phone the Databases state ("1 cannot connect") is below the first screen.
// - An expired access token makes System Status reads fail with 401 forever instead of
//   renewing the sign-in once.
// Admin users:
// - A user under review (review_reason) hides its chip or reason; a refused Reset & Resolve
//   clears the chip; a successful one leaves it.
// - The role select does not save the chosen role, or the list keeps the old role after a save;
//   the signed-in admin's own row can be changed; a refused change (403 "You are no longer an
//   admin. Reload the page") is not shown on its row or leaves the select on the refused role.
// About:
// - The versions panel reads /api/system/about; a failed read shows Retry instead of blank or
//   invented values, and Retry fills the panel once the read succeeds.
// Keyboard shortcuts:
// - Alt+number stops navigating, or navigates while a dialog is open.
// - ? no longer opens the help list, or the list disagrees with the shortcuts that work.
// Robot attention banner (every page; hidden while all is well and status is current):
// - An active recovery is missing from pages other than Scheduling (banner link and rail badge).
// - A failed read hides the last known recovery; the banner must say how old its data is.
// - A failed or malformed first read looks like "all clear" instead of "Robot status unavailable";
//   a reply without the scheduler's is_running is malformed. One reply (/status/queue) is read.
// - An acknowledged recovery whose queued jobs still wait for Resume shows as all clear.
// - On desktop the band carries the whole hold: the held run's name and the one action (Review
//   recovery on the workstation, What happened remotely); no Overview card repeats it.
// Overview:
// - A failed PyHSL status read keeps showing PyHSL as running or idle instead of Unknown.
// - A PyHSL run that needs a review is not shown as needing one.
// - A run past the user's estimate shows a bar stuck at 100 % or reads the estimate as a
//   promised end; the bar must stop claiming progress and say how far past the estimate it is.
// - A running job without a known start or estimate shows NaN, "0 min" or a false bar.
// - One panel's failed read (e.g. Runs on the robot) blanks the page instead of offering Retry.
// - Runs on the robot asks for a fixed number of runs instead of as many as fit the panel (the
//   request's limit must match the rows shown and grow with the window), shows a held run
//   (recovery_required) as anything but Held, or a run without a starter or start as a value.
// - Runs on the robot shows a PyHSL run as Running while PyHSL does not report that same run as
//   running (status read failed, idle): HxRun keeps a crashed ManagedHost run at Running.
// - The title row hides HxRun or PyHSL, or shows Scheduler, Storage or Camera while they are
//   fine; a camera not giving a picture must show there and link to System status.
// - A failed robot status read shows "Nothing running" as if the robot were idle.
// - A camera not giving a picture shows as Recording or Connected, or a good one says it is not.
// - The phone tabs (Pages) disappear with the status bar.
// - The strip shows SQL Server again, or Overview polls system-health for nothing.
// - On a 390x844 phone (Now) the first screen does not show, whole, the hold's Review recovery
//   together with the running job's name when runs are held, or the running job's name and bar
//   when nothing is held; or it repeats the hold in the strip above it. A phone shows when the
//   run finishes while within the estimate, and no finish time past it.
// Unrelated 503s (the backend has no "database restarting" 503; restore success is checked
// in database-restore.spec.ts):
// - A camera or scheduler 503 opens "Database Maintenance In Progress", blocks later
//   requests or Alt+number, or hides the caller's own message.

test.beforeEach(async ({ page }) => { await signIn(page); });

test('monitoring has one refresh owner and shows stale and unknown services accurately', async ({ page }, info) => {
  let healthRequests = 0, failed = false;
  await page.route('**/api/camera/streaming/status', route => route.fulfill({ status: 503, json: {} }));
  await page.route('**/api/monitoring/system-health', route => {
    healthRequests++;
    return route.fulfill(failed ? { status: 503, json: {} } : { json: { data: {
      sampled_at: new Date().toISOString(), system: { cpu_percent: 4, memory_percent: 12, disk_percent: 25 },
    } } });
  });
  // One connection fails and one reports a state this screen does not know: neither is healthy.
  await page.route('**/api/monitoring/databases', route => route.fulfill({ json: { data: {
    built_in: { id: 'built-in', name: 'Built-in Hamilton connection', access: 'built-in', server: 'Fixture server', database: 'Fixture DB', uses: ['Hamilton run records'], state: 'failed', message: 'Login timeout expired.' },
    connections: [{ id: 'reader', name: 'Lab reader', access: 'read', server: 'Fixture server', database: 'Fixture DB', uses: [], state: 'checking' }],
    checked_at: new Date().toISOString() } } }));
  await page.goto('/system-status');
  const databases = page.getByRole('region', { name: 'Databases', exact: true });
  await expect(databases.getByTitle('1 cannot connect', { exact: true })).toBeVisible();
  await expect(databases.getByTitle('Cannot connect', { exact: true })).toBeVisible();
  await expect(databases.getByTitle('Unknown', { exact: true })).toBeVisible();
  await expect(databases.getByText('Login timeout expired.', { exact: true })).toHaveCount(0);
  await databases.getByRole('button', { name: 'Details', exact: true }).click();
  await expect(databases.getByText('Login timeout expired.', { exact: true })).toBeVisible();
  await expect(databases.getByTitle('Connected', { exact: true })).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'Live view', exact: true }).getByTitle('Unavailable', { exact: true })).toBeVisible();
  expect(healthRequests).toBe(1);
  // On a phone the connection state is on the first screen, above the fold.
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(databases.getByTitle('1 cannot connect', { exact: true })).toBeInViewport({ ratio: 1 });
  failed = true;
  await page.getByRole('button', { name: 'Refresh', exact: true }).click();
  await expect(page.getByText('Stale data', { exact: true })).toBeVisible();
  expect(healthRequests).toBe(2);
  await page.setViewportSize({ width: 320, height: 740 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.screenshot({ path: info.outputPath('monitoring-phone.png') });
});

test('robot status keeps a recovery visible on every page and never reads a failed status as all clear', async ({ page }, info) => {
  await page.clock.install();
  let reply: 'recovery' | 'fail' | 'malformed' = 'recovery';
  // Same envelope as GET /api/scheduling/status/queue.
  await page.route('**/api/scheduling/status/queue', route => reply === 'recovery'
    ? route.fulfill({ json: { success: true, data: { is_running: true,
        queue: { queued_jobs: 0, running_job_details: [{ schedule_id: 'wash', experiment_name: 'Daily tip wash' }] },
        manual_recovery: { active: true, storage_healthy: true, safety_revision: 4, pending_recoveries: [{ schedule_id: 'feed-2', experiment_name: 'Cell feeding stack 2' }] } } } })
    : reply === 'fail'
      ? route.fulfill({ status: 503, json: { detail: 'Scheduler safety state unavailable' } })
      : route.fulfill({ json: { success: true, data: { queue: { queued_jobs: 0 } } } }));
  const banner = page.getByRole('region', { name: 'Robot status' });

  await page.goto('/database');
  const recovery = banner.getByRole('link', { name: 'What happened', exact: true });
  // The fixture session is remote (the tunnel), where recovery is refused: the hold leads to What happened.
  await expect(recovery).toHaveAttribute('href', '/held');
  await expect(banner).toContainText('Cell feeding stack 2 held');
  await expect(page.getByRole('link', { name: 'Scheduling, recovery requires attention' })).toBeVisible();
  await page.screenshot({ path: info.outputPath('status-recovery.png'), animations: 'disabled' });

  reply = 'fail';
  await page.clock.fastForward(40000);
  await expect(banner).toContainText(/Robot status updated \d+ s ago/);
  await expect(recovery).toBeVisible();
  await page.screenshot({ path: info.outputPath('status-stale.png'), animations: 'disabled' });

  for (const failure of ['fail', 'malformed'] as const) {
    reply = failure;
    await page.goto('/labware');
    await expect(banner).toContainText('Robot status unavailable');
    await expect(page.getByRole('link', { name: 'Scheduling', exact: true })).toBeVisible();
  }
  await page.screenshot({ path: info.outputPath('status-unavailable.png'), animations: 'disabled' });

  // Overview never reads a failed status as an idle robot.
  await page.goto('/');
  await expect(page.getByRole('region', { name: 'Now running' })).toContainText('Robot status unavailable.');
  await expect(page.getByText('Nothing running')).toHaveCount(0);
});

test('robot status keeps a Resume hold visible and clears only when the reply does', async ({ page }) => {
  await page.clock.install();
  const clear = (revision: number) => ({ active: false, storage_healthy: true, safety_revision: revision, resume_required: false, pending_recoveries: [] });
  let recovery: object = { active: true, storage_healthy: true, safety_revision: 9, pending_recoveries: [{ schedule_id: 'feed-2', experiment_name: 'Cell feeding stack 2' }] };
  const reads: string[] = [];
  page.on('request', request => { if (request.url().includes('/api/scheduling/status/')) reads.push(new URL(request.url()).pathname); });
  await page.route('**/api/scheduling/status/queue', route => route.fulfill({ json: { success: true,
    data: { is_running: true, queue: { queued_jobs: 1, running_job_details: [] }, manual_recovery: recovery } } }));
  const banner = page.getByRole('region', { name: 'Robot status' });
  const rail = page.getByRole('link', { name: 'Scheduling, recovery requires attention' });

  await page.goto('/database');
  const action = banner.getByRole('link', { name: 'What happened', exact: true });
  await expect(banner).toContainText('Cell feeding stack 2 held');
  await expect(action).toBeVisible();
  await expect(rail).toBeVisible();

  // Acknowledged: no pending run, but queued jobs wait for Resume.
  recovery = { ...clear(10), resume_required: true };
  await page.clock.fastForward(16000);
  await expect(banner).toContainText('Queued jobs paused until Resume');
  await expect(action).toBeVisible();
  await expect(rail).toBeVisible();
  await page.screenshot({ path: test.info().outputPath('status-resume-hold.png'), animations: 'disabled' });

  recovery = clear(11);
  await page.clock.fastForward(16000);
  await expect(rail).toHaveCount(0);
  await expect(banner).toHaveCount(0);
  await expect(page.getByRole('link', { name: 'Scheduling', exact: true })).toBeVisible();
  expect(new Set(reads)).toEqual(new Set(['/api/scheduling/status/queue']));
});

test('Overview shows elapsed time against the estimate and keeps other panels when one read fails', async ({ page }, info) => {
  const now = new Date('2026-09-30T14:30:00');
  // Schedule dates are local; the monitor's launched_at includes a UTC offset.
  const local = (date: Date) => new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
  await page.clock.install({ time: now });
  await page.route('**/api/scheduling/status/queue', route => route.fulfill({ json: { success: true, data: { is_running: true,
    queue: { queued_jobs: 1, running_job_details: [{ schedule_id: 'wash', experiment_name: 'Daily tip wash', experiment_path: 'Methods\\Wash\\DailyTipWash.hsl',
      estimated_duration: 60, monitoring: { state: 'monitoring', launched_at: new Date(now.getTime() - 42 * 60000).toISOString(), inactivity_seconds: 18, threshold_minutes: 3 } }] },
    hamilton: { is_running: true }, manual_recovery: { active: false, storage_healthy: true, safety_revision: 3, pending_recoveries: [] } } } }));
  await page.route('**/api/scheduling/list?*', route => route.fulfill({ json: { success: true, data: [
    { schedule_id: 'qc', experiment_name: 'Plate reader QC', experiment_path: 'qc.hsl', schedule_type: 'once', estimated_duration: 20, is_active: true, archived: false, next_run: local(new Date(now.getTime() + 90 * 60000)) },
    { schedule_id: 'deck', experiment_name: 'Weekly deck cleanup', experiment_path: 'deck.hsl', schedule_type: 'weekly', estimated_duration: 30, is_active: true, archived: false, next_run: local(new Date(now.getTime() + 30 * 60000)) },
  ] } }));
  const healthReads: string[] = [];
  page.on('request', request => { if (request.url().includes('/api/monitoring/system-health')) healthReads.push(request.url()); });
  let runsFail = true;
  await page.route('**/api/experiments/recent?*', route => runsFail
    ? route.fulfill({ status: 503, json: { success: false, message: 'HxRun database unavailable', data: null } })
    : route.fulfill({ json: { success: true, data: [{ run_guid: 'g1', name: 'Daily tip wash', runner: 'venus', started_by: 'schedule',
      start_time: '2026-09-29T13:45:00', duration_minutes: 58, status: 'completed', pyhsl_run_id: null }] } }));

  await page.goto('/');
  const running = page.getByRole('region', { name: 'Now running' });
  await expect(running).toContainText('Started 13:48 · 42 min of about 60 min');
  await expect(running).toContainText('Log active 18 s ago · alert after 3 min silent');
  await expect(running.getByRole('progressbar', { name: 'Elapsed time against the estimate' })).toHaveAttribute('aria-valuenow', '70');
  // Soonest first, whatever order the list arrives in.
  await expect(page.getByRole('region', { name: 'Up next' })).toContainText(/Today 15:00Weekly deck cleanupWeekly30 min.*Today 16:00Plate reader QCOnce20 min/);
  const health = page.getByRole('region', { name: 'Instrument health' });
  // SQL Server left the strip (the owner did not need it there; System status lists every connection).
  await expect(health).not.toContainText('SQL Server');
  expect(healthReads).toEqual([]);
  await expect(health).toContainText('HxRunRunning');
  // A recording camera is fine, so only System status lists it.
  await expect(health).not.toContainText('Camera');
  const recent = page.getByRole('region', { name: 'Runs on the robot' });
  await expect(recent).toContainText('Could not load runs.');
  await expect(page.getByRole('region', { name: 'Needs attention' })).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'Robot status' })).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('overview-within-estimate.png'), fullPage: true, animations: 'disabled' });

  runsFail = false;
  await recent.getByRole('button', { name: 'Retry' }).click();
  await expect(recent).toContainText('Completed');
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(running).toContainText('Finishes about 14:48 · 18 min left');
  await page.setViewportSize({ width: 1280, height: 720 });

  // Past the user's estimate: no percentage, and the text says by how much.
  await page.clock.fastForward(30 * 60000);
  await expect(running).toContainText('72 min · 12 min past the 60 min estimate');
  await expect(running.getByRole('progressbar', { name: 'Running past the estimate' })).toBeVisible();
  await expect(running.getByRole('progressbar', { name: 'Elapsed time against the estimate' })).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('overview-past-estimate.png'), fullPage: true, animations: 'disabled' });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1)).toBeTruthy();
  // A phone's first screen (Now) answers "is something running, does anything need attention".
  await page.locator('main').evaluate(main => main.scrollTo(0, 0));
  await expect(running.getByText('Daily tip wash', { exact: true })).toBeInViewport({ ratio: 1 });
  await expect(running.getByRole('progressbar', { name: 'Running past the estimate' })).toBeInViewport({ ratio: 1 });
  await expect(running).not.toContainText('Finishes about');
  // The strip and the recent runs are desktop panels; Runs holds the history.
  await expect(health).toHaveCount(0);
  await expect(recent).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('overview-phone.png'), animations: 'disabled' });

  // With runs held the hold comes first, with the run still on the first screen.
  await page.route('**/api/scheduling/status/queue', route => route.fulfill({ json: { success: true, data: { is_running: true,
    queue: { queued_jobs: 1, running_job_details: [{ schedule_id: 'wash', experiment_name: 'Daily tip wash', estimated_duration: 60,
      monitoring: { state: 'monitoring', launched_at: new Date(now.getTime() - 42 * 60000).toISOString(), inactivity_seconds: 18, threshold_minutes: 3 } }] },
    hamilton: { is_running: true }, manual_recovery: { active: true, storage_healthy: true, safety_revision: 4,
      pending_recoveries: [{ schedule_id: 'feed2', experiment_name: 'Cell feeding · stack 2', note: 'No log activity for 3 min.' }] } } } }));
  await page.clock.fastForward(16000);
  const hold = page.getByRole('region', { name: 'Needs attention' });
  await expect(hold.getByRole('link', { name: 'What happened' })).toBeInViewport({ ratio: 1 });
  await expect(running.getByText('Daily tip wash', { exact: true })).toBeInViewport({ ratio: 1 });
  // Now already leads with the hold; other pages keep it in the strip.
  await expect(page.getByRole('region', { name: 'Robot status' })).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('overview-phone-hold.png'), animations: 'disabled' });
  await page.getByRole('navigation', { name: 'Pages' }).getByRole('link', { name: 'Camera', exact: true }).click();
  // A phone strip names the held run (this reply has no hold time, so no "since").
  await expect(page.getByRole('region', { name: 'Robot status' }).getByRole('link', { name: 'Cell feeding · stack 2 held', exact: true })).toBeVisible();
});

test('Overview says when the camera is not giving a picture, and not when it is', async ({ page }, info) => {
  let capture = 'no_picture';
  await page.route('**/api/camera/control-status', route => route.fulfill({ json: { data: { cameras: [], health: {
    capture_state: capture, no_picture_reason: capture === 'no_picture' ? 'slow' : null,
    recording_state: capture === 'no_picture' ? 'error' : 'recording', error: null } } } }));
  await page.goto('/');
  const health = page.getByRole('region', { name: 'Instrument health' });
  await expect(health).toContainText('CameraNot giving a picture');
  await expect(health.getByRole('link')).toHaveAttribute('href', '/system-status');
  await health.screenshot({ path: info.outputPath('overview-no-picture.png'), animations: 'disabled' });
  capture = 'connected';
  // A camera giving a picture is fine, so it leaves the title row (System status lists it).
  await Promise.all([page.waitForResponse('**/api/camera/control-status'), page.reload()]);
  await expect(health).toContainText('HxRun');
  await expect(health).not.toContainText('Camera');
  await expect(health).not.toContainText('Not giving a picture');
});

test('Overview reports a PyHSL run and a deck that is not clear, and never reads a failed status as healthy', async ({ page }) => {
  const reading = { state: 'running', reason: '', checked_at: '2026-11-09T15:37:00+00:00',
    run: { run_id: 'r1', protocol: 'pyhsl_test_automation', status: 'running', mode: 'simulation', completed_count: 4, error: null, origin: 'person', created_at: '2026-11-09T15:36:00+00:00' },
    deck_clear: { clear: null as boolean | null, run_id: null as string | null } };
  let reply: Record<string, unknown> = reading;
  await page.route('**/api/pyhsl/status', route => reply.fails
    ? route.fulfill({ status: 503, json: { detail: 'Unavailable' } })
    : route.fulfill({ json: reply }));
  await page.goto('/');
  const health = page.getByRole('region', { name: 'Instrument health' });
  const panel = page.getByRole('region', { name: 'PyHSL' });
  await expect(health).toContainText('PyHSLRunning');
  await expect(panel).toContainText('pyhsl_test_automation');
  await expect(panel).toContainText('Simulation');
  // A scheduled run is shown in Now running, not twice.
  reply = { ...reading, run: { ...reading.run, origin: 'machine' } };
  await page.reload();
  await expect(health).toContainText('PyHSLRunning');
  await expect(panel).toHaveCount(0);
  // An active run a person started shows; the deck is checked after it ends.
  reply = { ...reading, deck_clear: { clear: false, run_id: 'r0' } };
  await page.reload();
  await expect(health).toContainText('PyHSLRunning');
  await expect(panel).toContainText('pyhsl_test_automation');
  await expect(panel).not.toContainText('Deck not clear');
  reply = { ...reading, run: null, deck_clear: { clear: false, run_id: 'r1' } };
  await page.reload();
  await expect(health).toContainText('PyHSLDeck not clear');
  await expect(panel).toContainText('Check the deck, then confirm it is clear in Run Control');
  reply = { fails: true };
  await page.reload();
  await expect(health).toContainText('PyHSLUnknown');
  await expect(panel).toHaveCount(0);
});

test('Runs on the robot asks for as many runs as fit and shows each run\'s record', async ({ page }) => {
  const limits: number[] = [];
  const run = (index: number) => ({ run_guid: `g${index}`, name: `Run ${index}`, runner: 'venus', started_by: 'venus',
    start_time: '2026-11-09T15:36:00+00:00', duration_minutes: 12, status: 'completed', pyhsl_run_id: null });
  await page.route('**/api/experiments/recent?*', route => {
    const limit = Number(new URL(route.request().url()).searchParams.get('limit'));
    limits.push(limit);
    return route.fulfill({ json: { success: true, data: [
      { run_guid: 'held', name: 'Cell feeding · stack 2', runner: 'venus', started_by: 'schedule', start_time: '2026-11-09T14:10:00+00:00',
        duration_minutes: 47, status: 'recovery_required', pyhsl_run_id: null },
      { run_guid: 'py', name: 'pyhsl_test_automation', runner: 'pyhsl', started_by: null, start_time: null, duration_minutes: null,
        status: 'completed', pyhsl_run_id: 'r1' },
      ...Array.from({ length: 48 }, (_, index) => run(index)),
    ].slice(0, limit) } });
  });
  const runs = page.getByRole('region', { name: 'Runs on the robot' });
  // The two fixed rows above, then the numbered ones.
  const shown = async () => 2 + await runs.getByText(/^Run \d+$/).count();
  const fits = async () => {
    await expect(async () => expect(await shown()).toBe(limits.at(-1))).toPass();
    return limits.at(-1)!;
  };
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto('/');
  const at1080 = await fits();
  await page.setViewportSize({ width: 1920, height: 1440 });
  await expect.poll(() => limits.at(-1)).toBeGreaterThan(at1080);
  await fits();
  expect(Math.max(...limits)).toBeLessThanOrEqual(50);
  // The scheduler's hold reads Held; a run without a starter or start says so instead of guessing.
  await expect(runs.getByText('Held', { exact: true })).toBeVisible();
  await expect(runs.getByRole('link', { name: 'pyhsl_test_automation', exact: true })).toHaveAttribute('href', '/pyhsl?run=r1');
  await expect(runs.getByText('Unknown', { exact: true })).toBeVisible();
  await expect(runs.getByText('—', { exact: true }).first()).toBeVisible();
});

test('Runs on the robot never shows a PyHSL run as running unless PyHSL confirms it', async ({ page }) => {
  const run = { run_id: 'r1', protocol: 'pyhsl_test_automation', status: 'running', mode: 'simulation', completed_count: 4, error: null, origin: 'person', created_at: '2026-11-09T15:36:00+00:00' };
  let status: Record<string, unknown> = { fails: true };
  await page.route('**/api/pyhsl/status', route => status.fails
    ? route.fulfill({ status: 503, json: { detail: 'Unavailable' } })
    : route.fulfill({ json: status }));
  await page.route('**/api/experiments/recent?*', route => route.fulfill({ json: { success: true, data: [
    { run_guid: 'g1', name: 'pyhsl_test_automation', runner: 'pyhsl', started_by: 'pyhsl', start_time: '2026-11-09T15:36:00+00:00',
      duration_minutes: null, status: 'running', pyhsl_run_id: 'r1' }] } }));
  await page.goto('/');
  const health = page.getByRole('region', { name: 'Instrument health' });
  const runs = page.getByRole('region', { name: 'Runs on the robot' });
  await expect(health).toContainText('PyHSLUnknown');
  await expect(runs).toContainText('pyhsl_test_automation');
  await expect(runs.getByText('Unknown', { exact: true })).toBeVisible();
  await expect(runs).not.toContainText('Running');
  status = { state: 'running', reason: '', checked_at: '2026-11-09T15:37:00+00:00', run, deck_clear: { clear: null, run_id: null } };
  await page.reload();
  await expect(runs.getByText('Running', { exact: true })).toBeVisible();
  status = { ...status, run: null, deck_clear: { clear: true, run_id: null } };
  await page.reload();
  // Wait for the idle reply itself: before it arrives the status is null and any guard shows Unknown.
  await expect(health).toContainText('PyHSLIdle');
  await expect(runs.getByText('Unknown', { exact: true })).toBeVisible();
  await expect(runs).not.toContainText('Running');
});

test('a remote phone gets what happened instead of a recovery dead end', async ({ page }) => {
  const now = new Date('2026-09-30T14:30:00');
  await page.clock.install({ time: now });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.route('**/api/auth/me', route => route.fulfill({ json: { success: true, data: {
    user_id: 'viewer-admin', username: 'operator', role: 'admin', session: { is_local: false } } } }));
  await page.route('**/api/scheduling/status/queue', route => route.fulfill({ json: { success: true, data: { is_running: true,
    queue: { queued_jobs: 0, running_job_details: [] }, hamilton: { is_running: false },
    manual_recovery: { active: true, storage_healthy: true, safety_revision: 4, pending_recoveries: [{ schedule_id: 'feed2',
      experiment_name: 'Cell feeding · stack 2', note: 'No log activity for 3 min.', triggered_at: new Date(now.getTime() - 208 * 60000).toISOString(), triggered_by: 'scheduler' }] } } } }));
  await page.route('**/api/monitoring/databases', route => route.fulfill({ json: { success: true, data: {
    built_in: { id: 'built-in', name: 'Built-in Hamilton connection', access: 'built-in', uses: [], state: 'connected' },
    connections: [{ id: 'archive', name: 'Archive reader', access: 'read', uses: [], state: 'failed', message: 'Login timeout expired.' }], checked_at: now.toISOString() } } }));
  await page.route('**/api/logfiles/browse?*', route => route.fulfill({ json: { success: true, data: { source: { id: 'hamilton_logfiles', label: 'Hamilton', path: 'C:\\Logs' },
    current_path: '', relative_path: '', total_items: 1, items: [{ name: 'Cellfeeding_4f2a_Trace.trc', is_directory: false, modified_date: new Date(now.getTime() - 211 * 60000).toISOString() }] } } }));
  let traceFails = true;
  await page.route('**/api/logfiles/preview?*', route => traceFails
    ? route.fulfill({ status: 500, json: { detail: 'Trace locked' } })
    : route.fulfill({ json: { success: true, data: { source_id: 'hamilton_logfiles', display_name: 'Cellfeeding_4f2a_Trace.trc',
      content: '10:58:41 Aspirate Plate 3\n10:59:31 Error Tip pick-up failed\n10:59:31 Waiting for user\n' } } }));

  await page.goto('/');
  // A failed connection is a problem line on Now; "All systems OK" needs every state known and fine.
  const problems = page.getByRole('region', { name: 'Needs a look' });
  await expect(problems).toContainText('Archive readerCannot connect');
  await expect(page.getByText('All systems OK')).toHaveCount(0);
  // Recovery is workstation work: the hold leads to the evidence, not to a page with nothing to do.
  await page.getByRole('region', { name: 'Needs attention' }).getByRole('link', { name: 'What happened' }).click();
  await expect(page).toHaveURL(/\/held$/);
  await expect(page.locator('main h1')).toHaveText('What happened');
  const held = page.getByRole('region', { name: 'Held run' });
  await expect(held).toContainText('Cell feeding · stack 2');
  await expect(held).toContainText('Held since 11:02 · 3 h ago');
  await expect(held).toContainText('Marked by the scheduler');
  await expect(page.getByText('Acknowledge and resume on the workstation, after checking the deck.')).toBeVisible();
  await expect(page.getByRole('link', { name: 'Open recovery' })).toHaveCount(0);
  await expect(page.getByRole('link', { name: 'Live camera' })).toHaveAttribute('href', '/camera');
  // The trace is labelled as the newest one, never claimed as this run's; a failed read offers Retry.
  const trace = page.getByRole('region', { name: 'Newest Hamilton trace' });
  await expect(trace).toContainText('Could not read the newest trace.');
  traceFails = false;
  await trace.getByRole('button', { name: 'Retry' }).click();
  await expect(trace).toContainText('Cellfeeding_4f2a_Trace.trc');
  await expect(trace).toContainText('10:59:31 Error Tip pick-up failed');
  await expect(page.getByRole('navigation', { name: 'Pages' }).getByRole('link', { name: /^Now/ })).toHaveAttribute('aria-current', 'page');
  await page.screenshot({ path: test.info().outputPath('held-phone.png'), animations: 'disabled' });
  // Elsewhere the strip names the held run and opens What happened.
  await page.getByRole('main').getByRole('link', { name: 'Now', exact: true }).click();
  await page.getByRole('navigation', { name: 'Pages' }).getByRole('link', { name: 'Camera', exact: true }).click();
  await expect(page.getByRole('region', { name: 'Robot status' }).getByRole('link', { name: 'Cell feeding · stack 2 held since 11:02' })).toHaveAttribute('href', '/held');
  // The workstation's own browser can recover, so it goes straight to Recovery.
  await page.unroute('**/api/auth/me');
  await page.route('**/api/auth/me', route => route.fulfill({ json: { success: true, data: {
    user_id: 'viewer-admin', username: 'operator', role: 'admin', session: { is_local: true } } } }));
  await page.reload();
  await expect(page.getByRole('region', { name: 'Robot status' }).getByRole('link', { name: 'Cell feeding · stack 2 held since 11:02' })).toHaveAttribute('href', '/scheduling?section=recovery');
  await page.goto('/');
  await expect(page.getByRole('region', { name: 'Needs attention' }).getByRole('link', { name: 'Review recovery' })).toHaveAttribute('href', '/scheduling?section=recovery');
});

test('System Status renews an expired sign-in', async ({ page }) => {
  let expired = false, refreshes = 0, rejected = 0;
  await page.route('**/api/auth/refresh', async route => {
    refreshes++;
    await signIn(page, 'e2e-admin');
    return route.fulfill({ json: { success: true, data: {} } });
  });
  await page.route('**/api/camera/streaming/status', route => route.fulfill({ json: { data: { status: { active_session_count: 0, max_sessions: 4 } } } }));
  await page.route('**/api/monitoring/system-health', async route => {
    if (expired && (await route.request().headerValue('cookie'))?.includes('rc_access=viewer-admin')) {
      rejected++;
      return route.fulfill({ status: 401, json: { detail: 'Expired' } });
    }
    return route.fulfill({ json: { data: { sampled_at: new Date().toISOString(),
      system: { cpu_percent: 4, memory_percent: 12, disk_percent: 25 } } } });
  });
  await page.goto('/system-status');
  await expect(page.getByRole('button', { name: 'Refresh', exact: true })).toBeEnabled();
  expired = true;
  await page.getByRole('button', { name: 'Refresh', exact: true }).click();
  await expect.poll(() => rejected).toBe(1);
  await expect.poll(async () => (await page.context().cookies()).find(c => c.name === 'rc_access')?.value).toBe('e2e-admin');
  await expect(page.getByRole('button', { name: 'Refresh', exact: true })).toBeEnabled();
  await expect(page.getByText('Stale data', { exact: true })).toHaveCount(0);
  expect(refreshes).toBe(1);
});

for (const width of [320, 1280]) {
  test(`connection details stay compact and report only supported facts at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 740 });
    let healthRequests = 0;
    await page.route('**/api/camera/streaming/status', route => route.fulfill({ json: { data: { status: {
      active_session_count: 2, max_sessions: 4,
    } } } }));
    await page.route('**/api/monitoring/system-health', route => {
      healthRequests++;
      return route.fulfill({ json: { data: {
        sampled_at: new Date().toISOString(), system: { cpu_percent: 4, robotcontrol_cpu_percent: 2.6, memory_percent: 12, disk_percent: 25 },
      } } });
    });
    await page.route('**/api/monitoring/databases', route => route.fulfill({ json: { data: {
      built_in: { id: 'built-in', name: 'Built-in Hamilton connection', access: 'built-in', server: 'LOCALHOST\\HAMILTON', database: 'EvoYeast',
        uses: ['Hamilton run records', 'Labware', 'Backup and restore'], state: 'connected', message: null },
      connections: [
        { id: 'writer', name: 'EvoYeast writer for the evening preparation steps', access: 'operation', server: 'fixture-server-with-a-very-long-hostname.internal',
          database: 'Fixture database with a long identifier', uses: ['Select EvoYeast experiment (changes)', 'Before-run step of 2 active schedules'], state: 'failed',
          message: "Cannot use connection 'EvoYeast writer for the evening preparation steps'. Check the connection settings, account permissions and query." },
        { id: 'reader', name: 'EvoYeast reader', access: 'read', server: 'LOCALHOST\\HAMILTON', database: 'EvoYeast',
          uses: ['Tables and Stored procedures', 'Culture history', 'Select EvoYeast experiment'], state: 'connected', message: null }],
      checked_at: new Date().toISOString() } } }));
    await page.goto('/system-status');
    // A readable slot count needs no chip.
    const liveView = page.getByRole('region', { name: 'Live view', exact: true });
    await expect(liveView.getByText('2 of 4', { exact: true })).toBeVisible();
    await expect(liveView.getByText('slots in use', { exact: true })).toBeVisible();
    await expect(liveView.getByTitle(/^(Unavailable|Enabled|Disabled)$/)).toHaveCount(0);
    await expect(page.getByRole('progressbar', { name: 'CPU usage', exact: true })).toHaveAttribute('aria-valuenow', '4');
    await expect(page.getByRole('region', { name: 'CPU', exact: true }).getByText('RobotControl 3%', { exact: true })).toBeVisible();
    // Each connection is one row: its name, then server and database; a failure's message opens from its own Details.
    const databases = page.getByRole('region', { name: 'Databases', exact: true });
    await expect(databases.getByTitle('1 cannot connect', { exact: true })).toBeVisible();
    await expect(databases.getByText('fixture-server-with-a-very-long-hostname.internal · Fixture database with a long identifier', { exact: true })).toBeVisible();
    await expect(databases.getByRole('button', { name: 'Details', exact: true })).toHaveCount(1);
    await databases.getByRole('button', { name: 'Details', exact: true }).click();
    await expect(databases.getByText("Cannot use connection 'EvoYeast writer for the evening preparation steps'.", { exact: false })).toBeVisible();
    await expect(page.getByText(/Connection mode|primary/)).toHaveCount(0);
    await expect(liveView.getByText('2 of 4', { exact: true })).toBeVisible();
    await expect(page.getByText(/Utilization|Bandwidth|Recording active|Robot healthy/i)).toHaveCount(0);
    expect(healthRequests).toBe(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
    await page.screenshot({ path: info.outputPath(`connections-${width}.png`), fullPage: true, animations: 'disabled' });
  });
}

test('live view slots stay unknown when the status contract is incomplete', async ({ page }) => {
  let status: Record<string, unknown> = {};
  await page.route('**/api/monitoring/system-health', route => route.fulfill({ json: { data: {
    sampled_at: new Date().toISOString(), system: { cpu_percent: 4, memory_percent: 12, disk_percent: 25, memory_total_gb: 16, disk_total_gb: 500 },
  } } }));
  await page.route('**/api/monitoring/databases', route => route.fulfill({ json: { data: {} } }));
  await page.route('**/api/camera/streaming/status', route => route.fulfill({ json: { data: { status } } }));
  await page.goto('/system-status');
  await expect(page.getByRole('region', { name: 'Live view', exact: true }).getByTitle('Unavailable', { exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Databases', exact: true }).getByTitle('Unavailable', { exact: true })).toBeVisible();
  await expect(page.getByRole('region', { name: 'CPU', exact: true }).getByText('RobotControl —', { exact: true })).toBeVisible();
  await expect(page.getByText(/undefined|NaN/)).toHaveCount(0);
  status = { active_session_count: '2', max_sessions: 4 };
  // A good reading shows no header chip, so wait for the refreshed status itself.
  await Promise.all([page.waitForResponse('**/api/camera/streaming/status'), page.getByRole('button', { name: 'Refresh', exact: true }).click()]);
  await expect(page.getByRole('button', { name: 'Refresh', exact: true })).toBeEnabled();
  await expect(page.getByRole('region', { name: 'Live view', exact: true }).getByTitle('Unavailable', { exact: true })).toBeVisible();
  await expect(page.getByText(/slots in use/)).toHaveCount(0);
});

test('administration gives storage health its own local section', async ({ page }) => {
  await page.route('**/api/auth/me', route => route.fulfill({ json: { success: true, data: { user_id: 'viewer-admin', username: 'operator', role: 'admin', session: { is_local: true } } } }));
  await page.goto('/admin?section=storage');
  await expect(page.getByRole('tab', { name: 'Storage health', exact: true })).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('list', { name: 'User accounts' })).toHaveCount(0);
});

test('camera and scheduler 503s show their own errors without database maintenance', async ({ page }, info) => {
  const schedulerDetail = 'Scheduler safety state unavailable. Review SQLite storage health and retry.';
  let schedulerRequests = 0;
  await page.route('**/api/monitoring/**', route => route.fulfill({ json: { data: [] } }));
  await page.route('**/api/camera/streaming/status', route => route.fulfill({ status: 503, json: { detail: 'Streaming service unavailable' } }));
  await page.route('**/api/scheduling/**', route => { schedulerRequests++; return route.fulfill({ status: 503, json: { detail: schedulerDetail } }); });
  // Text, not role: a modal under the page's own error dialog is aria-hidden.
  const maintenance = page.getByText('Database Maintenance In Progress');

  // Scheduling uses the shared Axios client, whose interceptor once turned any 503 into maintenance.
  await page.goto('/scheduling');
  const serverError = page.getByRole('dialog', { name: 'Server Error' });
  await expect(serverError).toContainText(schedulerDetail);
  await expect(maintenance).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('scheduler-503.png'), animations: 'disabled' });
  await serverError.getByRole('button', { name: 'Close', exact: true }).click();
  await expect(serverError).toBeHidden();
  // With the page's own error closed, no modal remains and shortcuts navigate.
  await page.keyboard.press('Alt+6');
  await expect(page).toHaveURL(/\/system-status$/);
  await expect(page.getByRole('region', { name: 'Live view', exact: true }).getByTitle('Unavailable', { exact: true })).toBeVisible();
  await expect(maintenance).toHaveCount(0);
  await page.screenshot({ path: info.outputPath('camera-503.png'), animations: 'disabled' });
  // Without a reload, later requests still reach the server instead of being held for maintenance.
  const before = schedulerRequests;
  await page.keyboard.press('Alt+7');
  await expect(page).toHaveURL(/\/scheduling$/);
  await expect.poll(() => schedulerRequests).toBeGreaterThan(before);
  await expect(maintenance).toHaveCount(0);
});

test('keyboard shortcuts navigate, show their help and yield to dialogs', async ({ page }) => {
  await page.route('**/api/monitoring/**', route => route.fulfill({ json: { data: [] } }));
  await page.route('**/api/camera/streaming/status', route => route.fulfill({ json: { data: { status: { active_session_count: 0, max_sessions: 4 } } } }));
  await page.goto('/about');
  // Navigation keys are registered only after saved sign-in is verified.
  await expect(page.getByRole('heading', { name: 'About', exact: true })).toBeVisible();
  await page.keyboard.press('Alt+6');
  await expect(page).toHaveURL(/\/system-status$/);
  await expect(page.getByRole('heading', { name: 'System status', exact: true })).toBeVisible();
  await page.keyboard.press('?');
  const help = page.getByRole('dialog', { name: 'Keyboard Shortcuts' });
  await expect(help).toBeVisible();
  for (const text of ['Go to Scheduling', 'Go Back', 'Show Keyboard Shortcuts (this dialog)']) {
    await expect(help.getByText(text, { exact: true })).toBeVisible();
  }
  await page.keyboard.press('Alt+8');
  await expect(page).toHaveURL(/\/system-status$/);
  await page.keyboard.press('Escape');
  await expect(help).toBeHidden();
  await page.keyboard.press('Alt+8');
  await expect(page).toHaveURL(/\/about$/);
});

test('About shows the versions it read and offers Retry when the read fails', async ({ page }) => {
  let fail = true;
  await page.route('**/api/system/about', route => route.fulfill(fail ? { status: 503, json: { detail: 'Package storage unavailable' } } : { json: {
    robotcontrol_version: '5.4.0', robotcontrol_build: 'packaged', pyhsl_release: '2026.11.1',
    packages: [{ id: 'evoyeast', name: 'EvoYeast', version: '1.2.0' }], data_folder: 'C:\\RobotControl\\data' } }));
  await page.goto('/about');
  const versions = page.getByRole('region', { name: 'Version & environment', exact: true });
  await expect(versions.getByRole('alert')).toContainText('Package storage unavailable');
  await expect(versions.getByText('—', { exact: true })).toHaveCount(3);
  await expect(versions.getByText(/undefined|NaN/)).toHaveCount(0);
  fail = false;
  await versions.getByRole('button', { name: 'Retry', exact: true }).click();
  await expect(versions.getByText('5.4.0 · Packaged build', { exact: true })).toBeVisible();
  await expect(versions.getByText('2026.11.1', { exact: true })).toBeVisible();
  await expect(versions.getByText('EvoYeast 1.2.0', { exact: true })).toBeVisible();
  await expect(versions.getByText('C:\\RobotControl\\data', { exact: true })).toBeVisible();
  await expect(versions.getByRole('alert')).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'Project repository', exact: true })).toBeVisible();
});

for (const accepted of [true, false]) {
  test(`a user under review: ${accepted ? 'Reset & Resolve clears the chip' : 'a refused reset keeps the chip'}`, async ({ page }) => {
    await page.route('**/api/auth/me', route => route.fulfill({ json: { success: true, data: { user_id: 'viewer-admin', username: 'admin', role: 'admin', session: { is_local: true } } } }));
    const reason = "The user's saved password cannot be checked";
    let current: string | null = reason;
    await page.route('**/api/admin/users', route => route.fulfill({ json: { success: true, data: [
      { username: 'admin', email: 'admin@localhost', role: 'admin', review_reason: null },
      { username: 'night', email: 'night@example.com', role: 'user', review_reason: current }] } }));
    await page.route('**/api/admin/password-reset/requests', route => route.fulfill({ json: { success: true, data: [
      { id: 7, username: 'night', email: 'night@example.com', status: 'pending', requested_at: '2026-11-11T09:00:00' }] } }));
    await page.route('**/api/admin/users/night/reset-password', route => {
      if (!accepted) return route.fulfill({ status: 404, json: { success: false, detail: 'User not found' } });
      current = null;
      return route.fulfill({ json: { success: true, data: { username: 'night', must_reset: true } } });
    });
    await page.route('**/api/admin/password-reset/requests/7/resolve', route => route.fulfill({ json: { success: true, data: { id: 7, status: 'resolved' } } }));
    await page.goto('/admin');
    const accounts = page.getByRole('list', { name: 'User accounts' });
    const row = accounts.getByRole('listitem').filter({ hasText: 'night@example.com' });
    await expect(row).toContainText('Needs review');
    await expect(row).toContainText(reason);
    await expect(accounts.getByRole('listitem').filter({ hasText: 'admin@localhost' })).not.toContainText('Needs review');
    await page.getByRole('button', { name: 'Reset password', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Reset password for night', exact: true });
    await dialog.getByLabel('Temporary password').fill('temporary-123');
    await dialog.getByRole('button', { name: 'Reset & Resolve', exact: true }).click();
    if (accepted) {
      await expect(dialog).toHaveCount(0);
    } else {
      await page.getByRole('dialog', { name: 'Server Error', exact: true }).getByRole('button', { name: 'Close', exact: true }).click();
      await expect(dialog).toContainText('User not found');
      await dialog.getByRole('button', { name: 'Cancel', exact: true }).click();
    }
    if (accepted) await expect(row).not.toContainText('Needs review');
    else await expect(row).toContainText(reason);
  });
}
for (const accepted of [true, false]) {
  test(`role select ${accepted ? 'saves the role and reloads the list' : 'shows a refusal and keeps the stored role'}`, async ({ page }) => {
    await page.route('**/api/auth/me', route => route.fulfill({ json: { success: true, data: { user_id: 'viewer-admin', username: 'admin', role: 'admin', session: { is_local: true } } } }));
    let role = 'user';
    const saved: unknown[] = [];
    await page.route('**/api/admin/users', route => route.fulfill({ json: { success: true, data: [
      { username: 'admin', email: 'admin@localhost', role: 'admin', review_reason: null },
      { username: 'day', email: 'day@example.com', role, review_reason: null }] } }));
    await page.route('**/api/admin/password-reset/requests', route => route.fulfill({ json: { success: true, data: [] } }));
    await page.route('**/api/admin/users/day/role', route => {
      saved.push({ method: route.request().method(), body: route.request().postDataJSON() });
      if (!accepted) return route.fulfill({ status: 403, json: { success: false, message: 'You are no longer an admin. Reload the page',
        error: { message: 'You are no longer an admin. Reload the page', code: 'FORBIDDEN' } } });
      role = 'admin';
      return route.fulfill({ json: { success: true, data: { username: 'day', role: 'admin' } } });
    });
    await page.goto('/admin');
    await expect(page.getByRole('combobox', { name: 'Role for admin' })).toHaveAttribute('aria-disabled', 'true');
    const select = page.getByRole('combobox', { name: 'Role for day' });
    await expect(select).toHaveText('User');
    await select.click();
    await page.getByRole('option', { name: 'Admin', exact: true }).click();
    await expect.poll(() => saved).toEqual([{ method: 'PUT', body: { role: 'admin' } }]);
    const row = page.getByRole('listitem').filter({ hasText: 'day@example.com' });
    if (accepted) {
      await expect(select).toHaveText('Admin');
      await expect(row.getByRole('alert')).toHaveCount(0);
    } else {
      await expect(row.getByRole('alert')).toHaveText('You are no longer an admin. Reload the page');
      await expect(select).toHaveText('User');
    }
  });
}
