import { expect, test, type Page, type Route } from '@playwright/test';
import { signIn } from './sign-in';
import { mkdirSync } from 'node:fs';

/** Failure cases for a schedule's stored fields and its "Before this run" step:
 * - A record under review (review_reason) reads as Active or Inactive, hides its reason,
 *   offers Archive, or is listed in the calendar or as a coming run.
 * - Editing it opens with its stored type chosen (a type the form no longer offers would be
 *   saved silently): Save must be refused until a type is picked; the other fields open from
 *   the stored values and the save sends the opened version. A successful save clears the
 *   chip; a refused save keeps the draft and the chip.
 * - The database step: a timing edit never sends it (the server keeps it); a non-admin sees it
 *   read-only; an administrator's change sends tool and inputs; a rejected save keeps them.
 * - The Simulation switch: it opens with the saved mode, an edit sends the mode shown, and a
 *   rejected save keeps it. A queued schedule shows why it is waiting.
 * - Cancel this run: it cancels without confirmation, Keep run still sends a cancel, the
 *   request carries the schedule's next run instead of the queue's due time, a refusal hides
 *   the reason or drops the queued run, or a remote session is offered the cancel. Server-side
 *   cancel cases are in backend/tests/test_scheduler_single_worker.py.
 * - A contact under review reads as Active or hides its reason; Edit opens without its stored
 *   values; a successful save keeps the chip, a refused save drops the draft or the chip.
 *   In the schedule form it counts as an alert recipient (no warning) or hides its review.
 * Server-side review cases are in backend/e2e/stored_data_check.py; preparation cases in
 * backend/e2e/scheduling_lab_check.py and backend/e2e/preparation_step_check.py; mode cases in
 * backend/e2e/simulation_mode_check.py.
 */
const evidence = '../test-output/scheduling-lab-verification';
const stored = (extra: Record<string, unknown>) => ({ schedule_type: 'once', estimated_duration: 20, log_inactivity_threshold_minutes: 3,
  is_active: true, created_by: 'operator', created_at: '2026-09-25T10:00:00', updated_at: '2026-09-25T10:00:00', prerequisites: [],
  notification_contacts: [], preparation: null, review_reason: null, ...extra });

/** A local session and the Scheduling routes; a write goes to `write` (default: 409, the draft stays open). */
async function scheduling(page: Page, options: { role?: 'admin' | 'user'; list: () => object[]; queued?: () => object[];
  contacts?: () => object[]; write?: (route: Route) => Promise<void> }) {
  await signIn(page);
  await page.route('**/api/auth/me', route => route.fulfill({ json: { success: true, data: {
    user_id: 'operator', username: 'operator', role: options.role ?? 'admin', session: { is_local: true } } } }));
  await page.route('**/api/scheduling/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() !== 'GET') {
      return options.write ? options.write(route) : route.fulfill({ status: 409, json: { detail: 'Fixture keeps this draft open.' } });
    }
    let data: unknown = [];
    if (path.endsWith('/list')) data = new URL(route.request().url()).searchParams.get('archived_only') === 'true' ? [] : options.list();
    else if (path.endsWith('/status/queue')) data = { is_running: true, queue: { running_jobs: 0, queued_jobs: options.queued?.().length ?? 0, queued_job_details: options.queued?.() ?? [] },
      manual_recovery: { active: false, storage_healthy: true, pending_recoveries: [] } };
    else if (path.endsWith('/experiments/available')) data = { experiments: options.list().map((item: any) => ({ name: item.experiment_name, path: item.experiment_path })) };
    else if (path.endsWith('/experiments/library')) data = { methods: [] };
    else if (path.endsWith('/contacts')) data = options.contacts?.() ?? [];
    return route.fulfill({ json: { success: true, data } });
  });
}

