import { test, expect } from '@playwright/test';
import { signIn } from './sign-in';
import { mkdirSync } from 'node:fs';

/** Failure cases for the Database pages and the database connections in Admin settings:
 * - One viewer database is shown; switching it clears the previous table and leaves Restore
 *   separate. The retired "Schedule preparation" setup does not return (schedules use a
 *   database step instead).
 * - Changing a parent choice clears its dependent choices; labels stay readable on phones.
 * - A failed account creation explains the reason (for example a name conflict), keeps
 *   non-secret settings and clears administrator credentials.
 * - A SQL administrator task acts on another account than the one named (the administrator's user
 *   name replaces it), Remove deletes the SQL account without being asked, or a new password that
 *   is shown once is lost to Escape or a click outside (server side:
 *   backend/e2e/database_account_help_check.py).
 * - Several operations in the Tools list each show their own inputs without submitting changes.
 * - Certificate trust is remembered only for the exact server after a successful save.
 * - Assign connections (one dialog, from Admin settings and Packages): the Reading
 *   connection offers an operation account or the Writing connection a read-only one; a save
 *   sends anything but the declared aliases and the writing connection; a failed save closes
 *   the dialog or loses the selection.
 * - A remote administrator (e.g. through the tunnel) sees local-only sections or requests
 *   them, or is not told those sections exist on the RobotControl computer.
 * - A saved draft under review (review_reason) hides its chip or reason, cannot be removed, or
 *   hides the other drafts; one whose file reads as JSON does not open in Edit (Resume); an
 *   unreadable one or one from the removed report wizard offers Resume (server side:
 *   backend/e2e/stored_data_check.py).
 * Server-side cases are in backend/e2e/database_workspace_check.py.
 * - An undeclared package shows Needs review and its recovery reason; import review
 *   permits installation but explains that the package cannot run.
 * - An incompatible package stays visible as Needs newer RobotControl; inspection
 *   explains the required/current versions and disables installation.
 */
const evidence = process.env.ROBOTCONTROL_E2E_EVIDENCE || '../test-output/database-workspace-verification';
async function login(page: any) {
  await signIn(page);
  await page.route('**/api/auth/me', (route: any) => route.fulfill({ json: { success: true, data: { user_id: 'viewer-admin', username: 'Fixture', role: 'admin', session: { is_local: true } } } }));
}

test('Needs newer RobotControl remains visible and disables installation', async ({ page }) => {
  await login(page);
  const reason = 'Requires RobotControl 1.0.0 or later. This computer has 1.0.0b2.';
  const pkg = { id: 'plate-report', name: 'Plate report', version: '1.0.0', sha256: 'a', running: 0,
    libraries: [], tools: [{ id: 'plate-report', name: 'Plate report', kind: 'report' }],
    min_robotcontrol_version: '1.0.0', state: 'needs_newer', reason };
  let installations = 0;
  await page.route('**/api/database/tools/packages', r => {
    if (r.request().method() === 'POST') installations++;
    return r.fulfill({ json: [pkg] });
  });
  await page.route('**/api/database/tools/drafts', r => r.fulfill({ json: [] }));
  await page.route('**/api/database/tools/packages/inspect', r => r.fulfill({ json: {
    package: pkg, sha256: 'b', current_version: null, current_sha256: '', running: 0, changelog: '',
  } }));
  await page.goto('/database?section=packages');
  const row = page.getByRole('button', { name: 'Details for Plate report', exact: true });
  await expect(row).toBeVisible();
  await expect(row).toContainText('Needs newer RobotControl');
  await expect(row).not.toContainText('Installed');
  await row.click();
  await expect(page.getByText(reason, { exact: true })).toBeVisible();
  await page.locator('input[type=file]').setInputFiles({ name: 'newer.zip', mimeType: 'application/zip', buffer: Buffer.from('fixture') });
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByText(reason, { exact: true })).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Install package', exact: true })).toBeDisabled();
  expect(installations).toBe(0);
});

