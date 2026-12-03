import { expect, test, type Page } from '@playwright/test';
import { signIn as signInCookie } from './sign-in';

/** Failure cases for PyHSL schedules and the Run page, against faked replies:
 * Schedule form
 * - The protocol list cannot be searched by name or ID, or offers a mode the protocol does not allow.
 * - A PyHSL schedule saves without a protocol PyHSL accepted, or in another mode than the one chosen.
 * - A refused protocol or an unreadable list hides Run Control's reason; Retry does not recover the list.
 * - A required integer without a default disappears after refusal, saves as text, or saves below its minimum.
 * - Pending validation or a refused edit reuses acceptance; clearing a number restores zero or a default.
 * Run page (PyHSL's Monitoring API view; every visible behaviour, owner's rule for this page)
 * - The view runs with RobotControl's origin (it could reach the sign-in tokens), or gets the bodies changed.
 * - After one whole read the page does not take the short reading every 2 s from the last step it has, posts the
 *   deck again, or keeps reading an ended run every 2 s.
 * - A failed read does not tell the view it is no longer connected, or a theme change posts a reading again.
 * - A view that asks for a whole run, or a reloaded frame, does not get a fresh one (the reloaded frame with the deck).
 * - A PyHSL without short readings is not given `{deck, state, theme}` every 5 s.
 * - The view does not follow light or dark, or does not redraw with a new reading.
 * - The 1.87 MB deck is read on every refresh or while the run read fails, or not read again for another run
 *   (also when the active run changes without a reload) or after a failed read.
 * - An unreachable Run Control loses the last reading or reads as healthy; its warning makes the page scroll.
 * - Without a run, the page does not say whether no run is active, Run Control is closed or its state is unknown.
 * - Before the first reading the view space is empty instead of "Loading".
 * - A failed script or deck read leaves an empty space instead of "Run view not shown: <reason>", or the view
 *   does not return without a reload once Run Control answers again.
 * - An ended run has no Show report, a failed report hides its reason, or PyHSL's report runs script inside
 *   RobotControl's page.
 * - With no run going the last run is not kept marked ended, or stays on screen after PyHSL closes.
 * PyHSL's own drawing is checked in PyHSL; here a stub with the same global shows what it receives.
 * Server-side cases are in backend/e2e/pyhsl_runner_check.py and pyhsl_client_check.py.
 */
const runId = 'a'.repeat(32);
const otherRun = 'b'.repeat(32);
const listed = (id: string, name: string, modes: string[]) => ({ id, name, revision: '048271bb', modes, description: '' });
const protocols = [listed('water_transfer', 'Water Transfer', ['simulation', 'real']),
  listed('pyhsl_test_automation', 'Automation Test', ['simulation', 'test', 'real']), listed('stack_shuttle', 'Stack Shuttle', ['simulation'])];
const checked = { name: 'Automation Test', revision: '048271bb',
  parameters: { round: { label: 'Round', type: 'choice', default: 'first', choices: ['first', 'second'] } } };
// Same global and call as PyHSL's /monitor.js; it writes what it was given so the page's part can be checked.
const stub = `window.PyHSLMonitor = (() => { const log = []; let first, whole, deck, run, resynced; const ids = []; return { mount(element, input) {
  first = first || input; deck = input.deck || deck; run = input.state || input.reading || run; whole = input.state || whole;
  if (input.reading) ids.push(input.reading.reply);
  log.push(Object.keys(input).sort().join(' ') + (input.connected === false ? ' gone' : ''));
  element.innerHTML = '<p>Stub view · ' + run.status + ' · ' + input.theme + ' · deck ' + deck.layout + '</p>'
    + '<p id="origin">origin ' + String(window.origin) + '</p><p id="first">' + JSON.stringify(first) + '</p>'
    + '<p id="log">' + JSON.stringify(log) + '</p><p id="ids">' + JSON.stringify(ids) + '</p>'
    + '<p id="whole">' + JSON.stringify(whole || null) + '</p>';
  if (input.reading && input.reading.resync && !resynced) { resynced = true; return 'whole'; }
} }; })();`;

