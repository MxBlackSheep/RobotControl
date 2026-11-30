"""One-time import of the sign-in settings used before file-backed configuration."""
from contextlib import closing
import logging
from pathlib import Path
import sqlite3
import tempfile

from backend.legacy_settings import legacy_values
from backend.services.auth import (
    AuthService, DEFAULT_ADMIN_PASSWORD, DEFAULT_ADMIN_USERNAME, _key_file,
)
from backend.services.auth_database import AuthDatabase, auth_database_path
from backend.utils.filesystem import publish_new_file
from backend.utils.data_paths import get_path_manager

logger = logging.getLogger(__name__)


def _copy_auth_database(filename, target):
    if not filename or target.exists():
        return
    source = target.parent / filename
    if source == target:
        return
    # SQLite backup includes committed WAL pages and leaves the old installation intact.
    def check_lock(status, remaining, total):
        if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise RuntimeError("Close the process locking the legacy account database and restart RobotControl")

    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as old:
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
            temp = Path(handle.name)
        try:
            with closing(sqlite3.connect(temp)) as new:
                old.backup(new, progress=check_lock)
                if new.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                    raise RuntimeError("The legacy account database failed its integrity check")
            if publish_new_file(temp, target):
                logger.info("Migrated ROBOTCONTROL_AUTH_DB_FILENAME")
        finally:
            temp.unlink(missing_ok=True)


def upgrade_auth_settings():
    config = get_path_manager().config_path
    done = config / "auth-settings-migrated"
    if done.exists():
        return
    values = legacy_values((
        "ROBOTCONTROL_AUTH_DB_FILENAME", "ROBOTCONTROL_ACCESS_TOKEN_SECRET",
        "ROBOTCONTROL_REFRESH_TOKEN_SECRET", "ROBOTCONTROL_ADMIN_USERNAME", "ROBOTCONTROL_ADMIN_PASSWORD",
    ))
    target = auth_database_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    _copy_auth_database(values["ROBOTCONTROL_AUTH_DB_FILENAME"], target)
    pair = values["ROBOTCONTROL_ACCESS_TOKEN_SECRET"], values["ROBOTCONTROL_REFRESH_TOKEN_SECRET"]
    _key_file(pair if all(pair) else None)
    username, password = values["ROBOTCONTROL_ADMIN_USERNAME"], values["ROBOTCONTROL_ADMIN_PASSWORD"]
    if username is not None or password is not None:
        if AuthService.bootstrap_admin(
            AuthDatabase(),
            username if username is not None else DEFAULT_ADMIN_USERNAME,
            password if password is not None else DEFAULT_ADMIN_PASSWORD,
        ):
            logger.info("Migrated administrator identity (%s)", ", ".join(
                name for name in ("ROBOTCONTROL_ADMIN_USERNAME", "ROBOTCONTROL_ADMIN_PASSWORD")
                if values[name] is not None))
    done.touch()
