"""Local SQL Server report connections. Database grants, not Python isolation."""
from contextlib import contextmanager, ExitStack
import copy
import json
import math
import re
import threading
import uuid
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from backend.services.database_packages import LOOKUP_ORDERS, PackageError, IDENTIFIER
from backend.utils.filesystem import replace_file
from backend.utils.odbc_driver import pyodbc
from backend.utils.secret_cipher import encrypt_secret, decrypt_secret


class ExcessPermissions(PackageError):
    pass


class SignInRefused(PackageError):
    pass


_KEEP_WRITER = object()


def odbc_connection_string(settings):
    # Brace every value so credentials and names cannot add connection settings.
    def quoted(value):
        return '{' + str(value).replace('}', '}}') + '}'
    return ';'.join(f'{key}={quoted(value)}' for key, value in settings.items())


def sql_error_codes(exc):
    args = getattr(exc, 'args', ())
    state = str(args[0]) if args and re.fullmatch(r'[A-Z0-9]{5}', str(args[0])) else None
    return state, {int(n) for arg in args[1:] for n in re.findall(r'\((-?\d+)\)', str(arg))}


def connection_failure(source, exc, *, signing_in):
    """A plain reason for a failed ODBC connection or query, from the driver's codes only."""
    state, native = sql_error_codes(exc)
    account, server, database = source['username'], source['server'], source['database']
    if 4060 in native:
        return PackageError(f"'{account}' cannot open database '{database}'. Check the database name and that the account has access to it.")
    if signing_in and state == '28000' and 18456 in native:
        # SQL Server gives one answer for an unknown account, a wrong password and a disabled account, on purpose.
        return SignInRefused(f"SQL Server refused the sign-in as '{account}'. The account name, its upper and lower case, "
                "or the password is wrong, or the account is disabled.")
    # 08001 also covers a certificate this PC does not trust (a Windows security code); that is not "not reachable".
    if state == '08001' and any(code < -1000 for code in native):
        return PackageError(f"SQL Server '{server}' answered, but this PC does not trust its certificate. "
                "Turn on Trust server certificate only for a server you know.")
    if state in ('08001', 'HYT00'):
        return PackageError(f"Cannot reach SQL Server '{server}'. Check the server name and that the server is running.")
    return PackageError(f"Cannot use connection '{source['name']}'. Check the connection settings, account permissions and query.")


class ConnectionSettings(BaseModel):
    model_config = ConfigDict(extra='forbid')
    server: str = Field(min_length=1, max_length=300)
    database: str = Field(min_length=1, max_length=128)
    username: str = Field(min_length=1, max_length=128)
    driver: str = Field(default='ODBC Driver 17 for SQL Server', max_length=128)
    trust_certificate: bool = False


class ReportSource(ConnectionSettings):
    id: str = Field(pattern=IDENTIFIER)
    name: str = Field(min_length=1, max_length=100)
    password: str | None = Field(default=None, max_length=1000)
    access: Literal['read', 'operation'] = 'read'


def _check_database_permissions(cursor, allowed):
    permissions = {r[0] for r in cursor.execute("SELECT permission_name FROM sys.fn_my_permissions(NULL, 'DATABASE')").fetchall()}
    denied = permissions - allowed['DATABASE']
    if denied:
        raise ExcessPermissions(f'Report account has database permission {sorted(denied)[0]}. Use a dedicated SELECT-only account.')
    # Per-user IMPERSONATE and other securables are outside database/object grants.
    extra = cursor.execute("SELECT TOP 1 permission_name FROM sys.database_permissions WHERE grantee_principal_id IN (SELECT principal_id FROM sys.user_token) AND state IN ('G','W') AND class NOT IN (0,1,3)").fetchone()
    if extra:
        raise ExcessPermissions(f'Report account has additional permission {extra[0]}. Use a dedicated SELECT-only account.')
    for scope, objects in (
        # SQL Server's guest owns an empty guest schema in system databases.
        # It has no CREATE TABLE permission; ignore that empty placeholder only.
        ('SCHEMA', "SELECT QUOTENAME(name) AS securable FROM sys.schemas s WHERE name NOT IN ('sys','INFORMATION_SCHEMA') AND NOT (name='guest' AND DB_ID()<=4 AND USER_NAME()='guest' AND NOT EXISTS (SELECT 1 FROM sys.objects o WHERE o.schema_id=s.schema_id))"),
        ('OBJECT', "SELECT QUOTENAME(SCHEMA_NAME(schema_id))+'.'+QUOTENAME(name) AS securable FROM sys.objects WHERE is_ms_shipped=0"),
    ):
        denied = cursor.execute(f"SELECT TOP 1 securable, permission_name FROM ({objects}) AS objects CROSS APPLY sys.fn_my_permissions(securable, '{scope}') AS permissions WHERE permission_name NOT IN ('SELECT','VIEW DEFINITION')").fetchone()
        if denied:
            raise ExcessPermissions(f'Report account has {denied[1]} on {denied[0]}. Use SELECT-only access.')