async function signIn(page: Page) {
  await signInCookie(page);
  await page.route('**/api/auth/me', route => route.fulfill({ json: { success: true, data: {
    user_id: 'operator', username: 'operator', role: 'admin', session: { is_local: true } } } }));
}

async function openPyHslForm(page: Page, writes: unknown[]) {
  await page.route('**/api/scheduling/**', async route => {
    const path = new URL(route.request().url()).pathname;
    if (route.request().method() !== 'GET') {
      writes.push(route.request().postDataJSON());
      return route.fulfill({ status: 409, json: { detail: 'Fixture keeps this draft open.' } });
    }
    let data: unknown = [];
    if (path.endsWith('/status/queue')) data = { is_running: true, queue: { running_jobs: 0, queued_jobs: 0 }, manual_recovery: { active: false, storage_healthy: true, pending_recoveries: [] } };
    else if (path.endsWith('/experiments/available')) data = { experiments: [] };
    else if (path.endsWith('/experiments/library')) data = { methods: [] };
    return route.fulfill({ json: { success: true, data } });
  });
  await page.goto('/scheduling?section=schedules');
  await page.getByRole('button', { name: /new schedule|create schedule/i }).first().click();
  const editor = page.getByRole('dialog', { name: 'Create schedule', exact: true });
  await expect(editor.getByRole('group', { name: 'Mode' }).getByRole('button')).toHaveText(['Simulation', 'Real']);
  await editor.getByRole('button', { name: 'PyHSL protocol', exact: true }).click();
  // The VENUS modes go; a PyHSL protocol shows its own modes only once one is chosen.
  await expect(editor.getByRole('group', { name: 'Mode' })).toHaveCount(0);
  return editor;
}

test('a PyHSL schedule is chosen by search and saves in a mode its protocol allows', async ({ page }) => {
  await signIn(page);
  const writes: any[] = [];
  const checks: any[] = [];
  await page.route('**/api/pyhsl/protocols', route => route.fulfill({ json: protocols }));
  await page.route('**/api/pyhsl/validate', route => {
    const request = route.request().postDataJSON();
    checks.push(request);
    return route.fulfill({ json: { protocol: { ...checked, parameters: { round: {
      ...checked.parameters.round, label: request.parameters.round === 'second' ? 'Validated round' : 'Round',
    } } } } });
  });
  const editor = await openPyHslForm(page, writes);
  const field = editor.getByRole('combobox', { name: 'Protocol' });

  await field.click();
  await expect(page.getByRole('option')).toHaveText([/Automation Test/, /Stack Shuttle/, /Water Transfer/]);
  await field.fill('stack_sh');
  await expect(page.getByRole('option')).toHaveText([/Stack Shuttle/]);
  await field.fill('automation');
  await page.getByRole('option', { name: /Automation Test/ }).click();

  const modes = editor.getByRole('group', { name: 'Mode' });
  await expect(modes.getByRole('button')).toHaveText(['Simulation', 'Test', 'Real']);
  await expect(modes.getByRole('button', { name: 'Simulation' })).toHaveAttribute('aria-pressed', 'true');
  await modes.getByRole('button', { name: 'Test' }).click();
  await expect.poll(() => checks.at(-1)?.mode).toBe('test');
  await editor.getByRole('combobox', { name: 'Round' }).click();
  await page.getByRole('option', { name: 'second', exact: true }).click();
  await expect(editor.getByRole('combobox', { name: 'Validated round' })).toBeVisible();
  await editor.getByRole('button', { name: 'Create schedule', exact: true }).click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toMatchObject({ runner: 'pyhsl', protocol_id: 'pyhsl_test_automation', parameters: { round: 'second' }, mode: 'test', experiment_name: 'Automation Test' });
});

