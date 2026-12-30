"""Independent checkout for HebrewVerbs declension; reuse existing account sessions.

No changes to the verb purchases, account identity, or introductory trial.
All access/paid decisions are made server-side from verified orders.
"""
import os
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse, HTMLResponse, RedirectResponse
from pydantic import BaseModel, Field

PREFIX = "/registration-test/account/preps"
PAGE = Path("/var/www/hebrewverbs-clean/preps.html")
PRIVATE = {"Cache-Control": "no-store"}
DEFAULT_PRICE = None  # Set the separate price in the administrator's account.
LANG = {"ru": "RU", "uk": "EN", "en": "EN"}
LINK_SECONDS = 1800
RETRY_SECONDS = 45


class PrepsCheckoutRequest(BaseModel):
    lang: str = Field(default="ru", pattern=r"^(ru|uk|en)$")


class PrepsPriceRequest(BaseModel):
    amount_ils: int = Field(ge=0, le=1000000, strict=True)


def ensure_tables(db):
    db.execute("""CREATE TABLE IF NOT EXISTS preps_access_price (
        id INTEGER PRIMARY KEY CHECK(id=1),
        amount_ils INTEGER NOT NULL CHECK(amount_ils>=0))""")
    db.execute("""CREATE TABLE IF NOT EXISTS preps_checkout_orders (
        id TEXT PRIMARY KEY,
        account_id INTEGER NOT NULL,
        amount_ils INTEGER NOT NULL CHECK(amount_ils>0),
        test_mode INTEGER NOT NULL CHECK(test_mode IN (0,1)),
        created_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        payment_url TEXT,
        confirmed_at INTEGER)""")
    db.execute("""CREATE INDEX IF NOT EXISTS preps_checkout_orders_account
        ON preps_checkout_orders(account_id,test_mode,expires_at)""")
    db.execute("""CREATE TABLE IF NOT EXISTS preps_account_payments (
        account_id INTEGER PRIMARY KEY,
        confirmed_at INTEGER NOT NULL)""")


def read_price(db):
    row = db.execute("SELECT amount_ils FROM preps_access_price WHERE id=1").fetchone()
    return row[0] if row else DEFAULT_PRICE


def owner(db, accounts, request, helpers):
    account = helpers["account_row"](db, accounts, request)
    if not account:
        raise HTTPException(401, "sign_in_required", headers=PRIVATE)
    return account


def state(db, accounts, account):
    account_id, email = account
    amount = read_price(db)
    test = os.getenv("HEBREWVERBS_ALLPAY_MODE", "test") == "test"
    paid = bool(db.execute("SELECT 1 FROM preps_account_payments WHERE account_id=?",
                           (account_id,)).fetchone())
    test_paid = bool(test and db.execute("""SELECT 1 FROM preps_checkout_orders
          WHERE account_id=? AND test_mode=1 AND confirmed_at IS NOT NULL LIMIT 1""",
          (account_id,)).fetchone())
    admin = bool(accounts.is_account_admin(email))
    allowed = bool(paid or test_paid or amount == 0 or admin)
    pending = db.execute("""SELECT amount_ils FROM preps_checkout_orders
        WHERE account_id=? AND test_mode=? AND expires_at>?
        AND confirmed_at IS NULL AND payment_url IS NOT NULL
        ORDER BY created_at DESC LIMIT 1""",
        (account_id, int(test), int(time.time()))).fetchone()
    return {"section": "preps", "amount_ils": pending[0] if pending and not allowed else amount,
            "configured_amount_ils": amount, "paid": paid, "test_paid": test_paid,
            "access": allowed, "test_mode": test,
            "pending": bool(pending and not allowed), "admin": admin}


def account_url(lang, **args):
    return "/registration-test/?" + urlencode({"section": "preps", "lang": lang if lang in LANG else "ru",
           "mode": "login", "view": "checkout", **args})


