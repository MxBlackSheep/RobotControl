// Request JSON and Access group administration. The two pages are static assets.
const json = (value, status = 200) => Response.json(value, { status, headers: {
  'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
}});
const fail = (status, message) => { throw Object.assign(new Error(message), { status }); };
const emailOf = value => {
  if (typeof value !== 'string' || value.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim())) fail(400, 'Invalid email');
  return value.trim().toLowerCase();
};
const text = (value, max, required = false) => {
  if (typeof value !== 'string' || value.length > max || (required && !value.trim())) fail(400, 'Invalid request field');
  return value.trim();
};

async function equalSecret(a, b) {
  if (!a || !b) return false;
  const encode = new TextEncoder();
  const hashes = await Promise.all([a, b].map(v => crypto.subtle.digest('SHA-256', encode.encode(v))));
  const left = new Uint8Array(hashes[0]), right = new Uint8Array(hashes[1]);
  let difference = 0;
  for (let i = 0; i < left.length; i++) difference |= left[i] ^ right[i];
  return difference === 0;
}

async function body(request) {
  if (Number(request.headers.get('content-length')) > 16384) fail(413, 'Request too large');
  const raw = await request.text();
  if (new TextEncoder().encode(raw).length > 16384) fail(413, 'Request too large');
  try {
    const value = request.headers.get('content-type')?.includes('application/json') ? JSON.parse(raw) : Object.fromEntries(new URLSearchParams(raw));
    if (!value || typeof value !== 'object' || Array.isArray(value)) fail(400, 'Invalid request');
    return value;
  } catch { fail(400, 'Invalid request'); }
}

