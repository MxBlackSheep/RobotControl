"""Cloudflare tunnel identity, request delivery and durable approval notifications."""
import asyncio
from contextlib import suppress
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler
from uuid import UUID

import jwt
from fastapi import HTTPException, Request as HTTPRequest
from starlette.responses import HTMLResponse, JSONResponse
from starlette.websockets import WebSocket

from backend.services.auth_database import ACCESS_SETTINGS_FILENAME, AuthDatabaseMissing
from backend.templates.access_error import render_access_error
from backend.utils.data_paths import get_path_manager
from backend.utils.filesystem import replace_file
from backend.utils.secret_cipher import encrypt_secret, decrypt_secret

logger = logging.getLogger(__name__)
PENDING_IDENTITY = 'Account pending admin review. Ask a lab administrator to link or create your account.'
ACCESS_EMAIL = 'COALESCE(cloudflare_email, email)'


def _blocks_identity(block, sub):
    return block and (block['removed'] or (block['sub'] and block['sub'] != sub))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward the Worker credential to a different host.


def fetch_json(url, *, method='GET', payload=None, key=None):
    headers = {'Accept': 'application/json'}
    if key:
        headers['Authorization'] = 'Bearer ' + key
    data = None
    if payload is not None:
        headers['Content-Type'] = 'application/json'
        data = json.dumps(payload).encode()
    with build_opener(NoRedirect).open(Request(url, data=data, headers=headers, method=method), timeout=10) as response:
        return json.loads(response.read(2_000_000))


class AccessSettings:
    _lock = threading.RLock()
    fields = ('team_domain', 'application_audience', 'worker_address')

    def __init__(self, path=None):
        self.path = Path(path) if path else get_path_manager().config_path / ACCESS_SETTINGS_FILENAME

    def read(self):
        with self._lock:
            if not self.path.exists():
                return dict.fromkeys(self.fields, '')
            value = json.loads(self.path.read_text(encoding='utf-8'))
            self.validate(value)
            return value

    @staticmethod
    def validate(value):
        team = value.get('team_domain', '')
        if team and not re.fullmatch(r'[a-zA-Z0-9-]+\.cloudflareaccess\.com', team):
            raise ValueError('Enter the Cloudflare team domain without a path or scheme')
        address = value.get('worker_address', '')
        if address:
            parsed = urlsplit(address)
            if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path not in ('', '/'):
                raise ValueError('Worker address must be an HTTPS origin')
        if not isinstance(value.get('application_audience', ''), str):
            raise ValueError('Application audience must be text')

    def public(self):
        value = self.read()
        return {key: value.get(key, '') for key in self.fields} | {'has_worker_key': bool(value.get('worker_key_encrypted'))}

    def save(self, changes):
        with self._lock:
            value = self.read()
            for key in self.fields:
                if key in changes:
                    value[key] = changes[key].strip().rstrip('/')
            self.validate(value)
            if changes.get('worker_key') is not None:
                value['worker_key_encrypted'] = encrypt_secret(changes['worker_key']) if changes['worker_key'] else None
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix('.tmp')
            temporary.write_text(json.dumps(value), encoding='utf-8')
            replace_file(temporary, self.path)
            return self.public()


class AssertionVerifier:
    def __init__(self, settings, fetch_keys=fetch_json):
        self.settings, self.fetch_keys = settings, fetch_keys
        self._keys, self._source, self._fetched = {}, None, 0
        self._lock = threading.Lock()

    def verify(self, assertion):
        try:
            value = self.settings.read()
            team, audience = value['team_domain'], value['application_audience']
            if not team or not audience or not assertion or len(assertion) > 16384:
                raise ValueError('Tunnel sign-in is missing or not configured')
            header = jwt.get_unverified_header(assertion)
            if header.get('alg') != 'RS256' or not isinstance(header.get('kid'), str):
                raise ValueError('Unsupported assertion')
            with self._lock:
                if self._source != team or time.monotonic() - self._fetched > 3600 or header['kid'] not in self._keys:
                    keys = self.fetch_keys(f'https://{team}/cdn-cgi/access/certs')['keys']
                    self._keys = {key['kid']: jwt.PyJWK.from_dict(key, algorithm='RS256').key for key in keys}
                    self._source, self._fetched = team, time.monotonic()
                key = self._keys[header['kid']]
            claims = jwt.decode(assertion, key, algorithms=['RS256'], audience=audience,
                                issuer=f'https://{team}', options={'require': ['exp', 'iss', 'aud', 'sub', 'email']})
            if not isinstance(claims['sub'], str) or not claims['sub'] or len(claims['sub']) > 256:
                raise ValueError('Missing identity')
            from backend.services.auth import check_user_email
            check_user_email(claims['email'])
            claims['email'] = claims['email'].strip().lower()
            return claims
        except Exception as exc:
            raise HTTPException(403, 'Cloudflare sign-in required') from exc


