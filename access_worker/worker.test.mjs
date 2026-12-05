// Local request boundary checks: scoped credentials, signed owner assertions,
// spam/challenges, approval/removal, retries, paged events, concurrent group edits.
// D1 is real in-memory SQLite; every external HTTP call is faked.
import test from 'node:test';
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { readFileSync } from 'node:fs';
import { generateKeyPairSync, createSign } from 'node:crypto';
import { createWorker, ApprovalCoordinator } from './worker.mjs';

const { privateKey, publicKey } = generateKeyPairSync('rsa', { modulusLength: 2048 });
const jwk = { ...publicKey.export({ format: 'jwk' }), kid: 'owner-key' };
function token(changes = {}, key = privateKey, kid = jwk.kid) {
  const data = [Buffer.from(JSON.stringify({ alg: 'RS256', kid })).toString('base64url'),
    Buffer.from(JSON.stringify({ iss: 'https://worker-test.cloudflareaccess.com', aud: 'owner-aud',
      email: 'owner@example.com', sub: 'owner-sub', exp: Date.now() / 1000 + 600, ...changes })).toString('base64url')].join('.');
  return data + '.' + createSign('RSA-SHA256').update(data).sign(key).toString('base64url');
}

function fixture(t) {
  const sqlite = new DatabaseSync(':memory:');
  sqlite.exec(readFileSync(new URL('./schema.sql', import.meta.url), 'utf8'));
  t.after(() => sqlite.close());
  function prepare(sql) {
    let params = [];
    const command = {
      bind(...values) { params = values; return command; },
      async first() { return sqlite.prepare(sql).get(...params) ?? null; },
      async all() { return { results: sqlite.prepare(sql).all(...params) }; },
      async run() { return sqlite.prepare(sql).run(...params); },
    };
    return command;
  }
  const state = { group: { name: 'Approved emails', include: [], exclude: [], require: [] },
    calls: [], challenge: true, failGroup: false, failRevoke: false, keys: [jwk] };
  const env = {
    DB: { prepare, async batch(commands) {
      sqlite.exec('BEGIN');
      try { const result = []; for (const command of commands) result.push(await command.run()); sqlite.exec('COMMIT'); return result; }
      catch (error) { sqlite.exec('ROLLBACK'); throw error; }
    } },
    ROBOTCONTROL_KEY: 'worker-test-key', TURNSTILE_SECRET: 'fake-secret', TURNSTILE_SITE_KEY: 'public-site-key',
    TEAM_DOMAIN: 'worker-test.cloudflareaccess.com', OWNER_AUDIENCE: 'owner-aud', OWNER_EMAIL: 'owner@example.com',
    ACCOUNT_ID: 'account', GROUP_ID: 'group', ACCESS_API_TOKEN: 'fake-api-token',
    ROBOTCONTROL_URL: 'https://robotcontrol.example.com',
    ASSETS: { fetch: async request => new Response(new URL(request.url).pathname) },
  };
  const coordinator = new ApprovalCoordinator({}, env);
  env.APPROVALS = { idFromName: name => name, get: () => coordinator };
  async function external(url, options = {}) {
    state.calls.push([url, options]);
    if (url.endsWith('/cdn-cgi/access/certs')) return Response.json({ keys: state.keys });
    if (url.includes('/turnstile/')) return Response.json({ success: state.challenge, hostname: 'access.example.com', action: 'access-request' });
    assert.equal(options.headers.Authorization, 'Bearer fake-api-token');
    if (url.endsWith('/groups/group')) {
      if (state.failGroup) return Response.json({ success: false }, { status: 503 });
      if (options.method === 'PUT') state.group = JSON.parse(options.body);
      return Response.json({ success: true, result: state.group });
    }
    if (url.endsWith('/organizations/revoke_user')) {
      assert.equal(options.method, 'POST');
      if (state.failRevoke) return Response.json({ success: false }, { status: 503 });
      return Response.json({ success: true, result: {} });
    }
    throw new Error('Unexpected external call: ' + url);
  }
  t.mock.method(globalThis, 'fetch', external);
  const worker = createWorker(external);
  async function call(path, method = 'GET', value, role = 'public', extra = {}) {
    const headers = { 'Content-Type': 'application/json', ...extra };
    if (role === 'machine') headers.Authorization = 'Bearer worker-test-key';
    if (role === 'public') headers['CF-Connecting-IP'] ??= '203.0.113.5';
    if (role === 'owner') {
      headers['Cf-Access-Jwt-Assertion'] = token();
      headers.Origin = 'https://access.example.com';
      headers['X-Requested-With'] = 'RobotControl';
    }
    return worker.fetch(new Request('https://access.example.com' + path, {
      method, headers, body: value === undefined ? undefined : JSON.stringify(value),
    }), env);
  }
  const submit = (email = 'alice@example.com', role = 'machine', values = {}) => call('/requests', 'POST', { name: 'Alice', email, turnstile_token: 'fake-challenge', ...values }, role);
  return { env, state, sqlite, call, submit };
}