test('Needs review row explains undeclared installation and recovery', async ({ page }) => {
  await login(page);
  const reason = 'Needs review: this package does not declare its RobotControl version. Import a copy that declares min_robotcontrol_version.';
  const pkg = { id: 'plate-report', name: 'Plate report', version: '1.0.0', sha256: 'a', running: 0,
    libraries: [], tools: [{ id: 'plate-report', name: 'Plate report', kind: 'report' }],
    state: 'needs_review', reason };
  let installations = 0;
  await page.route('**/api/database/tools/packages', r => {
    if (r.request().method() === 'POST') installations++;
    return r.fulfill({ json: [pkg] });
  });
  await page.route('**/api/database/tools/drafts', r => r.fulfill({ json: [] }));
  await page.route('**/api/database/tools/packages/inspect', r => r.fulfill({ json: {
    package: pkg, sha256: 'b', current_version: null, current_sha256: '', running: 0, changelog: '',
  } }));
  await page.goto('/database?section=packages');
  const row = page.getByRole('button', { name: 'Details for Plate report', exact: true });
  await expect(row).toBeVisible();
  await expect(row).toContainText('Needs review');
  await expect(row).not.toContainText('Installed');
  await row.click();
  await expect(page.getByText(reason, { exact: true })).toBeVisible();
  await page.locator('input[type=file]').setInputFiles({ name: 'undeclared.zip', mimeType: 'application/zip', buffer: Buffer.from('fixture') });
  const dialog = page.getByRole('dialog');

  await expect(dialog.getByText('This package will install as Needs review. It cannot run until you import a copy that declares min_robotcontrol_version.', { exact: true })).toBeVisible();
  await expect(dialog.getByRole('button', { name: 'Install package', exact: true })).toBeEnabled();
  expect(installations).toBe(0);
});

test('simplified settings show one viewer and no scheduling adapter setup', async ({page}) => {
  mkdirSync(evidence,{recursive:true}); await login(page);
  await page.route('**/api/database/tools/viewer-sources', r => r.fulfill({json:[{id:'primary',name:'Lab results',database:'EvoYeast',revision:'1'}]}));
  await page.route('**/api/database/tables?*', r => r.fulfill({json:{success:true,data:{table_details:[{name:'[dbo].[Experiments]'}]}}}));
  await page.goto('/database');
  await expect(page.getByText('Lab results · EvoYeast',{exact:true})).toBeVisible();
  await expect(page.getByRole('combobox',{name:'Database connection'})).toHaveCount(0);
  await page.screenshot({path:`${evidence}/viewer.png`});
  await page.goto('/admin?section=settings');
  await expect(page.getByRole('heading',{name:'Used by',exact:true})).toBeVisible();
  await expect(page.getByRole('heading',{name:'Schedule preparation'})).toHaveCount(0);
  await page.screenshot({path:`${evidence}/settings.png`,fullPage:true});
});

test('a remote administrator is told which sections need the RobotControl computer', async ({page}) => {
  mkdirSync(evidence,{recursive:true});
  await signIn(page);
  // The app reads data.session.is_local (backend/api/auth.py); without it, 127.0.0.1 counts as local.
  await page.route('**/api/auth/me', r => r.fulfill({ json: { success: true, data: { user_id: 'viewer-admin', username: 'Fixture', role: 'admin', session: { is_local: false } } } }));
  const localOnlyRequests: string[] = [];
  await page.route('**/api/database/tools/{packages,sources}**', r => { localOnlyRequests.push(r.request().url()); return r.abort(); });
  await page.goto('/database?section=packages');
  const tabs = page.getByRole('tablist', { name: 'Database sections' });
  await expect(page.getByText('On the RobotControl computer only: Packages.')).toBeVisible();
  await expect(tabs.getByRole('tab', { name: 'Packages' })).toHaveCount(0);
  for (const name of ['Tools', 'Backups']) await expect(tabs.getByRole('tab', { name })).toBeVisible();
  expect(localOnlyRequests).toEqual([]);
  await page.screenshot({path:`${evidence}/remote-admin.png`});
});