class AccessAccounts:
    def __init__(self, db, settings=None, *, transport=None, mail=None):
        self.db, self.settings = db, settings or AccessSettings()
        self.transport = transport or self._worker
        self.mail = mail
        self.connections = {}
        self._poll_lock = threading.Lock()
        self._mail_lock = threading.Lock()
        self._stopping = threading.Event()

    def _worker(self, method, path, payload=None):
        value = self.settings.read()
        key = decrypt_secret(value.get('worker_key_encrypted'))
        if not value['worker_address'] or not key:
            raise ValueError('Access Worker is not configured')
        return fetch_json(value['worker_address'] + path, method=method, payload=payload, key=key)

    def request_access(self, user_id, sub=None):
        row = self.db.get_user_by_id(int(user_id))
        if not row or not row['is_active']:
            raise HTTPException(403, 'Account unavailable')
        payload = {'username': row['username'], 'name': row['username'], 'email': row['cloudflare_email'] or row['email'],
                   'source': 'lab_pc', 'requested_at': time.time(), 'sub': sub,
                   'requires_approval': bool(row['access_pending'])}
        try:
            self.transport('POST', '/requests', payload)
            state = 'asked'
        except Exception:
            logger.warning('Access request could not be sent for account %s', user_id)
            state = 'could_not_send'
        with self.db._get_connection() as conn:
            conn.execute(f'UPDATE users SET access_from_home=? WHERE id=? AND {ACCESS_EMAIL}=?',
                         (state, user_id, payload['email']))
            conn.commit()
        return {'access_from_home': state}

    def identify(self, claims):
        """Link only an unambiguous email; a changed identity needs explicit owner approval."""
        from backend.services.auth import get_auth_service
        email, sub = claims['email'], claims['sub']
        relink_id = None
        with self.db._lock, self.db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            block = conn.execute('SELECT * FROM access_blocks WHERE email=?', (email,)).fetchone()
            rows = conn.execute(f'SELECT * FROM users WHERE {ACCESS_EMAIL}=? COLLATE NOCASE', (email,)).fetchall()
            tied = conn.execute('SELECT * FROM users WHERE cloudflare_sub=?', (sub,)).fetchone()
            if len(rows) > 1 or (tied and (not rows or tied['id'] != rows[0]['id'])):
                raise HTTPException(403, 'Account link needs review')
            row = rows[0] if rows else None
            if row and not row['is_active']:
                raise HTTPException(403, 'Account unavailable')
            if _blocks_identity(block, sub):
                if row and row['cloudflare_sub'] != sub:
                    relink_id = row['id']
                else:
                    raise HTTPException(403, 'Access removed')
            elif row and row['access_pending']:
                raise HTTPException(403, 'Access approval required')
            elif row and row['cloudflare_sub'] not in (None, sub):
                relink_id = row['id']
            elif not row or conn.execute('SELECT 1 FROM access_pending_identities WHERE email=? AND sub=?',
                                         (email, sub)).fetchone():
                now = datetime.now(timezone.utc).isoformat()
                conn.execute("""
                    INSERT INTO access_pending_identities(email, sub, first_seen_at, last_seen_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(email, sub) DO UPDATE SET last_seen_at=excluded.last_seen_at
                """, (email, sub, now, now))
                conn.commit()
                raise HTTPException(403, PENDING_IDENTITY)
            else:
                conn.execute('UPDATE users SET cloudflare_sub=? WHERE id=?', (sub, row['id']))
            conn.commit()
        if relink_id:
            self.request_access(relink_id, sub=sub)
            raise HTTPException(403, 'Identity link approval required')
        current = self.db.get_user_by_id(row['id'])
        if (not current or current['cloudflare_sub'] != sub or current['access_pending']
                or (current['cloudflare_email'] or current['email']).lower() != email):
            raise HTTPException(403, 'Account unavailable')
        user = get_auth_service()._row_to_user(current)
        if user.review_reason or not user.is_active:
            raise HTTPException(403, 'Account needs review')
        return user.to_dict()

    def pending_identities(self):
        with self.db._get_connection() as conn:
            return [dict(row) for row in conn.execute('SELECT * FROM access_pending_identities ORDER BY first_seen_at, id')]

    def resolve_pending(self, pending_id, actor_id, *, user_id=None, username=None, role=None):
        from backend.services.auth import NO_LONGER_ADMIN, get_auth_service

        with self.db._lock, self.db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if not conn.execute('SELECT ' + self.db._MAKER_IS_ADMIN, (actor_id,)).fetchone()[0]:
                raise HTTPException(403, NO_LONGER_ADMIN)
            pending = conn.execute('SELECT * FROM access_pending_identities WHERE id=?', (pending_id,)).fetchone()
            if not pending:
                raise HTTPException(404, 'Pending identity not found')

            user = None
            if user_id is not None or username is not None:
                user = self._bind_pending(conn, pending, user_id, username, role)
                user = get_auth_service()._row_to_user(dict(user))
                if user.review_reason:
                    raise HTTPException(409, 'Account needs review')
            conn.execute('DELETE FROM access_pending_identities WHERE id=?', (pending_id,))
            conn.commit()
        return user.to_dict() if user else {'id': pending_id}

    def _bind_pending(self, conn, pending, user_id, username, role):
        email, sub = pending['email'], pending['sub']
        block = conn.execute('SELECT * FROM access_blocks WHERE email=?', (email,)).fetchone()
        if _blocks_identity(block, sub):
            raise HTTPException(409, 'Cloudflare access must be approved before linking this identity')
        matches = conn.execute("""
            SELECT id FROM users
            WHERE cloudflare_sub=? OR email=? COLLATE NOCASE OR cloudflare_email=? COLLATE NOCASE
        """, (sub, email, email)).fetchall()
        if any(row['id'] != user_id for row in matches):
            raise HTTPException(409, 'Cloudflare identity or email is already in use')

        now = datetime.now(timezone.utc).isoformat()
        if user_id is not None:
            user = conn.execute('SELECT * FROM users WHERE id=?', (user_id,)).fetchone()
            if not user:
                raise HTTPException(404, 'User not found')
            if not user['is_active'] or user['access_pending'] or user['cloudflare_sub'] not in (None, sub):
                raise HTTPException(409, 'Account is unavailable or already linked to a different identity')
            alias = email if email != user['email'].lower() else None
            conn.execute('UPDATE users SET cloudflare_sub=?, cloudflare_email=?, updated_at=? WHERE id=?',
                         (sub, alias, now, user_id))
        else:
            try:
                user_id = conn.execute("""
                    INSERT INTO users(username, email, password_hash, role, created_at, updated_at,
                                      cloudflare_sub, has_lab_password)
                    VALUES (?, ?, '', ?, ?, ?, ?, 0)
                """, (username, email, role, now, now, sub)).lastrowid
            except sqlite3.IntegrityError as exc:
                raise HTTPException(409, 'Username is already in use') from exc
        return conn.execute(self.db._SELECT_USER + ' WHERE id=?', (user_id,)).fetchone()

    def _apply_feed(self, start, epoch, cursor, events, *, silent):
        with self.db._lock, self.db._get_connection() as conn:
            conn.execute('BEGIN IMMEDIATE')
            state = tuple(conn.execute('SELECT cursor, db_epoch FROM access_state WHERE id=1').fetchone())
            if state != start:
                raise ValueError('Access cursor changed during sync')
            saved_cursor, saved_epoch = start
            if epoch != saved_epoch:
                # Event IDs can be reused on the new Worker database.
                conn.execute('DELETE FROM access_mail')
            covered_cursor = saved_cursor if epoch == saved_epoch else 0
            if silent and covered_cursor:
                # Restore final blocks for applied history without changing account links again.
                history = {event['email']: event for event in events if event['id'] <= covered_cursor}
                events = [*history.values(), *(event for event in events if event['id'] > covered_cursor)]
            for event in events:
                number, email = event['id'], event['email']
                sub = event.get('sub')
                if event['kind'] == 'removed':
                    conn.execute('INSERT OR REPLACE INTO access_blocks VALUES(?,?,1)', (email, None))
                    conn.execute('UPDATE access_mail SET status=\'cancelled\' WHERE email=? AND status=\'pending\'', (email,))
                elif number <= covered_cursor:
                    # A local email edit can revoke access after an earlier approval.
                    conn.execute("""
                        INSERT INTO access_blocks VALUES(?,?,0)
                        ON CONFLICT(email) DO UPDATE SET sub=excluded.sub WHERE removed=0
                    """, (email, sub))
                else:
                    conn.execute('INSERT OR REPLACE INTO access_blocks VALUES(?,?,0)', (email, sub))
                    if sub:
                        conn.execute(f'UPDATE users SET access_pending=0, cloudflare_sub=? WHERE {ACCESS_EMAIL}=? COLLATE NOCASE',
                                     (sub, email))
                    else:
                        conn.execute(f'UPDATE users SET access_pending=0 WHERE {ACCESS_EMAIL}=? COLLATE NOCASE', (email,))
                    if not silent:
                        conn.execute('INSERT OR IGNORE INTO access_mail VALUES(?,?,\'pending\')', (number, email))
            conn.execute('UPDATE access_state SET cursor=?, db_epoch=? WHERE id=1', (cursor, epoch))
            conn.commit()

    def poll(self):
        if self._read_changes() is True:
            self._send_pending()

    def _change_page(self, since):
        reply = self.transport('GET', f'/changes?since={since}')
        epoch, cursor, events, has_more = (reply[key] for key in ('db_epoch', 'cursor', 'events', 'has_more'))
        if (not isinstance(epoch, str) or str(UUID(epoch)) != epoch
                or type(cursor) is not int or not isinstance(events, list) or type(has_more) is not bool):
            raise ValueError('Invalid change feed')
        last = since
        normalized = []
        for event in events:
            number, kind, email = event['id'], event['kind'], event['email']
            sub = event.get('sub')
            if (type(number) is not int or number <= last or kind not in ('approved', 'removed')
                    or not isinstance(email, str) or '@' not in email
                    or (sub is not None and (not isinstance(sub, str) or not sub))):
                raise ValueError('Invalid change event')
            normalized.append(event | {'email': email.lower()})
            last = number
        if cursor != last or (has_more and not events):
            raise ValueError('Invalid change feed cursor')
        return epoch, cursor, normalized, has_more

    def _read_changes(self, *, resync=False):
        with self._poll_lock:
            with self.db._get_connection() as conn:
                start = tuple(conn.execute('SELECT cursor, db_epoch FROM access_state WHERE id=1').fetchone())
            for _ in range(100):
                since = 0 if resync else start[0]
                page = self._change_page(since)
                epoch, cursor, events, has_more = page
                if resync or epoch != start[1]:
                    return self._hydrate(start, self._change_page(0) if since else page)
                self._apply_feed(start, epoch, cursor, events, silent=False)
                start = (cursor, epoch)
                if not has_more:
                    return True
            return False  # Continue next minute and wait for the final page before sending mail.

    def _hydrate(self, start, first_page):
        # A failed replay leaves the last known blocks and cursor in place,
        # including after a restart.
        epoch, cursor, events, has_more = first_page
        while has_more:
            next_epoch, cursor, page, has_more = self._change_page(cursor)
            if epoch != next_epoch:
                raise ValueError('Access Worker database changed during sync')
            events.extend(page)
        if epoch == start[1] and cursor < start[0]:
            raise ValueError('Access Worker cursor moved backwards')
        self._apply_feed(start, epoch, cursor, events, silent=True)
        return {'db_epoch': epoch, 'cursor': cursor, 'synced_events': len(events)}

    def _send_pending(self):
        with self._mail_lock:
            with self.db._get_connection() as conn:
                pending = conn.execute("""
                    SELECT access_mail.*, db_epoch FROM access_mail CROSS JOIN access_state
                    WHERE status='pending' ORDER BY event_id
                """).fetchall()
            for event in pending:
                if self._stopping.is_set():
                    return
                with self.db._get_connection() as conn:
                    claimed = conn.execute("""
                        UPDATE access_mail SET status='sending' WHERE event_id=? AND status='pending'
                        AND (SELECT db_epoch FROM access_state WHERE id=1) IS ?
                    """, (event['event_id'], event['db_epoch'])).rowcount
                    conn.commit()
                if not claimed:
                    continue
                mail = self.mail
                if mail is None:
                    from backend.services.notifications import EmailNotificationService
                    mail = EmailNotificationService()
                try:
                    sent = mail.send('RobotControl access approved',
                        'Your RobotControl access is approved. Sign in at ' + self.settings.read()['worker_address'] + '/sign-in.',
                        to=[event['email']], message_id=f"<access-approved-{event['db_epoch']}-{event['event_id']}@robotcontrol>", attempts=1, timeout_seconds=10)
                except Exception:
                    # The sender normally returns False. An unexpected exception may
                    # follow submission too, so never assume it is safe to repeat.
                    sent = None
                status = 'sent' if sent else 'uncertain' if sent is None or getattr(mail, 'last_delivery_status', None) == 'unknown' else 'pending'
                with self.db._get_connection() as conn:
                    conn.execute("""
                        UPDATE access_mail SET status=? WHERE event_id=?
                        AND (SELECT db_epoch FROM access_state WHERE id=1) IS ?
                    """, (status, event['event_id'], event['db_epoch']))
                    conn.commit()

    def allowed(self, sub, email):
        with self.db._get_connection() as conn:
            row = conn.execute(f'SELECT * FROM users WHERE cloudflare_sub=? AND {ACCESS_EMAIL}=? COLLATE NOCASE',
                               (sub, email)).fetchone()
            block = conn.execute('SELECT * FROM access_blocks WHERE email=?', (email,)).fetchone()
        return bool(row and row['is_active'] and not row['access_pending'] and
                    not _blocks_identity(block, sub))

    async def poll_and_close(self, *, resync=False):
        try:
            return await asyncio.to_thread(self._read_changes, resync=resync)
        finally:
            for number, (socket, sub, email) in list(self.connections.items()):
                if not await asyncio.to_thread(self.allowed, sub, email):
                    self.connections.pop(number, None)
                    with suppress(RuntimeError):
                        await socket.close(code=4403)

    async def run(self):
        mail_task = None
        self._stopping.clear()
        try:
            while True:
                try:
                    if self.settings.read().get('worker_address') and await self.poll_and_close() is True:
                        if mail_task is None or mail_task.done():
                            if mail_task:
                                completed, mail_task = mail_task, None
                                completed.result()
                            mail_task = asyncio.create_task(asyncio.to_thread(self._send_pending))
                except Exception:
                    logger.warning('Access changes could not be checked', exc_info=True)
                await asyncio.sleep(60)
        finally:
            self._stopping.set()
            if mail_task:
                try:
                    await mail_task
                except Exception:
                    logger.exception('Approval mail delivery stopped before completion')