def assert_read_only(cursor, *, mapped_databases=()):
    """Conservatively reject effective grants beyond reading, at every SQL scope.

    No probe writes or permission changes. Called for each opened connection, so
    previously checked credentials cannot silently acquire write privileges.
    Trusted Python can still obtain other credentials; this is not a sandbox.
    """
    allowed = {
        'SERVER': {'CONNECT SQL', 'VIEW ANY DATABASE', 'VIEW ANY DEFINITION', 'VIEW SERVER STATE'},
        'DATABASE': {'CONNECT', 'SELECT', 'VIEW DEFINITION', 'VIEW DATABASE STATE',
                     'VIEW ANY COLUMN MASTER KEY DEFINITION', 'VIEW ANY COLUMN ENCRYPTION KEY DEFINITION'},
        'SCHEMA': {'SELECT', 'VIEW DEFINITION'},
        'OBJECT': {'SELECT', 'VIEW DEFINITION'},
    }
    permissions = {r[0] for r in cursor.execute("SELECT permission_name FROM sys.fn_my_permissions(NULL, 'SERVER')").fetchall()}
    denied = permissions - allowed['SERVER']
    if denied:
        raise ExcessPermissions(f'Report account has server permission {sorted(denied)[0]}. Use a dedicated SELECT-only account.')
    if 'VIEW ANY DATABASE' not in permissions:
        raise PackageError('Report account needs VIEW ANY DATABASE so access to other databases can be checked.')
    extra = cursor.execute("SELECT TOP 1 permission_name FROM sys.server_permissions WHERE grantee_principal_id IN (SELECT principal_id FROM sys.login_token) AND state IN ('G','W') AND class<>100 AND NOT (class=105 AND permission_name='CONNECT')").fetchone()
    if extra:
        raise ExcessPermissions(f'Report account has additional server permission {extra[0]}. Use a dedicated SELECT-only account.')
    original = cursor.execute('SELECT DB_NAME()').fetchone()[0]
    # Check all accessible user databases, including permissions reached by
    # three-part table names. System temp objects are outside report data.
    names = [r[0] for r in cursor.execute("SELECT name FROM sys.databases WHERE database_id<>2 AND HAS_DBACCESS(name)=1").fetchall()]
    try:
        for name in set(names + [original]).union(mapped_databases):
            cursor.execute('USE [' + name.replace(']', ']]') + ']')
            _check_database_permissions(cursor, allowed)
    finally:
        cursor.execute('USE [' + original.replace(']', ']]') + ']')


def _upgrade_sources(state):
    state['operation_bindings'] = state.get('operation_bindings', {})
    for source in state['sources'].values():
        source.setdefault('access', 'read')
    state.setdefault('viewer_source', next((source['id'] for source in state['sources'].values()
                                           if source['access'] == 'read'), None))