test('limited key only submits and reads changes, never lists or administers', async t => {
  const s = fixture(t);
  assert.equal((await s.submit()).status, 202);
  assert.equal((await s.call('/changes?since=0', 'GET', undefined, 'machine')).status, 200);
  for (const path of ['/approve', '/approve/requests']) assert.equal((await s.call(path, 'GET', undefined, 'machine')).status, 403);
  for (const action of ['approve', 'remove']) assert.equal((await s.call(`/approve/requests/1/${action}`, 'POST', {}, 'machine')).status, 403);
  assert.equal((await s.call('/changes')).status, 401);
  assert.equal((await s.call('/changes?since=no', 'GET', undefined, 'machine')).status, 400);
  assert.equal((await s.call('/requests', 'POST', {}, 'public', { Authorization: 'Bearer wrong' })).status, 401);
  assert.equal(s.state.calls.length, 0);
});

test('changes reports one stable epoch for a database and a new epoch after rebuild', async t => {
  const s = fixture(t);
  const read = async since => (await s.call(`/changes?since=${since}`, 'GET', undefined, 'machine')).json();
  const [first, second] = await Promise.all([read(0), read(10)]);
  assert.match(first.db_epoch, /^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$/);
  assert.equal(second.db_epoch, first.db_epoch);
  assert.equal(second.cursor, 10);
  s.sqlite.exec('DROP TABLE access_state');
  s.sqlite.exec(readFileSync(new URL('./schema.sql', import.meta.url), 'utf8'));
  const rebuilt = await read(10);
  assert.notEqual(rebuilt.db_epoch, first.db_epoch);
  assert.equal((await read(0)).db_epoch, rebuilt.db_epoch);
});

test('public request validates Turnstile and limits each address without granting access', async t => {
  const s = fixture(t);
  s.state.challenge = false;
  assert.equal((await s.submit('alice@example.com', 'public')).status, 403);
  assert.equal(s.sqlite.prepare('SELECT count(*) AS n FROM requests').get().n, 0);
  s.state.challenge = true;
  assert.equal((await s.submit('Alice@Example.com', 'public', { sub: 'untrusted' })).status, 202);
  assert.equal(s.sqlite.prepare('SELECT * FROM requests').get().sub, '');
  for (let i = 0; i < 3; i++) assert.equal((await s.submit('alice@example.com', 'public')).status, 202);
  assert.equal((await s.submit('alice@example.com', 'public')).status, 429);
  assert.equal(s.sqlite.prepare('SELECT status FROM requests').get().status, 'waiting');
  assert.equal(s.state.group.include.length, 0);
  assert.equal((await s.call('/requests', 'POST', { email: 'bad', name: 'A' })).status, 400);
});

test('owner assertion must have valid signature, expiry, audience, issuer and email', async t => {
  const s = fixture(t);
  assert.equal((await s.call('/approve')).status, 403);
  for (const claims of [{ exp: 1 }, { aud: 'wrong' }, { iss: 'https://wrong.example.com' }, { email: 'other@example.com' }]) {
    assert.equal((await s.call('/approve', 'GET', undefined, 'public', { 'Cf-Access-Jwt-Assertion': token(claims) })).status, 403);
  }
  const other = generateKeyPairSync('rsa', { modulusLength: 2048 });
  assert.equal((await s.call('/approve', 'GET', undefined, 'public', { 'Cf-Access-Jwt-Assertion': token({}, other.privateKey) })).status, 403);
  assert.equal((await s.call('/approve', 'GET', undefined, 'owner')).status, 200);
  assert.equal((await s.call('/approve/requests/1/approve', 'POST', {}, 'public', { 'Cf-Access-Jwt-Assertion': token(), Origin: 'https://evil.example.com' })).status, 403);
});

test('static pages and sign-in destination are served independently of API data', async t => {
  const s = fixture(t);
  assert.equal(await (await s.call('/')).text(), '/form.html');
  assert.equal(await (await s.call('/approve', 'GET', undefined, 'owner')).text(), '/approve.html');
  assert.equal((await s.call('/sign-in')).headers.get('location'), s.env.ROBOTCONTROL_URL + '/');
  assert.equal((await (await s.call('/form-config')).json()).turnstile_action, 'access-request');
});

test('both pages can load their shared stylesheet through the Worker', async t => {
  const s = fixture(t);
  const style = await s.call('/style.css');
  assert.equal(style.status, 200);
  assert.equal(style.headers.get('X-Content-Type-Options'), 'nosniff');
  assert.equal(await style.text(), '/style.css');
});

