"""Tunnel boundary checks with disposable SQLite and locally signed assertions.

Refuse missing/forged/expired/wrong-audience assertions on HTTP and WebSocket;
refresh rotated keys; isolate accounts and local-only actions; protect inactive,
duplicate-email, edited-email and removed identities; persist mail retries/cursors.
No real network, camera, Cloudflare, SMTP or instrument calls.
"""
import asyncio
import json
import time
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Depends, WebSocket, WebSocketDisconnect
from fastapi.testclient import TestClient

from backend.services import auth, auth_database
from backend.services.access_accounts import AccessAccounts, AccessEntrance, AccessSettings, AssertionVerifier
from backend.services.auth import get_current_user
from backend.api.dependencies import require_local_access

EPOCH = 'c2cd8143-617d-410b-ac45-e181c6f2971d'
REBUILT_EPOCH = '50d2a3ba-e393-458a-882f-5c29651d6ee2'
PENDING = '/api/admin/access-pending-identities'
RESYNC = '/api/admin/access-settings/resync'


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(auth_database, 'get_data_path', lambda: tmp_path)
    monkeypatch.setattr(auth_database, '_auth_db_instance', None)
    monkeypatch.setattr(auth, '_auth_service', None)
    monkeypatch.setattr(auth.get_path_manager(), 'config_path', tmp_path / 'config')
    settings = AccessSettings(tmp_path / 'access.json')
    settings.save({'team_domain': 'lab.cloudflareaccess.com', 'application_audience': 'rc-aud',
                   'worker_address': 'https://access.example.com', 'worker_key': 'test-key'})
    requests = []
    feed = {'events': [], 'cursor': 0, 'has_more': False, 'db_epoch': EPOCH}
    def transport(method, path, payload=None):
        requests.append((method, path, payload))
        if method != 'GET':
            return {'status': 'waiting'}
        since = int(path.split('=')[1])
        events = [event for event in feed['events'] if event['id'] > since]
        return feed | {'events': events, 'cursor': events[-1]['id'] if events else since}
    mail = SimpleNamespace(send=lambda *args, **kwargs: True)
    service = AccessAccounts(auth.get_auth_service().db, settings, transport=transport, mail=mail)
    from backend.api import access_accounts as access_api
    monkeypatch.setattr(access_api, 'get_access_accounts', lambda: service)
    monkeypatch.setattr('backend.services.access_accounts.get_access_accounts', lambda: service)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    keys = {'keys': [dict(json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())), kid='first')]}
    verifier = AssertionVerifier(settings, fetch_keys=lambda url: keys)
    api = FastAPI()
    @api.get('/me')
    def me(user=Depends(get_current_user)):
        return user
    @api.post('/local')
    def local(context=Depends(require_local_access)):
        return {'allowed': True}
    @api.websocket('/socket')
    async def socket(ws: WebSocket):
        await ws.accept()
        await ws.send_json(ws.scope['state']['access_user'])
        try:
            await ws.receive_text()
        except WebSocketDisconnect:
            pass
    entrance = AccessEntrance(api, service, verifier)
    client = TestClient(entrance, client=('127.0.0.1', 5000))
    def token(**claims):
        return jwt.encode({'iss': 'https://lab.cloudflareaccess.com', 'aud': ['rc-aud'],
                           'sub': 'subject-one', 'email': 'alice@example.com',
                           'exp': int(time.time()) + 300, **claims}, key, algorithm='RS256', headers={'kid': 'first'})
    return SimpleNamespace(**locals())


@pytest.mark.parametrize('kind', ['missing', 'forged', 'expired', 'audience', 'issuer', 'email', 'subject'])
def test_bad_assertions_refuse_http_and_websocket(setup, kind):
    s = setup
    claims = {'exp': 1} if kind == 'expired' else {'aud': 'wrong'} if kind == 'audience' else {
        'iss': 'https://other.cloudflareaccess.com'} if kind == 'issuer' else {'email': ''} if kind == 'email' else {'sub': ''} if kind == 'subject' else {}
    assertion = s.token(**claims)
    if kind == 'forged':
        assertion = jwt.encode({'exp': int(time.time()) + 300}, 'forged', algorithm='HS256', headers={'kid': 'first'})
    headers = {} if kind == 'missing' else {'Cf-Access-Jwt-Assertion': assertion}
    assert s.client.get('/me', headers=headers).status_code == 403
    from starlette.websockets import WebSocketDisconnect
    with pytest.raises(WebSocketDisconnect):
        with s.client.websocket_connect('/socket', headers=headers):
            pass
    assert len(s.service.db.list_users()) == 1


