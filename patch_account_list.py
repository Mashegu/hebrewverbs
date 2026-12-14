"""Prepare guarded Personal List patches for the two deployed API modules."""
from pathlib import Path
import argparse


def once(source, old, replacement):
    if source.count(old) != 1:
        raise ValueError(f'Expected one anchor: {old.splitlines()[0]}')
    return source.replace(old, replacement, 1)


def registration(source):
    start = source.index('def start_account_session(')
    end = source.index('\ndef account_token(', start)
    part = source[start:end]
    anchor = "                        path=router.prefix + '/account', secure=True, httponly=True, samesite='lax')"
    part = once(part, anchor, anchor + """
    response.set_cookie('hebrewverbs_registration_list', token,
                        max_age=ACCOUNT_SESSION_SECONDS, path='/api/academy-test/storage',
                        secure=True, httponly=True, samesite='strict')""")
    source = source[:start] + part + source[end:]
    start = source.index('def logout_account(')
    end = source.index("\n    return {'ok': True}", start)
    return source[:end] + """
    response.delete_cookie('hebrewverbs_registration_list', path='/api/academy-test/storage',
                           secure=True, httponly=True, samesite='strict')""" + source[end:]


def storage(source):
    anchor = 'import hashlib\n'
    source = once(source, anchor, anchor + 'import account_list_bridge\n')
    anchor = 'def require_session(db, request):\n'
    source = once(source, anchor, """def personal_account_owner(request):
    if session_cookie(request) == TRIAL_COOKIE:
        return None
    return account_list_bridge.owner(request)


def list_scope(owner):
    return hashlib.sha256(owner.encode()).hexdigest() if owner else 'guest'


def require_session(db, request):
    account = personal_account_owner(request)
    requested_scope = request.headers.get('x-hebrewverbs-list-scope')
    if requested_scope is not None and requested_scope != list_scope(account):
        raise HTTPException(409, 'Personal list session changed')
    if account is not None:
        return account
""")
    anchor = """def session(request: Request, response: Response):
    same_origin(request)
    cookie = session_cookie(request)
"""
    source = once(source, anchor, anchor + """    account = personal_account_owner(request)
    if account is not None:
        with database() as db:
            db.execute('BEGIN IMMEDIATE')
            account_list_bridge.claim_guest_list(db, session_id(request), account)
        return {'ok': True, 'scope': list_scope(account), 'account': True}
""")
    start = source.index('def session(request:')
    end = source.index("@router.get('/verbs')", start)
    block = source[start:end].replace("return {'ok': True}", "return {'ok': True, 'scope': 'guest', 'account': False}")
    return source[:start] + block + source[end:]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=('registration', 'storage'))
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = globals()[args.kind](args.source.read_text(encoding='utf-8'))
    compile(result, str(args.source), 'exec')
    args.output.write_text(result, encoding='utf-8')