test('required catalog inputs survive refusal, block invalid saves and save a valid integer', async ({ page }) => {
  await signIn(page);
  const writes: any[] = [];
  const checks: any[] = [];
  const protocol = { ...listed('champions', 'Champions', ['simulation', 'test']),
    parameters: { experiment_id: { label: 'ExperimentID', type: 'integer', min: 1 } } };
  let defaultAvailable = false;
  let releaseValidation!: () => void;
  const validationHeld = new Promise<void>(resolve => { releaseValidation = resolve; });
  await page.route('**/api/pyhsl/protocols', route => route.fulfill({ json: [protocol] }));
  await page.route('**/api/pyhsl/validate', async route => {
    const request = route.request().postDataJSON();
    checks.push(request);
    const value = Object.prototype.hasOwnProperty.call(request.parameters, 'experiment_id')
      ? request.parameters.experiment_id : defaultAvailable ? 43 : undefined;
    if (Number.isInteger(value) && value >= 1) {
      await validationHeld;
      defaultAvailable = true;
      // A changed value on screen proves the success reply has reached React.
      return route.fulfill({ json: { protocol: { ...protocol, parameters: {
        experiment_id: { ...protocol.parameters.experiment_id, default: 43 },
      } }, parameters: { experiment_id: value === 42 ? 43 : value } } });
    }
    return route.fulfill({ status: 400, json: { detail: 'ExperimentID must be an integer of at least 1' } });
  });
  const editor = await openPyHslForm(page, writes);
  await editor.getByRole('combobox', { name: 'Protocol' }).fill('Champions');
  await page.getByRole('option', { name: /Champions/ }).click();
  const input = editor.getByRole('spinbutton', { name: 'ExperimentID' });
  const refusal = editor.getByText('ExperimentID must be an integer of at least 1', { exact: true });
  await expect(input).toBeVisible();
  await expect(refusal).toBeVisible();
  expect(checks[0].parameters).toEqual({});

  await input.fill('0');
  await expect.poll(() => checks.at(-1)?.parameters.experiment_id).toBe(0);
  await expect(refusal).toBeVisible();
  await editor.getByRole('button', { name: 'Create schedule', exact: true }).click();
  await expect(editor.getByText('Choose a protocol')).toBeVisible();
  expect(writes).toEqual([]);
  await expect(input).toHaveValue('0');

  await input.fill('42');
  try {
    await expect.poll(() => checks.at(-1)?.parameters.experiment_id).toBe(42);
    await expect(refusal).toHaveCount(0);
    await editor.getByRole('button', { name: 'Create schedule', exact: true }).click();
    await expect(editor.getByText('Choose a protocol')).toBeVisible();
    expect(writes).toEqual([]);
  } finally {
    releaseValidation();
  }
  await expect(input).toHaveValue('43');
  await editor.getByRole('button', { name: 'Create schedule', exact: true }).click();
  await expect.poll(() => writes.length).toBe(1);
  expect(writes[0]).toMatchObject({ runner: 'pyhsl', protocol_id: 'champions', parameters: { experiment_id: 43 }, mode: 'simulation' });
  await expect(editor.getByText('Fixture keeps this draft open.', { exact: true })).toBeVisible();

  const checksBeforeClear = checks.length;
  await input.fill('');
  await expect(input).toHaveValue('');
  await editor.getByRole('button', { name: 'Create schedule', exact: true }).click();
  await expect(editor.getByText('Choose a protocol')).toBeVisible();
  expect(writes).toHaveLength(1);
  await expect.poll(() => checks.length).toBeGreaterThan(checksBeforeClear);
  expect(checks.at(-1).parameters).toEqual({ experiment_id: null });
  await expect(refusal).toBeVisible();
  await expect(input).toHaveValue('');
  await editor.getByRole('button', { name: 'Create schedule', exact: true }).click();
  expect(writes).toHaveLength(1);
  const accepted = page.waitForResponse(response => response.url().endsWith('/api/pyhsl/validate') && response.status() === 200);
  await input.fill('44');
  await accepted;
  await expect.poll(() => checks.at(-1)?.parameters.experiment_id).toBe(44);
  await expect(refusal).toHaveCount(0);
  await editor.getByRole('button', { name: 'Create schedule', exact: true }).click();
  await expect.poll(() => writes.length).toBe(2);
  expect(writes[1].parameters).toEqual({ experiment_id: 44 });
});