test('simplified dependent choices clear children and use friendly labels on phone', async ({page}) => {
  mkdirSync(evidence,{recursive:true}); await login(page);
  await page.route('**/api/database/tools/catalogue?kind=report',r => r.fulfill({json:[{id:'plate-export',name:'Plate export',kind:'report',inputs:[
    {name:'experiment_id',label:'Experiment',type:'choice',required:true,choices:['Yeast','Bacteria']},
    {name:'plate_id',label:'Plate',type:'lookup',required:true,choices:[],lookup:{parameters:['experiment_id'],value_type:'integer'}}]}]}));
  await page.route('**/api/database/tools/catalogue?kind=operation',r => r.fulfill({json:[]}));
  await page.route('**/api/database/tools/reports/plate-export/choices/plate_id',r => r.fulfill({json:{options:[{value:11,label:'Growth plate'}],has_more:false}}));
  await page.goto('/database?section=tools');
  await page.getByRole('list',{name:'Reports'}).getByRole('button',{name:'Plate export'}).click();
  await expect(page.getByText('Choose Experiment first.',{exact:true})).toBeVisible();
  await page.getByRole('combobox',{name:'Experiment'}).click(); await page.getByRole('option',{name:'Yeast',exact:true}).click();
  await page.getByRole('combobox',{name:'Plate',exact:true}).click(); await page.getByRole('option',{name:'Growth plate · 11'}).click();
  await page.getByRole('combobox',{name:'Experiment'}).click(); await page.getByRole('option',{name:'Bacteria',exact:true}).click();
  await expect(page.getByRole('combobox',{name:'Plate',exact:true})).toHaveValue('');
  await expect(page.getByRole('listbox')).toHaveCount(0);
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.screenshot({path:`${evidence}/dependent-phone.png`,animations:'disabled'});
});

test('a SQL administrator task acts on the named account only, and Remove keeps the SQL account unless asked', async ({ page }) => {
  await login(page);
  const reader = { id: 'reader', name: 'Plate reader', server: 'LOCALHOST\HAMILTON', database: 'EvoYeast', username: 'lab_reader', driver: 'ODBC Driver 17 for SQL Server', trust_certificate: false, access: 'read', revision: 'saved-1' };
  const sent: { method: string; path: string; body: any }[] = [];
  await page.route('**/api/database/tools/sources**', route => {
    const request = route.request(), path = new URL(request.url()).pathname.split('/tools/')[1];
    // A password change saves a new revision, which the next task must send.
    if (request.method() === 'GET') return route.fulfill({ json: [{ ...reader, revision: sent.some(r => r.path.endsWith('/password')) ? 'saved-2' : 'saved-1' }] });
    sent.push({ method: request.method(), path, body: request.postDataJSON() });
    if (path === 'sources') return route.fulfill({ status: 400, json: { detail: "SQL Server refused the sign-in as 'lab_reader'.", cause: 'sign_in_refused' } });
    if (path === 'sources/access/diagnose') return route.fulfill({ json: { found: true, message: 'This account is disabled.' } });
    if (path === 'sources/reader/password') return route.fulfill({ json: { saved: false, password: 'new-fixture-secret', message: 'The password changed. RobotControl did not save it.' } });
    return route.fulfill({ json: { message: 'Connection removed.' } });
  });
  await page.goto('/admin?section=settings');
  await page.getByRole('button', { name: 'Manage connections', exact: true }).click();
  const signInAsAdministrator = async () => {
    await page.getByLabel('SQL administrator', { exact: true }).fill('fixture-admin');
    await page.getByLabel('Administrator password', { exact: true }).fill('fixture-secret');
  };
  await page.getByRole('button', { name: 'Edit', exact: true }).click();
  await page.getByRole('button', { name: 'Check and save', exact: true }).click();
  await page.getByRole('button', { name: 'Find out why', exact: true }).click();
  await signInAsAdministrator();
  const why = page.getByRole('dialog', { name: 'Find out why the sign-in failed' });
  await why.getByRole('button', { name: 'Find out why', exact: true }).click();
  await expect(why.getByRole('alert')).toContainText('This account is disabled.');
  expect(sent.at(-1)!.body).toMatchObject({ username: 'lab_reader', authority: { username: 'fixture-admin' } });
  await why.getByRole('button', { name: 'Done', exact: true }).click();

  // An unsaved edit never changes which account the administrator task names.
  await page.getByLabel('Account', { exact: true }).fill('other_reader');
  await page.getByRole('button', { name: 'Change password', exact: true }).click();
  const change = page.getByRole('dialog', { name: 'Change password · lab_reader' });
  await signInAsAdministrator();
  await change.getByRole('button', { name: 'Change password', exact: true }).click();
  await expect(change).toContainText('RobotControl did not save it.');
  expect(sent.at(-1)!.body).toMatchObject({ revision: 'saved-1' });
  // The only copy of the new password: Escape and a click outside must not discard it.
  await page.keyboard.press('Escape');
  await page.mouse.click(5, 5);
  await expect(change.getByText('new-fixture-secret')).toBeVisible();
  await change.getByRole('button', { name: 'Done', exact: true }).click();

  const remove = page.getByRole('dialog', { name: 'Remove Plate reader?' });
  await page.getByRole('button', { name: 'Remove', exact: true }).click();
  await remove.getByRole('button', { name: 'Remove', exact: true }).click();
  await expect(remove).toBeHidden();
  expect(sent.at(-1)).toMatchObject({ method: 'DELETE', body: null });
  await page.getByRole('button', { name: 'Remove', exact: true }).click();
  await remove.getByRole('checkbox', { name: /Also delete the account/ }).check();
  await signInAsAdministrator();
  await remove.getByRole('button', { name: 'Remove and delete account', exact: true }).click();
  await expect(remove).toBeHidden();
  expect(sent.at(-1)).toMatchObject({ method: 'DELETE', body: { drop_login: true, username: 'fixture-admin', revision: 'saved-2' } });
});