def test_tunnel_reports_database_removed_while_running(setup):
    setup.service.db.db_path.unlink()
    headers = {'Cf-Access-Jwt-Assertion': setup.token()}
    result = setup.client.get('/me', headers=headers)
    assert result.status_code == 503
    assert result.json() == {
        'detail': 'Sign-in database is missing. Restore robotcontrol_auth.db on the lab workstation.'
    }
    assert not setup.service.db.db_path.exists()


@pytest.mark.parametrize(('accept', 'destination', 'representation'), [
    ('text/html,application/xhtml+xml,*/*;q=0.8', None, 'html'),
    ('application/json;q=0.2,text/html;q=0.9', None, 'html'),
    ('application/json;q=0.9,text/html;q=0.2', None, 'html'),
    ('text/html;q=0,*/*;q=0.8', None, 'html'),
    ('application/json', None, 'json'),
    (None, None, 'json'),
    ('*/*', 'document', 'html'),
    ('text/html,application/xhtml+xml,*/*;q=0.8', 'empty', 'json'),
])
def test_tunnel_refusal_negotiates_browser_and_api_formats(setup, accept, destination, representation):
    headers = {} if accept is None else {'Accept': accept}
    if destination:
        headers['Sec-Fetch-Dest'] = destination
    response = setup.client.get('/me', headers=headers)
    assert response.status_code == 403
    assert response.headers['content-type'].startswith(f'{"text" if representation == "html" else "application"}/{representation}')
    if representation == 'html':
        assert 'Cloudflare sign-in required' in response.text
    else:
        assert response.json() == {'detail': 'Cloudflare sign-in required'}


def test_identity_first_link_account_isolation_and_local_refusal(setup):
    s = setup
    local_user = auth.get_auth_service().register_user('alice', 'Alice@Example.com', 'Password123!')
    headers = {'Cf-Access-Jwt-Assertion': s.token(), 'Authorization': 'Bearer other-account'}
    result = s.client.get('/me', headers=headers)
    assert result.status_code == 200
    assert result.json()['user_id'] == str(local_user.id)
    assert s.service.db.get_user_by_id(local_user.id)['cloudflare_sub'] == 'subject-one'
    assert s.client.post('/local', headers=headers).status_code == 403
    with s.client.websocket_connect('/socket', headers=headers) as ws:
        assert ws.receive_json()['user_id'] == str(local_user.id)
        ws.send_text('done')


def workstation_admin():
    from backend.main import app
    client = TestClient(app, client=('127.0.0.1', 5000), headers={'X-Requested-With': 'RobotControl'})
    client.post('/api/auth/login', json={
        'username': 'admin', 'password': auth.DEFAULT_ADMIN_PASSWORD,
    }).raise_for_status()
    return client


def test_unknown_identity_queues_once_and_refuses_browser_and_api(setup):
    s = setup
    headers = {'Cf-Access-Jwt-Assertion': s.token()}
    detail = 'Account pending admin review. Ask a lab administrator to link or create your account.'
    response = s.client.get('/me', headers=headers)
    assert response.status_code == 403
    assert response.json() == {'detail': detail}
    admin = workstation_admin()
    first, = admin.get(PENDING).json()['data']
    response = s.client.get('/me', headers=headers | {'Accept': 'text/html'})
    assert response.status_code == 403
    assert response.headers['content-type'].startswith('text/html')
    assert detail in response.text
    repeated, = admin.get(PENDING).json()['data']
    assert repeated['id'] == first['id']
    assert repeated['first_seen_at'] == first['first_seen_at']
    assert repeated['last_seen_at'] > first['last_seen_at']
    assert (repeated['email'], repeated['sub']) == ('alice@example.com', 'subject-one')
    assert [row['username'] for row in s.service.db.list_users()] == ['admin']
    assert admin.delete(f"{PENDING}/{first['id']}").status_code == 200
    assert admin.get(PENDING).json()['data'] == []
    assert s.client.get('/me', headers=headers).status_code == 403
    requeued, = admin.get(PENDING).json()['data']
    assert requeued['id'] != first['id']