test('an unreadable list or a refused protocol shows the reason and nothing is saved', async ({ page }) => {
  await signIn(page);
  const writes: unknown[] = [];
  let listUp = false;
  await page.route('**/api/pyhsl/protocols', route => listUp
    ? route.fulfill({ json: protocols })
    : route.fulfill({ status: 503, json: { detail: 'PyHSL is not running' } }));
  await page.route('**/api/pyhsl/validate', route => route.fulfill({ status: 400, json: { detail: 'Water Transfer needs its lab folder; nothing was started' } }));
  const editor = await openPyHslForm(page, writes);

  await expect(editor.getByText('PyHSL is not running')).toBeVisible();
  listUp = true;
  await editor.getByRole('button', { name: 'Retry' }).click();
  await editor.getByRole('combobox', { name: 'Protocol' }).fill('water');
  await page.getByRole('option', { name: /Water Transfer/ }).click();
  await expect(editor.getByRole('group', { name: 'Mode' }).getByRole('button')).toHaveText(['Simulation', 'Real']);
  await expect(editor.getByText('Water Transfer needs its lab folder', { exact: false })).toBeVisible();
  await editor.getByRole('button', { name: 'Create schedule', exact: true }).click();
  await expect(editor.getByText('Choose a protocol')).toBeVisible();
  expect(writes).toEqual([]);
});

/** Run Control as the page sees it through RobotControl's relays; each reply can be changed mid-test. */
async function runControl(page: Page) {
  const fake = {
    script: stub as string | null,
    deckUp: true,
    states: { [runId]: { run_id: runId, status: 'waiting_for_next', revision: 1 }, [otherRun]: { run_id: otherRun, status: 'running', revision: 9 } } as Record<string, object | null>,
    // Steps in the run, or null for a PyHSL without short readings.
    operations: 2 as number | null,
    asked: [] as number[],
    // Each short reading served is numbered, so a lost or doubled one shows.
    replies: 0,
    short: [] as number[],
    deckReads: 0,
    scriptReads: 0,
    report: '<h1>Fixture report</h1><script>parent.document.title = "escaped"</script>' as string | null,
    // Run Control as RobotControl's monitor last read it; the page follows its active run without ?run=.
    status: { state: 'running', reason: null, run: { run_id: runId, status: 'waiting_for_next' } as object | null,
      reviews: { known: true, blocked: false, run_ids: [] } } as Record<string, unknown>,
  };
  await page.route('**/api/pyhsl/status', route => route.fulfill({ json: { ...fake.status, checked_at: new Date().toISOString() } }));
  await page.route('**/api/pyhsl/monitor.js', route => {
    fake.scriptReads += 1;
    return fake.script ? route.fulfill({ contentType: 'text/plain', body: fake.script })
      : route.fulfill({ status: 502, json: { detail: 'PyHSL returned HTTP 404' } });
  });
  await page.route('**/api/pyhsl/deck', route => {
    fake.deckReads += 1;
    return fake.deckUp ? route.fulfill({ json: { layout: 'lab-deck', model: { labware: {} }, geometry: { labware: {} } } })
      : route.fulfill({ status: 504, json: { detail: 'PyHSL did not answer in time' } });
  });
  await page.route(/\/api\/pyhsl\/runs\/[^/]+\/monitor/, route => {
    const url = new URL(route.request().url());
    const state = fake.states[url.pathname.split('/').at(-2)!];
    const after = Number(url.searchParams.get('after'));
    fake.asked.push(after);
    if (!state) return route.fulfill({ status: 503, json: { detail: 'PyHSL is unreachable' } });
    if (fake.operations === null) return route.fulfill({ json: state });
    const reply = ++fake.replies;
    if (after) fake.short.push(reply);
    return route.fulfill({ json: { ...state, after, operation_count: fake.operations, reply } });
  });
  await page.route('**/api/pyhsl/runs/*/report', route => fake.report
    ? route.fulfill({ contentType: 'text/html', body: fake.report })
    : route.fulfill({ status: 502, json: { detail: 'Run Control report is too large' } }));
  return fake;
}