test('approve and remove update Access, revoke sessions and emit idempotent events', async t => {
  const s = fixture(t);
  await s.submit();
  assert.equal((await s.call('/approve/requests/1/approve', 'POST', {}, 'owner')).status, 200);
  assert.deepEqual(s.state.group.include, [{ email: { email: 'alice@example.com' } }]);
  await s.call('/approve/requests/1/approve', 'POST', {}, 'owner');
  assert.equal(s.sqlite.prepare('SELECT count(*) AS n FROM changes').get().n, 1);
  assert.equal((await s.call('/approve/requests/1/remove', 'POST', {}, 'owner')).status, 200);
  assert.equal(s.state.group.include.length, 0);
  const revoke = s.state.calls.find(([url]) => url.endsWith('/organizations/revoke_user'));
  assert.deepEqual(JSON.parse(revoke[1].body), { email: 'alice@example.com' });
  const feed = await (await s.call('/changes?since=0', 'GET', undefined, 'machine')).json();
  assert.deepEqual(feed.events.map(e => e.kind), ['approved', 'removed']);
  assert.equal(feed.cursor, 2);
  assert.equal(feed.has_more, false);
  await s.call('/approve/requests/1/remove', 'POST', {}, 'owner');
  assert.equal(s.sqlite.prepare('SELECT count(*) AS n FROM changes').get().n, 2);
});

test('Access failures remain retryable and removal event precedes revocation', async t => {
  const s = fixture(t);
  await s.submit();
  s.state.failGroup = true;
  assert.equal((await s.call('/approve/requests/1/approve', 'POST', {}, 'owner')).status, 502);
  assert.equal(s.sqlite.prepare('SELECT count(*) AS n FROM changes').get().n, 0);
  s.state.failGroup = false;
  await s.call('/approve/requests/1/approve', 'POST', {}, 'owner');
  s.state.failRevoke = true;
  assert.equal((await s.call('/approve/requests/1/remove', 'POST', {}, 'owner')).status, 502);
  assert.equal(s.sqlite.prepare('SELECT status FROM requests').get().status, 'removing');
  assert.equal(s.sqlite.prepare("SELECT count(*) AS n FROM changes WHERE kind='removed'").get().n, 1);
  s.state.failRevoke = false;
  assert.equal((await s.call('/approve/requests/1/remove', 'POST', {}, 'owner')).status, 200);
  assert.equal(s.sqlite.prepare("SELECT count(*) AS n FROM changes WHERE kind='removed'").get().n, 1);
});

test('concurrent approvals preserve both emails and relink identity is explicit', async t => {
  const s = fixture(t);
  await s.submit('alice@example.com');
  await s.submit('bob@example.com');
  const results = await Promise.all([1, 2].map(id => s.call(`/approve/requests/${id}/approve`, 'POST', {}, 'owner')));
  assert.deepEqual(results.map(r => r.status), [200, 200]);
  assert.deepEqual(s.state.group.include.map(rule => rule.email.email).sort(), ['alice@example.com', 'bob@example.com']);
  await s.submit('alice@example.com', 'machine', { sub: 'replacement-sub' });
  await s.call('/approve/requests/3/approve', 'POST', {}, 'owner');
  assert.equal(s.sqlite.prepare('SELECT sub FROM changes ORDER BY id DESC LIMIT 1').get().sub, 'replacement-sub');
});

test('changes feed pages are ordered and preserve an empty cursor', async t => {
  const s = fixture(t);
  const insert = s.sqlite.prepare("INSERT INTO changes(kind,email,time) VALUES('approved',?,?)");
  for (let i = 0; i < 205; i++) insert.run(`user${i}@example.com`, '2026-12-02T00:00:00Z');
  const first = await (await s.call('/changes?since=0', 'GET', undefined, 'machine')).json();
  assert.equal(first.events.length, 200);
  assert.equal(first.has_more, true);
  const next = await (await s.call('/changes?since=200', 'GET', undefined, 'machine')).json();
  assert.equal(next.events.length, 5);
  assert.equal(next.cursor, 205);
  assert.equal(next.has_more, false);
});

test('rotated owner key is fetched once on an unknown kid', async t => {
  const s = fixture(t);
  const fresh = generateKeyPairSync('rsa', { modulusLength: 2048 });
  s.state.keys = [{ ...fresh.publicKey.export({ format: 'jwk' }), kid: 'rotated-owner' }];
  const headers = { 'Cf-Access-Jwt-Assertion': token({}, fresh.privateKey, 'rotated-owner') };
  assert.equal((await s.call('/approve', 'GET', undefined, 'public', headers)).status, 200);
  assert.equal(s.state.calls.filter(([url]) => url.endsWith('/cdn-cgi/access/certs')).length, 1);
});

test('correcting an email back to an approved address can request approval again', async t => {
  const s = fixture(t);
  await s.submit();
  await s.call('/approve/requests/1/approve', 'POST', {}, 'owner');
  await s.submit('alice@example.com', 'public', { requires_approval: true, name: 'Forged name' });
  assert.equal(s.sqlite.prepare('SELECT status FROM requests').get().status, 'approved');
  assert.equal(s.sqlite.prepare('SELECT name FROM requests').get().name, 'Alice');
  await s.submit('alice@example.com', 'machine', { requires_approval: true });
  assert.equal(s.sqlite.prepare('SELECT status FROM requests').get().status, 'waiting');
  await s.call('/approve/requests/1/approve', 'POST', {}, 'owner');
  assert.equal(s.sqlite.prepare("SELECT count(*) AS n FROM changes WHERE kind='approved'").get().n, 2);
});