class ReportSources:
    def __init__(self, root):
        self.path = Path(root) / 'report-sources.json'
        self.lock = threading.RLock()
        self.account_lock = threading.RLock()
        self._removing = None
        if self.path.exists():
            from backend.services.stored_data import upgrade_json, UpgradeStopped
            try:
                upgrade_json(self.path, {2: _upgrade_sources})
                self.state = json.loads(self.path.read_text('utf-8'))
                for source in self.state['sources'].values():
                    if 'revision' not in source:
                        source['revision'] = uuid.uuid4().hex
            except UpgradeStopped as exc:
                raise PackageError(str(exc), 409) from exc
        else:
            self.state = {'version': 2, 'sources': {}, 'bindings': {}, 'operation_bindings': {}, 'viewer_source': None}

    def get(self, source_id, access='read'):
        with self.lock:
            source = self.state['sources'].get(source_id)
            if not source or source['access'] != access:
                raise PackageError('Choose a configured ' + ('read-only' if access == 'read' else 'operation') + ' connection.', 409)
            return copy.deepcopy(source)

    def viewer(self):
        with self.lock:
            source_id = self.state.get('viewer_source')
            return self.get(source_id) if source_id else None

    def set_viewer(self, source_id):
        with self.lock:
            self.get(source_id)
            state = copy.deepcopy(self.state)
            state['viewer_source'] = source_id
            self._save(state)

    def operation_target(self, package_id):
        with self.lock:
            return self.get(self.state['operation_bindings'].get(package_id), 'operation')

    def bind_operation(self, package_id, source_id):
        self.bind(package_id, operation_source=source_id)

    def _save(self, state):
        if self._removing is not None and self._removal_blocker(state, self._removing):
            # An assignment cannot claim the login while its SQL deletion is in flight.
            raise PackageError('This connection is being removed. Choose another connection.', 409)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(state), encoding='utf-8')
        replace_file(temporary, self.path)
        self.state = state

    def list(self):
        with self.lock:
            return [{k: v for k, v in source.items() if k != 'password_encrypted'} | {'has_password': True}
                    for source in self.state['sources'].values()]

    def save(self, source):
        value = source.model_dump(exclude={'password'})
        # A verified login must not be rotated or removed before its profile is saved.
        with self.account_lock:
            with self.lock:
                old = self.state['sources'].get(source.id, {})
            if old and old.get('access', 'read') != source.access:
                raise PackageError('Create a separate connection when changing its access type.')
            if source.password is not None:
                value['password_encrypted'] = encrypt_secret(source.password)
            else:
                value['password_encrypted'] = old.get('password_encrypted')
            if not value['password_encrypted']:
                raise PackageError('Enter the account password.')
            value['revision'] = uuid.uuid4().hex
            with self.open(value):
                pass
            with self.lock:
                state = copy.deepcopy(self.state)
                state['sources'][source.id] = value
                self._save(state)
        return {'message': 'Connection and effective read permissions checked.' if source.access == 'read' else 'Operation connection checked and saved.'}

    @staticmethod
    def _removal_blocker(state, source_id):
        if source_id == state.get('viewer_source'):
            return 'Tables and Stored procedures use this connection. Choose another in Database settings first.'
        if any(source_id in mapping.values() for mapping in state['bindings'].values()) or source_id in state['operation_bindings'].values():
            return 'This connection is assigned to a package. Change its mappings first.'
        return None

    def remove(self, source_id, before_remove=None):
        with self.account_lock:
            with self.lock:
                blocker = self._removal_blocker(self.state, source_id)
                if blocker:
                    raise PackageError(blocker, 409)
                self._removing = source_id
            try:
                if before_remove:
                    before_remove()
                with self.lock:
                    state = copy.deepcopy(self.state)
                    state['sources'].pop(source_id, None)
                    try:
                        self._save(state)
                    except OSError:
                        if before_remove:
                            raise PackageError('The login was deleted. RobotControl could not remove the saved connection.') from None
                        raise
            finally:
                with self.lock:
                    self._removing = None

    @staticmethod
    def aliases(manifest):
        return sorted({alias for tool in manifest['tools']
                       for alias in tool.get('sources', [])})

    def bindings(self, package_id):
        with self.lock:
            return dict(self.state['bindings'].get(package_id, {}))

    def bind(self, package_id, aliases=(), mapping=None, *, operation_source=_KEEP_WRITER):
        """Save the supplied assignments together. An explicit None clears the writer."""
        with self.lock:
            state = copy.deepcopy(self.state)
            if mapping is not None:
                if set(mapping) != set(aliases) or any(x not in state['sources'] or state['sources'][x].get('access', 'read') != 'read' for x in mapping.values()):
                    raise PackageError('Choose a report connection for every source alias.')
                state['bindings'][package_id] = dict(mapping)
            if operation_source is not _KEEP_WRITER:
                if operation_source:
                    self.get(operation_source, 'operation')
                state['operation_bindings'][package_id] = operation_source
            self._save(state)

    def unbind(self, package_id):
        with self.lock:
            state = copy.deepcopy(self.state)
            state['bindings'].pop(package_id, None)
            state['operation_bindings'].pop(package_id, None)
            self._save(state)

    def snapshot(self, package_id, aliases, mapping=None):
        with self.lock:
            mapping = mapping if mapping is not None else self.state['bindings'].get(package_id, {})
            if any(mapping.get(x) not in self.state['sources'] for x in aliases):
                raise PackageError('Connection setup needed. Ask a local administrator to assign read-only report connections.', 409)
            return {x: self.get(mapping[x]) for x in aliases}

    @contextmanager
    def open(self, source):
        config = {'DRIVER': source['driver'], 'SERVER': source['server'], 'DATABASE': source['database'],
                  'UID': source['username'], 'PWD': decrypt_secret(source['password_encrypted']),
                  'Encrypt': 'yes', 'TrustServerCertificate': 'yes' if source['trust_certificate'] else 'no'}
        conn = None
        try:
            conn = pyodbc.connect(odbc_connection_string(config), timeout=8)
            conn.timeout = 30
            if source['access'] == 'read':
                with conn.cursor() as cursor:
                    assert_read_only(cursor)
            else:
                conn.execute('SELECT DB_NAME()').fetchone()
            yield conn
        except pyodbc.Error as exc:
            # Driver errors can disclose addresses/usernames; never expose passwords.
            raise connection_failure(source, exc, signing_in=conn is None) from None
        finally:
            if conn is not None:
                conn.close()

    @contextmanager
    def connections(self, snapshot):
        with ExitStack() as stack:
            yield {name: stack.enter_context(self.open(source)) for name, source in snapshot.items()}