const view = (page: Page) => page.frameLocator('iframe[title="Run view"]');
/** The app scrolls only inside `main`; the Run page must fit it. */
const pageScrolls = (page: Page) => page.locator('main').evaluate(main => main.scrollHeight > main.clientHeight);

test('the Run page shows PyHSL\'s view in a sealed frame with the bodies unchanged, and follows the theme', async ({ page }) => {
  await signIn(page);
  await runControl(page);
  await page.goto(`/pyhsl?run=${runId}`);
  await expect(page.getByRole('heading', { name: 'PyHSL run' })).toBeVisible();
  await expect(view(page).getByText(/Stub view · waiting_for_next · light · deck lab-deck/)).toBeVisible();
  await expect(page.locator('iframe[title="Run view"]')).toHaveAttribute('sandbox', 'allow-scripts');
  await expect(view(page).locator('#origin')).toHaveText('origin null');
  expect(JSON.parse(await view(page).locator('#first').innerText())).toEqual({
    deck: { layout: 'lab-deck', model: { labware: {} }, geometry: { labware: {} } },
    state: { run_id: runId, status: 'waiting_for_next', revision: 1, after: 0, operation_count: 2, reply: 1 },
    theme: 'light', connected: true });
  for (const name of ['Stop', 'Pause', 'Next', 'Show report']) await expect(page.getByRole('button', { name, exact: true })).toHaveCount(0);

  await page.getByRole('button', { name: 'Appearance', exact: true }).click();
  await page.getByRole('menuitemradio', { name: 'Dark', exact: true }).click();
  await expect(view(page).getByText(/· dark ·/)).toBeVisible();
});

test('the Run page reads the deck once per run, redraws each reading and keeps the last one when Run Control is gone', async ({ page }) => {
  await signIn(page);
  const fake = await runControl(page);
  await page.goto(`/pyhsl?run=${runId}`);
  await expect(view(page).getByText(/Stub view · waiting_for_next ·/)).toBeVisible();

  fake.states[runId] = { run_id: runId, status: 'running', revision: 2 };
  await expect(view(page).getByText(/Stub view · running ·/)).toBeVisible({ timeout: 15000 });
  expect(fake.deckReads).toBe(1);

  fake.states[runId] = null;
  await expect(page.getByText(/PyHSL not reachable since \d\d:\d\d/)).toBeVisible({ timeout: 15000 });
  await expect(view(page).getByText(/Stub view · running ·/)).toBeVisible();

  await page.goto(`/pyhsl?run=${otherRun}`);
  await expect(view(page).getByText(/Stub view · running ·/)).toBeVisible();
  expect(fake.deckReads).toBe(2);
});

const messages = async (page: Page): Promise<string[]> => JSON.parse(await view(page).locator('#log').innerText());
const WHOLE = 'connected state theme';
const READING = 'connected reading theme';

