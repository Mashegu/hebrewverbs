"""Personal storage for the test site and a read-only academic lookup."""
import hashlib
import hmac
import base64
from email.message import EmailMessage
from urllib.parse import urlencode, urlsplit
from urllib.request import Request as HttpRequest, urlopen
import json
import os
import secrets
import re
import time
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

from dotenv import dotenv_values
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

router = APIRouter(prefix='/api/academy-test/storage')
ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv('HEBREWVERBS_TEST_STORAGE_DB', str(ROOT / 'academy_test_storage.sqlite3')))
COOKIE = 'hebrewverbs_test_storage'
TRIAL_COOKIE = 'hebrewverbs_trial'
TRIAL_ADDITIONS = 3
ORIGIN = 'https://hebrewverbs-api.duckdns.org'
LANGS = ('he', 'ru', 'uk', 'en')


@contextmanager
def database():
    with closing(sqlite3.connect(DB_PATH)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY)')
        db.execute('''CREATE TABLE IF NOT EXISTS trial_usage (
            id TEXT PRIMARY KEY, additions INTEGER NOT NULL DEFAULT 0,
            deletions INTEGER NOT NULL DEFAULT 0)''')
        for table in ('verbs', 'examples', 'binyanim'):
            db.execute(f'''CREATE TABLE IF NOT EXISTS {table} (
                user_id TEXT NOT NULL, verb_key TEXT NOT NULL, payload TEXT NOT NULL,
                PRIMARY KEY(user_id, verb_key))''')
        yield db


def same_origin(request):
    if request.headers.get('origin') != ORIGIN:
        raise HTTPException(403, 'Invalid origin')


def session_cookie(request):
    return TRIAL_COOKIE if request.headers.get('x-hebrewverbs-mode') == 'trial' else COOKIE


def trial_remaining(db, user):
    usage = db.execute('SELECT additions FROM trial_usage WHERE id=?', (user,)).fetchone()
    if usage is None:
        return None
    return {'additions': TRIAL_ADDITIONS - usage[0]}


def session_id(request):
    token = request.cookies.get(session_cookie(request), '')
    return hashlib.sha256(token.encode()).hexdigest() if token else ''


def require_session(db, request):
    key = session_id(request)
    table = 'trial_usage' if session_cookie(request) == TRIAL_COOKIE else 'sessions'
    if not key or not db.execute(f'SELECT 1 FROM {table} WHERE id=?', (key,)).fetchone():
        raise HTTPException(401, 'Session required')
    return key


def lookup(db, table, user, key):
    row = db.execute(f'SELECT payload FROM {table} WHERE user_id=? AND verb_key=?', (user,key)).fetchone()
    return json.loads(row[0]) if row else None


def store(db, table, user, key, value):
    encoded = json.dumps(value, ensure_ascii=False)
    if len(encoded.encode()) > 250000:
        raise HTTPException(413, 'Record too large')
    db.execute(f'''INSERT INTO {table} VALUES(?,?,?)
        ON CONFLICT(user_id,verb_key) DO UPDATE SET payload=excluded.payload''', (user,key,encoded))


class PersonalVerb(BaseModel):
    key: str = Field(min_length=1, max_length=200)
    record: dict


class Examples(BaseModel):
    examples: list[dict] = Field(max_length=20)


@router.post('/session')
def session(request: Request, response: Response):
    same_origin(request)
    cookie = session_cookie(request)
    table = 'trial_usage' if cookie == TRIAL_COOKIE else 'sessions'
    with database() as db:
        if db.execute(f'SELECT 1 FROM {table} WHERE id=?', (session_id(request),)).fetchone():
            return {'ok': True}
        token = secrets.token_urlsafe(32)
        db.execute(f'INSERT INTO {table}(id) VALUES(?)', (hashlib.sha256(token.encode()).hexdigest(),))
    response.set_cookie(cookie, token, max_age=31536000, path='/api/academy-test/storage',
                        secure=True, httponly=True, samesite='strict')
    return {'ok': True}


@router.get('/verbs')
def list_verbs(request: Request):
    with database() as db:
        user = require_session(db, request)
        rows = db.execute('SELECT verb_key,payload FROM verbs WHERE user_id=?', (user,))
        return {'verbs': {key:json.loads(value) for key,value in rows}, 'trial': trial_remaining(db, user)}


