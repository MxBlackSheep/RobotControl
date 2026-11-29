"""Route checks with fake ODBC only.
Failure cases: unsafe driver text, ambiguous sign-in, hidden or case-mismatched
logins, disabled/locked readers, uncertain commit, failed verification/storage,
protected/shared logins, changed reader permissions, partial assignments and removal,
pooled reader sessions, other clients and limited session permissions.
"""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, RLock
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pyodbc
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.database_tools import router, get_current_user, get_database_tools
from backend.services.database_access import DatabaseAccess
from backend.services.database_packages import PackageError
from backend.services.report_sources import ReportSources
from backend.services.database import get_database_service


def check_snapshot_during_save(call, sources, profile, verify):
    call('POST', body=profile)
    started, release = Event(), Event()

    def pause_verification(_connection):
        started.set()
        assert release.wait(10), 'Verification was never released'

    verify.side_effect = pause_verification
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            save = pool.submit(call, 'POST', body=dict(profile, name='Updated reader'))
            try:
                assert started.wait(5), 'Verification did not start'
                snapshot = pool.submit(sources.snapshot, 'package', ['primary'], {'primary': profile['id']})
                assert snapshot.result(timeout=2)['primary']['name'] == profile['name']
            finally:
                release.set()
            save.result()
    finally:
        verify.side_effect = None


def check_package_assignment(call, client, service, profile):
    sources = service.sources
    for name, access in [('alternate', 'read'), ('old-writer', 'operation'), ('new-writer', 'operation')]:
        call('POST', body=dict(profile, id=name, username=name, access=access))
    package = '/api/database/tools/packages/package/sources'
    manifest = {'tools': [{'kind': 'operation', 'sources': ['primary']}]}
    service.catalogue = SimpleNamespace(lock=RLock(), index={'package': {'manifest': manifest}},
                                        running={}, refuse_if_scheduled=lambda _: None)
    original = dict(mappings={'primary': 'reader'}, operation_source='old-writer')
    proposed = dict(mappings={'primary': 'alternate'}, operation_source='new-writer')
    assert client.put(package, json=original).status_code == 200
    before = sources.path.read_bytes()
    entered, release = Event(), Event()

    def pause_removal():
        entered.set()
        assert release.wait(10)

    with ThreadPoolExecutor(max_workers=1) as pool:
        removal = pool.submit(sources.remove, 'new-writer', before_remove=pause_removal)
        try:
            assert entered.wait(5)
            assert client.put(package, json=proposed).status_code == 409
            assert sources.path.read_bytes() == before, 'Refused assignment changed saved mappings'
            current = client.get(package).json()
            assert all(current[key] == value for key, value in original.items())
        finally:
            release.set()
        removal.result()
    sources.unbind('package')
    for name in ('old-writer', 'alternate'):
        call('DELETE', '/' + name)


def check_reader_refusals(call, routes, sources, mutations):
    before = sources.path.read_bytes()
    permission = 'Report account has EXECUTE on [dbo].[run]. Use SELECT-only access.'
    for method, path, body in routes:
        for error, reason in [(PackageError(permission), permission),
                              (pyodbc.Error('28000', 'driver-private (18456)'), 'Cannot use connection')]:
            with patch('backend.services.report_sources.assert_read_only', side_effect=error):
                detail = call(method, path, body, 400)['detail']
                assert reason in detail, detail
            assert not mutations and sources.path.read_bytes() == before
        with patch('pyodbc.connect', side_effect=pyodbc.Error('08001', 'driver-private (53)')):
            assert 'Cannot reach' in call(method, path, body, 400)['detail']
            assert not mutations and sources.path.read_bytes() == before