# Each order ends with the other column, so equal labels or values still page deterministically.
LOOKUP_ORDER_SQL = {'label': '[label], [value]', 'label_desc': '[label] DESC, [value] DESC',
                    'value': '[value], [label]', 'value_desc': '[value] DESC, [label]'}
assert set(LOOKUP_ORDER_SQL) == set(LOOKUP_ORDERS)


def lookup_rows(conn, field, values, search='', page=1, selected=None):
    lookup = field.lookup
    if any(values.get(x) is None or values.get(x) == '' for x in lookup.parameters):
        raise PackageError(f'Choose the inputs required by {field.label} first.')
    query = lookup.query.strip()
    # This restriction makes a composable subquery, not a security boundary.
    if not re.match(r'^SELECT\b', query, re.I) or ';' in query or '--' in query or '/*' in query:
        raise PackageError(f'{field.label}: use one SELECT query without comments or a trailing semicolon.')
    params = [values[x] for x in lookup.parameters]
    where = '[value] = ?' if selected is not None else 'CAST([label] AS nvarchar(2000)) LIKE ?'
    params.append(selected if selected is not None else '%' + search.replace('[', '[[]').replace('%', '[%]').replace('_', '[_]') + '%')
    # ROW_NUMBER also supports deployed SQL Server 2008 installations. The order clause comes
    # from this fixed table, never from package text.
    order = LOOKUP_ORDER_SQL[lookup.order]
    sql = f'SELECT [value], [label] FROM (SELECT [value], [label], ROW_NUMBER() OVER (ORDER BY {order}) AS rn FROM (SELECT DISTINCT [value], [label] FROM ({query}) AS options WHERE {where}) AS distinct_options) AS numbered WHERE rn > ? AND rn <= ? ORDER BY rn'
    params.extend([(page - 1) * 25, (page - 1) * 25 + 26])
    conn.timeout = 30
    with conn.cursor() as cursor:
        rows = cursor.execute(sql, params).fetchall()
    result = []
    for value, label in rows[:25]:
        if lookup.value_type == 'text':
            value = str(value) if value is not None else None
        elif lookup.value_type == 'integer':
            if value is None or int(value) != value:
                raise PackageError(f'{field.label}: query returned a non-integer value.')
            value = int(value)
        else:
            try:
                value = float(value)
                if not math.isfinite(value):
                    raise ValueError()
            except (ValueError, TypeError, OverflowError):
                raise PackageError(f'{field.label}: query returned an invalid number.')
        if value is not None:
            result.append({'value': value, 'label': str(label) if label is not None else str(value)})
    return {'options': result, 'has_more': len(rows) > 25}


def validate_choices(tool, inputs, connections):
    for field in tool.inputs:
        if field.lookup and field.name in inputs:
            options = lookup_rows(connections[field.lookup.source], field, inputs, selected=inputs[field.name])['options']
            if not any(x['value'] == inputs[field.name] for x in options):
                raise PackageError(f'{field.label} is no longer available. Choose it again.')