@router.put('/verbs')
def put_verb(item: PersonalVerb, request: Request):
    same_origin(request)
    from academy_minimal_candidate import _VERB_SLOTS
    data = item.record.get('data')
    if item.record.get('base') != item.key or not isinstance(data, dict) or not isinstance(data.get('infinitive'), dict):
        raise HTTPException(422, 'Invalid conjugation')
    for tense, slots in _VERB_SLOTS.items():
        rows = data.get(tense)
        if not isinstance(rows, list) or len(rows) != len(slots) or not all(
            isinstance(row, dict) and isinstance(row.get('he'), str) and row['he'] for row in rows
        ):
            raise HTTPException(422, 'Incomplete conjugation')
    with database() as db:
        user = require_session(db, request)
        db.execute('BEGIN IMMEDIATE')
        remaining = trial_remaining(db, user)
        if remaining is not None and lookup(db, 'verbs', user, item.key) is None:
            if remaining['additions'] <= 0:
                raise HTTPException(409, 'trial_additions_exhausted')
            db.execute('UPDATE trial_usage SET additions=additions+1 WHERE id=?', (user,))
        store(db, 'verbs', user, item.key, item.record)
        return {'ok': True, 'trial': trial_remaining(db, user)}


@router.delete('/verbs/{key}')
def delete_verb(key: str, request: Request):
    same_origin(request)
    with database() as db:
        user = require_session(db, request)
        db.execute('BEGIN IMMEDIATE')
        owner_and_key = (user, key)
        db.execute('DELETE FROM examples WHERE user_id=? AND verb_key=?', owner_and_key)
        db.execute('DELETE FROM binyanim WHERE user_id=? AND verb_key=?', owner_and_key)
        db.execute('DELETE FROM verbs WHERE user_id=? AND verb_key=?', owner_and_key)
        return {'ok': True, 'trial': trial_remaining(db, user)}


@router.get('/verbs/{key}/examples')
def get_examples(key: str, request: Request):
    with database() as db:
        user = require_session(db, request)
        if not lookup(db,'verbs',user,key):
            raise HTTPException(404, 'Personal table required')
        return {'examples': lookup(db,'examples',user,key) or []}


@router.put('/verbs/{key}/examples')
def put_examples(key: str, data: Examples, request: Request):
    same_origin(request)
    if not all(all(isinstance(row.get(lang),str) and row[lang].strip() for lang in LANGS) for row in data.examples):
        raise HTTPException(422, 'Invalid examples')
    with database() as db:
        user = require_session(db, request)
        db.execute('BEGIN IMMEDIATE')
        if not lookup(db,'verbs',user,key):
            raise HTTPException(404, 'Personal table required')
        store(db,'examples',user,key,data.examples)
    return {'ok': True}


@router.delete('/verbs/{key}/examples')
def delete_examples(key: str, request: Request):
    same_origin(request)
    with database() as db:
        db.execute('DELETE FROM examples WHERE user_id=? AND verb_key=?', (require_session(db,request),key))
    return {'ok': True}


class BinyanEntry(BaseModel):
    id: str
    he: str = Field(min_length=1, max_length=120)
    ru: str = Field(min_length=1, max_length=300)
    uk: str = Field(min_length=1, max_length=300)
    en: str = Field(min_length=1, max_length=300)
    past_translation: bool = False


class BinyanList(BaseModel):
    root: str = Field(pattern=r'^[א-ת]{2,4}$')
    bins: list[BinyanEntry] = Field(min_length=1, max_length=7)


@router.get('/verbs/{key}/binyanim')
def get_binyanim(key: str, request: Request):
    with database() as db:
        user = require_session(db, request)
        if not lookup(db, 'verbs', user, key):
            raise HTTPException(404, 'Personal table required')
        return {'binyanim': lookup(db, 'binyanim', user, key)}


@router.put('/verbs/{key}/binyanim')
def put_binyanim(key: str, data: BinyanList, request: Request):
    same_origin(request)
    allowed = {'paal', 'nifal', 'piel', 'pual', 'hifil', 'hufal', 'hitpael'}
    ids = {item.id for item in data.bins}
    if not ids <= allowed or len(ids) != len(data.bins):
        raise HTTPException(422, 'Invalid binyan list')
    with database() as db:
        user = require_session(db, request)
        db.execute('BEGIN IMMEDIATE')
        record = lookup(db, 'verbs', user, key)
        if record is None:
            raise HTTPException(404, 'Personal table required')
        if record['data'].get('root') not in (None, '', data.root):
            raise HTTPException(422, 'Root does not match personal table')
        store(db, 'binyanim', user, key, data.model_dump(exclude_defaults=True))
    return {'ok': True}


