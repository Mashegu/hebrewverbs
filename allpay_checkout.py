"""Checkout and access control for the registration service."""
import json
import logging
import os
import re
import secrets
import subprocess
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from fastapi import HTTPException, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

PREFIX = '/registration-test/account'
CHECKOUT = PREFIX + '/checkout'
LESSONS = PREFIX + '/conjugations'
LESSON_FILE = Path('/var/www/hebrewverbs-clean/verbs-ai-test.html')
PRIVATE = {'Cache-Control': 'no-store'}
LANGUAGES = {'ru': 'RU', 'uk': 'EN', 'en': 'EN'}
LINK_SECONDS = 1800
RETRY_SECONDS = 45
logger = logging.getLogger(__name__)


class CheckoutRequest(BaseModel):
    lang: str = Field(default='ru', pattern=r'^(ru|uk|en)$')


def create_orders_table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS checkout_orders (
        id TEXT PRIMARY KEY,
        account_id INTEGER NOT NULL,
        amount_ils INTEGER NOT NULL CHECK (amount_ils > 0),
        test_mode INTEGER NOT NULL CHECK (test_mode IN (0, 1)),
        created_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        payment_url TEXT,
        confirmed_at INTEGER
    )""")
    db.execute("""CREATE INDEX IF NOT EXISTS checkout_orders_account
                  ON checkout_orders(account_id, test_mode, expires_at)""")


def settings(accounts):
    mode = os.getenv('HEBREWVERBS_ALLPAY_MODE', 'test')
    login = os.getenv('HEBREWVERBS_ALLPAY_LOGIN', '').strip()
    key = os.getenv('HEBREWVERBS_ALLPAY_KEY', '').strip()
    vat = os.getenv('HEBREWVERBS_ALLPAY_VAT', '0' if mode == 'test' else '')
    if mode not in ('test', 'live') or vat not in ('0', '1', '3'):
        raise HTTPException(503, 'allpay_unavailable', headers=PRIVATE)
    if mode == 'test' and not login and not key:
        try:
            login, key = accounts.allpay_test_settings()
        except (AttributeError, HTTPException):
            raise HTTPException(503, 'allpay_unavailable', headers=PRIVATE) from None
    if not login or not key:
        raise HTTPException(503, 'allpay_unavailable', headers=PRIVATE)
    return login, key, int(mode == 'test'), int(vat)


def provider_request(accounts, method, payload, key):
    request = {**payload, 'sign': accounts.allpay_signature(payload, key)}
    url = 'https://allpay.to/app/?' + urlencode({'show': method, 'mode': 'api16'})
    try:
        result = subprocess.run(
            ['curl', '--disable', '--silent', '--show-error', '--max-time', '12',
             '--header', 'Content-Type: application/json', '--data-binary', '@-',
             '--write-out', '\n%{http_code}', url],
            input=json.dumps(request, ensure_ascii=False).encode('utf-8'),
            capture_output=True, timeout=14,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        logger.warning('Allpay %s: transport unavailable (%s)', method, type(error).__name__)
        raise HTTPException(502, 'allpay_unavailable', headers=PRIVATE) from None
    if result.returncode:
        logger.warning('Allpay %s: curl exit %d', method, result.returncode)
        raise HTTPException(502, 'allpay_unavailable', headers=PRIVATE)

    body, _, status = result.stdout.rpartition(b'\n')
    try:
        response = json.loads(body)
    except ValueError:
        response = None
    if not status.isdigit() or not 200 <= int(status) < 300 or not isinstance(response, dict) or response.get('error_code'):
        code = str(response.get('error_code') or '') if isinstance(response, dict) else ''
        logger.warning('Allpay %s: HTTP %s, provider error %s', method,
                       int(status) if status.isdigit() else 'unknown',
                       int(code) if code.isascii() and code.isdecimal() and len(code) <= 8 else 'unknown')
        raise HTTPException(502, 'allpay_unavailable', headers=PRIVATE)
    return response


def account_row(db, accounts, request):
    profile = accounts.active_account(db, request)
    if not profile:
        return None
    return db.execute('SELECT id, email FROM accounts WHERE email=?', (profile[0],)).fetchone()


def access(db, accounts, request, access_price):
    account = account_row(db, accounts, request)
    amount = access_price(db)
    test = os.getenv('HEBREWVERBS_ALLPAY_MODE', 'test') == 'test'
    if not account:
        return account, amount, test, False, False
    account_id, email = account
    paid = db.execute('SELECT 1 FROM account_payments WHERE account_id=? AND confirmed_at IS NOT NULL',
                      (account_id,)).fetchone()
    if test and not paid:
        paid = db.execute('''SELECT 1 FROM checkout_orders
                            WHERE account_id=? AND test_mode=1 AND confirmed_at IS NOT NULL LIMIT 1''',
                          (account_id,)).fetchone()
    pending = db.execute('''SELECT amount_ils FROM checkout_orders WHERE account_id=? AND test_mode=?
                            AND expires_at>? AND confirmed_at IS NULL AND payment_url IS NOT NULL
                            ORDER BY created_at DESC LIMIT 1''',
                         (account_id, int(test), int(time.time()))).fetchone()
    allowed = bool(paid or amount == 0 or accounts.is_account_admin(email))
    return account, pending[0] if pending and not allowed else amount, test, allowed, bool(pending)


def account_url(lang, **params):
    lang = lang if lang in LANGUAGES else 'ru'
    return '/registration-test/?' + urlencode({'lang':lang, 'mode':'login', 'view':'checkout', **params})


def checkout_url(value):
    try:
        parts = urlsplit(value) if isinstance(value, str) else urlsplit('')
    except ValueError:
        return None
    if parts.scheme == 'https' and parts.netloc == 'allpay.to' and parts.path not in ('', '/'):
        return value
    return None


def matches_charge(payload, amount, test_mode):
    try:
        charged = Decimal(str(payload.get('amount')))
    except InvalidOperation:
        return False
    return (
        str(payload.get('status')) == '1'
        and str(payload.get('test_mode')) == str(test_mode)
        and charged == amount
        and payload.get('currency_display') == 'ILS'
        and payload.get('currency_payment') == 'ILS'
        and not any(field in payload for field in ('preauth', 'subscription_create'))
    )


def install(app, accounts, access_price):
    # HEBREWVERBS_SHARED_ACCOUNT_V2
    from preps_checkout import install as install_preps_checkout
    install_preps_checkout(app, accounts, globals())
    with accounts.account_database() as db:
        create_orders_table(db)

    @app.get(CHECKOUT, include_in_schema=False)
    def checkout_status(request: Request, response: Response):
        response.headers.update(PRIVATE)
        with accounts.account_database() as db:
            account, amount, test, allowed, pending = access(db, accounts, request, access_price)
            if not account:
                raise HTTPException(401, 'sign_in_required', headers=PRIVATE)
            paid = bool(db.execute('SELECT 1 FROM account_payments WHERE account_id=? AND confirmed_at IS NOT NULL', (account[0],)).fetchone())
            test_paid = bool(test and db.execute('SELECT 1 FROM checkout_orders WHERE account_id=? AND test_mode=1 AND confirmed_at IS NOT NULL', (account[0],)).fetchone())
        return {'amount_ils':amount, 'access':allowed, 'test_mode':test, 'pending':pending,
                'paid':paid, 'test_paid':test_paid}

    @app.get(LESSONS, include_in_schema=False)
    def conjugations(request: Request, lang: str = 'ru'):
        with accounts.account_database() as db:
            account, _, _, allowed, _ = access(db, accounts, request, access_price)
        if not account or not allowed:
            return RedirectResponse(account_url(lang), status_code=303, headers=PRIVATE)
        return FileResponse(LESSON_FILE, media_type='text/html', headers=PRIVATE)

    @app.post(CHECKOUT, include_in_schema=False)
    def create_checkout(data: CheckoutRequest, request: Request, response: Response):
        accounts.same_origin(request)
        response.headers.update(PRIVATE)
        now = int(time.time())
        with accounts.account_database() as db:
            db.execute('BEGIN IMMEDIATE')
            account, amount, test, allowed, _ = access(db, accounts, request, access_price)
            if not account:
                raise HTTPException(401, 'sign_in_required', headers=PRIVATE)
            if allowed:
                return {'access':True}
            login, key, test_mode, vat = settings(accounts)
            if test != bool(test_mode):
                raise HTTPException(503, 'allpay_unavailable', headers=PRIVATE)
            account_id = account[0]
            previous = db.execute('''SELECT created_at, payment_url FROM checkout_orders
                                     WHERE account_id=? AND test_mode=? AND expires_at>?
                                     AND confirmed_at IS NULL ORDER BY created_at DESC LIMIT 1''',
                                  (account_id, test_mode, now)).fetchone()
            if previous and previous[1]:
                return {'payment_url':previous[1]}
            if previous and previous[0] + RETRY_SECONDS > now:
                raise HTTPException(429, 'retry_later', headers=PRIVATE)
            order_id = 'hv-' + secrets.token_hex(16)
            expires = now + LINK_SECONDS
            db.execute('''INSERT INTO checkout_orders(id,account_id,amount_ils,test_mode,created_at,expires_at)
                          VALUES(?,?,?,?,?,?)''', (order_id, account_id, amount, test_mode, now, expires))
        if str(provider_request(accounts, 'checkkeys', {'login':login}, key).get('test_mode')) != str(test_mode):
            raise HTTPException(503, 'allpay_mode_mismatch', headers=PRIVATE)
        result = provider_request(accounts, 'getpayment', {
            'login':login, 'order_id':order_id, 'expire':expires,
            'items':[{'name':'HebrewVerbs — lifetime access', 'qty':1, 'price':amount, 'vat':vat}],
            'currency_display':'ILS', 'currency_payment':'ILS', 'lang':LANGUAGES[data.lang],
            'success_url':accounts.ORIGIN + account_url(data.lang, payment='return'),
            'backlink_url':accounts.ORIGIN + account_url(data.lang),
            'webhook_url':accounts.ORIGIN + PREFIX + '/allpay/callback',
        }, key)
        url = checkout_url(result.get('payment_url'))
        if not url or str(result.get('test_mode')) != str(test_mode):
            raise HTTPException(502, 'allpay_mode_mismatch', headers=PRIVATE)
        with accounts.account_database() as db:
            db.execute('UPDATE checkout_orders SET payment_url=? WHERE id=?', (url, order_id))
        return {'payment_url':url}

    @app.post(PREFIX + '/allpay/callback', include_in_schema=False)
    def allpay_callback(payload: dict):
        _, key, _, _ = settings(accounts)
        signature = payload.get('sign')
        if not isinstance(signature, str) or not secrets.compare_digest(signature, accounts.allpay_signature(payload, key)):
            raise HTTPException(400, 'invalid_signature')
        order_id = payload.get('order_id')
        if not isinstance(order_id, str) or not re.fullmatch(r'hv-[0-9a-f]{32}', order_id):
            raise HTTPException(400, 'invalid_order')
        if payload.get('type'):
            return {'ok':True}
        with accounts.account_database() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('''SELECT account_id, amount_ils, test_mode, confirmed_at
                                FROM checkout_orders WHERE id=?''', (order_id,)).fetchone()
            if row is None or row[3] is not None or not matches_charge(payload, row[1], row[2]):
                return {'ok':True}
            now = int(time.time())
            db.execute('UPDATE checkout_orders SET confirmed_at=? WHERE id=?', (now, order_id))
            if not row[2]:
                db.execute('''INSERT INTO account_payments(account_id, confirmed_at) VALUES(?,?)
                              ON CONFLICT(account_id) DO NOTHING''', (row[0], now))
        return {'ok':True}