def test_admin_links_by_user_id_and_preserves_local_account(setup):
    from backend.main import app
    s = setup
    local = auth.get_auth_service().register_user('alice', 'lab-alice@example.com', 'Password123!')
    headers = {'Cf-Access-Jwt-Assertion': s.token()}
    assert s.client.get('/me', headers=headers).status_code == 403
    admin = workstation_admin()
    pending, = admin.get(PENDING).json()['data']
    link = f"{PENDING}/{pending['id']}/link"
    regular = TestClient(app, client=('127.0.0.1', 5000), headers={'X-Requested-With': 'RobotControl'})
    regular.post('/api/auth/login', json={'username': 'alice', 'password': 'Password123!'}).raise_for_status()
    assert regular.get(PENDING).status_code == 403
    assert regular.post(link, json={'user_id': local.id}).status_code == 403
    assert admin.post(link, json={'user_id': local.id + 100}).status_code == 404
    response = admin.post(link, json={'user_id': local.id})
    assert response.status_code == 200
    assert response.json()['data']['user_id'] == str(local.id)
    assert admin.get(PENDING).json()['data'] == []
    user = s.client.get('/me', headers=headers).json()
    assert (user['user_id'], user['username'], user['email']) == (str(local.id), 'alice', local.email)
    assert s.service.allowed('subject-one', 'alice@example.com')
    assert auth.get_auth_service().login('alice', 'Password123!') is not None
    assert s.client.get('/me', headers={'Cf-Access-Jwt-Assertion': s.token(email=local.email)}).status_code == 403
    assert admin.post(link, json={'user_id': local.id}).status_code == 404
    s.feed.update(events=[{'id': 1, 'kind': 'removed', 'email': 'alice@example.com'}], cursor=1)
    s.service.poll()
    assert not s.service.allowed('subject-one', 'alice@example.com')
    assert s.client.get('/me', headers=headers).status_code == 403


def create_pending_account(s, username='alice', role='user'):
    headers = {'Cf-Access-Jwt-Assertion': s.token()}
    assert s.client.get('/me', headers=headers).status_code == 403
    admin = workstation_admin()
    pending, = admin.get(PENDING).json()['data']
    route = f"{PENDING}/{pending['id']}/create"
    response = admin.post(route, json={'username': username, 'role': role})
    assert response.status_code == 201, response.text
    assert admin.get(PENDING).json()['data'] == []
    return response.json()['data']


def test_admin_creates_named_passwordless_account_with_explicit_role(setup):
    s = setup
    user = create_pending_account(s, username='alice-lab', role='admin')
    assert user['username'] == 'alice-lab' and user['role'] == 'admin' and user['has_lab_password'] is False
    assert s.service.db.get_user_by_id(int(user['user_id']))['cloudflare_sub'] == 'subject-one'
    headers = {'Cf-Access-Jwt-Assertion': s.token()}
    assert s.client.get('/me', headers=headers).json()['user_id'] == user['user_id']
    with s.service.db._get_connection() as conn:
        conn.execute('UPDATE users SET is_active=0 WHERE id=?', (int(user['user_id']),))
        conn.commit()
    assert s.client.get('/me', headers=headers).status_code == 403


def test_unknown_kid_refreshes_once_and_cached_keys_expire(setup):
    s = setup
    auth.get_auth_service().register_user('alice', 'alice@example.com', 'Password123!')
    s.verifier.verify(s.token())
    new_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    s.keys['keys'].append(dict(json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(new_key.public_key())), kid='rotated'))
    rotated = jwt.encode(jwt.decode(s.token(), options={'verify_signature': False}), new_key,
                         algorithm='RS256', headers={'kid': 'rotated'})
    assert s.client.get('/me', headers={'Cf-Access-Jwt-Assertion': rotated}).status_code == 200
    calls = []
    s.verifier.fetch_keys = lambda url: calls.append(url) or s.keys
    bad = jwt.encode({'exp': 1}, new_key, algorithm='RS256', headers={'kid': 'unknown'})
    assert s.client.get('/me', headers={'Cf-Access-Jwt-Assertion': bad}).status_code == 403
    assert len(calls) == 1


def test_duplicate_emails_refused_including_old_store(setup):
    s = setup
    service = auth.get_auth_service()
    service.register_user('alice', 'Alice@Example.com', 'Password123!')
    with pytest.raises(ValueError):
        service.register_user('other', 'ALICE@example.com', 'Password123!')
    service.register_user('other', 'other@example.com', 'Password123!')
    assert not service.update_user_email('other', 'alice@EXAMPLE.com')
    with s.service.db._get_connection() as conn:
        conn.execute('DROP INDEX IF EXISTS idx_users_email_nocase')
        conn.execute("UPDATE users SET email='ALICE@example.com' WHERE username='other'")
        conn.commit()
    assert s.client.get('/me', headers={'Cf-Access-Jwt-Assertion': s.token()}).status_code == 403