def check_pooled_removal(call, sources, profile, authority, conn):
    call('POST', body=dict(profile, id='pooled', username='pooled'))
    drop = dict(authority, revision=sources.get('pooled')['revision'], drop_login=True)
    before = sources.path.read_bytes()
    # Two pooled sessions, another local process, the same PID on another PC, and another login.
    pid = os.getpid()
    sessions = {51: ('pooled', 'local', pid), 52: ('pooled', 'local', pid),
                53: ('pooled', 'local', pid + 1), 54: ('pooled', 'remote', pid),
                55: ('other', 'local', pid)}
    cleanup = MagicMock()
    denied = None
    execute_account = conn.execute.side_effect

    def execute(sql, *args):
        if sql.startswith('DROP LOGIN') and any(login == 'pooled' for login, _, _ in sessions.values()):
            raise pyodbc.Error('42000', 'driver-private (15434)')
        return execute_account(sql, *args)

    def execute_cleanup(sql, *args):
        sql = ' '.join(sql.split())
        assert 'original_login_name=?' in sql and 'host_name=HOST_NAME()' in sql and 'host_process_id=?' in sql
        assert args == ('pooled', pid)
        owned = [sid for sid, identity in sessions.items() if identity == ('pooled', 'local', pid)]
        if sql.startswith('SELECT'):
            if denied == 'view':
                raise pyodbc.Error('42000', 'driver-private (229)')
            return MagicMock(fetchall=lambda: [(sid,) for sid in owned])
        sid = int(sql.split('KILL ')[1])
        assert f'session_id={sid}' in sql and sid in owned
        if denied == 'kill':
            raise pyodbc.Error('42000', 'driver-private (15247)')
        del sessions[sid]

    cleanup.execute.side_effect = execute_cleanup

    def connect(settings, **kwargs):
        if kwargs.get('autocommit'):
            assert 'UID={admin}' in settings
            return cleanup
        return conn

    refusal = 'The login has an active session. No removal was committed. The connection was kept.'
    with patch('pyodbc.connect', side_effect=connect), patch.object(conn, 'execute', side_effect=execute):
        for denied in ('view', 'kill', None):
            assert call('DELETE', '/pooled', drop, 400)['detail'] == refusal
            assert sources.path.read_bytes() == before
            if denied:
                assert set(sessions) == {51, 52, 53, 54, 55}
        del sessions[53], sessions[54]  # The two other clients disconnect.
        sessions[51] = ('pooled', 'local', pid)  # Reader sign-in on retry leaves a pooled session.
        call('DELETE', '/pooled', drop)
        assert set(sessions) == {55} and 'pooled' not in sources.state['sources']


