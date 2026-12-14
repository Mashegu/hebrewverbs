"""Read-only administrator view for registration, trial and purchases."""
from contextlib import closing
from pathlib import Path
import sqlite3

from fastapi import HTTPException, Request, Response
from fastapi.responses import FileResponse

PREFIX = '/registration-test/account/admin/progress'
PAGE = Path(__file__).with_name('user-progress.html')
TRIAL_DB = Path('/opt/hebrewverbs-ai/academy_test_storage.sqlite3')
PRIVATE = {'Cache-Control': 'no-store'}


def require_admin(accounts, database, request):
    account = accounts.active_account(database, request)
    if account is None:
        raise HTTPException(401, 'sign_in_required', headers=PRIVATE)
    if not accounts.is_account_admin(account[0]):
        raise HTTPException(403, 'admin_required', headers=PRIVATE)


def trial_accounts(database_path, ids):
    keys = tuple(f'trial:registration:{i}' for i in ids)
    if not keys:
        return set()
    placeholders = ','.join('?' for _ in keys)
    try:
        with closing(sqlite3.connect(database_path.as_uri() + '?mode=ro', uri=True, timeout=3)) as db:
            rows = db.execute(f'SELECT id FROM trial_usage WHERE id IN ({placeholders})', keys)
            return {row[0] for row in rows}
    except sqlite3.Error as exc:
        raise HTTPException(503, 'trial_status_unavailable', headers=PRIVATE) from exc


def install(app, accounts, trial_db=TRIAL_DB):
    @app.get(PREFIX, include_in_schema=False)
    def view(request: Request):
        with accounts.account_database() as db:
            require_admin(accounts, db, request)
        return FileResponse(PAGE, media_type='text/html', headers=PRIVATE)

    @app.get(PREFIX + '/users', include_in_schema=False)
    def users(request: Request, response: Response, before: int | None = None):
        response.headers.update(PRIVATE)
        with accounts.account_database() as db:
            require_admin(accounts, db, request)
            rows = db.execute("""
                SELECT a.id, COALESCE(p.name, ''), a.email,
                       pay.confirmed_at IS NOT NULL
                FROM accounts AS a
                LEFT JOIN account_profiles AS p ON p.account_id = a.id
                LEFT JOIN account_payments AS pay ON pay.account_id = a.id
                WHERE (? IS NULL OR a.id < ?)
                ORDER BY a.id DESC
                LIMIT 101
            """, (before, before)).fetchall()
        page = rows[:100]
        started = trial_accounts(trial_db, [row[0] for row in page])
        return {
            'users': [
                {'name': name, 'email': email,
                 'status': 'paid' if paid else 'trial' if f'trial:registration:{ident}' in started else 'registered'}
                for ident, name, email, paid in page
            ],
            'next': page[-1][0] if len(rows) > len(page) else None,
        }