test('after one whole run the page sends short readings, and a whole run again only when one is needed', async ({ page }) => {
  await signIn(page);
  const fake = await runControl(page);
  await page.clock.install();
  fake.states[runId] = { run_id: runId, status: 'running', revision: 1 };
  await page.goto(`/pyhsl?run=${runId}`);
  await expect.poll(async () => (await messages(page)).filter(m => m === READING).length, { timeout: 6000 }).toBeGreaterThanOrEqual(2);
  expect((await messages(page))[0]).toBe('connected deck state theme');
  expect(fake.asked.slice(0, 3)).toEqual([0, 2, 2]);
  fake.operations = 5;
  await expect.poll(() => fake.asked.at(-1), { timeout: 6000 }).toBe(5);
  expect(fake.asked.filter(after => after === 0)).toHaveLength(1);

  fake.states[runId] = null;
  await expect.poll(async () => (await messages(page)).at(-1), { timeout: 6000 }).toBe('connected theme gone');
  const before = (await messages(page)).length;
  await page.getByRole('button', { name: 'Appearance', exact: true }).click();
  await page.getByRole('menuitemradio', { name: 'Dark', exact: true }).click();
  await expect.poll(async () => (await messages(page)).length).toBeGreaterThan(before);
  expect((await messages(page)).slice(before).every(m => m === 'connected theme gone')).toBe(true);
  fake.states[runId] = { run_id: runId, status: 'running', revision: 2 };
  await expect.poll(async () => (await messages(page)).at(-1), { timeout: 6000 }).toBe(READING);
  // Every short reading served reaches the view once, in order.
  const delivered: number[] = JSON.parse(await view(page).locator('#ids').innerText());
  expect(delivered).toEqual(fake.short.slice(0, delivered.length));
  expect(delivered.length).toBeGreaterThanOrEqual(fake.short.length - 1);

  // The view cannot add a reading to what it holds: it gets a whole run, without the deck again.
  fake.states[runId] = { run_id: runId, status: 'running', revision: 3, resync: true };
  await expect.poll(async () => (await messages(page)).filter(m => m === WHOLE).length, { timeout: 8000 }).toBe(1);
  await expect.poll(async () => (await messages(page)).at(-1), { timeout: 6000 }).toBe(READING);
  expect(fake.asked.filter(after => after === 0)).toHaveLength(2);
  expect(JSON.parse(await view(page).locator('#whole').innerText())).toMatchObject({ revision: 3, after: 0 });
  fake.states[runId] = { run_id: runId, status: 'running', revision: 4 };

  await page.locator('iframe[title="Run view"]').evaluate((frame: HTMLIFrameElement) => { frame.srcdoc += ' '; });
  await expect.poll(async () => (await messages(page))[0], { timeout: 8000 }).toBe('connected deck state theme');
  expect(JSON.parse(await view(page).locator('#first').innerText()).state).toMatchObject({ revision: 4, after: 0 });
  expect(fake.asked.filter(after => after === 0)).toHaveLength(3);
  expect(fake.deckReads).toBe(1);

  fake.states[runId] = { run_id: runId, status: 'completed', revision: 5 };
  await expect(view(page).getByText(/Stub view · completed ·/)).toBeVisible({ timeout: 6000 });
  const reads = fake.asked.length;
  await page.waitForTimeout(5000);
  expect(fake.asked.length).toBe(reads);
  await page.clock.fastForward(30000);
  await expect.poll(() => fake.asked.length).toBe(reads + 1);
});

test('a PyHSL without short readings gets the whole run and the deck every 5 s', async ({ page }) => {
  await signIn(page);
  const fake = await runControl(page);
  fake.operations = null;
  fake.states[runId] = { run_id: runId, status: 'running', revision: 1 };
  await page.goto(`/pyhsl?run=${runId}`);
  await expect(view(page).getByText(/Stub view · running ·/)).toBeVisible();
  await page.waitForTimeout(3500);
  expect(fake.asked).toEqual([0]);
  await expect.poll(async () => (await messages(page)).length, { timeout: 6000 }).toBeGreaterThanOrEqual(2);
  expect(new Set(await messages(page))).toEqual(new Set(['deck state theme']));
  expect(fake.asked).toEqual([0, 0]);
  expect(fake.deckReads).toBe(1);
});

test('a failed script or deck read says "Run view not shown" in the view\'s place, and the view returns without a reload', async ({ page }) => {
  await signIn(page);
  const fake = await runControl(page);
  fake.script = null;
  await page.goto(`/pyhsl?run=${runId}`);
  await expect(page.getByRole('alert')).toHaveText('Run view not shown: PyHSL returned HTTP 404');
  // The script is asked for again with the next reading; Run Control failing is not RobotControl's connection failing.
  await expect.poll(() => fake.scriptReads, { timeout: 15000 }).toBeGreaterThanOrEqual(2);
  await expect(page.getByText('Connection to RobotControl lost')).toHaveCount(0);
  fake.script = stub;
  await expect(view(page).getByText(/Stub view ·/)).toBeVisible({ timeout: 15000 });

  fake.deckUp = false;
  const reads = fake.deckReads;
  await page.reload();
  await expect(page.getByRole('alert')).toHaveText('Run view not shown: PyHSL did not answer in time');
  fake.deckUp = true;
  await expect(view(page).getByText(/Stub view ·/)).toBeVisible({ timeout: 15000 });
  expect(fake.deckReads - reads).toBe(2);
  // Nothing reached the view while the deck failed, so the run was still asked for as a whole.
  expect((await messages(page))[0]).toBe('connected deck state theme');
});

