"""Explicit, reviewed creation of a new SQL read-only identity."""
from contextlib import closing, contextmanager
import secrets
import logging
import time
import uuid
from pydantic import BaseModel, ConfigDict, Field
from backend.services.database_packages import PackageError
from backend.services.database import get_database_service
from backend.services.report_sources import (
    ConnectionSettings, ExcessPermissions, ReportSource, SignInRefused, assert_read_only,
    odbc_connection_string, sql_error_codes,
)
from backend.utils.odbc_driver import pyodbc

logger = logging.getLogger(__name__)
EXCESS_RIGHTS = 'This login has rights RobotControl did not give it. Change it in SQL Server Management Studio.'


def setup_error(exc, stage, source, authority):
    """Expose known causes and numeric diagnostics, never raw ODBC/SQL text."""
    if isinstance(exc, PackageError):
        return str(exc)
    state, codes = sql_error_codes(exc)
    codes = sorted(codes)[:8]
    logger.warning('Read-only account setup failed: stage=%s sqlstate=%s codes=%s', stage, state, codes)
    if 15025 in codes:
        return f"SQL login '{source.username}' already exists. Choose a new name, such as RobotControl_ReadOnly. Existing logins are not changed."
    if 15023 in codes:
        return f"Database user '{source.username}' already exists in {source.database}. Choose a different new login name."
    if any(code in codes for code in (911, 4060, 916)):
        return f"Cannot open database '{source.database}' with the setup account. Check the database name and that account's access."
    if state == '28000' or 18456 in codes:
        return ('SQL Server rejected RobotControl\'s Windows sign-in. Uncheck the Windows option and use an authorized SQL administrator.'
                if authority.windows_auth else 'SQL Server rejected the administrator sign-in. Check the SQL administrator account and password.')
    if any(code in codes for code in (15247, 229)):
        who = "RobotControl's Windows account" if authority.windows_auth else 'This SQL account'
        return f'{who} lacks permission for {stage}. Use an authorized SQL administrator or download the setup SQL for them.'
    if state in ('IM002', 'IM003'):
        return 'The selected ODBC driver is unavailable on the RobotControl computer. Check Driver in Details.'
    if stage == 'connect':
        return f'Cannot connect to SQL Server using the setup account. Check Server and the certificate settings in Details. SQLSTATE: {state or "unavailable"}.'
    diagnostic = ' · '.join(x for x in [f'SQLSTATE {state}' if state else '', 'SQL '+', '.join(map(str,codes)) if codes else ''] if x)
    return f'Account setup failed during {stage}. {diagnostic}. Download the setup SQL for your administrator.'


class Authority(BaseModel):
    model_config = ConfigDict(extra='forbid')
    windows_auth: bool = False
    username: str = Field(default='', max_length=128)
    password: str = Field(default='', max_length=1000)


class ProvisionAuthority(Authority):
    token: str = Field(pattern=r'^[0-9a-f]{32}$')


class DiagnoseAccount(ConnectionSettings):
    authority: Authority


class SavedAccountAuthority(Authority):
    revision: str = Field(min_length=1, max_length=64)


class RemoveAccount(SavedAccountAuthority):
    drop_login: bool = Field(default=False, strict=True)


def new_password():
    return secrets.token_urlsafe(36) + 'aA1!'


def identifier(value):
    return '[' + value.replace(']', ']]') + ']'


def rollback_confirmed(conn):
    try:
        conn.rollback()
    except pyodbc.Error:
        return False
    return True


@contextmanager
def administrator_connection(source, authority):
    config = dict(DRIVER=source.driver, SERVER=source.server, DATABASE='master', Encrypt='yes',
                  TrustServerCertificate='yes' if source.trust_certificate else 'no')
    if authority.windows_auth:
        config['Trusted_Connection'] = 'yes'
    else:
        if not authority.username or not authority.password:
            raise PackageError('Enter the SQL administrator account and password.')
        config.update(UID=authority.username, PWD=authority.password)
    conn = None
    try:
        try:
            conn = pyodbc.connect(odbc_connection_string(config), timeout=8)
            conn.timeout = 30
        except pyodbc.Error as exc:
            raise PackageError(setup_error(exc, 'connect', source, authority)) from None
        yield conn
    finally:
        if conn is not None:
            try:
                conn.close()
            except pyodbc.Error:
                logger.warning('Could not close the account setup connection')