const reason = "The schedule type 'cron' is no longer supported";
// A stored next run must still not read as a coming run.
const review = stored({ schedule_id: 'old-cron', experiment_name: 'Old cron method', experiment_path: 'C:\\Methods\\old-cron.med',
  schedule_type: 'cron', estimated_duration: 25, next_run: '2026-12-01T10:00:00', review_reason: reason });
const coming = stored({ schedule_id: 'wash', experiment_name: 'Daily wash', experiment_path: 'C:\\Methods\\wash.med',
  schedule_type: 'daily', next_run: '2026-12-01T09:00:00' });

test('blocked armed preparation explains its refusal in the list, details and phone agenda', async ({ page }) => {
  const blocked = [
    { state: 'needs_review', label: 'Needs review', reason: 'Import a copy that declares min_robotcontrol_version.' },
    { state: 'needs_newer', label: 'Needs newer RobotControl', reason: 'Requires RobotControl 1.0.0 or later. This computer has 1.0.0b1.' },
  ];
  const rows = blocked.map(item => stored({ schedule_id: item.state, experiment_name: item.state,
    experiment_path: 'blocked.med', next_run: new Date().toISOString(),
    preparation: { tool_id: 'log-run', package_id: 'log-run', package_version: '1.0.0', inputs: {} },
    preparation_state: item.state, preparation_review_reason: item.reason }));
  await scheduling(page, { list: () => rows });
  for (const width of [1920, 3840]) {
    await page.setViewportSize({ width, height: width === 1920 ? 1080 : 2160 });
    await page.goto('/scheduling?section=schedules');
    for (const item of blocked) {
      const row = page.getByRole('button', { name: `Open ${item.state}`, exact: true });
      await expect(row).toContainText(item.label);
      await expect(row).toContainText(item.reason);
      await expect(row).not.toContainText('Active');
      await row.click();
      const details = page.getByTestId('schedule-detail');
      await expect(details).toContainText(item.reason);
      await expect(details).toContainText(item.label);
      await expect(details).not.toContainText('Active');
    }
  }
  await page.route('**/api/auth/me', route => route.fulfill({ json: { success: true, data: {
    user_id: 'operator', username: 'operator', role: 'user', session: { is_local: false } } } }));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto('/scheduling');
  await expect(page.getByRole('button', { name: 'Agenda', exact: true })).toBeVisible();
  for (const item of blocked) {
    const row = page.getByRole('button').filter({ hasText: item.state });
    await expect(row).toContainText(item.label);
    await row.click();
    await expect(page.getByText(item.reason, { exact: true })).toBeVisible();
  }
});

