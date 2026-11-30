"""Route checks with fake ODBC only.
Failure cases: unsafe driver text, ambiguous sign-in, hidden or case-mismatched
logins, disabled/locked readers, uncertain commit, failed verification/storage,
protected/shared logins, changed reader permissions, partial assignments and removal,
pooled reader sessions and Windows-only sign-in.
"""
from concurrent.futures import ThreadPoolExecutor
import json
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
from backend.services.report_sources import ExcessPermissions, ReportSources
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


EXCESS_RIGHTS = 'This login has rights RobotControl did not give it. Change it in SQL Server Management Studio.'


def check_reader_refusals(call, routes, sources, mutations):
    before = sources.path.read_bytes()
    permission = 'Report account has EXECUTE on [dbo].[run]. Use SELECT-only access.'
    for method, path, body in routes:
        for error, reason in [(ExcessPermissions(permission), EXCESS_RIGHTS),
                              (pyodbc.Error('28000', 'driver-private (18456)'), 'Cannot use connection')]:
            with patch('backend.services.report_sources.assert_read_only', side_effect=error):
                detail = call(method, path, body, 400)['detail']
                assert reason in detail, detail
            assert not mutations and sources.path.read_bytes() == before
        with patch('pyodbc.connect', side_effect=pyodbc.Error('08001', 'driver-private (53)')):
            assert 'Cannot reach' in call(method, path, body, 400)['detail']
            assert not mutations and sources.path.read_bytes() == before