test('account setup explains a name conflict and retains settings without credentials', async ({ page }) => {
  mkdirSync(evidence, { recursive: true }); await login(page);
  await page.route('**/api/database/tools/sources/access/create', route => route.fulfill({ status: 400, json: {
    detail: "SQL login 'Hamilton' already exists. Choose a new name, such as RobotControl_ReadOnly. Existing logins are not changed.",
  } }));
  await page.goto('/admin?section=settings');
  await page.getByRole('button', { name: 'Manage connections', exact: true }).click();
  await page.getByRole('combobox', { name: 'Account setup' }).click();
  await page.getByRole('option', { name: 'Create read-only account', exact: true }).click();
  await page.getByLabel('Name', { exact: true }).fill('ShouLab-ReadOnly');
  await page.getByLabel('Server', { exact: true }).fill('LOCALHOST\\HAMILTON');
  await page.getByRole('textbox', { name: 'Database', exact: true }).fill('EvoYeast');
  await page.getByLabel('New account name', { exact: true }).fill('Hamilton');
  await expect(page.getByText('A new SQL login, e.g. RobotControl_ReadOnly. Do not enter an existing administrator login.')).toBeVisible();
  await page.getByRole('button', { name: 'Review access', exact: true }).click();
  await page.getByLabel('SQL administrator', { exact: true }).fill('fixture-admin');
  await page.getByLabel('Administrator password', { exact: true }).fill('fixture-secret');
  await page.getByLabel("Use RobotControl's Windows account").check();
  await page.getByRole('button', { name: 'Create account', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText("SQL login 'Hamilton' already exists");
  await expect(page.getByLabel('Name', { exact: true })).toHaveValue('ShouLab-ReadOnly');
  await expect(page.getByLabel('New account name', { exact: true })).toHaveValue('Hamilton');
  expect(await page.evaluate(() => localStorage.getItem('database-certificate-trust'))).toBeNull();
  await page.screenshot({ path: `${evidence}/account-conflict-desktop.png` });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: `${evidence}/account-conflict-phone.png` });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
  await page.getByLabel('New account name', { exact: true }).fill('RobotControl_ReadOnly');
  await page.getByRole('button', { name: 'Review access', exact: true }).click();
  await expect(page.getByLabel("Use RobotControl's Windows account")).not.toBeChecked();
  await expect(page.getByLabel('SQL administrator', { exact: true })).toHaveValue('');
  await expect(page.getByLabel('Administrator password', { exact: true })).toHaveValue('');
});

