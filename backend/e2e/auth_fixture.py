"""Seed an administrator in a disposable account database."""
from backend.services.auth import AuthService, DEFAULT_ADMIN_EMAIL


def seed_admin(db, username, password, email=DEFAULT_ADMIN_EMAIL):
    password_hash = AuthService.get_password_hash(password)
    if not db.ensure_admin(username, email, password_hash):
        raise AssertionError("The disposable account store already has a bootstrap account")
    return password_hash
