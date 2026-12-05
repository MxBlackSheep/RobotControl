"""Missing accounts stay missing until the workstation restores a backup."""
import shutil
import sqlite3
from contextlib import closing

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.services import access_accounts, auth, auth_database, sqlite_health
from backend.services.sqlite_safety import StorageUnavailable


@pytest.fixture
def storage(tmp_path, monkeypatch):
    config = tmp_path / 'config'
    config.mkdir()
    monkeypatch.setattr(auth_database, 'get_data_path', lambda: tmp_path)
    monkeypatch.setattr(auth.get_path_manager(), 'config_path', config)
    monkeypatch.setattr(auth_database, '_auth_db_instance', None)
    monkeypatch.setattr(auth, '_auth_service', None)
    monkeypatch.setattr(access_accounts, '_accounts', None)
    return auth_database.auth_database_path(), config


@pytest.mark.parametrize('evidence', ['initialized', 'settings'])
def test_missing_auth_database_at_startup(storage, evidence):
    path, config = storage
    if evidence == 'initialized':
        assert auth.get_auth_service().db.has_admin()
        path.unlink()
    else:
        (config / 'access-settings.json').write_text('{}', encoding='utf-8')

    with pytest.raises(StorageUnavailable, match=r'Restore robotcontrol_auth\.db'):
        auth_database.AuthDatabase()
    assert not path.exists()


def test_tunnel_reports_missing_database_after_startup(storage):
    path, config = storage
    (config / 'access-settings.json').write_text('{}', encoding='utf-8')
    client = TestClient(access_accounts.AccessEntrance(FastAPI()))
    response = client.get('/api/auth/me')
    assert response.status_code == 503
    assert response.json() == {
        'detail': 'Sign-in database is missing. Restore robotcontrol_auth.db on the lab workstation.'
    }
    response = client.get('/', headers={'Accept': 'text/html'})
    assert response.status_code == 503
    assert response.headers['content-type'].startswith('text/html')
    assert 'Restore robotcontrol_auth.db on the lab workstation.' in response.text
    assert not path.exists()


def test_auth_snapshot_restores_committed_wal_and_config(storage):
    path, config = storage
    db = auth_database.AuthDatabase()
    settings = config / 'access-settings.json'
    settings.write_text('{"team_domain":"lab.cloudflareaccess.com"}', encoding='utf-8')
    (config / 'nested').mkdir()
    (config / 'nested' / 'settings.json').write_text('{"enabled":true}', encoding='utf-8')
    backup_directory = path.parent / 'backups' / 'sqlite-safety'
    with closing(sqlite3.connect(path)) as writer:
        writer.execute('PRAGMA journal_mode = WAL')
        writer.execute('UPDATE access_state SET cursor = 17')
        writer.commit()
        assert path.with_suffix('.db-wal').is_file()
        snapshot = sqlite_health.backup_auth_snapshot(path, config, backup_directory)

    path.unlink()
    shutil.rmtree(config)
    shutil.copy2(snapshot / path.name, path)
    shutil.copytree(snapshot / 'config', config)
    with db._get_connection() as restored:
        assert restored.execute('PRAGMA quick_check').fetchone()[0] == 'ok'
        assert restored.execute('SELECT cursor FROM access_state').fetchone()[0] == 17
    assert access_accounts.AccessSettings().read()['team_domain'] == 'lab.cloudflareaccess.com'
    assert (config / 'nested' / 'settings.json').read_text(encoding='utf-8') == '{"enabled":true}'


def test_failed_snapshot_leaves_no_restore_point(storage):
    path, config = storage
    backup_directory = path.parent / 'snapshots'
    with pytest.raises(sqlite3.OperationalError):
        sqlite_health.backup_auth_snapshot(path, config, backup_directory)
    assert not path.exists()
    assert list(backup_directory.iterdir()) == []