test('an ended run offers Show report, and the report runs no script', async ({ page }) => {
  await signIn(page);
  const fake = await runControl(page);
  fake.states[runId] = { run_id: runId, status: 'completed', revision: 40 };
  await page.goto(`/pyhsl?run=${runId}`);
  await expect(view(page).getByText(/Stub view · completed ·/)).toBeVisible();
  await page.getByRole('button', { name: 'Show report', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Report' });
  await expect(dialog.frameLocator('iframe[title="PyHSL report"]').getByRole('heading', { name: 'Fixture report' })).toBeVisible();
  await expect(dialog.locator('iframe[title="PyHSL report"]')).toHaveAttribute('sandbox', '');
  await expect(page).not.toHaveTitle('escaped');
});

test('without a run the page says why, and before the first reading the view says Loading', async ({ page }) => {
  await signIn(page);
  const fake = await runControl(page);
  for (const [state, text] of [['running', 'No run is active.'], ['not_running', 'PyHSL is not running.'], ['unknown', 'PyHSL state is unknown.']]) {
    fake.status = { ...fake.status, state, run: null };
    await page.goto('/pyhsl');
    await expect(page.getByText(text, { exact: true })).toBeVisible();
  }

  fake.states[runId] = null;
  await page.goto(`/pyhsl?run=${runId}`);
  await expect(page.getByText('Loading', { exact: true })).toBeVisible();
  await expect(page.getByText('PyHSL not reachable.', { exact: true })).toBeVisible();
  expect(fake.deckReads).toBe(0);
  expect(await pageScrolls(page)).toBe(false);
});

test('the page follows the active run in place, reads its deck, and a warning never makes it scroll', async ({ page }) => {
  await signIn(page);
  const fake = await runControl(page);
  await page.goto('/pyhsl');
  await expect(view(page).getByText(/Stub view · waiting_for_next ·/)).toBeVisible();
  expect(await pageScrolls(page)).toBe(false);

  // The next scheduled run starts; the status is read every 15 s and the page changes run without a reload.
  fake.status = { ...fake.status, run: { run_id: otherRun, status: 'running' } };
  await expect(view(page).getByText(/Stub view · running ·/)).toBeVisible({ timeout: 25000 });
  expect(fake.deckReads).toBe(2);

  fake.states[otherRun] = null;
  await expect(page.getByText(/PyHSL not reachable since \d\d:\d\d/)).toBeVisible({ timeout: 15000 });
  await expect.poll(() => pageScrolls(page)).toBe(false);
});

test('with no run going the last run stays marked ended, and leaves when PyHSL closes', async ({ page }) => {
  await signIn(page);
  const fake = await runControl(page);
  fake.status = { ...fake.status, state: 'running', run: null, last_run: { run_id: runId, status: 'completed' } };
  fake.states[runId] = { run_id: runId, status: 'completed', revision: 40 };
  await page.goto('/pyhsl');
  await expect(view(page).getByText(/Stub view · completed ·/)).toBeVisible();
  await expect(page.getByRole('button', { name: 'Show report', exact: true })).toBeVisible();

  fake.status = { ...fake.status, state: 'not_running', last_run: null };
  await expect(page.getByText('PyHSL is not running.', { exact: true })).toBeVisible({ timeout: 25000 });
  await expect(page.getByRole('button', { name: 'Show report', exact: true })).toHaveCount(0);
});

test('a report that cannot be read says why', async ({ page }) => {
  await signIn(page);
  const fake = await runControl(page);
  fake.states[runId] = { run_id: runId, status: 'failed', revision: 12 };
  fake.report = null;
  await page.goto(`/pyhsl?run=${runId}`);
  await page.getByRole('button', { name: 'Show report', exact: true }).click();
  await expect(page.getByText('Run Control report is too large')).toBeVisible();
  await expect(page.getByRole('dialog', { name: 'Report' })).toHaveCount(0);
});
