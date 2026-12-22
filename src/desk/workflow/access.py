"""People, roles and tokens. A token is shown once and only its hash is kept."""

import hashlib
import secrets

from desk.workflow.service import User
from desk.workflow.store import Store

ROLES = {
    "clerk": {"send", "view", "correct", "approve", "reject"},
    "manager": {"send", "view", "correct", "approve", "reject", "retry"},
    "auditor": {"view", "audit"},
    "admin": {"view", "retry"},  # runs the system, so does not approve payments
}


def add_user(store: Store, name: str, role: str) -> str:
    """Creates a person, or gives an existing one a new role and token. Returns the token."""
    if role not in ROLES or not name.strip():
        raise ValueError(f"a user needs a name and one of these roles: {', '.join(ROLES)}")
    token = secrets.token_urlsafe(32)
    with store.write() as conn:
        conn.execute(
            "INSERT INTO users VALUES (?, ?, ?) ON CONFLICT (name) DO UPDATE"
            " SET role = excluded.role, token_hash = excluded.token_hash",
            (name.strip(), role, _hash(token)),
        )
        store.audit(conn, None, "command line", "user_saved", {"name": name.strip(), "role": role})
    return token


def find_user(store: Store, token: str) -> User | None:
    found = store.rows("SELECT name, role FROM users WHERE token_hash = ?", _hash(token))
    return User(**found[0]) if found else None


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()  # tokens are 256 random bits, so no slow hash is needed