def install(app, accounts, helpers):
    """Register only the new section's routes on the existing registration app."""
    required = ("account_row", "settings", "checkout_url", "matches_charge")
    if any(not callable(helpers.get(n)) for n in required):
        raise RuntimeError("Unsupported checkout helper layout")
    if not callable(helpers.get("provider_request")) and not callable(getattr(accounts, "allpay_request", None)):
        raise RuntimeError("Missing existing Allpay provider helper")
    def call_provider(method, payload, key):
        fn = helpers.get("provider_request")
        return fn(accounts, method, payload, key) if callable(fn) else accounts.allpay_request(method, payload, key)

    @app.get(PREFIX + "/price", include_in_schema=False)
    def public_price():
        with accounts.account_database() as db:
            ensure_tables(db)
            amount = read_price(db)
        return JSONResponse({"section": "preps", "amount_ils": amount},
            headers={**PRIVATE, "Access-Control-Allow-Origin": "https://mashegu.github.io"})

    @app.get(PREFIX + "/checkout", include_in_schema=False)
    def checkout_status(request: Request, response: Response):
        response.headers.update(PRIVATE)
        with accounts.account_database() as db:
            account = owner(db, accounts, request, helpers)
            ensure_tables(db)
            return state(db, accounts, account)

    @app.post(PREFIX + "/admin/price", include_in_schema=False)
    def set_price(data: PrepsPriceRequest, request: Request, response: Response):
        accounts.same_origin(request)
        response.headers.update(PRIVATE)
        with accounts.account_database() as db:
            account = owner(db, accounts, request, helpers)
            if not accounts.is_account_admin(account[1]):
                raise HTTPException(403, "admin_required", headers=PRIVATE)
            ensure_tables(db)
            db.execute("""INSERT INTO preps_access_price(id,amount_ils) VALUES(1,?)
                ON CONFLICT(id) DO UPDATE SET amount_ils=excluded.amount_ils""",
                (data.amount_ils,))
            return {"section": "preps", "amount_ils": data.amount_ils}

    @app.get(PREFIX + "/lesson", include_in_schema=False)
    def lesson(request: Request, lang: str = "ru"):
        lang = lang if lang in LANG else "ru"
        with accounts.account_database() as db:
            account = helpers["account_row"](db, accounts, request)
            if not account:
                return RedirectResponse(account_url(lang), status_code=303, headers=PRIVATE)
            ensure_tables(db)
            if not state(db, accounts, account)["access"]:
                return RedirectResponse(account_url(lang), status_code=303, headers=PRIVATE)
        if not PAGE.is_file():
            raise HTTPException(503, "lesson_unavailable", headers=PRIVATE)
        # Serve the CURRENT learning page, rather than copying an old version.
        # Only the protected view's back link/language entry are adapted.
        page = PAGE.read_text(encoding="utf-8")
        old = "window.location.assign('index.html');"
        new = "window.location.assign('/index-preps.html?lang='+encodeURIComponent(document.documentElement.lang||'ru'));"
        page = page.replace(old, new, 1)
        anchor = '  function loadState(){'
        if page.count(anchor) == 1:
            # Existing loadState reads its saved language afterwards.  Override
            # that value only for this protected navigation, retaining normal
            # in-page language controls and the user's database.
            target = 'if(UI[l])currentLang=l;'
            if page.count(target) == 1:
                page = page.replace(target, target + '\n      var fromAccount=new URLSearchParams(location.search).get("lang");if(["ru","uk","en"].includes(fromAccount))currentLang=fromAccount;', 1)
        return HTMLResponse(page, headers=PRIVATE)

    @app.post(PREFIX + "/checkout", include_in_schema=False)
    def create_checkout(data: PrepsCheckoutRequest, request: Request, response: Response):
        accounts.same_origin(request)
        response.headers.update(PRIVATE)
        now = int(time.time())
        with accounts.account_database() as db:
            db.execute("BEGIN IMMEDIATE")
            account = owner(db, accounts, request, helpers)
            ensure_tables(db)
            status = state(db, accounts, account)
            if status["access"]:
                return {"section": "preps", "access": True}
            amount = status["amount_ils"]
            if type(amount) is not int or amount <= 0:
                raise HTTPException(503, "price_not_configured", headers=PRIVATE)
            login, key, test_mode, vat = helpers["settings"](accounts)
            if status["test_mode"] != bool(test_mode):
                raise HTTPException(503, "allpay_unavailable", headers=PRIVATE)
            previous = db.execute("""SELECT created_at,payment_url FROM preps_checkout_orders
                WHERE account_id=? AND test_mode=? AND expires_at>? AND confirmed_at IS NULL
                ORDER BY created_at DESC LIMIT 1""",
                (account[0], test_mode, now)).fetchone()
            if previous and previous[1]:
                url = helpers["checkout_url"](previous[1])
                if not url:
                    raise HTTPException(502, "allpay_unavailable", headers=PRIVATE)
                return {"section": "preps", "payment_url": url}
            if previous and previous[0] + RETRY_SECONDS > now:
                raise HTTPException(429, "retry_later", headers=PRIVATE)
            order_id = "hv-preps-" + secrets.token_hex(16)
            expires = now + LINK_SECONDS
            db.execute("""INSERT INTO preps_checkout_orders
                (id,account_id,amount_ils,test_mode,created_at,expires_at)
                VALUES(?,?,?,?,?,?)""", (order_id, account[0], amount, test_mode, now, expires))
        if str(call_provider("checkkeys", {"login": login}, key).get("test_mode")) != str(test_mode):
            raise HTTPException(503, "allpay_mode_mismatch", headers=PRIVATE)
        result = call_provider("getpayment", {
            "login": login, "order_id": order_id, "expire": expires,
            "items": [{"name": "HebrewVerbs — word and preposition declension, lifetime access",
                       "qty": 1, "price": amount, "vat": vat}],
            "currency_display": "ILS", "currency_payment": "ILS", "lang": LANG[data.lang],
            "success_url": accounts.ORIGIN + account_url(data.lang, payment="return"),
            "backlink_url": accounts.ORIGIN + account_url(data.lang),
            "webhook_url": accounts.ORIGIN + PREFIX + "/allpay/callback",
        }, key)
        url = helpers["checkout_url"](result.get("payment_url"))
        if not url or str(result.get("test_mode")) != str(test_mode):
            raise HTTPException(502, "allpay_mode_mismatch", headers=PRIVATE)
        with accounts.account_database() as db:
            db.execute("UPDATE preps_checkout_orders SET payment_url=? WHERE id=?", (url, order_id))
        return {"section": "preps", "payment_url": url}

    @app.post(PREFIX + "/allpay/callback", include_in_schema=False)
    def allpay_callback(payload: dict):
        _, key, _, _ = helpers["settings"](accounts)
        signature = payload.get("sign")
        if not isinstance(signature, str) or not secrets.compare_digest(
                signature, accounts.allpay_signature(payload, key)):
            raise HTTPException(400, "invalid_signature")
        order_id = payload.get("order_id")
        if not isinstance(order_id, str) or not re.fullmatch(r"hv-preps-[0-9a-f]{32}", order_id):
            raise HTTPException(400, "invalid_order")
        if payload.get("type"):
            return {"ok": True}
        with accounts.account_database() as db:
            db.execute("BEGIN IMMEDIATE")
            ensure_tables(db)
            row = db.execute("""SELECT account_id,amount_ils,test_mode,confirmed_at
                FROM preps_checkout_orders WHERE id=?""", (order_id,)).fetchone()
            if row is None or row[3] is not None or not helpers["matches_charge"](payload,row[1],row[2]):
                return {"ok": True}
            now = int(time.time())
            db.execute("UPDATE preps_checkout_orders SET confirmed_at=? WHERE id=?", (now, order_id))
            if not row[2]:
                db.execute("""INSERT INTO preps_account_payments(account_id,confirmed_at)
                    VALUES(?,?) ON CONFLICT(account_id) DO NOTHING""", (row[0], now))
        return {"ok": True}