class DatabaseAccess:
    def __init__(self, sources):
        self.sources = sources
        self.reviews = {}

    def review(self, source: ReportSource, owner):
        if source.access != 'read' or source.password:
            raise PackageError('Create a new read-only account; its password is generated automatically.')
        with self.sources.lock:
            if source.id in self.sources.state['sources']:
                raise PackageError('Choose a new connection ID. Existing accounts are never changed.')
            self.reviews = {k: v for k, v in self.reviews.items() if v['expires'] > time.time()}
            if len(self.reviews) >= 50:
                raise PackageError('Too many open account reviews. Try again later.', 429)
            token = uuid.uuid4().hex
            self.reviews[token] = dict(source=source, owner=owner, expires=time.time()+600)
        return dict(token=token, server=source.server, database=source.database, account=source.username,
                    grants=['CONNECT', 'SELECT on this database', 'VIEW DEFINITION on this database', 'EXECUTE denied on this database'],
                    sql=self.script(source, '<REPLACE_WITH_STRONG_PASSWORD>'))

    @staticmethod
    def script(source, password):
        login = identifier(source.username)
        return (f"CREATE LOGIN {login} WITH PASSWORD=N'{password.replace(chr(39), chr(39)*2)}', CHECK_POLICY=ON;\n"
                f"USE {identifier(source.database)};\nCREATE USER {login} FOR LOGIN {login};\n"
                f"GRANT CONNECT, SELECT, VIEW DEFINITION TO {login};\n"
                f"DENY EXECUTE TO {login};\n")

    def create(self, authority, owner):
        with self.sources.account_lock:
            with self.sources.lock:
                review = self.reviews.get(authority.token)
                if not review or review['owner'] != owner or review['expires'] < time.time():
                    raise PackageError('Account review expired. Review the settings again.', 409)
                source = review['source']
                del self.reviews[authority.token]  # Do not repeat a partially completed setup.
                if source.id in self.sources.state['sources']:
                    raise PackageError('Connection already exists. Review a new connection.', 409)
            with administrator_connection(source, authority) as conn:
                created = False
                password = new_password()
                try:
                    stage = 'check login name'
                    if conn.execute('SELECT 1 FROM sys.server_principals WHERE name = ?', (source.username,)).fetchone():
                        raise PackageError(f"SQL login '{source.username}' already exists. Choose a new name, such as RobotControl_ReadOnly. Existing logins are not changed.")
                    # CREATE rejects an existing name; never ALTER an existing principal.
                    login = identifier(source.username)
                    stage = 'create login'
                    conn.execute(f"CREATE LOGIN {login} WITH PASSWORD=N'{password}', CHECK_POLICY=ON")
                    stage = 'open database'
                    conn.execute(f'USE {identifier(source.database)}')
                    stage = 'create database user'
                    conn.execute(f'CREATE USER {login} FOR LOGIN {login}')
                    stage = 'grant read-only access'
                    conn.execute(f'GRANT CONNECT, SELECT, VIEW DEFINITION TO {login}')
                    # Database diagram procedures commonly grant EXECUTE to public.
                    # Override inherited execution for this new reader; never relax verification.
                    conn.execute(f'DENY EXECUTE TO {login}')
                    stage = 'commit account'
                    conn.commit()
                    created = True
                    stage = 'verify and save connection'
                    self.sources.save(source.model_copy(update={'password': password}))
                    return {'message': 'Read-only account created, checked and saved.', 'password': password}
                except Exception as exc:
                    detail = setup_error(exc, stage, source, authority)
                    try:
                        conn.rollback()
                    except Exception:
                        raise PackageError(f'{detail} Rollback could not be confirmed. Ask the SQL administrator to check the new login {source.username} before retrying.') from None
                    if created:
                        try:
                            # Verification closed its connection, but ODBC pooling
                            # can retain a session and prevent DROP LOGIN. Only this
                            # newly created identity belongs to the failed setup.
                            conn.autocommit = True
                            sessions = conn.execute('SELECT session_id FROM sys.dm_exec_sessions WHERE login_name=?', (source.username,)).fetchall()
                            for session in sessions:
                                conn.execute(f'KILL {int(session[0])}')
                            conn.autocommit = False
                            conn.execute(f'USE {identifier(source.database)}')
                            conn.execute(f'DROP USER {identifier(source.username)}')
                            conn.execute('USE master')
                            conn.execute(f'DROP LOGIN {identifier(source.username)}')
                            conn.commit()
                        except Exception:
                            try:
                                conn.rollback()
                            except Exception:
                                pass
                            raise PackageError(f'{detail} Connection was not saved. Ask the SQL administrator to check/remove the new account {source.username} from {source.database} and its server login before retrying.') from None
                    raise PackageError(detail) from None

    def diagnose(self, request):
        with administrator_connection(request, request.authority) as conn:
            try:
                row = conn.execute("""
                    SELECT TOP (1) name, is_disabled, CAST(LOGINPROPERTY(name, 'IsLocked') AS int),
                        CASE WHEN name = ? THEN 1 ELSE 0 END AS name_matches
                    FROM sys.server_principals WHERE name = ? OR name COLLATE Latin1_General_100_CI_AS = ?
                    ORDER BY name_matches DESC, name
                """, request.username, request.username, request.username).fetchone()
                if conn.execute("SELECT CAST(SERVERPROPERTY('IsIntegratedSecurityOnly') AS int)").fetchone()[0] == 1:
                    return dict(found=row is not None, message='This server accepts Windows sign-in only.')
                if row is None:
                    visible = conn.execute("""
                        SELECT CASE WHEN HAS_PERMS_BY_NAME(NULL,NULL,'ALTER ANY LOGIN')=1
                            OR HAS_PERMS_BY_NAME(NULL,NULL,'VIEW ANY DEFINITION')=1 THEN 1 ELSE 0 END
                    """).fetchone()[0]
                    message = ('No account with that name was found.' if visible else
                               'This administrator cannot see other logins to find the cause.')
                    return dict(found=False, message=message)
                name, disabled, locked, name_matches = row
                if not name_matches:
                    message = f"The account is named '{name}'. Match its upper and lower case."
                elif disabled:
                    message = 'This account is disabled.'
                elif locked:
                    message = 'This account is locked after failed sign-ins.'
                elif locked is None:
                    message = 'This administrator cannot check whether the account is locked.'
                else:
                    message = 'This account is enabled. The password is wrong.'
                return dict(found=True, message=message)
            except pyodbc.Error:
                raise PackageError('This administrator could not check the login.') from None

    @contextmanager
    def reader_account(self, source_id, authority):
        # The caller holds the account lock through SQL and the local profile update.
        saved = self.sources.get(source_id)
        if saved['revision'] != authority.revision:
            raise PackageError('Connection changed. Reload it and try again.', 409)
        source = ReportSource(**{k: saved[k] for k in ReportSource.model_fields if k in saved})
        if source.username.strip().casefold() == 'sa':
            raise PackageError('The sa login is protected.')
        try:
            with self.sources.open(saved):
                pass
        except ExcessPermissions:
            raise PackageError(EXCESS_RIGHTS) from None
        except SignInRefused:
            pass  # The saved password may be the credential being replaced.
        except PackageError:
            raise
        except Exception:
            raise PackageError('RobotControl could not check the saved account permissions.') from None
        with administrator_connection(source, authority) as conn:
            try:
                conn.execute('SET TRANSACTION ISOLATION LEVEL SERIALIZABLE')
                visible = conn.execute("""
                    SELECT HAS_PERMS_BY_NAME(NULL,NULL,'VIEW ANY DEFINITION')
                """).fetchone()[0]
                if not visible:
                    raise PackageError('This administrator cannot check all server roles.')
                row = conn.execute("""
                    SELECT p.type, CASE WHEN p.sid=0x01 THEN 1 ELSE 0 END,
                        CASE WHEN p.sid IN (SUSER_SID(), SUSER_SID(ORIGINAL_LOGIN())) THEN 1 ELSE 0 END,
                        CASE WHEN EXISTS (SELECT 1 FROM sys.server_role_members m
                            JOIN sys.server_principals r ON r.principal_id=m.role_principal_id
                            WHERE m.member_principal_id=p.principal_id AND r.name<>'public') THEN 1 ELSE 0 END
                    FROM sys.server_principals p WHERE p.name=?
                """, source.username).fetchone()
            except pyodbc.Error:
                raise PackageError('This administrator could not check the login and its roles.') from None
            if not row or row[0] != 'S':
                raise PackageError('Choose an existing SQL login.')
            if row[1]:
                raise PackageError('The sa login is protected.')
            if row[2]:
                raise PackageError('You cannot change your own login.')
            if row[3]:
                raise PackageError(EXCESS_RIGHTS)
            try:
                users = self.check_login_rights(source, conn)
            except ExcessPermissions:
                raise PackageError(EXCESS_RIGHTS) from None
            except pyodbc.Error:
                raise PackageError('This administrator could not check all login permissions.') from None
            self.check_shared_login(source, conn)
            yield source, conn, users

    def check_login_rights(self, source, conn):
        # Read direct grants as administrator, including grant options and roles
        # whose permissions would otherwise look like ordinary read access.
        if conn.execute("""
            SELECT 1 FROM sys.server_permissions
            WHERE grantee_principal_id=SUSER_ID(?) AND state IN ('G','W')
              AND NOT (state='G' AND class=100 AND permission_name='CONNECT SQL')
            UNION ALL
            SELECT 1 FROM sys.endpoints WHERE principal_id=SUSER_ID(?)
        """, source.username, source.username).fetchone():
            raise PackageError(EXCESS_RIGHTS)
        # Server role ownership and contained database users arrived in SQL Server 2012.
        major = conn.execute("""
            SELECT CAST(PARSENAME(CAST(SERVERPROPERTY('ProductVersion') AS varchar(128)), 4) AS int)
        """).fetchone()[0]
        if major >= 11 and conn.execute("""
            SELECT 1 FROM sys.server_principals WHERE owning_principal_id=SUSER_ID(?)
        """, source.username).fetchone():
            raise PackageError(EXCESS_RIGHTS)
        full_list = conn.execute("""
            SELECT CASE WHEN HAS_PERMS_BY_NAME(NULL,NULL,'ALTER ANY DATABASE')=1 OR
                HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','CREATE DATABASE')=1 THEN 1 ELSE 0 END
        """).fetchone()[0]
        if not full_list:
            raise PackageError('This administrator cannot check every database for this login.')
        databases = conn.execute("""
            SELECT name FROM sys.databases WHERE database_id<>DB_ID(?)
        """, source.database).fetchall()
        users = {}
        for database, in [*databases, (source.database,)]:
            saved_database = database == source.database
            user = self.database_user(conn, database, source.username, saved_database, major)
            if user is None:
                if saved_database:
                    raise PackageError('The saved database user is not mapped to this login.')
                continue
            users[database] = user
            if conn.execute("""
                SELECT 1 FROM sys.database_role_members WHERE member_principal_id=USER_ID(?)
                UNION ALL
                SELECT 1 FROM sys.database_permissions WHERE grantee_principal_id=USER_ID(?)
                  AND state IN ('G','W')
                  AND NOT (state='G' AND ((class=0 AND permission_name='CONNECT') OR
                       (class IN (0,1,3) AND permission_name IN ('SELECT','VIEW DEFINITION'))))
                UNION ALL
                SELECT 1 FROM sys.database_principals WHERE owning_principal_id=USER_ID(?)
                UNION ALL
                SELECT 1 FROM sys.certificates WHERE principal_id=USER_ID(?)
                UNION ALL
                SELECT 1 FROM sys.asymmetric_keys WHERE principal_id=USER_ID(?)
                UNION ALL
                SELECT 1 WHERE USER_ID(?)=1
            """, user, user, user, user, user, user).fetchone():
                raise PackageError(EXCESS_RIGHTS)

        # Evaluate inherited permissions with the same policy as a reader sign-in.
        conn.execute('USE master')
        login = source.username.replace("'", "''")
        conn.execute(f"EXECUTE AS LOGIN = N'{login}'")
        try:
            # pyodbc's cursor context commits on exit. The management action owns this transaction.
            with closing(conn.cursor()) as cursor:
                assert_read_only(cursor, mapped_databases=users)
        finally:
            conn.execute('REVERT')
        return users

    def check_shared_login(self, source, conn):
        def uses_login(profile, username, connection):
            if not username:
                return False
            try:
                # SQL Server's collation decides whether the account names match.
                matches = conn.execute('SELECT CASE WHEN CAST(? AS nvarchar(128))=CAST(? AS nvarchar(128)) THEN 1 ELSE 0 END',
                                       source.username, username).fetchone()[0]
                if not matches:
                    return False
                if profile['server'].strip().casefold() == source.server.strip().casefold():
                    return True
                # Different server names may be aliases for the same instance.
                with connection as other:
                    return other.getinfo(pyodbc.SQL_SERVER_NAME).casefold() == conn.getinfo(pyodbc.SQL_SERVER_NAME).casefold()
            except Exception:
                raise PackageError('RobotControl could not verify whether another connection uses this login.') from None

        native = get_database_service()
        primary = native._primary_config
        if uses_login(primary, primary.get('user'), native.get_connection()):
            raise PackageError('RobotControl is using this login.')
        with self.sources.lock:
            profiles = list(self.sources.state['sources'].values())
        for profile in profiles:
            if profile['id'] != source.id and uses_login(profile, profile['username'], self.sources.open(profile)):
                raise PackageError(f"Changing this login would stop connection '{profile['name']}' from working.")

    def change_password(self, source_id, authority):
        with self.sources.account_lock, self.reader_account(source_id, authority) as (source, conn, _):
            password = new_password()
            uncertain = dict(saved=False, password=password, message='The password may have changed. RobotControl did not save it.')
            try:
                conn.execute(f"ALTER LOGIN {identifier(source.username)} WITH PASSWORD=N'{password}', CHECK_POLICY=ON")
            except pyodbc.Error:
                if rollback_confirmed(conn):
                    raise PackageError('SQL Server did not change the password. The saved connection was kept.') from None
                return uncertain
            try:
                conn.commit()
            except pyodbc.Error:
                return uncertain
            try:
                self.sources.save(source.model_copy(update={'password': password}))
            except Exception as exc:
                message = 'The password changed. RobotControl did not save it.'
                if isinstance(exc, PackageError):
                    message += f' {exc}'
                return dict(saved=False, password=password, message=message)
            return dict(saved=True, password=password, message='Password changed, checked and saved.')

    def drop_login(self, source_id, authority):
        with self.reader_account(source_id, authority) as (source, conn, users):
            for database in users:
                if database != source.database:
                    raise PackageError(f"The login still has a user in '{database}'. The connection was kept.")
            stage = 'drop database user'
            try:
                user = users[source.database]
                conn.execute(f'USE {identifier(source.database)}')
                conn.execute(f'DROP USER {identifier(user)}')
                stage = 'drop server login'
                conn.execute('USE master')
                conn.execute(f'DROP LOGIN {identifier(source.username)}')
                stage = 'commit removal'
                conn.commit()
            except pyodbc.Error as exc:
                if not rollback_confirmed(conn) or stage == 'commit removal':
                    raise PackageError('SQL removal could not be confirmed. The saved connection was kept.') from None
                _, codes = sql_error_codes(exc)
                if 15434 in codes:
                    reason = 'The login has an active session.'
                elif codes.intersection({15138, 15141, 15183, 15174}):
                    reason = 'The account owns objects on SQL Server.'
                elif codes.intersection({229, 15247, 15151}):
                    reason = f'This administrator could not {stage}.'
                else:
                    reason = f'SQL Server could not {stage}.'
                raise PackageError(f'{reason} No removal was committed. The connection was kept.') from None

    @staticmethod
    def database_user(conn, database, login, saved_database, major):
        db = identifier(database)
        conn.execute(f'USE {db}')
        visible = conn.execute("""
            SELECT HAS_PERMS_BY_NAME(DB_NAME(),'DATABASE','VIEW DEFINITION')
        """).fetchone()[0]
        if not visible:
            raise PackageError(f"This administrator cannot check users in '{database}'. The connection was kept.")
        query = f'SELECT name FROM {db}.sys.database_principals WHERE sid=SUSER_SID(?)'
        params = [login]
        if saved_database:
            query += " AND name=? AND type='S'"
            params.append(login)
            if major >= 11:
                query += ' AND authentication_type=1'  # INSTANCE, excluding contained users
        row = conn.execute(query, *params).fetchone()
        return row[0] if row else None
