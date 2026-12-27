"""HebrewVerbs: administrator-approved root store and guarded V5.3 integration."""
import argparse
import hashlib
import json
import logging
import os
import re
import sqlite3
import unicodedata
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

SOURCE_SHA256 = '357ad883b1ad6ddb0104badd525b0b02b22a3acde30e444d25d2c72962e68201'
DEFAULT_DB = Path('/opt/hebrewverbs-ai/roots_verified.sqlite3')
ORDER = ('paal', 'nifal', 'piel', 'pual', 'hifil', 'hufal', 'hitpael')
LANGS = ('ru', 'uk', 'en')
logger = logging.getLogger('hebrewverbs.ai')
SEPARATORS = '-־–—·.\u200e\u200f"\'׳״‘’“”'
FINAL = str.maketrans('ךםןףץ', 'כמנפצ')


def bare(value):
    return ''.join(c for c in unicodedata.normalize('NFD', value)
                   if not unicodedata.combining(c))


def normalize_root(value):
    if not isinstance(value, str):
        raise ValueError('Expected Hebrew root')
    root = ''.join(c for c in bare(value) if not c.isspace() and c not in SEPARATORS)
    if not re.fullmatch(r'[א-ת]{2,4}', root):
        raise ValueError('Invalid Hebrew root')
    return root


def key(value):
    return normalize_root(value).translate(FINAL)


def nonempty(value, name, limit=1000):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError('Invalid ' + name)
    return value.strip()


def translations(obj):
    if not isinstance(obj, dict) or not set(LANGS) <= set(obj):
        raise ValueError('Missing translations')
    result = {}
    for lang in LANGS:
        value = nonempty(obj[lang], lang, 300)
        if not re.search(r'[A-Za-z]' if lang == 'en' else r'[А-Яа-яЁёІіЇїЄєҐґ]', value):
            raise ValueError('Invalid translation: ' + lang)
        result[lang] = value
    return result


def pointed_form(value, binyan):
    form = unicodedata.normalize('NFC', nonempty(value, 'Hebrew form', 64))
    if not re.fullmatch(r'[א-ת][א-ת\u0591-\u05c7]*', form) or not re.search(r'[\u05b0-\u05bb\u05c7]', form):
        raise ValueError('Expected pointed Hebrew form: ' + binyan)
    passive = binyan in ('pual', 'hufal')
    passive_lamed = binyan == 'pual' and re.match(r'^ל(?:\u05bb|ו\u05bc)', unicodedata.normalize('NFD', form))
    if (passive and form.startswith('ל') and not passive_lamed) or (not passive and not form.startswith('ל')):
        raise ValueError('Unexpected active/passive citation form: ' + binyan)
    return form


def validate_record(record):
    if not isinstance(record, dict) or set(record) != {'root', 'topic', 'bins', 'excluded', 'review_note'}:
        raise ValueError('Expected root, topic, bins, excluded, review_note')
    root = normalize_root(record['root'])
    topic = translations(record['topic'])
    note = nonempty(record['review_note'], 'review note')
    if not isinstance(record['bins'], list) or not 1 <= len(record['bins']) <= 7:
        raise ValueError('Expected one to seven approved binyanim')
    bins, seen_forms = {}, set()
    for row in record['bins']:
        if not isinstance(row, dict) or set(row) != {'id', 'he', *LANGS}:
            raise ValueError('Invalid binyan row')
        b = row['id']
        if b not in ORDER or b in bins:
            raise ValueError('Invalid or duplicate binyan')
        he = pointed_form(row['he'], b)
        if he in seen_forms:
            raise ValueError('Duplicate pointed form')
        seen_forms.add(he)
        bins[b] = {'id': b, 'he': he, **translations(row)}
    excluded = record['excluded']
    if not isinstance(excluded, dict) or set(excluded) != set(ORDER) - set(bins):
        raise ValueError('All seven binyanim must be explicitly reviewed; list reasons for each omitted one')
    excluded = {b: nonempty(excluded[b], 'exclusion reason') for b in ORDER if b in excluded}
    return {'root': root, 'topic': topic, 'bins': [bins[b] for b in ORDER if b in bins],
            'excluded': excluded, 'review_note': note}