@router.delete('/verbs/{key}/binyanim')
def delete_binyanim(key: str, request: Request):
    same_origin(request)
    with database() as db:
        db.execute('DELETE FROM binyanim WHERE user_id=? AND verb_key=?', (require_session(db, request), key))
    return {'ok': True}


@router.get('/academy')
def academy_lookup(topic: str, binyan: str | None=None, root: str | None=None):
    from academy_minimal_candidate import _academy_matches, _pointed
    with (ROOT / 'academy_master.json').open(encoding='utf-8') as source:
        academy = json.load(source)
    for record in academy:
        record['infinitive'] = record.get('infinitive') or '—'
        record['infinitives'] = record.get('infinitives') or []
    matches = _academy_matches(academy, topic, binyan, root)
    if len(matches) != 1:
        return {'record': None}
    r = matches[0]
    passive = r['binyan_api'] in ('pual','hufal')
    he = r['forms']['past'][3][0] if passive else r['infinitive']
    headings = {'he':he, **{lang:r.get(lang) or he for lang in LANGS[1:]}}
    if not passive:
        headings['he'] = next((word for word in r['infinitives'] if _pointed(word)==_pointed(topic)),he)
    layouts = {'present':(0,1,0,1,0,1,2,2,3,2,3),'past':range(9),'future':range(9),'imperative':range(4)}
    result = {'infinitive':headings, 'grammaticalInfinitive':dict.fromkeys(LANGS,'—') if passive else headings,
              'root':r['root'], 'binyan':r['binyan_api']}
    for tense, slots in layouts.items():
        rows = [['—']]*4 if passive and tense=='imperative' else r['forms'][tense]
        result[tense] = [{'he':rows[i][0], 'ru':'—', 'uk':'—', 'en':'—'} for i in slots]
    base = ':'.join((r['root'],r['binyan_api'],_pointed(he))) if passive else he
    return {'record': {'base':base,'data':result,'aliases':[]}}


ACCOUNT_COOKIE = 'hebrewverbs_email_account'
ACCOUNT_CODE_SECONDS = 600
ACCOUNT_CODE_ATTEMPTS = 5
ACCOUNT_SESSION_SECONDS = 30 * 24 * 60 * 60