def _prefers_html(accept: str) -> bool:
    # Stick to JSON unless the client explicitly accepts HTML. A specific media
    # range sets a representation's quality ahead of a matching wildcard.
    preferences = {}
    for index, item in enumerate(accept.lower().split(',')):
        media_type, *parameters = item.split(';')
        quality = 1.0
        for parameter in parameters:
            name, _, value = parameter.partition('=')
            if name.strip() == 'q':
                try:
                    quality = float(value)
                except ValueError:
                    quality = 0.0
                break
        if 0 <= quality <= 1:
            media_type = media_type.strip()
            rank = (quality, -index)
            preferences[media_type] = max(rank, preferences.get(media_type, rank))

    html = preferences.get('text/html', (0, 0))
    json_rank = preferences.get('application/json')
    if json_rank is None:
        wildcard = preferences.get('application/*', preferences.get('*/*', (0, 0)))
        return html[0] > 0 and html[0] >= wildcard[0]
    return html[0] > 0 and html > json_rank


def _refusal(request, status, detail, **extra):
    """A browser gets the refusal page; an API caller gets the JSON body."""
    headers = {'Vary': 'Accept', 'Cache-Control': 'no-store'}
    if _prefers_html(','.join(request.headers.getlist('accept'))):
        return HTMLResponse(render_access_error(status, detail), status, headers)
    return JSONResponse({'detail': detail, **extra}, status, headers)


