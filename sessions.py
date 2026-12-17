"""Encrypted, revocable browser sessions for local and Supabase accounts."""
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from contextlib import closing

from cryptography.fernet import Fernet, InvalidToken


LIFETIME = 30 * 24 * 3600
COOKIE = "__Host-pluto_session"
LOCAL_COOKIE = "pluto_local_session"
# Serialize refresh-token rotation between tabs on this single-instance host.
_LOCKS = [threading.Lock() for _ in range(64)]


def session_lock(token):
    return _LOCKS[hash(token) % len(_LOCKS)]


def _db(directory):
    directory.mkdir(mode=0o700, exist_ok=True)
    db = sqlite3.connect(directory / "sessions.sqlite3")
    db.execute("""CREATE TABLE IF NOT EXISTS browser_sessions (
        digest BLOB PRIMARY KEY, expires INTEGER NOT NULL, payload BLOB NOT NULL)""")
    return db


def _digest(token):
    return hashlib.sha256(token.encode()).digest()


def _payload(token, identity, cloud_session):
    # The key lives only in the browser and active connections. A copy of
    # sessions.sqlite3 cannot be used to read or replay Supabase credentials.
    data = {"provider": os.getenv("SUPABASE_URL") or "local",
            "identity": identity, "cloud": cloud_session}
    return Fernet(token.encode()).encrypt(json.dumps(data).encode())


def create(directory, identity, cloud_session):
    token = Fernet.generate_key().decode()
    now = int(time.time())
    with closing(_db(directory)) as db, db:
        db.execute("DELETE FROM browser_sessions WHERE expires <= ?", (now,))
        db.execute("INSERT INTO browser_sessions VALUES (?, ?, ?)",
                   (_digest(token), now + LIFETIME, _payload(token, identity, cloud_session)))
    return token


def read(directory, token):
    if not token or not re.fullmatch(r"[a-zA-Z0-9_-]{43}=", token):
        return None
    with closing(_db(directory)) as db:
        row = db.execute("SELECT payload FROM browser_sessions WHERE digest=? AND expires>?",
                         (_digest(token), time.time())).fetchone()
    if not row:
        return None
    try:
        data = json.loads(Fernet(token.encode()).decrypt(row[0]))
    except InvalidToken:
        return None
    if data["provider"] != (os.getenv("SUPABASE_URL") or "local"):
        return None
    return data


def update(directory, token, identity, cloud_session):
    with closing(_db(directory)) as db, db:
        db.execute("UPDATE browser_sessions SET payload=? WHERE digest=?",
                   (_payload(token, identity, cloud_session), _digest(token)))


def revoke(directory, token):
    with closing(_db(directory)) as db, db:
        db.execute("DELETE FROM browser_sessions WHERE digest=?", (_digest(token),))