@contextmanager
def account_database():
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS accounts (
            id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, salt BLOB NOT NULL,
            password_hash BLOB NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS account_sessions (
            token_hash TEXT PRIMARY KEY, account_id INTEGER NOT NULL, expires INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS account_attempts (
            scope TEXT PRIMARY KEY, bucket INTEGER NOT NULL, attempts INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS account_profiles (
            account_id INTEGER PRIMARY KEY, name TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS account_codes (
            id TEXT PRIMARY KEY, email TEXT NOT NULL, name TEXT NOT NULL, digest TEXT NOT NULL,
            expires INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0)""")
        db.execute("""CREATE TABLE IF NOT EXISTS account_payments (
            account_id INTEGER PRIMARY KEY, confirmed_at INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS allpay_test_orders (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, created_at INTEGER NOT NULL,
            payment_url TEXT, confirmed_at INTEGER)""")
        yield db


class CodeRequest(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    name: str = Field(default='', max_length=80)
    lang: str = Field(default='ru', max_length=2)


class CodeConfirmation(BaseModel):
    challenge: str = Field(pattern=r'^[A-Za-z0-9_-]{32}$')
    code: str = Field(pattern=r'^[0-9]{6}$')


def account_email(value):
    email = value.strip().lower()
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email):
        raise HTTPException(422, 'invalid_email')
    return email


def limit_account_attempts(email):
    bucket = int(time.time()) // 900
    with account_database() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM account_attempts WHERE bucket < ?', (bucket,))
        for scope, maximum in ((email, 3), ('*', 120)):
            count = db.execute('SELECT attempts FROM account_attempts WHERE scope=?', (scope,)).fetchone()
            if count and count[0] >= maximum:
                raise HTTPException(429, 'retry_later')
            db.execute("""INSERT INTO account_attempts VALUES(?,?,1)
                ON CONFLICT(scope) DO UPDATE SET attempts=attempts+1""", (scope, bucket))


def start_account_session(db, response, account_id):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    db.execute('DELETE FROM account_sessions WHERE expires<=?', (now,))
    db.execute('INSERT INTO account_sessions VALUES(?,?,?)',
               (hashlib.sha256(token.encode()).hexdigest(), account_id, now + ACCOUNT_SESSION_SECONDS))
    response.set_cookie(ACCOUNT_COOKIE, token, max_age=ACCOUNT_SESSION_SECONDS,
                        path=router.prefix + '/account', secure=True, httponly=True, samesite='lax')


def account_token(request):
    return hashlib.sha256(request.cookies.get(ACCOUNT_COOKIE, '').encode()).hexdigest()


def account_mail_settings():
    names = ('GMAIL_CLIENT_ID', 'GMAIL_CLIENT_SECRET', 'GMAIL_REFRESH_TOKEN', 'GMAIL_FROM', 'CODE_SECRET')
    values = {name: os.getenv('HEBREWVERBS_' + name, '') for name in names}
    if not all(values.values()) or len(values['CODE_SECRET']) < 32:
        raise HTTPException(503, 'email_unavailable')
    return values


def code_digest(settings, challenge, code):
    return hmac.new(settings['CODE_SECRET'].encode(), f'{challenge}:{code}'.encode(), hashlib.sha256).hexdigest()


def send_account_code(settings, recipient, code, lang):
    subject, body = {
        'ru': ('Код входа в «Изучаем иврит»', 'Код: {}. Он действует 10 минут.'),
        'uk': ('Код входу до «Вивчаємо іврит»', 'Код: {}. Він діє 10 хвилин.'),
        'en': ('Learn Hebrew sign-in code', 'Your code is {}. It expires in 10 minutes.'),
    }.get(lang, ('Learn Hebrew sign-in code', 'Your code is {}. It expires in 10 minutes.'))
    message = EmailMessage()
    message['Subject'] = subject
    message['From'] = settings['GMAIL_FROM']
    message['To'] = recipient
    message.set_content(body.format(code))
    token_request = HttpRequest('https://oauth2.googleapis.com/token', data=urlencode({
        'client_id': settings['GMAIL_CLIENT_ID'],
        'client_secret': settings['GMAIL_CLIENT_SECRET'],
        'refresh_token': settings['GMAIL_REFRESH_TOKEN'],
        'grant_type': 'refresh_token',
    }).encode())
    with urlopen(token_request, timeout=10) as response:
        token = json.load(response)['access_token']
    message_request = HttpRequest('https://gmail.googleapis.com/gmail/v1/users/me/messages/send',
                                  data=json.dumps({'raw': base64.urlsafe_b64encode(message.as_bytes()).decode()}).encode(),
                                  headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'})
    with urlopen(message_request, timeout=10) as response:
        if not json.load(response).get('id'):
            raise ValueError('Gmail did not confirm message submission')


@router.post('/account/code')
def request_account_code(data: CodeRequest, request: Request):
    same_origin(request)
    email = account_email(data.email)
    name = ' '.join(data.name.split())
    if data.name and not name:
        raise HTTPException(422, 'invalid_name')
    settings = account_mail_settings()
    limit_account_attempts(email)
    challenge = secrets.token_urlsafe(24)
    code = f'{secrets.randbelow(1_000_000):06}'
    with account_database() as db:
        db.execute('BEGIN IMMEDIATE')
        known = db.execute('SELECT 1 FROM accounts WHERE email=?', (email,)).fetchone()
        if not known and not name:
            return {'challenge': challenge}
        now = int(time.time())
        db.execute('DELETE FROM account_codes WHERE expires<=? OR email=?', (now, email))
        db.execute('INSERT INTO account_codes(id,email,name,digest,expires) VALUES(?,?,?,?,?)',
                   (challenge, email, name, code_digest(settings, challenge, code), now + ACCOUNT_CODE_SECONDS))
    try:
        send_account_code(settings, email, code, data.lang)
    except (OSError, ValueError, KeyError, TypeError):
        with account_database() as db:
            db.execute('DELETE FROM account_codes WHERE id=?', (challenge,))
        raise HTTPException(503, 'email_unavailable') from None
    return {'challenge': challenge}


@router.post('/account/confirm')
def confirm_account(data: CodeConfirmation, request: Request, response: Response):
    same_origin(request)
    settings = account_mail_settings()
    with account_database() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT email,name,digest,expires,attempts FROM account_codes WHERE id=?',
                         (data.challenge,)).fetchone()
        if row is None or row[3] <= int(time.time()) or row[4] >= ACCOUNT_CODE_ATTEMPTS:
            raise HTTPException(401, 'invalid_code')
        email, name, digest, _, _ = row
        if not secrets.compare_digest(digest, code_digest(settings, data.challenge, data.code)):
            db.execute('UPDATE account_codes SET attempts=attempts+1 WHERE id=?', (data.challenge,))
            db.commit()
            raise HTTPException(401, 'invalid_code')
        db.execute('DELETE FROM account_codes WHERE id=?', (data.challenge,))
        db.execute('INSERT OR IGNORE INTO accounts(email,salt,password_hash) VALUES(?,?,?)',
                   (email, b'', b''))
        account_id = db.execute('SELECT id FROM accounts WHERE email=?', (email,)).fetchone()[0]
        if name:
            db.execute('INSERT OR IGNORE INTO account_profiles VALUES(?,?)', (account_id, name))
        profile = db.execute('SELECT name FROM account_profiles WHERE account_id=?', (account_id,)).fetchone()
        db.execute('DELETE FROM account_sessions WHERE token_hash=?', (account_token(request),))
        start_account_session(db, response, account_id)
        return {'email': email, 'name': profile[0] if profile else '', 'admin': is_account_admin(email)}


def active_account(db, request):
    return db.execute("""SELECT accounts.email, COALESCE(account_profiles.name, '') FROM account_sessions
        JOIN accounts ON accounts.id=account_sessions.account_id
        LEFT JOIN account_profiles ON account_profiles.account_id=accounts.id
        WHERE token_hash=? AND expires>?""", (account_token(request), int(time.time()))).fetchone()


def is_account_admin(email):
    owner = os.getenv('HEBREWVERBS_ADMIN_EMAIL', '').strip().lower()
    return bool(owner and owner == email)


@router.get('/account/session')
def read_account(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    with account_database() as db:
        row = active_account(db, request)
        return {'email': row[0], 'name': row[1], 'admin': is_account_admin(row[0])} if row else {'email': None}


@router.get('/account/admin/users')
def account_admin_users(request: Request, response: Response, before: int | None = None):
    response.headers['Cache-Control'] = 'no-store'
    with account_database() as db:
        administrator = active_account(db, request)
        if administrator is None:
            raise HTTPException(401, 'sign_in_required', headers={'Cache-Control': 'no-store'})
        if not is_account_admin(administrator[0]):
            raise HTTPException(403, 'admin_required', headers={'Cache-Control': 'no-store'})
        rows = db.execute("""SELECT accounts.id, account_profiles.name, accounts.email,
            account_payments.confirmed_at IS NOT NULL
            FROM account_profiles
            JOIN accounts ON accounts.id=account_profiles.account_id
            LEFT JOIN account_payments ON account_payments.account_id=accounts.id
            WHERE (? IS NULL OR accounts.id < ?)
            ORDER BY accounts.id DESC LIMIT 101""", (before, before)).fetchall()
    return {
        'users': [{'name': name, 'email': email, 'paid': bool(paid)} for _, name, email, paid in rows[:100]],
        'next': rows[99][0] if len(rows) > 100 else None,
    }


@router.post('/account/logout')
def logout_account(request: Request, response: Response):
    same_origin(request)
    with account_database() as db:
        db.execute('DELETE FROM account_sessions WHERE token_hash=?', (account_token(request),))
    response.delete_cookie(ACCOUNT_COOKIE, path=router.prefix + '/account', secure=True, httponly=True, samesite='lax')
    return {'ok': True}


ALLPAY_TEST_AMOUNT = 100
ALLPAY_TEST_SETTINGS = ROOT / '.allpay-test.env'


def allpay_test_settings():
    settings = dotenv_values(ALLPAY_TEST_SETTINGS, interpolate=False)
    login, key = settings.get('ALLPAY_API_LOGIN'), settings.get('ALLPAY_API_KEY')
    if settings.get('ALLPAY_TEST_MODE') != '1' or not login or not key:
        raise HTTPException(503, 'allpay_unavailable')
    return login, key


def allpay_signature(payload, key):
    def parts(value):
        if value is None or value == '':
            return []
        if isinstance(value, dict):
            return [part for field in sorted(value) for part in parts(value[field])]
        if isinstance(value, list):
            return [part for item in value for part in parts(item)]
        if isinstance(value, bool) or isinstance(value, float) and value.is_integer():
            return [str(int(value))]
        return [str(value)]

    values = parts({field: value for field, value in payload.items() if field != 'sign'})
    return hashlib.sha256(':'.join([*values, key]).encode()).hexdigest()


def allpay_request(method, body, key):
    payload = {**body, 'sign': allpay_signature(body, key)}
    request = HttpRequest('https://allpay.to/app/?' + urlencode({'show': method, 'mode': 'api16'}),
                          data=json.dumps(payload).encode(), headers={'Content-Type': 'application/json'})
    try:
        with urlopen(request, timeout=12) as response:
            data = json.load(response)
    except (OSError, ValueError):
        raise HTTPException(502, 'allpay_unavailable') from None
    if not isinstance(data, dict) or data.get('error_code'):
        raise HTTPException(502, 'allpay_unavailable')
    return data


def require_account_admin(db, request):
    account = active_account(db, request)
    if account is None:
        raise HTTPException(401, 'sign_in_required')
    if not is_account_admin(account[0]):
        raise HTTPException(403, 'admin_required')
    return account[0]


@router.post('/account/allpay/test')
def create_allpay_test(request: Request):
    same_origin(request)
    now = int(time.time())
    order_id = 'test-' + secrets.token_hex(16)
    with account_database() as db:
        db.execute('BEGIN IMMEDIATE')
        owner = require_account_admin(db, request)
        previous = db.execute("""SELECT payment_url, confirmed_at FROM allpay_test_orders
            WHERE owner=? AND created_at>? ORDER BY created_at DESC LIMIT 1""", (owner, now - 60)).fetchone()
        if previous and previous[1] is None:
            if previous[0]:
                return {'payment_url': previous[0]}
            raise HTTPException(429, 'retry_later')
        login, key = allpay_test_settings()
        db.execute('INSERT INTO allpay_test_orders(id,owner,created_at) VALUES(?,?,?)', (order_id, owner, now))
    try:
        if str(allpay_request('checkkeys', {'login': login}, key).get('test_mode')) != '1':
            raise HTTPException(503, 'allpay_test_required')
        result = allpay_request('getpayment', {
            'login': login, 'order_id': order_id, 'test_mode': 1,
            'items': [{'name': 'Hebrew AI — test payment', 'qty': 1, 'price': ALLPAY_TEST_AMOUNT}],
            'currency_display': 'ILS', 'currency_payment': 'ILS',
            'webhook_url': ORIGIN + router.prefix + '/account/allpay/webhook',
        }, key)
        payment_url = result.get('payment_url', '')
        parsed = urlsplit(payment_url) if isinstance(payment_url, str) else urlsplit('')
        if str(result.get('test_mode')) != '1' or parsed.scheme != 'https' or parsed.netloc != 'allpay.to':
            raise HTTPException(502, 'allpay_test_required')
        with account_database() as db:
            db.execute('UPDATE allpay_test_orders SET payment_url=? WHERE id=?', (payment_url, order_id))
    except HTTPException:
        with account_database() as db:
            db.execute('DELETE FROM allpay_test_orders WHERE id=? AND payment_url IS NULL', (order_id,))
        raise
    return {'payment_url': payment_url}


@router.post('/account/allpay/webhook')
def allpay_test_webhook(payload: dict):
    _, key = allpay_test_settings()
    sign = payload.get('sign')
    if not isinstance(sign, str) or not secrets.compare_digest(sign, allpay_signature(payload, key)):
        raise HTTPException(400, 'invalid_signature')
    if (payload.get('type') or str(payload.get('status')) != '1' or
            str(payload.get('test_mode')) != '1' or
            payload.get('currency_display') != 'ILS' or payload.get('currency_payment') != 'ILS' or
            payload.get('amount') not in (ALLPAY_TEST_AMOUNT, str(ALLPAY_TEST_AMOUNT), f'{ALLPAY_TEST_AMOUNT:.2f}')):
        return {'ok': True}
    order_id = payload.get('order_id')
    if not isinstance(order_id, str) or not re.fullmatch(r'test-[0-9a-f]{32}', order_id):
        raise HTTPException(400, 'invalid_order')
    with account_database() as db:
        db.execute('UPDATE allpay_test_orders SET confirmed_at=? WHERE id=? AND confirmed_at IS NULL',
                   (int(time.time()), order_id))
    return {'ok': True}


@router.get('/account/allpay/test')
def read_allpay_test(request: Request, response: Response):
    response.headers['Cache-Control'] = 'no-store'
    with account_database() as db:
        owner = require_account_admin(db, request)
        row = db.execute("""SELECT confirmed_at FROM allpay_test_orders
            WHERE owner=? AND payment_url IS NOT NULL ORDER BY created_at DESC LIMIT 1""", (owner,)).fetchone()
    return {'status': 'none' if row is None else 'confirmed' if row[0] else 'pending'}