test('switching viewer database clears the previous table and leaves restore separate', async ({ page }) => {
  await login(page);
  const profiles=[{id:'a',name:'Lab A',server:'SQL-A',database:'ResultsA'}, {id:'b',name:'Lab B',server:'SQL-B',database:'ResultsB'}];
  let current='a';
  await page.route('**/api/database/tools/viewer-sources', r => r.fulfill({json:profiles.filter(x => x.id===current)}));
  await page.route('**/api/database/tools/sources', r => r.fulfill({json:profiles}));
  await page.route('**/api/database/tools/viewer-source', r => {current=r.request().postDataJSON().source_id; return r.fulfill({json:profiles.filter(x => x.id===current)});});
  await page.route('**/api/database/tables?*', route => route.fulfill({ json: { success: true, data: { table_details: [{ name: new URL(route.request().url()).searchParams.get('source_id') === 'a' ? '[dbo].[Samples]' : '[other].[Readings]' }] } } }));
  await page.route('**/api/database/tables/*?*', route => route.fulfill({ json: { success: true, data: { columns: ['value'], rows: [{ value: 'Sample A' }], total_count: 1 } } }));
  await page.goto('/database');
  await page.getByRole('button', { name: '[dbo].[Samples]', exact: false }).click();
  await expect(page.getByText('Sample A', { exact: true })).toBeVisible();
  await page.goto('/admin?section=settings');
  const usedBy = page.getByRole('region', { name: 'Used by' });
  await usedBy.getByRole('button', { name: 'Change', exact: true }).click();
  await page.getByRole('combobox', { name: 'Viewer database' }).click();
  await page.getByRole('option', { name: 'Lab B · ResultsB' }).click();
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Save', exact: true })).toHaveCount(0);
  await expect(usedBy.getByRole('button', { name: 'Change', exact: true })).toBeVisible();
  await page.goto('/database');
  await expect(page.getByRole('button', { name: '[other].[Readings]', exact: false })).toBeVisible();
  await expect(page.getByText('Sample A', { exact: true })).toHaveCount(0);
  await expect(page.getByRole('listbox')).toHaveCount(0);
  await page.screenshot({ path: `${evidence}/viewer-target.png`, animations: 'disabled', fullPage: true });
  await page.goto('/database?section=restore');
  await expect(page.getByRole('combobox', { name: 'Database connection' })).toHaveCount(0);
});


test('multiple operation choices show their own inputs without submitting changes', async ({ page }) => {
  await login(page);
  await page.route('**/api/database/tools/catalogue?kind=operation', route => route.fulfill({ json: [
    { id: 'fixture-a', name: 'Archive experiment', kind: 'operation', package_version: '1.0.0', target: 'Disposable lab', inputs: [{ name: 'id', label: 'Experiment ID', type: 'integer', required: true, choices: [] }] },
    { id: 'fixture-b', name: 'Update plate note', kind: 'operation', package_version: '1.0.0', target: 'Disposable lab', inputs: [{ name: 'plate', label: 'Plate ID', type: 'integer', required: true, choices: [] }, { name: 'note', label: 'Note', type: 'text', required: true, choices: [] }] },
  ] }));
  await page.route('**/api/database/tools/catalogue?kind=report', route => route.fulfill({ json: [] }));
  let executions = 0;
  page.on('request', r => { if (r.method() === 'POST' && r.url().includes('/operations/')) executions++; });
  await page.goto('/database?section=tools');
  const operations = page.getByRole('list', { name: 'Operations' });
  await operations.getByRole('button', { name: 'Archive experiment' }).click();
  await page.getByRole('spinbutton', { name: 'Experiment ID', exact: false }).fill('42');
  await page.screenshot({ path: `${evidence}/multiple-operations.png`, animations: 'disabled' });
  await operations.getByRole('button', { name: 'Update plate note' }).click();
  await expect(page.getByRole('spinbutton', { name: 'Plate ID', exact: false })).toHaveValue('');
  await expect(page.getByRole('textbox', { name: 'Note', exact: false })).toBeVisible();
  await expect(page.getByRole('spinbutton', { name: 'Experiment ID', exact: false })).toHaveCount(0);
  expect(executions).toBe(0);
});