const decode64 = value => Uint8Array.from(atob(value.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
const parse64 = value => JSON.parse(new TextDecoder().decode(decode64(value)));
const keyCache = new Map();

export async function verifyOwner(request, env, fetcher = fetch) {
  try {
    if (!/^[a-zA-Z0-9-]+\.cloudflareaccess\.com$/.test(env.TEAM_DOMAIN) || !env.OWNER_AUDIENCE || !env.OWNER_EMAIL) fail(403, 'Owner sign-in required');
    const token = request.headers.get('Cf-Access-Jwt-Assertion');
    if (!token || token.length > 16384) fail(403, 'Owner sign-in required');
    const parts = token.split('.');
    if (parts.length !== 3) fail(403, 'Owner sign-in required');
    const header = parse64(parts[0]), claims = parse64(parts[1]);
    if (header.alg !== 'RS256' || typeof header.kid !== 'string') fail(403, 'Owner sign-in required');
    let cached = keyCache.get(env.TEAM_DOMAIN);
    if (!cached || cached.expires < Date.now() || !cached.keys.some(k => k.kid === header.kid)) {
      const reply = await fetcher(`https://${env.TEAM_DOMAIN}/cdn-cgi/access/certs`);
      if (!reply.ok) fail(403, 'Owner sign-in required');
      cached = { keys: (await reply.json()).keys, expires: Date.now() + 3600000 };
      keyCache.set(env.TEAM_DOMAIN, cached);
    }
    const jwk = cached.keys.find(k => k.kid === header.kid);
    if (!jwk || jwk.kty !== 'RSA') fail(403, 'Owner sign-in required');
    const key = await crypto.subtle.importKey('jwk', jwk, { name: 'RSASSA-PKCS1-v1_5', hash: 'SHA-256' }, false, ['verify']);
    const valid = await crypto.subtle.verify('RSASSA-PKCS1-v1_5', key, decode64(parts[2]), new TextEncoder().encode(parts.slice(0, 2).join('.')));
    const now = Date.now() / 1000;
    if (!valid || claims.iss !== `https://${env.TEAM_DOMAIN}` || !Number.isFinite(claims.exp) || claims.exp <= now ||
        (claims.nbf !== undefined && (!Number.isFinite(claims.nbf) || claims.nbf > now)) ||
        !(Array.isArray(claims.aud) ? claims.aud : [claims.aud]).includes(env.OWNER_AUDIENCE) ||
        !claims.sub || emailOf(claims.email) !== emailOf(env.OWNER_EMAIL)) fail(403, 'Owner sign-in required');
    return claims;
  } catch { fail(403, 'Owner sign-in required'); }
}

export function createWorker(fetcher = (...args) => fetch(...args)) {
  return { async fetch(request, env) {
    try {
      const url = new URL(request.url), path = url.pathname;
      const credential = request.headers.get('authorization');
      const machine = await equalSecret(credential, env.ROBOTCONTROL_KEY ? `Bearer ${env.ROBOTCONTROL_KEY}` : '');
      // An invalid submitted machine key never falls through to the public form.
      if (credential && !machine) fail(401, 'Invalid credential');
      if (path === '/requests' && request.method === 'POST') {
        const value = await body(request), email = emailOf(value.email);
        const name = text(value.name ?? value.username ?? '', 100, true);
        const note = text(value.note ?? '', 2000);
        const username = machine && value.username ? text(value.username, 100) : null;
        const sub = machine && value.sub ? text(value.sub, 256, true) : '';
        const needsApproval = machine && value.requires_approval === true ? 1 : 0;
        if (!machine) {
          const address = request.headers.get('cf-connecting-ip');
          if (!address) fail(400, 'Client address unavailable');
          const window = Math.floor(Date.now() / 60000);
          await env.DB.prepare('DELETE FROM rate_limits WHERE window < ?').bind(window - 1).run();
          const limit = await env.DB.prepare(`INSERT INTO rate_limits(address,window,count) VALUES(?,?,1)
            ON CONFLICT(address) DO UPDATE SET count=CASE WHEN window=excluded.window THEN count+1 ELSE 1 END, window=excluded.window RETURNING count`).bind(address, window).first();
          if (limit.count > 5) fail(429, 'Too many requests');
          const challenge = text(value['cf-turnstile-response'] ?? value.turnstile_token ?? '', 2048, true);
          const response = await fetcher('https://challenges.cloudflare.com/turnstile/v0/siteverify', {
            method: 'POST', body: new URLSearchParams({ secret: env.TURNSTILE_SECRET, response: challenge, remoteip: address }),
          });
          const result = response.ok && await response.json();
          if (!result.success || result.hostname !== url.hostname || result.action !== 'access-request') fail(403, 'Challenge refused');
        }
        const now = new Date().toISOString();
        await env.DB.prepare(`INSERT INTO requests(email,name,username,note,source,sub,requested_at,updated_at) VALUES(?,?,?,?,?,?,?,?)
          ON CONFLICT(email,sub) DO UPDATE SET name=excluded.name, username=COALESCE(excluded.username,requests.username),
          note=excluded.note, updated_at=excluded.updated_at,
          status=CASE WHEN ? OR requests.status='removed' THEN 'waiting' ELSE requests.status END
          WHERE requests.status IN ('waiting','removed') OR (? AND requests.status='approved')`).bind(email, name, username, note, machine ? 'lab_pc' : 'public', sub, now, now, needsApproval, needsApproval).run();
        return json({ status: 'waiting' }, 202);
      }
      if (path === '/changes' && request.method === 'GET') {
        if (!machine) fail(401, 'Credential required');
        const since = url.searchParams.get('since') ?? '0';
        if (!/^\d{1,15}$/.test(since)) fail(400, 'Invalid cursor');
        // Read the epoch and page from the same database snapshot, including an empty page.
        const page = () => env.DB.prepare(`
          SELECT access_state.db_epoch, changes.* FROM access_state
          LEFT JOIN changes ON changes.id>?
          WHERE access_state.id=1 ORDER BY changes.id LIMIT 201
        `).bind(Number(since)).all();
        let { results: rows } = await page();
        if (!rows.length) {
          await env.DB.prepare('INSERT OR IGNORE INTO access_state(id, db_epoch) VALUES(1, ?)').bind(crypto.randomUUID()).run();
          ({ results: rows } = await page());
        }
        const db_epoch = rows[0].db_epoch;
        const events = rows[0].id === null ? [] : rows.slice(0, 200).map(({ db_epoch, ...event }) => event);
        return json({ db_epoch, events, cursor: events.at(-1)?.id ?? Number(since), has_more: rows.length > 200 });
      }
      if (path === '/form-config' && request.method === 'GET') return json({ turnstile_site_key: env.TURNSTILE_SITE_KEY, turnstile_action: 'access-request' });
      if (path === '/sign-in' && request.method === 'GET') {
        const target = new URL(env.ROBOTCONTROL_URL);
        if (target.protocol !== 'https:' || target.username || target.password) fail(503, 'Sign-in address unavailable');
        return Response.redirect(target.href, 302);
      }
      if (path === '/approve' || path.startsWith('/approve/')) {
        if (machine) fail(403, 'Owner sign-in required');
        await verifyOwner(request, env, fetcher);
        if (request.method !== 'GET') {
          if (request.headers.get('origin') !== url.origin || request.headers.get('x-requested-with') !== 'RobotControl') fail(403, 'Request origin refused');
        }
        if (path === '/approve' && request.method === 'GET') return staticPage(env, request, '/approve.html');
        return env.APPROVALS.get(env.APPROVALS.idFromName('access-group')).fetch(request);
      }
      if (path === '/' && request.method === 'GET') return staticPage(env, request, '/form.html');
      if (path === '/style.css' && request.method === 'GET') return staticPage(env, request, '/style.css');
      fail(404, 'Not found');
    } catch (error) {
      return json({ error: error.status ? error.message : 'Service unavailable' }, error.status ?? 503);
    }
  }};
}

async function staticPage(env, request, path) {
  if (!env.ASSETS) return json({ error: 'Page not installed' }, 503);
  const response = await env.ASSETS.fetch(new Request(new URL(path, request.url)));
  const headers = new Headers(response.headers);
  headers.set('Cache-Control', 'no-store');
  headers.set('X-Content-Type-Options', 'nosniff');
  headers.set('X-Frame-Options', 'DENY');
  return new Response(response.body, { status: response.status, headers });
}

export class ApprovalCoordinator {
  constructor(state, env) { this.env = env; this.tail = Promise.resolve(); }
  fetch(request) {
    // One named Durable Object owns the group's read/modify/write sequence.
    const result = this.tail.then(() => this.handle(request));
    this.tail = result.catch(() => {});
    return result;
  }
  async api(path, method = 'GET', data) {
    const response = await fetch(`https://api.cloudflare.com/client/v4/accounts/${this.env.ACCOUNT_ID}/access/${path}`, {
      method, headers: { Authorization: `Bearer ${this.env.ACCESS_API_TOKEN}`, 'Content-Type': 'application/json' },
      body: data === undefined ? undefined : JSON.stringify(data),
    });
    const reply = await response.json();
    if (!response.ok || !reply.success) fail(502, 'Access update failed; retry this action');
    return reply.result;
  }
  async group(email, approve) {
    const group = await this.api(`groups/${this.env.GROUP_ID}`);
    // The owner dedicates one group to approved emails. Refuse unexpected rules.
    if (!Array.isArray(group.include) || group.include.some(rule => !rule.email || Object.keys(rule).length !== 1)) fail(409, 'Access group is not an email list');
    const include = group.include.filter(rule => emailOf(rule.email.email) !== email);
    if (approve) include.push({ email: { email } });
    await this.api(`groups/${this.env.GROUP_ID}`, 'PUT', { name: group.name, include, exclude: group.exclude ?? [], require: group.require ?? [] });
  }
  async handle(request) {
    try {
      const url = new URL(request.url);
      if (url.pathname === '/approve/requests' && request.method === 'GET') {
        const rows = await this.env.DB.prepare('SELECT * FROM requests ORDER BY updated_at DESC, id DESC').all();
        return json({ requests: rows.results });
      }
      const match = /^\/approve\/requests\/(\d+)\/(approve|remove)$/.exec(url.pathname);
      if (!match || request.method !== 'POST') fail(404, 'Not found');
      const row = await this.env.DB.prepare('SELECT * FROM requests WHERE id=?').bind(Number(match[1])).first();
      if (!row) fail(404, 'Request not found');
      const approve = match[2] === 'approve', now = new Date().toISOString();
      if (approve && row.status === 'approved') return json({ status: 'approved', id: row.id });
      if (!approve && row.status === 'removed') return json({ status: 'removed', id: row.id });
      if (approve) {
        await this.group(row.email, true);
        await this.env.DB.batch([
          this.env.DB.prepare("UPDATE requests SET status='approved', updated_at=? WHERE id=?").bind(now, row.id),
          this.env.DB.prepare("INSERT INTO changes(kind,email,username,sub,time) VALUES('approved',?,?,?,?)").bind(row.email, row.username, row.sub || null, now),
        ]);
      } else {
        // Record removal first, so local views close even if the Access API is down.
        // 'removing' remains retryable until both the group and session revocation succeed.
        if (row.status !== 'removing') await this.env.DB.batch([
          this.env.DB.prepare("UPDATE requests SET status='removing', updated_at=? WHERE email=?").bind(now, row.email),
          this.env.DB.prepare("INSERT INTO changes(kind,email,username,sub,time) VALUES('removed',?,?,NULL,?)").bind(row.email, row.username, now),
        ]);
        await this.group(row.email, false);
        await this.api('organizations/revoke_user', 'POST', { email: row.email });
        await this.env.DB.prepare("UPDATE requests SET status='removed', updated_at=? WHERE email=?").bind(now, row.email).run();
      }
      return json({ id: row.id, status: approve ? 'approved' : 'removed' });
    } catch (error) {
      return json({ error: error.status ? error.message : 'Service unavailable' }, error.status ?? 503);
    }
  }
}

export default createWorker();
