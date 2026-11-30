r"""Disposable SQL Server databases and a SELECT-only login for the HTTP/SQL checks.

Needs a local .\HAMILTON SQL Server administrator through Windows authentication. Creates
two UUID-named databases (dbo.Projects, dbo.Plates, dbo.Runs) and one login, and drops
them, with any login named <login>_<role>, when the block ends. The packaged database checks also remove abandoned fixtures.
"""
from contextlib import closing, contextmanager
from pathlib import Path
import re
import secrets
import uuid

import pyodbc

ROOT = Path(__file__).resolve().parents[2]
BASE = '/api/database/tools'


FIXTURE_LOGIN = r"rc_report_check_[0-9a-fA-F]{12}"
DATABASE_NAME = re.compile(f"({FIXTURE_LOGIN})_[ab]")
LOGIN_NAME = re.compile(f"({FIXTURE_LOGIN})(?:_[A-Za-z0-9]+(?:_[A-Za-z0-9]+)*)?")


@contextmanager
def _fixture_lock(admin, login):
    # A killed process loses its session lock. Another live check can be between
    # SQL calls for minutes, so an idle connection is not evidence of abandonment.
    row = admin.execute("SET NOCOUNT ON; DECLARE @rc int; EXEC @rc = sys.sp_getapplock "
                        "@Resource=?, @LockMode='Exclusive', @LockOwner='Session', "
                        "@LockTimeout=0; SELECT @rc", login).fetchone()
    if row[0] < -1:
        raise RuntimeError(f"Could not lock fixture {login} (SQL result {row[0]})")
    acquired = row[0] >= 0
    try:
        yield acquired
    finally:
        if acquired:
            admin.execute("USE master")
            admin.execute("EXEC sys.sp_releaseapplock @Resource=?, @LockOwner='Session'", login)


def _objects(admin, prefix):
    """Return only names whose complete spelling matches a disposable fixture."""
    objects = {}
    for catalog, pattern in (("sys.databases", DATABASE_NAME), ("sys.sql_logins", LOGIN_NAME)):
        rows = admin.execute(f"SELECT name FROM {catalog} WHERE LEFT(name, ?)=?",
                             len(prefix), prefix).fetchall()
        for (name,) in rows:
            match = pattern.fullmatch(name)
            if match:
                databases, logins = objects.setdefault(match[1], ([], []))
                (databases if pattern is DATABASE_NAME else logins).append(name)
    return objects


def _drop(admin, databases, logins):
    for name in databases:
        admin.execute(f'ALTER DATABASE [{name}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE')
        admin.execute(f'DROP DATABASE [{name}]')
        print(f'Dropped fixture database {name}', flush=True)
    for name in logins:
        for (session,) in admin.execute('SELECT session_id FROM sys.dm_exec_sessions '
                                        'WHERE login_name=?', name).fetchall():
            admin.execute(f'KILL {int(session)}')
        admin.execute(f'DROP LOGIN [{name}]')
        print(f'Dropped fixture login {name}', flush=True)


def _drop_leftovers(admin):
    for login in _objects(admin, 'rc_report_check_'):
        with _fixture_lock(admin, login) as acquired:
            if acquired:
                # The fixture may have finished since discovery. Read its names under lock.
                _drop(admin, *_objects(admin, login).get(login, ([], [])))


@contextmanager
def sql_fixture(*, clean_leftovers=False):
    suffix = uuid.uuid4().hex[:12]
    login = 'rc_report_check_' + suffix
    names = [login + '_a', login + '_b']
    password = secrets.token_urlsafe(32)
    server = r'.\HAMILTON'
    connection_string = (f'DRIVER={{ODBC Driver 17 for SQL Server}};SERVER={server};DATABASE=master;'
                         'Trusted_Connection=yes;TrustServerCertificate=yes')
    with (closing(pyodbc.connect(connection_string, timeout=5, autocommit=True)) as admin,
          _fixture_lock(admin, login) as acquired):
        if not acquired:
            raise RuntimeError(f"Fixture {login} is already active")
        if clean_leftovers:
            _drop_leftovers(admin)
        admin.execute(f"CREATE LOGIN [{login}] WITH PASSWORD='{password}', CHECK_POLICY=OFF")
        created = []
        try:
            for name in names:
                admin.execute(f'CREATE DATABASE [{name}]')
                created.append(name)
                admin.execute(f'USE [{name}]')
                admin.execute(f'CREATE USER [{login}] FOR LOGIN [{login}]')
                admin.execute(f'GRANT SELECT TO [{login}]')
                admin.execute('CREATE TABLE dbo.Projects (id int PRIMARY KEY, label nvarchar(80)); INSERT dbo.Projects VALUES (1,N\'Yeast Ω\'),(2,N\'Other\')')
                admin.execute('CREATE TABLE dbo.Plates (id int PRIMARY KEY, project int, label nvarchar(80)); INSERT dbo.Plates VALUES (11,1,N\'Same name\'),(12,1,N\'Same name\'),(21,2,N\'Other plate\')')
                # 30 runs labelled by a permutation of 01..30 (id*7 mod 31): label order is not id order.
                admin.execute("CREATE TABLE dbo.Runs (id int PRIMARY KEY, label nvarchar(80)); INSERT dbo.Runs SELECT number, RIGHT('0' + CAST(number * 7 % 31 AS varchar(2)), 2) FROM master.dbo.spt_values WHERE type = 'P' AND number BETWEEN 1 AND 30")
            admin.execute('USE master')
            yield dict(server=server, names=names, login=login, password=password, admin=admin)
        finally:
            admin.execute('USE master')
            _, logins = _objects(admin, login).get(login, ([], []))
            _drop(admin, reversed(created), logins)