def db_path():
    return Path(os.getenv('HEBREWVERBS_VERIFIED_ROOTS_DB', str(DEFAULT_DB)))


def init_store(path):
    path = Path(path)
    # Never replace a store or reset its contents.
    if path.exists():
        if path.is_symlink():
            raise ValueError('Refusing symlink store')
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True)) as conn:
            conn.execute('SELECT root_key, revision, payload, approved_at FROM approved_roots LIMIT 0')
        return
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    os.close(fd)
    with closing(sqlite3.connect(str(path))) as conn, conn:
        conn.execute('CREATE TABLE approved_roots (root_key TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL, approved_at TEXT NOT NULL, PRIMARY KEY(root_key, revision))')
    os.chmod(path, 0o644)


def approve(path, record, expected_revision):
    record = validate_record(record)
    root_key = key(record['root'])
    if expected_revision < 0:
        raise ValueError('Revision must be nonnegative')
    # Explicit approval uses append-only revisions. No update/delete API.
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=rw', uri=True, timeout=5)) as conn, conn:
        conn.execute('BEGIN IMMEDIATE')
        current = conn.execute('SELECT COALESCE(MAX(revision),0) FROM approved_roots WHERE root_key=?', (root_key,)).fetchone()[0]
        if current != expected_revision:
            raise ValueError(f'Revision mismatch: current={current}, expected={expected_revision}; no changes made')
        revision = current + 1
        conn.execute('INSERT INTO approved_roots VALUES (?, ?, ?, ?)',
                     (root_key, revision, json.dumps(record, ensure_ascii=False), datetime.now(timezone.utc).isoformat()))
    return revision