def test_email_edit_revokes_old_identity_and_holds_new_until_approval(setup):
    s = setup
    create_pending_account(s)
    assert s.client.get('/me', headers={'Cf-Access-Jwt-Assertion': s.token()}).status_code == 200
    row = s.service.db.get_user_by_email('alice@example.com')
    auth.get_auth_service().update_user_email(row['username'], 'new@example.com')
    assert s.service.db.get_user_by_id(row['id'])['cloudflare_sub'] is None
    assert s.client.get('/me', headers={'Cf-Access-Jwt-Assertion': s.token()}).status_code == 403
    new_headers = {'Cf-Access-Jwt-Assertion': s.token(email='new@example.com')}
    assert s.client.get('/me', headers=new_headers).status_code == 403
    s.feed.update(events=[{'id': 1, 'kind': 'approved', 'email': 'new@example.com', 'sub': None}], cursor=1)
    s.service.poll()
    assert s.client.get('/me', headers=new_headers).status_code == 200


def test_removed_identity_requires_explicit_relink(setup):
    s = setup
    create_pending_account(s)
    assert s.client.get('/me', headers={'Cf-Access-Jwt-Assertion': s.token()}).status_code == 200
    s.feed.update(events=[{'id': 1, 'kind': 'removed', 'email': 'alice@example.com'}], cursor=1)
    s.service.poll()
    assert s.client.get('/me', headers={'Cf-Access-Jwt-Assertion': s.token()}).status_code == 403
    new_headers = {'Cf-Access-Jwt-Assertion': s.token(sub='replacement')}
    assert s.client.get('/me', headers=new_headers).status_code == 403
    assert s.requests[-1][2]['sub'] == 'replacement'
    s.feed.update(events=[{'id': 2, 'kind': 'approved', 'email': 'alice@example.com', 'sub': 'replacement'}], cursor=2)
    s.service.poll()
    assert s.client.get('/me', headers=new_headers).status_code == 200
    assert s.client.get('/me', headers={'Cf-Access-Jwt-Assertion': s.token()}).status_code == 403


def test_registration_failure_retry_and_mail_once_across_restart(setup):
    s = setup
    s.service.transport = lambda *args: (_ for _ in ()).throw(OSError('offline'))
    row = auth.get_auth_service().register_user('bob', 'bob@example.com', 'Password123!')
    assert s.service.request_access(row.id)['access_from_home'] == 'could_not_send'
    s.service.transport = s.transport
    assert s.service.request_access(row.id)['access_from_home'] == 'asked'
    sent = []
    s.mail.send = lambda *args, **kwargs: sent.append(kwargs['to']) or True
    start_live_polling(s)
    s.feed.update(events=[{'id': 3, 'kind': 'approved', 'email': 'bob@example.com'}], cursor=3)
    s.service.poll()
    reopened = AccessAccounts(s.service.db, s.settings, transport=s.transport, mail=s.mail)
    reopened.poll()
    assert sent == [['bob@example.com']]
    assert s.requests[-1][1] == '/changes?since=3'


def test_failed_mail_retries_and_removal_before_send_suppresses(setup):
    s = setup
    sent = []
    s.mail.send = lambda *args, **kwargs: sent.append(kwargs['to']) or False
    start_live_polling(s)
    s.feed.update(events=[{'id': 2, 'kind': 'approved', 'email': 'alice@example.com'}], cursor=2)
    s.service.poll()
    assert sent == [['alice@example.com']]
    s.feed.update(events=[{'id': 3, 'kind': 'removed', 'email': 'alice@example.com'}], cursor=3)
    s.mail.send = lambda *args, **kwargs: sent.append(kwargs['to']) or True
    s.service.poll()
    assert sent == [['alice@example.com']]


def test_failed_mail_retries_after_reopen(setup):
    s = setup
    sent = []
    s.mail.send = lambda *args, **kwargs: False
    start_live_polling(s)
    s.feed.update(events=[{'id': 2, 'kind': 'approved', 'email': 'alice@example.com'}], cursor=2)
    s.service.poll()
    s.mail.send = lambda *args, **kwargs: sent.append(kwargs['to']) or True
    reopened = AccessAccounts(s.service.db, s.settings, transport=s.transport, mail=s.mail)
    reopened.poll()
    reopened.poll()
    assert sent == [['alice@example.com']]


def test_removed_socket_closes_on_next_poll(setup):
    s = setup
    async def run():
        closed = []
        socket = SimpleNamespace(close=lambda: None)
        async def close(code=1000):
            closed.append(code)
        socket.close = close
        s.service.connections[socket_id := id(socket)] = (socket, 'subject-one', 'alice@example.com')
        s.feed.update(events=[{'id': 1, 'kind': 'removed', 'email': 'alice@example.com'}], cursor=1)
        await s.service.poll_and_close()
        assert closed == [4403]
        assert socket_id not in s.service.connections
    asyncio.run(run())