test('a record under review shows its reason, cannot run, and saving it with a type clears the chip', async ({ page }) => {
  mkdirSync(evidence, { recursive: true });
  await page.setViewportSize({ width: 1280, height: 844 });
  let current: Record<string, unknown> = review;
  const writes: any[] = [];
  await page.route('**/api/database/tools/catalogue?kind=preparation', route => route.fulfill({ json: [] }));
  await scheduling(page, { list: () => [current, coming], write: async route => {
    writes.push(route.request().postDataJSON());
    current = { ...review, schedule_type: writes[0].schedule_type, review_reason: null, updated_at: '2026-09-25T11:00:00' };
    await route.fulfill({ json: { success: true, data: current } });
  } });
  await page.goto('/scheduling?section=runs');
  await page.getByRole('group', { name: 'Runs view' }).getByRole('button', { name: 'Calendar', exact: true }).click();
  await expect(page.getByText('Daily wash', { exact: true })).toBeVisible();
  await expect(page.getByText('Old cron method', { exact: true })).toHaveCount(0);
  await page.goto('/scheduling?section=schedules');
  const row = page.getByRole('button', { name: 'Open Old cron method', exact: true });
  await expect(row).toContainText('Needs review');
  await expect(row).toContainText(reason);
  await expect(row).not.toContainText('10:00');
  await row.click();
  const detail = page.getByTestId('schedule-detail');
  await expect(detail.getByText(`Needs review: ${reason}`)).toBeVisible();
  await expect(detail.getByText('No run until reviewed', { exact: true })).toBeVisible();
  await expect(detail.getByRole('button', { name: /Archive schedule|Restore schedule/ })).toHaveCount(0);
  await expect(detail.getByRole('button', { name: 'Delete schedule', exact: true })).toBeEnabled();
  await page.screenshot({ path: `${evidence}/review-row.png` });

  await detail.getByRole('button', { name: 'Edit schedule', exact: true }).click();
  const editor = page.getByRole('dialog', { name: 'Edit schedule', exact: true });
  const type = editor.getByRole('combobox', { name: 'Schedule Type' });
  await expect(type).not.toContainText(/Run Once|Fixed Interval|Daily|Weekly|Cron/);
  await expect(editor.getByLabel('Estimated duration (minutes)', { exact: true })).toHaveValue('25');
  await editor.getByRole('button', { name: 'Save schedule', exact: true }).click();
  await expect(editor.getByText('Choose a schedule type')).toBeVisible();
  expect(writes).toEqual([]);
  await type.click();
  await page.getByRole('option', { name: 'Daily', exact: true }).click();
  await editor.getByRole('button', { name: 'Save schedule', exact: true }).click();
  await expect(editor).toHaveCount(0);
  expect(writes).toHaveLength(1);
  expect(writes[0]).toMatchObject({ schedule_type: 'daily', experiment_path: review.experiment_path, estimated_duration: 25,
    expected_updated_at: review.updated_at });
  await expect(row).toContainText('Active');
  await expect(row).not.toContainText('Needs review');
  await expect(detail.getByText(`Needs review: ${reason}`)).toHaveCount(0);
});

test('a refused save of a record under review keeps the draft and the chip', async ({ page }) => {
  mkdirSync(evidence, { recursive: true });
  await page.setViewportSize({ width: 390, height: 844 });
  const writes: any[] = [];
  await page.route('**/api/database/tools/catalogue?kind=preparation', route => route.fulfill({ json: [] }));
  await scheduling(page, { list: () => [review], write: async route => {
    writes.push(route.request().postDataJSON());
    await route.fulfill({ status: 400, json: { detail: 'Daily schedules need a start time' } });
  } });
  await page.goto('/scheduling?section=schedules');
  await page.getByRole('button', { name: 'Open Old cron method', exact: true }).click();
  await page.getByRole('button', { name: 'Edit schedule', exact: true }).click();
  const editor = page.getByRole('dialog', { name: 'Edit schedule', exact: true });
  await editor.getByRole('combobox', { name: 'Schedule Type' }).click();
  await page.getByRole('option', { name: 'Daily', exact: true }).click();
  await editor.getByLabel('Estimated duration (minutes)', { exact: true }).fill('40');
  await editor.getByRole('button', { name: 'Save schedule', exact: true }).click();
  await expect(editor.getByText('Daily schedules need a start time')).toBeVisible();
  expect(writes).toHaveLength(1);
  await expect(editor.getByRole('combobox', { name: 'Schedule Type' })).toContainText('Daily');
  await expect(editor.getByLabel('Estimated duration (minutes)', { exact: true })).toHaveValue('40');
  await page.screenshot({ path: `${evidence}/review-refused-390.png` });
  await editor.getByRole('button', { name: 'Cancel', exact: true }).click();
  await page.getByRole('button', { name: 'Discard changes', exact: true }).click();
  await expect(page.getByTestId('schedule-detail').getByText(`Needs review: ${reason}`)).toBeVisible();
});

