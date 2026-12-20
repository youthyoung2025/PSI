"""Account credentials and one-time upgrade of legacy cleartext rows."""
import hashlib
import os
import secrets
from threading import BoundedSemaphore

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError


# Limit peak hashing memory to 76 MiB per process, even under concurrent logins.
_SLOTS = BoundedSemaphore(4)
_HASHER = PasswordHasher(type=Type.ID, memory_cost=19456, time_cost=2, parallelism=1)
MIN_LENGTH = 6
MAX_LENGTH = 256
LENGTH_HINT = f'{MIN_LENGTH} 至 {MAX_LENGTH} 个字符'


def valid_new(password):
    return MIN_LENGTH <= len(password.strip()) and len(password) <= MAX_LENGTH


def hash_password(password):
    with _SLOTS:
        return _HASHER.hash(password)


def initial_password():
    password = os.getenv('JXC_ADMIN_PASSWORD', '')
    if not valid_new(password):
        raise RuntimeError(f'首次启动或升级默认管理员时，请设置 JXC_ADMIN_PASSWORD（{LENGTH_HINT}）')
    return password


def upgrade_accounts(conn):
    """Runs under the database startup lock. Never replace an existing custom hash."""
    users = conn.execute('SELECT id,username,password FROM users').fetchall()
    if not users:
        conn.execute("INSERT INTO users(username,password,realname,is_admin) VALUES('admin',?,'系统管理员',1)",
                     (hash_password(initial_password()),))
        return
    for row in users:
        old = row['password'] or ''
        if old.startswith('$argon2id$'):
            continue
        if row['username'] == 'admin' and old in ('', 'admin', '123456'):
            old = initial_password()
        elif old in ('', '123456'):
            # The old UI used a shared fallback. A manager must reset it before next login.
            old = secrets.token_urlsafe(32)
        conn.execute('UPDATE users SET password=? WHERE id=?', (hash_password(old), row['id']))


def verify(username, stored, candidate):
    """Return (valid, replacement_hash). Handle older imports added after startup."""
    if not stored or not candidate or len(candidate) > 4096:
        return False, None
    if stored.startswith('$argon2id$'):
        try:
            with _SLOTS:
                _HASHER.verify(stored, candidate)
        except (InvalidHashError, VerificationError):
            return False, None
        rehash = _HASHER.check_needs_rehash(stored)
    else:
        if stored == '123456' or (username == 'admin' and stored == 'admin'):
            return False, None
        if not secrets.compare_digest(stored.encode(), candidate.encode()):
            return False, None
        rehash = True
    return True, hash_password(candidate) if rehash else None


def token_key(token):
    return 'sha256:' + hashlib.sha256(token.encode()).hexdigest()