def test_settings_hide_encrypted_key_and_validate_urls(setup):
    s = setup
    assert s.settings.public()['has_worker_key'] is True
    assert 'test-key' not in s.settings.path.read_text()
    assert 'worker_key_encrypted' not in s.settings.public()
    with pytest.raises(ValueError):
        s.settings.save({'team_domain': 'https://evil/path'})


def test_real_routes_tunnel_account_password_settings_and_logout(setup, monkeypatch):
    from backend.main import app
    s = setup
    create_pending_account(s)
    tunnel = TestClient(AccessEntrance(app, s.service, s.verifier), client=('127.0.0.1', 5000),
                        headers={'Cf-Access-Jwt-Assertion': s.token(), 'X-Requested-With': 'RobotControl'})
    me = tunnel.get('/api/auth/me')
    assert me.status_code == 200
    user = me.json()['data']
    assert user['email'] == 'alice@example.com'
    assert user['session']['is_local'] is False
    assert tunnel.get('/api/admin/access-settings').status_code == 403
    assert tunnel.post('/api/auth/lab-password', json={'new_password': 'LabPassword123!'}).status_code == 200
    assert tunnel.post('/api/auth/lab-password', json={'new_password': 'Replacement123!'}).status_code == 409
    assert auth.get_auth_service().login(user['username'], 'LabPassword123!') is not None
    assert tunnel.post('/api/auth/access-request').json()['data']['access_from_home'] == 'asked'
    assert tunnel.post('/api/auth/register', json={'username': 'intruder', 'email': 'intruder@example.com', 'password': 'Password123!'}).status_code == 403
    # A supplied account/password cannot select a different remote account.
    signed_in = tunnel.post('/api/auth/login', json={'username': 'admin', 'password': auth.DEFAULT_ADMIN_PASSWORD})
    assert signed_in.json()['data']['user']['user_id'] == user['user_id']
    with s.service.db._get_connection() as conn:
        conn.execute("UPDATE users SET role='admin' WHERE id=?", (int(user['user_id']),))
        conn.commit()
    assert tunnel.get('/api/admin/access-settings').status_code == 200
    assert tunnel.get(PENDING).status_code == 403
    assert tunnel.post(RESYNC).status_code == 403
    settings_update = {'application_audience': 'updated-audience'}
    refused = tunnel.put('/api/admin/access-settings', json=settings_update)
    assert refused.status_code == 403
    assert s.settings.public()['application_audience'] == 'rc-aud'
    logout = tunnel.post('/api/auth/logout')
    assert logout.json()['data']['logout_url'] == 'https://lab.cloudflareaccess.com/cdn-cgi/access/logout'

    local = TestClient(app, client=('127.0.0.1', 5000), headers={'X-Requested-With': 'RobotControl'})
    assert local.post('/api/auth/login', json={
        'username': user['username'], 'password': 'LabPassword123!',
    }).status_code == 200
    response = local.put('/api/admin/access-settings', json=settings_update)
    assert response.status_code == 200
    saved = response.json()['data']
    assert saved['application_audience'] == 'updated-audience'
    assert s.settings.public()['application_audience'] == 'updated-audience'
    assert saved['has_worker_key'] is True
    assert 'worker_key' not in saved


def test_me_reports_home_access_approval(setup):
    from backend.main import app
    s = setup
    auth.get_auth_service().register_user('alice', 'alice@example.com', 'Password123!')
    local = TestClient(app, client=('127.0.0.1', 5000), headers={'X-Requested-With': 'RobotControl'})
    assert local.post('/api/auth/login', json={'username': 'alice', 'password': 'Password123!'}).status_code == 200

    def access_state(client):
        reply = client.get('/api/auth/me')
        assert reply.status_code == 200
        return reply.json()['data']['access_from_home']

    assert access_state(local) == 'none'
    assert local.post('/api/auth/access-request').json()['data']['access_from_home'] == 'asked'
    assert access_state(local) == 'asked'

    def approve_during_request(method, path, payload=None):
        if method == 'POST':
            s.feed.update(events=[{'id': 1, 'kind': 'approved', 'email': 'ALICE@example.com'}], cursor=1)
            s.service.poll()
        return s.transport(method, path, payload)

    # The approval feed can catch up before a repeated request finishes.
    s.service.transport = approve_during_request
    local.post('/api/auth/access-request').raise_for_status()
    s.service.transport = s.transport
    assert access_state(local) == 'approved'

    tunnel = TestClient(AccessEntrance(app, s.service, s.verifier),
                        headers={'Cf-Access-Jwt-Assertion': s.token()})
    assert access_state(tunnel) == 'approved'

    s.feed.update(events=[{'id': 2, 'kind': 'removed', 'email': 'alice@example.com'}], cursor=2)
    s.service.poll()
    assert access_state(local) != 'approved'
    assert tunnel.get('/api/auth/me').status_code == 403


