"""
SQLite-backed persistence layer for the authentication service.

Stores user accounts, refresh tokens, and login metadata in a lightweight
database that lives alongside other RobotControl data artefacts. Designed to work
both in development and when the application is packaged with PyInstaller.
"""

import logging
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from backend.services.sqlite_safety import StorageUnavailable, configure_connection
from backend.utils.data_paths import get_data_path, get_path_manager

logger = logging.getLogger(__name__)
ACCESS_SETTINGS_FILENAME = 'access-settings.json'
# The email Cloudflare signs a user in with.
ACCESS_EMAIL = 'COALESCE(cloudflare_email, email)'


def access_email(row) -> str:
    return row['cloudflare_email'] or row['email']


def auth_database_path() -> Path:
    return get_data_path() / "robotcontrol_auth.db"


class AuthDatabaseMissing(StorageUnavailable):
    def __init__(self, path: Path):
        super().__init__(f'Sign-in database is missing. Restore {path.name} on the lab workstation.')


def _init_marker(path: Path) -> Path:
    return path.with_name(path.name + '.initialized')


def auth_database_exists(path: Path) -> bool:
    if path.exists():
        return True
    if _init_marker(path).exists() or (
        path.resolve() == auth_database_path().resolve()
        and (get_path_manager().config_path / ACCESS_SETTINGS_FILENAME).exists()
    ):
        raise AuthDatabaseMissing(path)
    return False


