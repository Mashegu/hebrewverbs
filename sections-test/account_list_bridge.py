"""Resolve Personal List owners from the test registration service."""
import hashlib
import re
import time
from contextlib import closing
from pathlib import Path
import sqlite3

from fastapi import HTTPException

COOKIE = 'hebrewverbs_registration_list'
REGISTRATION_COOKIE = 'hebrewverbs_registration_test'
PREFIX = 'registration:'


def owner(request):
    token = request.cookies.get(COOKIE, '')
    if not token:
        return None
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
        raise HTTPException(401, 'Registration session expired')
    configuration = Path(__file__).with_name('account_list_database.txt')
    try:
        database = Path(configuration.read_text(encoding='utf-8').strip())
        # SQLite opens the registration database read-only. The session is
        # checked against its original token hash and expiry on each request.
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True, timeout=3)) as db:
            row = db.execute(
                'SELECT s.account_id FROM account_sessions s '
                'JOIN accounts a ON a.id=s.account_id '
                'WHERE s.token_hash=? AND s.expires>?',
                (hashlib.sha256(token.encode()).hexdigest(), int(time.time())),
            ).fetchone()
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise HTTPException(503, 'Registration session unavailable') from exc
    if row is None:
        raise HTTPException(401, 'Registration session expired')
    return PREFIX + str(row[0])


def claim_guest_list(db, guest, account):
    """One-time atomic move of the current guest list to the verified owner."""
    if not guest or not db.execute('SELECT 1 FROM sessions WHERE id=?', (guest,)).fetchone():
        return
    for table in ('verbs', 'examples', 'binyanim'):
        db.execute(
            f'INSERT OR IGNORE INTO {table} (user_id,verb_key,payload) '
            f'SELECT ?,verb_key,payload FROM {table} WHERE user_id=?',
            (account, guest),
        )
    # Keep the old rows available to server backups. The old guest cookie can
    # no longer read them or import them into a different account.
    db.execute('DELETE FROM sessions WHERE id=?', (guest,))