def read_approved(path, root):
    root_key = key(root)
    if not Path(path).is_file():
        return None
    # The runtime uses the read-only SQLite URI, never creates or modifies the store.
    with closing(sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro', uri=True, timeout=2)) as conn:
        row = conn.execute('SELECT revision,payload FROM approved_roots WHERE root_key=? ORDER BY revision DESC LIMIT 1', (root_key,)).fetchone()
    if row is None:
        return None
    record = validate_record(json.loads(row[1]))
    if key(record['root']) != root_key:
        raise ValueError('Stored record root mismatch')
    return row[0], record


def lookup(req, resolved_root=None):
    # Use the same reviewed, passive-compatible roots contract as V5.3.
    if req.section != 'roots' or not req.test_namespace:
        return None
    root = req.root or resolved_root
    if not root:
        return None
    try:
        root = normalize_root(root)
        found = read_approved(db_path(), root)
        if found is None:
            return None
        revision, record = found
        selected = next((row for row in record['bins'] if row['id'] == req.binyan), None)
        if not req.binyan:
            matches = [row for row in record['bins'] if bare(row['he']) == bare(req.topic.strip())]
            if len(matches) == 1:
                selected = matches[0]
        topic = selected or record['topic']
        result = {
            'section': 'roots',
            'topic': {'he': root, **translations(topic)},
            'entries': [{'he': row['he'], **translations(row),
                         'grammar': {'root': root, 'binyan': row['id']}} for row in record['bins']],
            'level': req.level,
            'root_review_version': 5.3,
            'root_source': 'verified',
            'root_verified_revision': revision,
        }
        if req.binyan and selected is None:
            result['root_verified_requested_binyan_missing'] = True
            logger.warning('Verified root %s does not contain requested binyan %s; not inserting it', root, req.binyan)
        logger.info('Root source=verified root=%s revision=%s', root, revision)
        return result
    except (ValueError, TypeError, KeyError, sqlite3.Error, OSError) as exc:
        logger.warning('Verified root lookup unavailable; using existing V5.3: %s', exc)
        return None


def patch_source(source):
    if hashlib.sha256(source.encode('utf-8')).hexdigest() != SOURCE_SHA256:
        raise ValueError('V5.3 source SHA256 mismatch; no changes made')
    changes = [
        ('import academy_test_storage as personal_storage\n',
         'import academy_test_storage as personal_storage\nimport academy_roots_verified_v1 as verified_roots\n'),
        ("    cache_key = _cache_key(req)\n    cached = _cached(cache_key)\n", 
         "    approved = verified_roots.lookup(req)\n    if approved is not None:\n        return validate_result(approved, 'roots', passive_roots=True)\n    cache_key = _cache_key(req)\n    cached = _cached(cache_key)\n"),
        ("    if cached is not None:\n        if req.section == 'verbs':\n",
         "    if cached is not None:\n        if req.section == 'roots' and req.test_namespace and not req.root:\n            approved = verified_roots.lookup(req, cached.get('topic', {}).get('he'))\n            if approved is not None:\n                return validate_result(approved, 'roots', passive_roots=True)\n        if req.section == 'verbs':\n"),
        ("        # Recheck cache after obtaining the gate.\n        cached = _cached(cache_key)\n        if cached is not None:\n            return cached\n",
         "        # Recheck verified roots and cache after obtaining the gate.\n        approved = verified_roots.lookup(req)\n        if approved is not None:\n            return validate_result(approved, 'roots', passive_roots=True)\n        cached = _cached(cache_key)\n        if cached is not None:\n            if req.section == 'roots' and req.test_namespace and not req.root:\n                approved = verified_roots.lookup(req, cached.get('topic', {}).get('he'))\n                if approved is not None:\n                    return validate_result(approved, 'roots', passive_roots=True)\n            return cached\n"),
        ("        root = _normalize_lexical_root(identity['root'])\n\n    # Stage 1: generate all seven",
         "        root = _normalize_lexical_root(identity['root'])\n    approved = verified_roots.lookup(req, root)\n    if approved is not None:\n        return validate_result(approved, 'roots', passive_roots=True)\n\n    # Stage 1: generate all seven"),
        ("            if not data.get('root_review_unresolved'):\n",
         "            if not data.get('root_review_unresolved') and data.get('root_source') != 'verified':\n"),
    ]
    for old, new in changes:
        if source.count(old) != 1:
            raise ValueError('Unexpected V5.3 source anchor: ' + old[:100])
        source = source.replace(old, new, 1)
    compile(source, '<verified roots V1>', 'exec')
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--db', type=Path, default=db_path())
    sub = parser.add_subparsers(dest='command', required=True)
    patch = sub.add_parser('patch')
    patch.add_argument('source', type=Path)
    patch.add_argument('output', type=Path)
    sub.add_parser('init')
    sub.add_parser('list')
    show = sub.add_parser('show')
    show.add_argument('root')
    add = sub.add_parser('approve')
    add.add_argument('file', type=Path)
    add.add_argument('--confirm-reviewed', action='store_true', required=True)
    add.add_argument('--expected-revision', type=int, default=0)
    args = parser.parse_args()
    if args.command == 'patch':
        output = patch_source(args.source.read_bytes().decode('utf-8'))
        with args.output.open('x', encoding='utf-8') as f:
            f.write(output)
        print('VERIFIED ROOTS V1 PATCH OK')
    elif args.command == 'init':
        init_store(args.db)
        print('VERIFIED ROOTS STORAGE OK')
    elif args.command == 'approve':
        if not args.confirm_reviewed:
            parser.error('Explicit linguistic review required')
        record = json.loads(args.file.read_text(encoding='utf-8'))
        revision = approve(args.db, record, args.expected_revision)
        print('ROOT APPROVED:', normalize_root(record['root']), 'REVISION:', revision)
    elif args.command == 'list':
        with closing(sqlite3.connect(args.db.resolve().as_uri()+'?mode=ro', uri=True)) as conn:
            rows = conn.execute('SELECT root_key, MAX(revision) FROM approved_roots GROUP BY root_key ORDER BY root_key').fetchall()
        for root, revision in rows:
            print(root, 'revision', revision)
        print('TOTAL VERIFIED ROOTS:', len(rows))
    else:
        found = read_approved(args.db, args.root)
        print(json.dumps({'revision': found[0], 'record': found[1]} if found else None, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