class AuthDatabase:
    """Lightweight SQLite wrapper for authentication data."""

    def __init__(self, db_name: Optional[str] = None) -> None:
        self.db_path = auth_database_path() if db_name is None else get_data_path() / db_name
        self._lock = threading.RLock()
        self._initialised = False
        self._ensure_database()

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _ensure_database(self) -> None:
        """Create schema lazily on first use."""
        with self._lock:
            if self._initialised:
                return

            exists = auth_database_exists(self.db_path)
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            # Reserve the empty file only on first use. All SQLite opens require an existing file.
            if not exists:
                try:
                    self.db_path.touch(exist_ok=False)
                except FileExistsError:
                    pass
            _init_marker(self.db_path).touch()

            from backend.services.stored_data import upgrade_sqlite
            from backend.services.sqlite_health import SQLiteHealthService
            health = SQLiteHealthService(self.db_path, 'auth', self.db_path.parent / 'backups/sqlite-safety')
            try:
                upgrade_sqlite(
                    self._get_connection,
                    [self._create_schema, self._access_schema, self._access_review_schema],
                    health._backup,
                )
            except StorageUnavailable:
                if not self.db_path.exists():
                    raise AuthDatabaseMissing(self.db_path) from None
                raise
            with self._get_connection() as conn:
                self._integrity_error = None if [row[0] for row in conn.execute('PRAGMA quick_check')] == ['ok'] else 'SQLite integrity check failed; restore a verified backup'

            self._initialised = True
            logger.info("Auth database initialised at %s", self.db_path)

    @staticmethod
    def _create_schema(conn):
        cursor = conn.cursor()
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('admin', 'user')),
                is_active INTEGER NOT NULL DEFAULT 1,
                must_reset INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_login_at TEXT,
                last_login_ip TEXT,
                last_login_ip_type TEXT
            )
            """
        )
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS refresh_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                issued_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                revoked_at TEXT,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_users_username ON users(username)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_tokens_user ON refresh_tokens(user_id)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_tokens_hash ON refresh_tokens(token_hash)"
        )

        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS password_reset_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                username TEXT NOT NULL,
                email TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                note TEXT,
                client_ip TEXT,
                user_agent TEXT,
                requested_at TEXT NOT NULL,
                resolved_at TEXT,
                resolved_by TEXT,
                resolution_note TEXT,
                FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE SET NULL
            )
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_password_reset_status
            ON password_reset_requests(status, requested_at DESC)
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_password_reset_user
            ON password_reset_requests(username)
            """
        )

    @contextmanager
    def _get_connection(self) -> Iterable[sqlite3.Connection]:
        try:
            conn = sqlite3.connect(self.db_path.resolve().as_uri() + '?mode=rw', uri=True,
                                   timeout=2.0, check_same_thread=False)
        except sqlite3.OperationalError:
            if not self.db_path.exists():
                raise AuthDatabaseMissing(self.db_path) from None
            raise
        try:
            configure_connection(conn)
            yield conn
        finally:
            conn.close()

    @staticmethod
    def _access_schema(conn):
        conn.execute('ALTER TABLE users ADD COLUMN cloudflare_sub TEXT')
        conn.execute("ALTER TABLE users ADD COLUMN access_from_home TEXT NOT NULL DEFAULT 'none'")
        conn.execute('ALTER TABLE users ADD COLUMN access_pending INTEGER NOT NULL DEFAULT 0')
        conn.execute('ALTER TABLE users ADD COLUMN has_lab_password INTEGER NOT NULL DEFAULT 1')
        conn.execute('CREATE UNIQUE INDEX idx_users_cloudflare_sub ON users(cloudflare_sub)')
        # Older stores can contain case variants. Preserve them for local repair;
        # tunnel linking refuses ambiguous emails and writes check under BEGIN IMMEDIATE.
        duplicate = conn.execute('SELECT 1 FROM users GROUP BY lower(email) HAVING COUNT(*)>1').fetchone()
        if not duplicate:
            conn.execute('CREATE UNIQUE INDEX idx_users_email_nocase ON users(email COLLATE NOCASE)')
        conn.execute('CREATE TABLE access_state (id INTEGER PRIMARY KEY CHECK(id=1), cursor INTEGER NOT NULL DEFAULT 0)')
        conn.execute('INSERT INTO access_state(id) VALUES(1)')
        conn.execute('CREATE TABLE access_blocks (email TEXT PRIMARY KEY COLLATE NOCASE, sub TEXT, removed INTEGER NOT NULL)')
        conn.execute('CREATE TABLE access_mail (event_id INTEGER PRIMARY KEY, email TEXT NOT NULL COLLATE NOCASE, status TEXT NOT NULL)')

    @staticmethod
    def _access_review_schema(conn):
        conn.execute('ALTER TABLE access_state ADD COLUMN db_epoch TEXT')
        conn.execute('ALTER TABLE users ADD COLUMN cloudflare_email TEXT')
        conn.execute("""
            CREATE TABLE access_pending_identities (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL COLLATE NOCASE,
                sub TEXT NOT NULL,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                UNIQUE(email, sub)
            )
        """)

    # ------------------------------------------------------------------
    # User management
    # ------------------------------------------------------------------
    def has_admin(self) -> bool:
        with self._get_connection() as conn:
            return conn.execute("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1").fetchone() is not None

    def ensure_admin(self, username: str, email: str, password_hash: str) -> bool:
        """Guarantee a single bootstrap admin user exists."""
        now = datetime.utcnow().isoformat()
        with self._lock, self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute("BEGIN IMMEDIATE")
            cursor.execute(
                "SELECT id FROM users WHERE role = 'admin' OR username = ?",
                (username,),
            )
            if cursor.fetchone():
                return False

            cursor.execute(
                """
                INSERT INTO users (
                    username, email, password_hash, role,
                    is_active, must_reset, created_at, updated_at
                )
                VALUES (?, ?, ?, 'admin', 1, 0, ?, ?)
                """,
                (username, email, password_hash, now, now),
            )
            conn.commit()
            logger.info("Created bootstrap administrator")
            return True

    def create_user(
        self,
        username: str,
        email: str,
        password_hash: str,
        role: str,
        must_reset: bool = False,
    ) -> Dict[str, Any]:
        """Create a new user account."""
        now = datetime.utcnow().isoformat()
        with self._lock, self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute('BEGIN IMMEDIATE')
            if cursor.execute('SELECT 1 FROM users WHERE email=? COLLATE NOCASE OR cloudflare_email=? COLLATE NOCASE',
                              (email, email)).fetchone():
                raise ValueError('Email already registered')
            cursor.execute(
                """
                INSERT INTO users (
                    username, email, password_hash, role,
                    is_active, must_reset, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (username, email, password_hash, role, int(must_reset), now, now),
            )
            user_id = cursor.lastrowid
            conn.commit()
            return self.get_user_by_id(user_id)

    # The change feed owns approval. Request delivery can finish after approval.
    _SELECT_USER = """
        SELECT users.*, EXISTS (
            SELECT 1 FROM access_blocks
            -- ACCESS_EMAIL with the users. prefix: access_blocks also has an email column.
            WHERE access_blocks.email = COALESCE(users.cloudflare_email, users.email) AND removed = 0
              AND users.access_pending = 0 AND (sub IS NULL OR sub = users.cloudflare_sub)
        ) AS access_approved
        FROM users
    """

    def get_user_by_username(self, username: str) -> Optional[Dict[str, Any]]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                self._SELECT_USER + " WHERE username = ?",
                (username,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_user_by_email(self, email: str) -> Optional[Dict[str, Any]]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                self._SELECT_USER + " WHERE email = ? COLLATE NOCASE",
                (email,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def get_user_by_id(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                self._SELECT_USER + " WHERE id = ?",
                (user_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def update_last_login(
        self,
        user_id: int,
        ip_address: Optional[str],
        ip_type: Optional[str],
    ) -> None:
        with self._lock, self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE users
                SET last_login_at = ?, last_login_ip = ?, last_login_ip_type = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    datetime.utcnow().isoformat(),
                    ip_address,
                    ip_type,
                    datetime.utcnow().isoformat(),
                    user_id,
                ),
            )
            conn.commit()

    def list_users(self) -> List[Dict[str, Any]]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(self._SELECT_USER + " ORDER BY username ASC")
            rows = cursor.fetchall()
            return [dict(row) for row in rows]

    def update_user_email(self, username: str, email: str) -> bool:
        with self._lock, self._get_connection() as conn:
            cursor = conn.cursor()
            try:
                cursor.execute('BEGIN IMMEDIATE')
                old = cursor.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
                if not old:
                    return False
                if old['email'].lower() == email.lower():
                    return True
                if cursor.execute('SELECT 1 FROM users WHERE (email=? COLLATE NOCASE OR cloudflare_email=? COLLATE NOCASE) AND username<>?',
                                  (email, email, username)).fetchone():
                    return False
                old_access_email = access_email(old)
                cursor.execute('INSERT OR REPLACE INTO access_blocks VALUES(?,?,1)', (old_access_email, old['cloudflare_sub']))
                cursor.execute('UPDATE access_mail SET status=\'cancelled\' WHERE email=? COLLATE NOCASE AND status=\'pending\'',
                               (old_access_email,))
                cursor.execute(
                    """
                    UPDATE users
                    SET email = ?, updated_at = ?, cloudflare_sub = NULL, cloudflare_email = NULL,
                        access_pending=1, access_from_home='none'
                    WHERE username = ?
                    """,
                    (email, datetime.utcnow().isoformat(), username),
                )
                conn.commit()
            except sqlite3.IntegrityError:
                return False
            return cursor.rowcount > 0

    # Saved only while the account making the change is still an active admin, checked in the
    # same statement: of two admins changing each other at once, the second is refused, so an
    # admin who can sign in always remains (the maker passed the sign-in check on this request).
    _MAKER_IS_ADMIN = "EXISTS (SELECT 1 FROM users WHERE id = ? AND role = 'admin' AND is_active = 1)"

    def set_user_role(self, username: str, role: str, actor_id: int) -> bool:
        with self._lock, self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"UPDATE users SET role = ?, updated_at = ? WHERE username = ? AND {self._MAKER_IS_ADMIN}",
                (role, datetime.utcnow().isoformat(), username, actor_id),
            )
            conn.commit()
            return cursor.rowcount > 0

    def delete_user(self, username: str, actor_id: int) -> bool:
        with self._lock, self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(f"DELETE FROM users WHERE username = ? AND {self._MAKER_IS_ADMIN}", (username, actor_id))
            conn.commit()
            return cursor.rowcount > 0

    def update_password(
        self,
        user_id: int,
        password_hash: str,
        must_reset: bool = False,
    ) -> None:
        with self._lock, self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE users
                SET password_hash = ?, must_reset = ?, updated_at = ?, has_lab_password=1
                WHERE id = ?
                """,
                (
                    password_hash,
                    int(must_reset),
                    datetime.utcnow().isoformat(),
                    user_id,
                ),
            )
            conn.commit()


    # ------------------------------------------------------------------
    # Refresh token management
    # ------------------------------------------------------------------
    def store_refresh_token(
        self,
        user_id: int,
        token_hash: str,
        expires_at: datetime,
    ) -> None:
        with self._lock, self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO refresh_tokens (user_id, token_hash, issued_at, expires_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    user_id,
                    token_hash,
                    datetime.utcnow().isoformat(),
                    expires_at.isoformat(),
                ),
            )
            conn.commit()

    def revoke_refresh_token(self, token_hash: str) -> None:
        with self._lock, self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE refresh_tokens
                SET revoked_at = ?
                WHERE token_hash = ?
                """,
                (datetime.utcnow().isoformat(), token_hash),
            )
            conn.commit()

    def revoke_tokens_for_user(
        self,
        user_id: int,
        except_hash: Optional[str] = None,
    ) -> None:
        with self._lock, self._get_connection() as conn:
            cursor = conn.cursor()
            if except_hash:
                cursor.execute(
                    """
                    UPDATE refresh_tokens
                    SET revoked_at = ?
                    WHERE user_id = ? AND token_hash != ?
                    """,
                    (datetime.utcnow().isoformat(), user_id, except_hash),
                )
            else:
                cursor.execute(
                    """
                    UPDATE refresh_tokens
                    SET revoked_at = ?
                    WHERE user_id = ?
                    """,
                    (datetime.utcnow().isoformat(), user_id),
                )
            conn.commit()

    def get_refresh_token(self, token_hash: str) -> Optional[Dict[str, Any]]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM refresh_tokens WHERE token_hash = ?",
                (token_hash,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def purge_expired_tokens(self) -> int:
        """Delete tokens that expired more than 24h ago to keep the table tidy."""
        cutoff = (datetime.utcnow() - timedelta(hours=24)).isoformat()
        with self._lock, self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                DELETE FROM refresh_tokens
                WHERE expires_at < ?
                """,
                (cutoff,),
            )
            deleted = cursor.rowcount
            conn.commit()
            return deleted

    # ------------------------------------------------------------------
    # Password reset request management
    # ------------------------------------------------------------------
    def create_password_reset_request(
        self,
        user_id: Optional[int],
        username: str,
        email: str,
        note: Optional[str],
        client_ip: Optional[str],
        user_agent: Optional[str],
    ) -> Dict[str, Any]:
        now = datetime.utcnow().isoformat()
        with self._lock, self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO password_reset_requests (
                    user_id, username, email, status, note,
                    client_ip, user_agent, requested_at
                )
                VALUES (?, ?, ?, 'pending', ?, ?, ?, ?)
                """,
                (
                    user_id,
                    username,
                    email,
                    note,
                    client_ip,
                    user_agent,
                    now,
                ),
            )
            request_id = cursor.lastrowid
            conn.commit()
            return self.get_password_reset_request(request_id)

    def get_password_reset_request(self, request_id: int) -> Optional[Dict[str, Any]]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM password_reset_requests WHERE id = ?",
                (request_id,),
            )
            row = cursor.fetchone()
            return dict(row) if row else None

    def list_password_reset_requests(
        self,
        status: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        with self._get_connection() as conn:
            cursor = conn.cursor()
            if status:
                cursor.execute(
                    """
                    SELECT * FROM password_reset_requests
                    WHERE status = ?
                    ORDER BY requested_at DESC
                    """,
                    (status,),
                )
            else:
                cursor.execute(
                    """
                    SELECT * FROM password_reset_requests
                    ORDER BY requested_at DESC
                    """
                )
            rows = cursor.fetchall()
            return [dict(row) for row in rows]

    def resolve_password_reset_request(
        self,
        request_id: int,
        resolved_by: str,
        resolution_note: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        now = datetime.utcnow().isoformat()
        with self._lock, self._get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                UPDATE password_reset_requests
                SET status = 'resolved',
                    resolved_at = ?,
                    resolved_by = ?,
                    resolution_note = ?
                WHERE id = ?
                """,
                (
                    now,
                    resolved_by,
                    resolution_note,
                    request_id,
                ),
            )
            if cursor.rowcount == 0:
                return None
            conn.commit()
            return self.get_password_reset_request(request_id)


_auth_db_instance: Optional[AuthDatabase] = None
_auth_db_lock = threading.Lock()


def get_auth_database() -> AuthDatabase:
    """Singleton accessor so multiple services reuse the same database manager."""
    global _auth_db_instance
    if _auth_db_instance is None:
        with _auth_db_lock:
            if _auth_db_instance is None:
                _auth_db_instance = AuthDatabase()
    return _auth_db_instance