test('certificate trust is remembered only for a successfully saved exact server', async ({ page }) => {
  await login(page);
  await page.route('**/api/database/tools/sources', route => route.request().method() === 'POST'
    ? route.fulfill({ json: { message: 'Fixture connection saved.' } }) : route.continue());
  await page.goto('/admin?section=settings');
  await page.getByRole('button', { name: 'Manage connections', exact: true }).click();
  for (const [label, value] of [['Name','Fixture'],['Server','LAB-SQL'],['Database','Results'],['Account','reader'],['Password','fixture-only']])
    await page.getByRole('dialog').getByLabel(label, { exact: true }).fill(value);
  await page.getByLabel('Trust server certificate', { exact: true }).check();
  await page.getByRole('button', { name: 'Check and save', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Fixture connection saved.');
  await page.getByLabel('Server', { exact: true }).fill('LAB-SQL');
  await expect(page.getByLabel('Trust server certificate', { exact: true })).toBeChecked();
  await page.getByLabel('Server', { exact: true }).fill('ANOTHER-LAB');
  await expect(page.getByLabel('Trust server certificate', { exact: true })).not.toBeChecked();
});

test('assigning package connections offers matching accounts and saves only declared aliases', async ({ page }) => {
  mkdirSync(evidence, { recursive: true }); await login(page);
  const profiles = [{ id: 'reader', name: 'Lab reader', database: 'EvoYeast', access: 'read' }, { id: 'writer', name: 'Lab writer', database: 'EvoYeast', access: 'operation' }];
  const packages = [{ id: 'delete-experiment', name: 'Delete Experiment', version: '1.0.0', sha256: 'a', min_robotcontrol_version: '1.0.0b1', state: 'ready', reason: '', running: 0, libraries: [], tools: [{ id: 'delete-experiment', name: 'Delete Experiment', kind: 'operation' }] },
    { id: 'plate-report', name: 'Plate report', version: '1.0.0', sha256: 'b', min_robotcontrol_version: '1.0.0b1', state: 'ready', reason: '', running: 0, libraries: [], tools: [{ id: 'plate-report', name: 'Plate report', kind: 'report' }] }];
  // 'retired' is a stale alias from an earlier version; it must not be sent back.
  const bindings: Record<string, any> = { 'delete-experiment': { aliases: ['primary'], mappings: { retired: 'reader' }, has_operation: true, operation_source: null },
    'plate-report': { aliases: ['plates', 'results'], mappings: {}, has_operation: false, operation_source: null },
    experiments: { aliases: [], mappings: {}, has_operation: true, operation_source: null } };
  const saved: any[] = [];
  await page.route('**/api/database/tools/sources', r => r.fulfill({ json: profiles }));
  await page.route('**/api/database/tools/viewer-sources', r => r.fulfill({ json: [] }));
  await page.route('**/api/database/tools/drafts', r => r.fulfill({ json: [] }));
  await page.route('**/api/database/tools/packages', r => r.fulfill({ json: packages }));
  await page.route('**/api/database/tools/packages/*/sources', r => {
    const id = r.request().url().split('/packages/')[1].split('/')[0];
    if (r.request().method() === 'GET') return r.fulfill({ json: bindings[id] });
    saved.push(r.request().postDataJSON());
    return saved.length === 1 ? r.fulfill({ status: 409, json: { detail: 'Package is running. Wait until it finishes.' } }) : r.fulfill({ json: { message: 'Connections assigned.' } });
  });
  await page.goto('/admin?section=settings');
  await expect(page.getByText('Reading connection · plates: Not configured · Reading connection · results: Not configured', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Assign', exact: true }).first().click();
  const dialog = page.getByRole('dialog', { name: 'Assign connections — Delete Experiment' });
  const reading = dialog.getByRole('combobox', { name: /^Reading connection(?! ·)/ }) // a select's name also carries its value;
  const writing = dialog.getByRole('combobox', { name: /^Writing connection/ });
  await reading.click();
  await expect(page.getByRole('option')).toHaveText(['Lab reader · EvoYeast']);
  await page.getByRole('option', { name: 'Lab reader · EvoYeast' }).click();
  await writing.click();
  await expect(page.getByRole('option')).toHaveText(['Not configured', 'Lab writer · EvoYeast']);
  await page.getByRole('option', { name: 'Lab writer · EvoYeast' }).click();
  for (const [width, height] of [[1440, 900], [390, 844]]) for (const scheme of ['light', 'dark'] as const) {
    await page.setViewportSize({ width, height }); await page.emulateMedia({ colorScheme: scheme });
    await page.screenshot({ path: `${evidence}/assign-connections-${width}-${scheme}.png`, animations: 'disabled' });
  }
  await page.emulateMedia({ colorScheme: 'light' }); await page.setViewportSize({ width: 1440, height: 900 });
  await dialog.getByRole('button', { name: 'Save connections', exact: true }).click();
  await expect(dialog.getByRole('alert')).toContainText('Package is running.');
  await expect(reading).toHaveText('Lab reader · EvoYeast');
  await expect(writing).toHaveText('Lab writer · EvoYeast');
  await dialog.getByRole('button', { name: 'Save connections', exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await page.goto('/database?section=packages');
  await page.getByRole('button', { name: 'Details for Plate report', exact: true }).click();
  await page.getByRole('button', { name: 'More', exact: true }).click();
  await page.getByRole('menuitem', { name: 'Connections', exact: true }).click();
  const plates = page.getByRole('dialog', { name: 'Assign connections — Plate report' });
  await expect(plates.getByRole('combobox')).toHaveCount(2);
  await expect(plates.getByRole('combobox', { name: /^Writing connection/ })).toHaveCount(0);
  for (const alias of ['plates', 'results']) {
    await plates.getByRole('combobox', { name: new RegExp(`^Reading connection · ${alias}`) }).click();
    await page.getByRole('option', { name: 'Lab reader · EvoYeast' }).click();
  }
  await page.screenshot({ path: `${evidence}/assign-connections-aliases.png`, animations: 'disabled' });
  await plates.getByRole('button', { name: 'Save connections', exact: true }).click();
  await expect(plates).toHaveCount(0);
  expect(saved).toEqual([{ mappings: { primary: 'reader' }, operation_source: 'writer' }, { mappings: { primary: 'reader' }, operation_source: 'writer' },
    { mappings: { plates: 'reader', results: 'reader' }, operation_source: null }]);
});

test('a saved draft under review: a readable one opens in Edit, an unreadable or old wizard one offers Remove only', async ({ page }) => {
  await login(page);
  const unreadable = 'The draft file is damaged', invalid = 'The draft has no name';
  const wizard = 'This draft was made with the old report wizard, which has been removed';
  const [good, readable, broken, old] = ['a', 'c', 'b', 'e'].map(c => c.repeat(32));
  let drafts = [{ id: good, name: 'Plate summary', revision: 2, review_reason: null, openable: true },
    { id: readable, name: readable, revision: 3, review_reason: invalid, openable: true },
    { id: broken, name: broken, revision: null, review_reason: unreadable, openable: false },
    { id: old, name: 'Old wizard report', revision: 2, review_reason: wizard, openable: false }];
  const requests: string[] = [];
  await page.route('**/api/database/tools/viewer-sources', r => r.fulfill({ json: [] }));
  await page.route('**/api/database/tools/packages', r => r.fulfill({ json: [] }));
  await page.route('**/api/database/tools/drafts', r => r.fulfill({ json: drafts }));
  await page.route('**/api/database/tools/drafts/*', r => {
    const id = r.request().url().split('/drafts/')[1];
    requests.push(r.request().method() + ' ' + id);
    if (r.request().method() === 'GET') return r.fulfill({ json: { id, revision: 3, review_reason: invalid, draft: { name: '', package_id: 'growth-curve',
      version: '1.0.0', libraries: [], original: '', handler: '', sources: ['primary'], mappings: {}, inputs: [], step: 0, kind: 'report',
      definition_file: 'growth.py', files: { 'growth.py': '' } } } });
    drafts = drafts.filter(d => d.id !== broken);
    return r.fulfill({ json: { message: 'Draft removed.' } });
  });
  await page.goto('/database?section=packages');
  await page.locator('summary').filter({ hasText: 'Saved drafts' }).click();
  const row = (text: string) => page.getByText(text, { exact: true }).locator('xpath=ancestor::div[contains(@class, "MuiStack")][1]');
  await expect(row('Plate summary').getByRole('button', { name: 'Resume', exact: true })).toBeVisible();
  await expect(row(unreadable)).toContainText('Needs review');
  await expect(row(unreadable).getByRole('button', { name: 'Resume', exact: true })).toHaveCount(0);
  await expect(row(wizard)).toContainText('Needs review');
  await expect(row(wizard).getByRole('button', { name: 'Resume', exact: true })).toHaveCount(0);
  await expect(row(wizard).getByRole('button', { name: 'Remove draft', exact: true })).toBeVisible();
  await row(unreadable).getByRole('button', { name: 'Remove draft', exact: true }).click();
  await page.getByRole('dialog', { name: 'Remove draft?' }).getByRole('button', { name: 'Remove draft', exact: true }).click();
  await expect(page.getByText(unreadable, { exact: true })).toHaveCount(0);
  expect(requests).toEqual(['DELETE ' + broken]);
  await expect(row(invalid)).toContainText('Needs review');
  await row(invalid).getByRole('button', { name: 'Resume', exact: true }).click();
  await expect.poll(() => requests).toContain('GET ' + readable);
});


test('package More holds secondary actions and removal confirms and refuses an in-use package', async ({ page }) => {
  await login(page);
  let running = 0;
  let removals = 0;
  const pkg = { id: 'plate-report', name: 'Plate report', version: '1.0.0', sha256: 'a', min_robotcontrol_version: '1.0.0b1', state: 'ready', reason: '', libraries: [],
    tools: [{ id: 'plate-report', name: 'Plate report', kind: 'report' }] };
  await page.route('**/api/database/tools/packages', r => r.fulfill({ json: [{ ...pkg, running }] }));
  await page.route('**/api/database/tools/drafts', r => r.fulfill({ json: [] }));
  await page.route('**/api/database/tools/packages/plate-report', r => {
    expect(r.request().method()).toBe('DELETE');
    removals++;
    return r.fulfill({ status: 409, json: { detail: 'Package is running. Wait until it finishes.' } });
  });
  await page.goto('/database?section=packages');
  const row = page.getByRole('button', { name: 'Details for Plate report', exact: true });
  await row.click();
  await expect(row).toHaveAttribute('aria-current', 'true');
  await expect(page.getByRole('menuitem')).toHaveCount(0);
  const more = page.getByRole('button', { name: 'More', exact: true });
  await more.click();
  await expect(page.getByRole('menuitem')).toHaveText(['Edit report', 'Connections', 'History', 'Update package', 'Download package', 'Remove']);
  await page.keyboard.press('Escape');
  await expect(more).toBeFocused();
  await more.click();
  await page.getByRole('menuitem', { name: 'Remove Plate report', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Remove Plate report?', exact: true });
  await expect(dialog).toContainText("Removing deletes this package's history. Database changes already made are not undone; an older ZIP is needed to go back.");
  expect(removals).toBe(0);
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click();
  await expect(dialog).toHaveCount(0);
  expect(removals).toBe(0);
  await more.click();
  await page.getByRole('menuitem', { name: 'Remove Plate report', exact: true }).click();
  await dialog.getByRole('button', { name: 'Remove package', exact: true }).click();
  await expect(dialog.getByRole('alert')).toHaveText('Package is running. Wait until it finishes.');
  await expect(dialog).toBeVisible();
  expect(removals).toBe(1);
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click();
  await expect(row).toBeVisible();
  running = 1;
  await page.reload();
  await row.click();
  await more.click();
  for (const name of ['Update package', 'Connections', 'Remove Plate report'])
    await expect(page.getByRole('menuitem', { name, exact: true })).toBeDisabled();
  expect(removals).toBe(1);

  await test.step('narrow-screen Back keeps the package row selected and restores keyboard focus', async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/database?section=packages');
    await row.focus();
    await row.press('Enter');
    const back = page.getByRole('button', { name: 'Back to packages', exact: true });
    await back.focus();
    await back.press('Enter');
    await expect(row).toBeFocused();
    await expect(row).toHaveAttribute('aria-current', 'true');
    await page.keyboard.press('Tab');
  });
});