def check_reader_removal(call, sources, profile, authority, conn):
    call('POST', body=profile)
    drop = dict(authority, revision=sources.get('reader')['revision'], drop_login=True)
    reader = MagicMock()

    def connect(settings, **kwargs):
        assert pyodbc.pooling is False, 'Closing a pooled connection can leave the reader signed in'
        if 'UID={reader}' in settings:
            return reader
        reader.close.assert_called_once()
        return conn

    conn.execute.reset_mock()
    with patch('pyodbc.connect', side_effect=connect):
        call('DELETE', '/reader', drop)
    statements = [c.args[0] for c in conn.execute.call_args_list]
    assert 'DROP LOGIN [reader]' in statements
    assert all('dm_exec_sessions' not in sql and 'KILL' not in sql for sql in statements)
    assert 'reader' not in sources.state['sources']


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
        windows_only = False
        principal = ('reader', False, 0)
        case_sensitive = False
        protected = ('S', 0, 0, 0)
        other_db = False
        database_role = None
        server_grant = None
        server_major = 15
        server_owner = None
        database_owner = None
        saved_user = ('reader', 'INSTANCE')
        blocked = None
        mutations = []

        impersonated = False

        def admin_execute(sql, *args):
            nonlocal impersonated
            result = MagicMock()
            if sql.startswith('EXECUTE AS'):
                assert sql == "EXECUTE AS LOGIN = N'reader'" and not impersonated
                impersonated = True
                return result
            if sql == 'REVERT':
                assert impersonated
                impersonated = False
                return result
            assert not impersonated
            if server_major == 10 and (
                    ('sys.server_principals' in sql and 'owning_principal_id' in sql) or
                    'authentication_type' in sql):
                raise pyodbc.Error('42S22', 'Invalid column name (207)')
            if "SERVERPROPERTY('ProductVersion')" in sql:
                result.fetchone.return_value = (server_major,)
            elif "SERVERPROPERTY('IsIntegratedSecurityOnly')" in sql:
                result.fetchone.return_value = (int(windows_only),)
            elif 'WHEN CAST(? AS nvarchar(128))' in sql:
                result.fetchone.return_value = (args[0].casefold() == args[1].casefold(),)
            elif sql.lstrip().startswith('SELECT 1 FROM sys.server_principals WHERE owning_principal_id='):
                result.fetchone.return_value = (1,) if server_owner == 'server_principals' else None
            elif sql.startswith('SELECT 1 FROM sys.server_principals'):
                result.fetchone.return_value = None
            elif 'IsLocked' in sql:
                assert 'CASE WHEN name = ?' in sql
                result.fetchone.return_value = None
                if principal:
                    matches = principal[0] == args[0] if case_sensitive else principal[0].casefold() == args[0].casefold()
                    result.fetchone.return_value = (*principal, matches)
            elif 'sys.database_role_members' in sql:
                owns = database_owner and f'FROM sys.{database_owner} WHERE principal_id=USER_ID(?)' in sql
                result.fetchone.return_value = (1,) if database_role or owns else None
            elif 'sys.server_permissions' in sql:
                owns = server_owner and f'sys.{server_owner}' in sql
                result.fetchone.return_value = (1,) if server_grant or owns else None
            elif 'sys.server_role_members' in sql:
                result.fetchone.return_value = protected
            elif 'sys.databases' in sql:
                result.fetchall.return_value = [('other',)]
            elif 'sys.database_principals' in sql:
                assert 'sid=SUSER_SID(?)' in sql and args[0] == target['username']
                mapped = saved_user if '[lab]' in sql else (('reader', 'INSTANCE') if other_db else None)
                if mapped and 'AND name=?' in sql and mapped[0] != args[1]:
                    mapped = None
                if mapped and "authentication_type=1" in sql and mapped[1] != 'INSTANCE':
                    mapped = None
                result.fetchone.return_value = (mapped[0],) if mapped else None
            elif sql.startswith(('ALTER LOGIN', 'DROP USER', 'DROP LOGIN')):
                mutations.append(sql)
                if blocked and sql.startswith(blocked[0]):
                    raise pyodbc.Error('42000', f'driver-private ({blocked[1]})')
            else:
                result.fetchone.return_value = (int(visible),)
            return result

        reader_database = 'master'
        inherited_write = False

        def reader_execute(sql):
            nonlocal reader_database
            assert impersonated
            result = MagicMock()
            result.fetchone.return_value = None
            if sql.startswith('USE ['):
                reader_database = sql[5:-1]
            elif "fn_my_permissions(NULL, 'SERVER')" in sql:
                result.fetchall.return_value = [('CONNECT SQL',), ('VIEW ANY DATABASE',)]
            elif "fn_my_permissions(NULL, 'DATABASE')" in sql:
                result.fetchall.return_value = [('CONNECT',), ('SELECT',)]
                if inherited_write and reader_database == 'other':
                    result.fetchall.return_value.append(('UPDATE',))
            elif 'SELECT DB_NAME()' in sql:
                result.fetchone.return_value = ('master',)
            elif 'sys.databases' in sql:
                result.fetchall.return_value = [('lab',)]
            return result

        cursor = conn.cursor.return_value
        cursor.__enter__.return_value = cursor
        cursor.execute.side_effect = reader_execute
        conn.execute.side_effect = admin_execute
        for principal, visible, case_sensitive, found, words in [
                (None, False, False, False, 'cannot see'), (None, True, False, False, 'No account with that name was found.'),
                (('Reader', False, 0), True, True, True, 'Match its upper and lower case'),
                (('Reader', True, 0), True, False, True, 'disabled'),
                (('Reader', False, 1), True, False, True, 'locked'), (('reader', False, 0), True, False, True, 'password')]:
            result = call('POST', '/access/diagnose', dict(target, authority=authority))
            assert result['found'] is found and words in result['message'], result
        windows_only = True
        for principal in [('reader', False, 0), None]:
            result = call('POST', '/access/diagnose', dict(target, authority={'windows_auth': True}))
            assert result['found'] is bool(principal), result
            assert 'Windows sign-in only' in result['message'] and 'password' not in result['message'], result
        windows_only = False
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
                                     (('S', 0, 1, 0), 'own login'), (('S', 0, 0, 1), EXCESS_RIGHTS)]:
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

        before = sources.path.read_bytes()
        for method, path, body in protected_routes[1:]:
            server_major = 15
            for saved_user in [None, ('alias', 'INSTANCE'), ('reader', 'DATABASE')]:
                assert 'mapped' in call(method, path, body, 400)['detail']
                assert not mutations and sources.path.read_bytes() == before
            saved_user = ('reader', 'INSTANCE')
            for database_owner in ['certificates', 'asymmetric_keys']:
                assert call(method, path, body, 400)['detail'] == EXCESS_RIGHTS
                assert not mutations and sources.path.read_bytes() == before
            database_owner = None
            for server_major, server_owner in [(15, 'server_principals'), (15, 'endpoints'), (10, 'endpoints')]:
                assert call(method, path, body, 400)['detail'] == EXCESS_RIGHTS
                assert not mutations and sources.path.read_bytes() == before
            server_owner = None
        # Exercise direct grants, ordinary recovery and removal on the 2008 R2 catalog too.
        server_major = 10
        for stale in (True, False):
            with patch('pyodbc.connect', side_effect=refuse_old_password if stale else None, return_value=conn):
                for method, path, body in protected_routes[1:]:
                    for database_role, server_grant, role_member in [
                            ('db_datawriter', None, 0), (None, 'ALTER ANY LOGIN', 0), (None, None, 1)]:
                        protected = ('S', 0, 0, role_member)
                        assert call(method, path, body, 400)['detail'] == EXCESS_RIGHTS
                        assert not mutations and sources.path.read_bytes() == before
                    database_role = server_grant = None
                    protected = ('S', 0, 0, 0)
                    other_db = inherited_write = True
                    assert call(method, path, body, 400)['detail'] == EXCESS_RIGHTS
                    assert not impersonated and not mutations and sources.path.read_bytes() == before
                    other_db = inherited_write = False
        with patch('pyodbc.connect', side_effect=refuse_old_password) as recovery:
            def cursor_exit(*_):
                assert not impersonated, 'Cursor exit would commit the administrator inspection'
                return False

            cursor.__exit__.side_effect = cursor_exit
            result = call('POST', '/reader/password', account)
        assert 'PWD={previous}' in recovery.call_args_list[0].args[0]
        saved_password = result['password']
        assert f'PWD={{{saved_password}}}' in recovery.call_args.args[0]
        assert result['password'] not in str(call('GET')) and 'one-off-secret' not in sources.path.read_text()
        assert result['saved'] and result['password'] in mutations[-1] and verify.called
        account['revision'] = call('GET')[0]['revision']
        drop['revision'] = account['revision']
        old = sources.path.read_bytes()
        unsaved = 'The password changed. RobotControl did not save it.'
        reason = 'Report account has database permission INSERT. Use a dedicated SELECT-only account.'
        permission_check = 'backend.services.report_sources.assert_read_only'
        for failure, message in [
            (patch.object(conn, 'commit', side_effect=pyodbc.Error('08S01', 'driver-private')),
             'The password may have changed. RobotControl did not save it.'),
            (patch(permission_check, side_effect=[None, PackageError(reason)]), f'{unsaved} {reason}'),
            (patch(permission_check, side_effect=[None, RuntimeError()]), unsaved),
            (patch.object(sources, '_save', side_effect=OSError()), unsaved),
        ]:
            with failure:
                result = call('POST', '/reader/password', account)
                assert result['message'] == message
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
            return admin_execute(sql, *args)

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
        check_reader_removal(call, sources, profile, authority, conn)

        # Older profiles can predate revision tokens.
        stored = json.loads(sources.path.read_text())
        del stored['sources']['viewer']['revision']
        sources.path.write_text(json.dumps(stored))
        legacy = ReportSources(Path(directory))
        assert legacy.list()[0]['revision'] == legacy.get('viewer')['revision']
    print('PASS database account help')


if __name__ == '__main__':
    run()