def run():
    with TemporaryDirectory() as directory, patch('pyodbc.connect') as connect, \
            patch('backend.services.report_sources.assert_read_only') as verify, \
            patch('backend.services.report_sources.encrypt_secret', side_effect=lambda p: 'encoded-' + p), \
            patch('backend.services.report_sources.decrypt_secret', side_effect=lambda p: p[8:]), \
            patch('backend.api.database_tools.log_action'):
        sources = ReportSources(Path(directory))
        service = SimpleNamespace(sources=sources, access=DatabaseAccess(sources))
        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_current_user] = lambda: dict(username='local', role='admin')
        app.dependency_overrides[get_database_tools] = lambda: service
        client = TestClient(app, client=('127.0.0.1', 1234))
        base = '/api/database/tools/sources'
        target = dict(server='sql', database='lab', username='reader')
        profile = dict(target, name='Reader', id='reader', password='previous')
        authority = dict(username='admin', password='one-off-secret', windows_auth=False)

        def call(method, path='', body=None, status=200):
            r = client.request(method, base + path, json=body)
            assert r.status_code == status, (path, r.status_code, r.text)
            assert 'one-off-secret' not in r.text and 'driver-private' not in r.text
            return r.json()

        for state, codes, words in [('28000', [18456], 'refused'), ('42000', [4060], 'cannot open'),
                                    ('28000', [18456, 4060], 'cannot open'),
                                    ('08001', [-2146893019], 'certificate'), ('08001', [53], 'Cannot reach'),
                                    ('HYT00', [0], 'Cannot reach'), ('42000', [42], 'Cannot use')]:
            connect.side_effect = pyodbc.Error(state, 'driver-private ' + ' '.join(f'({code})' for code in codes))
            result = call('POST', body=profile, status=400)
            assert words in result['detail'], result
            assert result.get('cause') == ('sign_in_refused' if codes == [18456] else None)
        connect.side_effect = None
        conn = connect.return_value
        visible = True
        principal = ('reader', False, 0)
        case_sensitive = False
        protected = ('S', 0, 0, 0)
        other_db = False
        blocked = None
        mutations = []

        def execute(sql, *args):
            result = MagicMock()
            if 'WHEN CAST(? AS nvarchar(128))' in sql:
                result.fetchone.return_value = (args[0].casefold() == args[1].casefold(),)
            elif sql.startswith('SELECT 1 FROM sys.server_principals'):
                result.fetchone.return_value = None
            elif 'IsLocked' in sql:
                assert 'CASE WHEN name = ?' in sql
                result.fetchone.return_value = None
                if principal:
                    matches = principal[0] == args[0] if case_sensitive else principal[0].casefold() == args[0].casefold()
                    result.fetchone.return_value = (*principal, matches)
            elif 'sys.server_role_members' in sql:
                result.fetchone.return_value = protected
            elif 'sys.databases' in sql:
                result.fetchall.return_value = [('other',)]
            elif 'sys.database_principals' in sql:
                result.fetchone.return_value = ('reader',) if '[lab]' in sql or other_db else None
            elif sql.startswith(('ALTER LOGIN', 'DROP USER', 'DROP LOGIN')):
                mutations.append(sql)
                if blocked and sql.startswith(blocked[0]):
                    raise pyodbc.Error('42000', f'driver-private ({blocked[1]})')
            else:
                result.fetchone.return_value = (int(visible),)
            return result

        conn.execute.side_effect = execute
        for principal, visible, case_sensitive, found, words in [
                (None, False, False, False, 'cannot see'), (None, True, False, False, 'No account with that name was found.'),
                (('Reader', False, 0), True, True, True, 'Match its upper and lower case'),
                (('Reader', True, 0), True, False, True, 'disabled'),
                (('Reader', False, 1), True, False, True, 'locked'), (('reader', False, 0), True, False, True, 'password')]:
            result = call('POST', '/access/diagnose', dict(target, authority=authority))
            assert result['found'] is found and words in result['message'], result
        assert not mutations
        assert all(c.args[0].lstrip().startswith('SELECT') for c in conn.execute.call_args_list)
        review = call('POST', '/access/review', dict(target, id='new', name='New', username='new'))
        created = call('POST', '/access/create', dict(authority, token=review['token']))
        assert created['password'] and created['password'] not in str(call('GET'))
        call('DELETE', '/new')
        invalid = call('POST', '/access/diagnose', dict(target, authority=[authority]), 422)
        assert isinstance(invalid['detail'], str)
        check_snapshot_during_save(call, sources, profile, verify)
        check_package_assignment(call, client, service, profile)
        account = dict(authority, revision=call('GET')[0]['revision'])
        call('POST', body=profile)
        connect.reset_mock()
        call('POST', '/reader/password', authority, 422)
        call('DELETE', '/reader', dict(authority, drop_login=True), 422)
        for method, path, body in [('POST', '/reader/password', account),
                                   ('DELETE', '/reader', dict(account, drop_login=True))]:
            assert 'changed' in call(method, path, body, 409)['detail']
        connect.assert_not_called()
        account['revision'] = call('GET')[0]['revision']
        drop = dict(account, drop_login=True)
        protected_routes = [('POST', '/access/diagnose', dict(target, authority=authority)),
                            ('POST', '/reader/password', account), ('DELETE', '/reader', drop)]
        app.dependency_overrides[get_current_user] = lambda: dict(username='viewer', role='user')
        for method, path, body in protected_routes:
            call(method, path, body, 403)
        app.dependency_overrides[get_current_user] = lambda: dict(username='local', role='admin')
        remote = TestClient(app, client=('10.1.2.3', 1234))
        for method, path, body in protected_routes:
            assert remote.request(method, base + path, json=body).status_code == 403
        check_reader_refusals(call, protected_routes[1:], sources, mutations)
        for method, path, body in protected_routes[1:]:
            for protected, words in [(('U', 0, 0, 0), 'SQL login'), (('S', 1, 0, 0), 'sa'),
                                     (('S', 0, 1, 0), 'own login'), (('S', 0, 0, 1), 'server role')]:
                result = call(method, path, body, 400)
                assert words in result['detail'] and not mutations
            protected = ('S', 0, 0, 0)
            with patch.dict(get_database_service()._primary_config, server='sql', user='reader'):
                assert 'RobotControl' in call(method, path, body, 400)['detail']
            call('POST', body=dict(profile, id='shared', name='Shared', database='other'))
            assert 'Shared' in call(method, path, body, 400)['detail']
            call('DELETE', '/shared')
            call('POST', body=dict(profile, id='alias', name='Alias', server='alias', access='operation'))
            assert 'Alias' in call(method, path, body, 400)['detail']
            call('DELETE', '/alias')
        call('POST', body=dict(profile, id='operation', username='writer', access='operation'))
        call('POST', '/operation/password', account, 409)
        call('DELETE', '/operation', drop, 409)
        call('DELETE', '/operation')
        verify.reset_mock()
        saved_password = profile['password']

        def refuse_old_password(settings, **kwargs):
            if 'UID={reader}' in settings and f'PWD={{{saved_password}}}' in settings:
                raise pyodbc.Error('28000', 'driver-private (18456)')
            return conn

        with patch('pyodbc.connect', side_effect=refuse_old_password) as recovery:
            result = call('POST', '/reader/password', account)
        assert 'PWD={previous}' in recovery.call_args_list[0].args[0]
        saved_password = result['password']
        assert f'PWD={{{saved_password}}}' in recovery.call_args.args[0]
        assert result['password'] not in str(call('GET')) and 'one-off-secret' not in sources.path.read_text()
        assert result['saved'] and result['password'] in mutations[-1] and verify.called
        account['revision'] = call('GET')[0]['revision']
        drop['revision'] = account['revision']
        old = sources.path.read_bytes()
        for failure in [patch.object(conn, 'commit', side_effect=pyodbc.Error('08S01', 'driver-private')),
                        patch('backend.services.report_sources.assert_read_only', side_effect=[None, RuntimeError()]),
                        patch.object(sources, '_save', side_effect=OSError())]:
            with failure:
                result = call('POST', '/reader/password', account)
                assert not result['saved'] and result['password'] in mutations[-1]
                assert sources.path.read_bytes() == old
        blocked = ('ALTER LOGIN', 15247)
        assert 'detail' in call('POST', '/reader/password', account, 400)
        for blocked, reason in [(('DROP USER', 15138), 'owns objects'), (('DROP LOGIN', 15434), 'active session'),
                                (('DROP LOGIN', 15247), 'administrator')]:
            conn.rollback.reset_mock()
            assert reason in call('DELETE', '/reader', drop, 400)['detail']
            conn.rollback.assert_called_once()
            assert sources.path.read_bytes() == old
        blocked = None
        other_db = True
        assert 'other' in call('DELETE', '/reader', drop, 400)['detail']
        other_db = False
        sources.bind('package', ['primary'], {'primary': 'reader'})
        connect.reset_mock()
        call('DELETE', '/reader', drop, 409)
        connect.assert_not_called()
        sources.unbind('package')
        sources.set_viewer('reader')
        connect.reset_mock()
        call('DELETE', '/reader', drop, 409)
        connect.assert_not_called()
        call('POST', body=dict(profile, id='viewer', username='viewer'))
        sources.set_viewer('viewer')
        entered, release = Event(), Event()

        def pause_drop(sql, *args):
            if sql.startswith('DROP LOGIN'):
                entered.set()
                assert release.wait(10)
            return execute(sql, *args)

        with patch('pyodbc.connect', side_effect=refuse_old_password) as recovery, \
                patch.object(conn, 'execute', side_effect=pause_drop), ThreadPoolExecutor(max_workers=2) as pool:
            removal = pool.submit(call, 'DELETE', '/reader', drop)
            try:
                assert entered.wait(5)
                assignment = pool.submit(client.put, '/api/database/tools/viewer-source', json={'source_id': 'reader'})
                assert assignment.result(timeout=2).status_code == 409
                pool.submit(sources.bind, 'package', ['primary'], {'primary': 'viewer'}).result(timeout=2)
            finally:
                release.set()
            removal.result()
        assert f'PWD={{{saved_password}}}' in recovery.call_args_list[0].args[0]
        assert mutations[-2:] == ['DROP USER [reader]', 'DROP LOGIN [reader]']
        assert 'reader' not in sources.state['sources']
        assert sources.bindings('package') == {'primary': 'viewer'}
        check_pooled_removal(call, sources, profile, authority, conn)

        # Older profiles can predate revision tokens.
        stored = json.loads(sources.path.read_text())
        del stored['sources']['viewer']['revision']
        sources.path.write_text(json.dumps(stored))
        legacy = ReportSources(Path(directory))
        assert legacy.list()[0]['revision'] == legacy.get('viewer')['revision']
    print('PASS database account help')


if __name__ == '__main__':
    run()