def test_local_registration_still_works_offline(setup):
    from backend.main import app
    s = setup
    s.service.transport = lambda *args: (_ for _ in ()).throw(OSError('offline'))
    local = TestClient(app, client=('127.0.0.1', 5000), headers={'X-Requested-With': 'RobotControl'})
    created = local.post('/api/auth/register', json={'username': 'offline', 'email': 'offline@example.com', 'password': 'Password123!'})
    assert created.status_code == 201
    assert created.json()['data']['user']['access_from_home'] == 'could_not_send'
    assert local.post('/api/auth/login', json={'username': 'offline', 'password': 'Password123!'}).status_code == 200


def test_notification_sender_with_faked_smtp_is_deduplicated_after_restart(setup, monkeypatch):
    from backend.services import notifications
    from backend.models import NotificationSettings
    s = setup
    monkeypatch.setattr(notifications, '_load_notification_settings', lambda: NotificationSettings(
        host='smtp.test', sender='lab@example.com', username='lab', password_encrypted='fake', use_tls=True))
    monkeypatch.setattr(notifications, 'decrypt_secret', lambda value: 'fake-password')
    messages = []
    class SMTP:
        def __init__(self, *args, **kwargs): pass
        def starttls(self, **kwargs): pass
        def login(self, *args): pass
        def send_message(self, message):
            messages.append(message)
            return {}
        def close(self): pass
    monkeypatch.setattr(notifications.smtplib, 'SMTP', SMTP)
    start_live_polling(s)
    s.feed.update(events=[{'id': 2, 'kind': 'approved', 'email': 'alice@example.com'}], cursor=2)
    s.service.mail = None
    s.service.poll()
    AccessAccounts(s.service.db, s.settings, transport=s.transport).poll()
    assert len(messages) == 1
    assert messages[0]['From'] == 'lab@example.com'
    assert messages[0]['To'] == 'alice@example.com'
    assert 'https://access.example.com/sign-in' in messages[0].get_content()


def test_later_feed_page_removal_prevents_queued_mail(setup):
    s = setup
    start_live_polling(s)
    replies = iter([
        {'db_epoch': EPOCH, 'events': [{'id': 2, 'kind': 'approved', 'email': 'alice@example.com'}], 'cursor': 2, 'has_more': True},
        {'db_epoch': EPOCH, 'events': [{'id': 3, 'kind': 'removed', 'email': 'alice@example.com'}], 'cursor': 3, 'has_more': False},
    ])
    s.service.transport = lambda *args: next(replies)
    sent = []
    s.mail.send = lambda *args, **kwargs: sent.append(kwargs) or True
    s.service.poll()
    assert sent == []


def test_camera_socket_is_owned_by_verified_identity(setup, monkeypatch):
    from backend.main import app
    from starlette.websockets import WebSocketDisconnect
    s = setup
    auth.get_auth_service().register_user('alice', 'alice@example.com', 'Password123!')
    streaming = SimpleNamespace(sessions={'someone-elses-session': SimpleNamespace(session=SimpleNamespace(user_id='999'))})
    monkeypatch.setattr('backend.api.camera.get_live_streaming_service', lambda: streaming)
    tunnel = TestClient(AccessEntrance(app, s.service, s.verifier), client=('127.0.0.1', 5000))
    with pytest.raises(WebSocketDisconnect) as closed:
        with tunnel.websocket_connect('/api/camera/streaming/video/someone-elses-session',
                                       headers={'Cf-Access-Jwt-Assertion': s.token()}):
            pass
    assert closed.value.code == 4403


