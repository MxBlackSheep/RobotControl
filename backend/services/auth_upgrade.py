"""One-time import of the sign-in settings used before file-backed configuration."""
from contextlib import closing
import logging
import os
from pathlib import Path
import sqlite3
import tempfile

from backend.legacy_settings import legacy_values
from backend.services.auth import (
    AuthService, DEFAULT_ADMIN_PASSWORD, DEFAULT_ADMIN_USERNAME, _key_file,
)
from backend.services.auth_database import AuthDatabase, auth_database_exists, auth_database_path
from backend.utils.filesystem import keep_pre_upgrade_file, publish_new_file
from backend.utils.data_paths import get_path_manager

logger = logging.getLogger(__name__)


def _copy_auth_database(filename, target):
    if not filename:
        return
    source = target.parent / filename
    if source.resolve() == target.resolve() or (
        target.exists() and source.exists() and source.samefile(target)
    ):
        return
    # SQLite backup includes committed WAL pages and leaves the old installation intact.
    def check_lock(status, remaining, total):
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise RuntimeError("Close the process locking the legacy account database and restart RobotControl")

    try:
        connection = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)
    except sqlite3.OperationalError as exc:
        raise RuntimeError(
            f"Cannot open the selected account database at {source}. Restore access and restart RobotControl."
        ) from exc
    with closing(connection) as old:
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
            temp = Path(handle.name)
        try:
            with closing(sqlite3.connect(temp)) as new:
                old.backup(new, progress=check_lock)
                if new.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise RuntimeError("The legacy account database failed its integrity check")
            backup = None
            if target.exists():
                if any(Path(str(target) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")):
                    raise RuntimeError("Close and recover the default account database before migration")
                backup = keep_pre_upgrade_file(target)
            if not publish_new_file(temp, target):
                raise RuntimeError("The account database changed during migration; restart RobotControl")
            if backup:
                logger.info("Migrated ROBOTCONTROL_AUTH_DB_FILENAME; previous database: %s", backup.name)
            else:
                logger.info("Migrated ROBOTCONTROL_AUTH_DB_FILENAME")
        finally:
            temp.unlink(missing_ok=True)


def upgrade_auth_settings():
    config = get_path_manager().config_path
    done = config / "auth-settings-migrated"
    if done.exists():
        return
    username_key, password_key = "ROBOTCONTROL_ADMIN_USERNAME", "ROBOTCONTROL_ADMIN_PASSWORD"
    filename, access, refresh = legacy_values(
        "ROBOTCONTROL_AUTH_DB_FILENAME", "ROBOTCONTROL_ACCESS_TOKEN_SECRET",
        "ROBOTCONTROL_REFRESH_TOKEN_SECRET",
    )
    target = auth_database_path()
    auth_database_exists(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    _copy_auth_database(filename, target)
    _key_file((access, refresh) if access and refresh else None)
    # The old authentication module captured bootstrap credentials before .env loaded.
    identity = {name: os.environ[name] for name in (username_key, password_key) if name in os.environ}
    if identity and AuthService.bootstrap_admin(
        AuthDatabase(), identity.get(username_key, DEFAULT_ADMIN_USERNAME),
        identity.get(password_key, DEFAULT_ADMIN_PASSWORD),
    ):
        logger.info("Migrated administrator identity (%s)", ", ".join(identity))
    done.touch()
