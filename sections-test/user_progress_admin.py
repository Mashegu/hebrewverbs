"""Administrator view for registration, purchases and access price."""
import os
from pathlib import Path
from urllib.parse import urlencode

from fastapi import HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

PREFIX = '/registration-test/account/admin/progress'
PAGE = Path(__file__).with_name('user-progress.html')
TRIAL_DB = Path('/opt/hebrewverbs-ai/academy_test_storage.sqlite3')
PRIVATE = {'Cache-Control': 'no-store'}
PUBLIC_PRICE = '/registration-test/access-price'
TEST_EMAIL = os.getenv('HEBREWVERBS_TEST_ACCOUNT_EMAIL', 'vladimir1369@icloud.com').strip().lower()
ARCHIVED_EMAIL_SUFFIX = '@hebrewverbs-test-archive.invalid'
SITE_HEADERS = {**PRIVATE, 'Access-Control-Allow-Origin': 'https://mashegu.github.io'}


class AccessPrice(BaseModel):
    amount_ils: int = Field(strict=True, ge=0, le=1_000_000)


def access_price(db):
    db.execute('CREATE TABLE IF NOT EXISTS access_price (id INTEGER PRIMARY KEY CHECK (id=1), amount_ils INTEGER NOT NULL CHECK (amount_ils>=0))')
    row = db.execute('SELECT amount_ils FROM access_price WHERE id=1').fetchone()
    return row[0] if row else 100


def require_admin(accounts, database, request):
    account = accounts.active_account(database, request)
    if account is None:
        raise HTTPException(401, 'sign_in_required', headers=PRIVATE)
    if not accounts.is_account_admin(account[0]):
        raise HTTPException(403, 'admin_required', headers=PRIVATE)


def reset_test_account(db, account_id):
    row = db.execute(
        """SELECT a.email, EXISTS(SELECT 1 FROM account_payments AS p
                                 WHERE p.account_id=a.id AND p.confirmed_at IS NOT NULL)
           FROM accounts AS a WHERE a.id=?""", (account_id,)
    ).fetchone()
    if row is None or row[0] != TEST_EMAIL or row[1]:
        raise HTTPException(409, 'test_account_not_resettable', headers=PRIVATE)
    # Keep the old ID reserved because Personal Lists in the other service use account IDs.
    db.execute('UPDATE accounts SET email=? WHERE id=?',
               (f'{account_id}{ARCHIVED_EMAIL_SUFFIX}', account_id))
    db.execute('DELETE FROM account_sessions WHERE account_id=?', (account_id,))
    db.execute('DELETE FROM account_codes WHERE email=?', (TEST_EMAIL,))
    db.execute('DELETE FROM account_attempts WHERE scope=?', (TEST_EMAIL,))


def install(app, accounts, trial_db=TRIAL_DB):
    # Existing callers may still pass a trial database path.
    @app.post(PREFIX + '/users/{account_id}/reset-test', include_in_schema=False)
    def reset_user(account_id: int, request: Request, response: Response, test: bool = False):
        accounts.same_origin(request)
        response.headers.update(PRIVATE)
        with accounts.account_database() as db:
            db.execute('BEGIN IMMEDIATE')
            require_admin(accounts, db, request)
            if not test:
                raise HTTPException(404, 'test_view_required', headers=PRIVATE)
            if accounts.is_account_admin(TEST_EMAIL):
                raise HTTPException(409, 'test_account_not_resettable', headers=PRIVATE)
            reset_test_account(db, account_id)
        return {'ok': True}

    @app.get(PUBLIC_PRICE, include_in_schema=False)
    def public_price():
        with accounts.account_database() as db:
            return JSONResponse({'amount_ils': access_price(db)}, headers=SITE_HEADERS)

    @app.post(PREFIX + '/price', include_in_schema=False)
    def update_price(price: AccessPrice, request: Request, response: Response):
        accounts.same_origin(request)
        response.headers.update(PRIVATE)
        with accounts.account_database() as db:
            require_admin(accounts, db, request)
            access_price(db)
            db.execute('INSERT INTO access_price VALUES(1, ?) ON CONFLICT(id) DO UPDATE SET amount_ils=excluded.amount_ils',
                       (price.amount_ils,))
        return {'amount_ils': price.amount_ils}

    @app.get(PREFIX, include_in_schema=False)
    def view(request: Request):
        with accounts.account_database() as db:
            account = accounts.active_account(db, request)
        if account is None:
            lang = request.query_params.get('lang')
            query = {'mode': 'login', 'lang': lang if lang in ('ru', 'uk', 'en') else 'ru'}
            if request.query_params.get('test') == '1':
                query['test'] = '1'
            return RedirectResponse('/registration-test/?' + urlencode(query), status_code=303, headers=PRIVATE)
        if not accounts.is_account_admin(account[0]):
            raise HTTPException(403, 'admin_required', headers=PRIVATE)
        return FileResponse(PAGE, media_type='text/html', headers=PRIVATE)

    @app.get(PREFIX + '/users', include_in_schema=False)
    def users(request: Request, response: Response, before: int | None = None, test: bool = False):
        response.headers.update(PRIVATE)
        with accounts.account_database() as db:
            require_admin(accounts, db, request)
            amount = access_price(db)
            rows = db.execute("""
                SELECT a.id, COALESCE(p.name, ''), a.email,
                       pay.confirmed_at IS NOT NULL
                FROM accounts AS a
                LEFT JOIN account_profiles AS p ON p.account_id = a.id
                LEFT JOIN account_payments AS pay ON pay.account_id = a.id
                WHERE (? IS NULL OR a.id < ?) AND a.email NOT LIKE ?
                ORDER BY a.id DESC
                LIMIT 101
            """, (before, before, f'%{ARCHIVED_EMAIL_SUFFIX}')).fetchall()
        page = rows[:100]
        return {
            'amount_ils': amount,
            'users': [
                {'name': name, 'email': email,
                 'reset_id': ident if test and email == TEST_EMAIL and not paid and not accounts.is_account_admin(email) else None,
                 'status': 'paid' if paid else 'registered'}
                for ident, name, email, paid in page
            ],
            'next': page[-1][0] if len(rows) > len(page) else None,
        }