def test_slow_mail_does_not_delay_removal_poll_or_socket_close(setup):
    import threading
    s = setup
    create_pending_account(s)
    start_live_polling(s)
    s.feed.update(events=[{'id': 2, 'kind': 'approved', 'email': 'alice@example.com'}], cursor=2)
    s.service._read_changes()
    entered, release = threading.Event(), threading.Event()
    def send(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return True
    s.mail.send = send
    async def run():
        task = asyncio.create_task(asyncio.to_thread(s.service._send_pending))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            closed = []
            async def close(code): closed.append(code)
            socket = SimpleNamespace(close=close)
            s.service.connections[id(socket)] = (socket, 'subject-one', 'alice@example.com')
            s.feed.update(events=[{'id': 3, 'kind': 'removed', 'email': 'alice@example.com'}], cursor=3)
            await s.service.poll_and_close()
            assert closed == [4403]
            assert not task.done()
        finally:
            release.set()
            await task
    asyncio.run(run())


def test_open_socket_closes_when_signed_assertion_expires(setup):
    from starlette.websockets import WebSocketDisconnect
    s = setup
    create_pending_account(s)
    with s.client.websocket_connect('/socket', headers={'Cf-Access-Jwt-Assertion': s.token(exp=time.time() + 2)}) as ws:
        assert ws.receive_json()['email'] == 'alice@example.com'
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
        assert closed.value.code == 4403


def test_interrupted_mail_claim_is_not_resent_after_restart(setup):
    s = setup
    start_live_polling(s)
    s.feed.update(events=[{'id': 2, 'kind': 'approved', 'email': 'alice@example.com'}], cursor=2)
    s.service._read_changes()
    with s.service.db._get_connection() as conn:
        conn.execute("UPDATE access_mail SET status='sending'")
        conn.commit()
    sent = []
    s.mail.send = lambda *args, **kwargs: sent.append(kwargs) or True
    s.feed.update(events=[], cursor=2)
    AccessAccounts(s.service.db, s.settings, transport=s.transport, mail=s.mail).poll()
    assert sent == []


def test_upgrade_keeps_case_duplicate_legacy_accounts_for_local_repair(setup):
    import sqlite3
    s = setup
    path = s.tmp_path / 'legacy.db'
    password_hash = auth.AuthService.get_password_hash('LegacyPassword123!')
    with sqlite3.connect(path) as conn:
        auth_database.AuthDatabase._create_schema(conn)
        conn.execute('CREATE TABLE SchemaMigrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)')
        conn.execute("INSERT INTO SchemaMigrations VALUES(1, '2026-11-30')")
        for name, email in [('first', 'Alice@example.com'), ('second', 'ALICE@example.com')]:
            conn.execute("INSERT INTO users(username,email,password_hash,role,created_at,updated_at) VALUES(?,?,?,'user','2026-11-30','2026-11-30')", (name, email, password_hash))
        conn.commit()
    upgraded = auth_database.AuthDatabase(db_name='legacy.db')
    assert len(upgraded.list_users()) == 2
    assert all(user['has_lab_password'] == 1 for user in upgraded.list_users())
    with pytest.raises(ValueError):
        upgraded.create_user('third', 'alice@example.com', password_hash, 'user')
    access = AccessAccounts(upgraded, s.settings, transport=s.transport)
    with pytest.raises(__import__('fastapi').HTTPException) as refusal:
        access.identify({'email': 'alice@example.com', 'sub': 'new'})
    assert refusal.value.status_code == 403


def test_lost_smtp_acknowledgement_is_not_automatically_retried(setup, monkeypatch):
    from backend.services import notifications
    from backend.models import NotificationSettings
    s = setup
    monkeypatch.setattr(notifications, '_load_notification_settings', lambda: NotificationSettings(
        host='smtp.test', sender='lab@example.com', username='lab', password_encrypted='fake', use_tls=False))
    monkeypatch.setattr(notifications, 'decrypt_secret', lambda value: 'fake-password')
    messages = []
    class SMTP:
        def __init__(self, *args, **kwargs): pass
        def login(self, *args): pass
        def send_message(self, message):
            messages.append(message)
            raise TimeoutError('Accepted by server, acknowledgement lost')
        def close(self): pass
    monkeypatch.setattr(notifications.smtplib, 'SMTP', SMTP)
    start_live_polling(s)
    s.feed.update(events=[{'id': 2, 'kind': 'approved', 'email': 'alice@example.com'}], cursor=2)
    s.service.mail = None
    s.service.poll()
    AccessAccounts(s.service.db, s.settings, transport=s.transport).poll()
    assert len(messages) == 1
    with s.service.db._get_connection() as conn:
        assert conn.execute('SELECT status FROM access_mail').fetchone()[0] == 'uncertain'


def start_live_polling(s):
    s.feed.update(events=[{'id': 1, 'kind': 'removed', 'email': 'old@example.com'}], cursor=1)
    s.service.poll()


def test_first_approval_after_an_empty_feed_sends_mail(setup):
    s = setup
    sent = []
    s.mail.send = lambda *args, **kwargs: sent.append(kwargs['to']) or True
    s.service.poll()
    with s.service.db._get_connection() as conn:
        assert tuple(conn.execute('SELECT db_epoch, cursor FROM access_state').fetchone()) == (EPOCH, 0)
    assert sent == []

    s.feed.update(events=[{'id': 1, 'kind': 'approved', 'email': 'alice@example.com'}], cursor=1)
    s.service.poll()
    assert sent == [['alice@example.com']]


def test_initial_hydration_stays_silent_across_pages_and_keeps_live_mail(setup):
    s = setup
    replies = iter([
        {'db_epoch': EPOCH, 'events': [
            {'id': 1, 'kind': 'approved', 'email': 'alice@example.com', 'sub': 'subject-one'},
        ], 'cursor': 1, 'has_more': True},
        {'db_epoch': EPOCH, 'events': [
            {'id': 2, 'kind': 'approved', 'email': 'bob@example.com'},
        ], 'cursor': 2, 'has_more': False},
        {'db_epoch': EPOCH, 'events': [
            {'id': 3, 'kind': 'approved', 'email': 'live@example.com'},
        ], 'cursor': 3, 'has_more': False},
    ])
    s.service.transport = lambda *args: next(replies)
    sent = []
    s.mail.send = lambda *args, **kwargs: sent.append(kwargs['to']) or True
    s.service.poll()
    with s.service.db._get_connection() as conn:
        assert [tuple(row) for row in conn.execute('SELECT * FROM access_blocks ORDER BY email')] == [
            ('alice@example.com', 'subject-one', 0), ('bob@example.com', None, 0),
        ]
        assert conn.execute('SELECT count(*) FROM access_mail').fetchone()[0] == 0
    assert sent == []
    s.service.poll()
    assert sent == [['live@example.com']]


def test_epoch_change_resets_cursor_clears_old_mail_and_keeps_revocations(setup):
    s = setup
    start_live_polling(s)
    s.feed.update(events=[{'id': 3, 'kind': 'approved', 'email': 'old-mail@example.com'}], cursor=3)
    s.service._read_changes()
    s.requests.clear()
    s.feed.update(db_epoch=REBUILT_EPOCH, events=[
        {'id': 1, 'kind': 'removed', 'email': 'alice@example.com'},
        {'id': 2, 'kind': 'approved', 'email': 'restored@example.com'},
    ], cursor=2)

    def rebuilt_feed(method, path):
        s.requests.append(path)
        if path == '/changes?since=3':
            return s.feed | {'events': [], 'cursor': 3}
        return s.feed

    sent = []
    s.mail.send = lambda *args, **kwargs: sent.append(kwargs['to']) or True
    s.service.transport = rebuilt_feed
    s.service.poll()
    assert s.requests == ['/changes?since=3', '/changes?since=0']
    assert sent == []
    with s.service.db._get_connection() as conn:
        assert tuple(conn.execute('SELECT db_epoch, cursor FROM access_state').fetchone()) == (REBUILT_EPOCH, 2)
        assert conn.execute('SELECT count(*) FROM access_mail').fetchone()[0] == 0
        assert [row[0] for row in conn.execute('SELECT email FROM access_blocks WHERE removed=1 ORDER BY email')] == [
            'alice@example.com', 'old@example.com',
        ]
        assert conn.execute("SELECT removed FROM access_blocks WHERE email='restored@example.com'").fetchone()[0] == 0
    s.service.transport = s.transport
    s.feed['events'].append({'id': 3, 'kind': 'approved', 'email': 'new-live@example.com'})
    s.service.poll()
    assert sent == [['new-live@example.com']]


def test_manual_resync_returns_feed_state_and_failure_keeps_cursor(setup):
    s = setup
    admin = workstation_admin()
    start_live_polling(s)
    sent = []
    s.mail.send = lambda *args, **kwargs: sent.append(kwargs['to']) or True
    s.feed.update(events=[{'id': 1, 'kind': 'approved', 'email': 'alice@example.com'}], has_more=True)

    def unavailable_second_page(method, path):
        if path == '/changes?since=0':
            return s.feed
        raise OSError('Worker offline')

    s.service.transport = unavailable_second_page
    assert admin.post(RESYNC).status_code == 502
    with s.service.db._get_connection() as conn:
        assert tuple(conn.execute('SELECT db_epoch, cursor FROM access_state').fetchone()) == (EPOCH, 1)
        assert conn.execute("SELECT 1 FROM access_blocks WHERE email='alice@example.com'").fetchone() is None
    s.service.transport = s.transport
    s.feed['has_more'] = False
    response = admin.post(RESYNC)
    assert response.status_code == 200
    assert response.json() == {'ok': True, 'db_epoch': EPOCH, 'cursor': 1, 'synced_events': 1}
    assert s.requests[-1][1] == '/changes?since=0'
    with s.service.db._get_connection() as conn:
        assert conn.execute("SELECT removed FROM access_blocks WHERE email='alice@example.com'").fetchone()[0] == 0
    assert sent == []