class AccessEntrance:
    """Dedicated tunnel ASGI entrance: HTTP and WebSocket fail before routing."""
    def __init__(self, app, accounts=None, verifier=None):
        self.app, self.accounts, self.verifier = app, accounts, verifier

    @staticmethod
    async def _reject(request, receive, send, status, detail, *, close_code):
        scope = request.scope
        if scope['type'] == 'websocket':
            return await send({'type': 'websocket.close', 'code': close_code})
        return await _refusal(request, status, detail)(scope, receive, send)

    async def __call__(self, scope, receive, send):
        if scope['type'] not in ('http', 'websocket'):
            return await self.app(scope, receive, send)
        request = HTTPRequest(scope) if scope['type'] == 'http' else WebSocket(scope, receive, send)
        try:
            accounts = self.accounts or get_access_accounts()
            verifier = self.verifier
            if verifier is None:
                self.verifier = verifier = AssertionVerifier(accounts.settings)
            claims = await asyncio.to_thread(verifier.verify, request.headers.get('cf-access-jwt-assertion'))
            user = await asyncio.to_thread(accounts.identify, claims)
        except HTTPException as exc:
            return await self._reject(request, receive, send, exc.status_code, exc.detail, close_code=4403)
        except AuthDatabaseMissing as exc:
            return await self._reject(request, receive, send, 503, str(exc), close_code=4503)
        except Exception:
            return await self._reject(request, receive, send, 503, 'Sign-in storage unavailable', close_code=4503)
        scope.setdefault('state', {}).update(access_user=user, access_claims=claims)
        if scope['type'] == 'http':
            return await self.app(scope, receive, send)
        accounts.connections[id(request)] = (request, claims['sub'], claims['email'])
        # A signed assertion also expires while a stream is open.
        async def expire():
            await asyncio.sleep(max(0, claims['exp'] - time.time()))
            await request.close(code=4403)
        expiry = asyncio.create_task(expire())
        try:
            return await self.app(scope, receive, send)
        finally:
            accounts.connections.pop(id(request), None)
            expiry.cancel()
            with suppress(asyncio.CancelledError):
                await expiry


class LocalEntrance:
    """The password entrance is reachable only from the workstation itself."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] in ('http', 'websocket') and not scope.get('state', {}).get('access_user'):
            from backend.api.dependencies import get_connection_context
            context = await get_connection_context(HTTPRequest(dict(scope, type='http')))
            if not context.is_local:
                if scope['type'] == 'websocket':
                    return await send({'type': 'websocket.close', 'code': 4403})
                refusal = _refusal(HTTPRequest(scope), 403, 'Use the Cloudflare entrance. Open RobotControl from its Cloudflare address.',
                                   error_code='CLOUDFLARE_ENTRANCE_REQUIRED')
                return await refusal(scope, receive, send)
        return await self.app(scope, receive, send)


_accounts = None
_accounts_lock = threading.Lock()


def get_access_accounts():
    global _accounts
    from backend.services.auth import get_auth_service
    with _accounts_lock:
        db = get_auth_service().db
        if _accounts is None or _accounts.db is not db:
            _accounts = AccessAccounts(db)
        return _accounts