for (const role of ['admin', 'user'] as const) {
  test(`database step before the run: ${role}`, async ({ page }) => {
    mkdirSync(evidence, { recursive: true });
    const preparation = { tool_id: 'log-run', package_id: 'log-run', tool_name: 'Log the run', package_version: '1.0.0', inputs: { note: 'nightly' } };
    const schedule = stored({ schedule_id: 'prepared', experiment_name: 'Prepared method', experiment_path: 'C:\\Methods\\prepared.med',
      is_active: false, preparation, preparation_state: 'needs_review' });
    const writes: any[] = [];
    await page.route('**/api/database/tools/catalogue?kind=preparation', route => route.fulfill({ json: [
      { id: 'log-run', name: 'Log the run', package_version: '1.0.1', target: 'Writer · LAB / EvoYeast', setup_needed: false,
        inputs: [{ name: 'note', label: 'Note', type: 'text', required: false, choices: [] }] }] }));
    await scheduling(page, { role, list: () => [schedule], write: async route => {
      writes.push(route.request().postDataJSON());
      await route.fulfill({ status: 409, json: { detail: 'The package changed. Review the step again.' } });
    } });
    await page.goto('/scheduling?section=schedules');
    await page.getByRole('button', { name: 'Open Prepared method', exact: true }).click();
    await page.getByRole('button', { name: 'Edit schedule', exact: true }).click();
    const editor = page.getByRole('dialog', { name: 'Edit schedule', exact: true });
    await expect(editor.getByText('Needs review', { exact: true })).toBeVisible();
    if (role === 'user') {
      await expect(editor.getByText('Database step: Log the run · v1.0.0')).toBeVisible();
      await expect(editor.getByText('Only a local administrator can change this step.')).toBeVisible();
      await expect(editor.getByRole('combobox', { name: 'Database step' })).toHaveCount(0);
      await editor.getByLabel('Estimated duration (minutes)', { exact: true }).fill('25');
      await editor.getByRole('button', { name: 'Save schedule', exact: true }).click();
      await expect.poll(() => writes.length).toBe(1);
      expect(writes[0]).not.toHaveProperty('preparation');
      await page.screenshot({ path: `${evidence}/database-step-user.png` });
      return;
    }
    await expect(editor.getByRole('combobox', { name: 'Database step' })).toContainText('Log the run');
    await expect(editor.getByText('The package or its connection changed after this step was saved.', { exact: false })).toBeVisible();
    const note = editor.getByLabel('Note', { exact: true });
    await expect(note).toHaveValue('nightly');
    await note.fill('weekly');
    await editor.getByText('Runs before the method starts, writing to Writer · LAB / EvoYeast', { exact: false }).scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${evidence}/database-step-admin.png` });
    await editor.getByRole('button', { name: 'Save schedule', exact: true }).click();
    await expect.poll(() => writes.length).toBe(1);
    expect(writes[0].preparation).toEqual({ tool_id: 'log-run', inputs: { note: 'weekly' } });
    // A rejected save keeps the dialog and the edited step.
    await expect(editor).toBeVisible();
    await expect(note).toHaveValue('weekly');
  });
}

for (const [saved, sent] of [['real', 'simulation'], ['simulation', 'real']] as const) {
  test(`Simulation switch: a ${saved} schedule edited to ${sent}`, async ({ page }) => {
    const waiting = 'VENUS is in Simulation Mode; this schedule is real. Turn it off in VENUS: Settings > Simulation Mode.';
    const schedule = stored({ schedule_id: 'nightly', experiment_name: 'Nightly method', experiment_path: 'C:\\Methods\\nightly.med', mode: saved });
    const writes: any[] = [];
    await page.route('**/api/database/tools/catalogue?kind=preparation', route => route.fulfill({ json: [] }));
    // The queue names the due time of every queued run (the schedule's stored start).
    await scheduling(page, { list: () => [schedule], queued: () => [{ schedule_id: 'nightly', experiment_name: 'Nightly method', due_time: '2026-12-01T09:00:00', waiting_reason: waiting }],
      write: async route => {
        writes.push(route.request().postDataJSON());
        await route.fulfill({ status: 409, json: { detail: 'Fixture keeps this draft open.' } });
      } });
    await page.goto('/scheduling?section=schedules');
    await page.getByRole('button', { name: 'Open Nightly method', exact: true }).click();
    const detail = page.getByTestId('schedule-detail');
    await expect(detail.getByText(waiting, { exact: true })).toBeVisible();
    await page.getByRole('button', { name: 'Edit schedule', exact: true }).click();
    const editor = page.getByRole('dialog', { name: 'Edit schedule', exact: true });
    const toggle = editor.getByLabel('Run in VENUS Simulation Mode');
    await expect(toggle).toBeChecked({ checked: saved === 'simulation' });
    await toggle.click();
    await editor.getByRole('button', { name: 'Save schedule', exact: true }).click();
    await expect.poll(() => writes.length).toBe(1);
    expect(writes[0].mode).toBe(sent);
    await expect(toggle).toBeChecked({ checked: sent === 'simulation' });
  });
}

const contactReason = "The contact's address is not a valid email address";
const contactRefusal = 'Invalid email address format';
const reviewContact = { contact_id: 'night', display_name: 'Night shift', email_address: 'night shift', is_active: true,
  created_at: '2026-09-25T10:00:00', updated_at: '2026-09-25T10:00:00', review_reason: contactReason };
for (const accepted of [true, false]) {
  test(`a contact under review: ${accepted ? 'saving an address clears the chip' : 'a refused save keeps the draft and the chip'}`, async ({ page }) => {
    // Notification contacts left Scheduling and have no page until Admin settings lists them;
    // this case moves there with them.
    test.fixme(true, 'Notification contacts have no section until Admin settings lists them');
    mkdirSync(evidence, { recursive: true });
    let current: Record<string, unknown> = reviewContact;
    const writes: any[] = [];
    await scheduling(page, { list: () => [], contacts: () => [current], write: async route => {
      writes.push(route.request().postDataJSON());
      if (!accepted) return route.fulfill({ status: 400, json: { detail: contactRefusal } });
      current = { ...reviewContact, ...writes[0], review_reason: null };
      await route.fulfill({ json: { success: true, data: current } });
    } });
    await page.goto('/scheduling?section=notifications');
    const row = page.getByRole('listitem').filter({ hasText: 'Night shift' });
    await expect(row).toContainText('Needs review');
    await expect(row).toContainText(contactReason);
    await expect(row).not.toContainText('Active');
    await row.getByRole('button', { name: 'Edit Night shift', exact: true }).click();
    const editor = page.getByRole('dialog', { name: 'Edit Contact', exact: true });
    await expect(editor.getByLabel('Email Address')).toHaveValue('night shift');
    await editor.getByLabel('Email Address').fill('night@example.test');
    await editor.getByRole('button', { name: 'Save changes', exact: true }).click();
    await expect.poll(() => writes.length).toBe(1);
    expect(writes[0]).toMatchObject({ display_name: 'Night shift', email_address: 'night@example.test', is_active: true });
    if (accepted) {
      await expect(editor).toHaveCount(0);
      await expect(row).toContainText('Active');
      await expect(row).not.toContainText('Needs review');
      return;
    }
    const refusal = page.getByRole('dialog', { name: 'Update failed', exact: true });
    await expect(refusal).toContainText(contactRefusal);
    await refusal.getByRole('button', { name: 'Close', exact: true }).click();
    // The app-wide error dialog for a refused request sits on top as well.
    await page.getByRole('dialog', { name: 'Server Error', exact: true }).getByRole('button', { name: 'Close', exact: true }).click();
    await expect(editor.getByLabel('Email Address')).toHaveValue('night@example.test');
    await editor.getByRole('button', { name: 'Cancel', exact: true }).click();
    await expect(row).toContainText('Needs review');
  });
}
test('a contact under review is not an alert recipient in the schedule form', async ({ page }) => {
  const schedule = stored({ schedule_id: 'alerted', experiment_name: 'Alerted method', experiment_path: 'C:\\Methods\\alerted.med',
    notification_contacts: ['night'] });
  await page.route('**/api/database/tools/catalogue?kind=preparation', route => route.fulfill({ json: [] }));
  await scheduling(page, { list: () => [schedule], contacts: () => [reviewContact] });
  await page.goto('/scheduling?section=schedules');
  await page.getByRole('button', { name: 'Open Alerted method', exact: true }).click();
  await page.getByRole('button', { name: 'Edit schedule', exact: true }).click();
  const editor = page.getByRole('dialog', { name: 'Edit schedule', exact: true });
  await expect(editor.getByText('Log monitoring will continue, but no alert emails will be sent.')).toBeVisible();
  await editor.getByRole('combobox', { name: 'Email alert recipients' }).click();
  await expect(page.getByRole('option', { name: /Night shift/ })).toContainText('Needs review');
});

test('a queued run is cancelled only after confirmation, with the queue\'s due time, and a refusal keeps it', async ({ page }) => {
  // The queue's due time differs from the schedule's next run: the server compares it with the stored start.
  const due = '2026-12-01T09:00:00';
  const reasonShown = 'Behind Cell feeding · stack 1';
  const schedule = stored({ schedule_id: 'nightly', experiment_name: 'Nightly method', experiment_path: 'C:\\Methods\\nightly.med',
    schedule_type: 'daily', next_run: '2026-12-02T09:00:00' });
  let queued = [{ schedule_id: 'nightly', experiment_name: 'Nightly method', due_time: due, waiting_reason: reasonShown }];
  let refuse = true;
  const writes: { path: string; body: unknown }[] = [];
  await scheduling(page, { list: () => [schedule], queued: () => queued, write: async route => {
    writes.push({ path: new URL(route.request().url()).pathname, body: route.request().postDataJSON() });
    if (refuse) return route.fulfill({ status: 409, json: { detail: 'The run has already started.' } });
    queued = [];
    await route.fulfill({ json: { success: true, data: {} } });
  } });
  await page.goto('/scheduling?section=schedules');
  await page.getByRole('button', { name: 'Open Nightly method', exact: true }).click();
  const detail = page.getByTestId('schedule-detail');
  const cancel = detail.getByRole('button', { name: 'Cancel this run', exact: true });
  await expect(detail.getByText(reasonShown, { exact: true })).toBeVisible();

  // Keep run leaves the run untouched.
  await cancel.click();
  await detail.getByRole('button', { name: 'Keep run', exact: true }).click();
  await expect(cancel).toBeVisible();
  expect(writes).toEqual([]);

  // A refusal keeps the run queued and shows the server's reason.
  await cancel.click();
  await detail.getByRole('button', { name: 'Cancel run', exact: true }).click();
  const refusal = page.getByRole('dialog', { name: 'Server Error', exact: true });
  await expect(refusal).toContainText('The run has already started.');
  await refusal.getByRole('button', { name: 'Close', exact: true }).click();
  await expect(cancel).toBeVisible();

  refuse = false;
  await cancel.click();
  await detail.getByRole('button', { name: 'Cancel run', exact: true }).click();
  await expect(detail.getByText(reasonShown, { exact: true })).toHaveCount(0);
  await expect(cancel).toHaveCount(0);
  const sent = { path: '/api/scheduling/nightly/cancel-run', body: { due_time: due } };
  expect(writes).toEqual([sent, sent]);

  // A remote session sees the queued run but cannot cancel it (the server refuses it too).
  queued = [{ schedule_id: 'nightly', experiment_name: 'Nightly method', due_time: due, waiting_reason: reasonShown }];
  await page.route('**/api/auth/me', route => route.fulfill({ json: { success: true, data: {
    user_id: 'operator', username: 'operator', role: 'admin', session: { is_local: false } } } }));
  await page.reload();
  await page.getByRole('button', { name: 'Open Nightly method', exact: true }).click();
  await expect(detail.getByText(reasonShown, { exact: true })).toBeVisible();
  await expect(cancel).toHaveCount(0);
  expect(writes).toHaveLength(2);
});
