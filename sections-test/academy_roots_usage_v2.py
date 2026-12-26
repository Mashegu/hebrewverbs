"""Install a narrow, version-checked roots-only review in the current API module.

Run with paths to the current source and a NEW output file. No restart, no database
changes, and no overwrite of the input. Source is parsed, not imported.
"""
import ast
import hashlib
import sys
from pathlib import Path

PATCH = r'''
# ROOT_USAGE_V2: audit all patterns internally; expose established contemporary usage only.
_ROOT_REVIEW_ORDER = ('paal', 'nifal', 'piel', 'pual', 'hifil', 'hufal', 'hitpael')
# Dictionary evidence is not a frequency verdict. Never reinsert entries solely from this map.
_ROOT_REVIEW_VERIFIED = {
    'רחץ': {
        'paal': ('לִרְחוֹץ', 'לנקות במים'),
        'nifal': ('לְהֵירָחֵץ', 'שירחצו אותו'),
        'hitpael': ('לְהִתְרַחֵץ', 'לרחוץ את הגוף של עצמו'),
        # Rare Hifil recorded by Avneon; not forced into the modern list without review.
    },
    'פרק': {
        'paal': ('לִפְרוֹק', 'להוריד מטען'),
        'nifal': ('לְהִפָּרֵק', 'להיות מורד או מופרק ממטען'),
        'piel': ('לְפָרֵק', 'להפריד לחלקים'),
        'pual': ('פֹּרַק', 'הופרד לחלקים'),
        'hitpael': ('לְהִתְפָּרֵק', 'להיפרד לחלקים'),
    },
}
# Existing dictionary evidence above is only a candidate list.
# Reviewed educational inventory for קשר (not a claim that other forms never existed).
# Pealim entries 1968, 1969, 1970; Avneon for contemporary Pual; Klein lists historical Hifil/Hufal.
_ROOT_USAGE_REVIEWED = {
    'קשר': {
        'paal': ('לִקְשׁוֹר', 'לחבר בחבל או לקשור דבר לדבר'),
        'nifal': ('לְהִיקָּשֵׁר', 'להיות מחובר או לפתח קשר רגשי'),
        'piel': ('לְקַשֵּׁר', 'לחבר בין דברים או אנשים'),
        'pual': ('קֻשַּׁר', 'חובר לדבר אחר או נוצר בינו לבין דבר אחר קשר'),
        'hitpael': ('לְהִתְקַשֵּׁר', 'ליצור קשר או לטלפן'),
    },
}
_ROOT_USAGE_STATUSES = ('modern', 'rare_specialized', 'historical', 'absent', 'uncertain')

def _root_usage_apply_review(root, chosen):
    for key, forms in _ROOT_USAGE_REVIEWED.items():
        if _root_review_key(key) == _root_review_key(root):
            return {b: {'form': _root_review_form(he, b), 'meaning_he': meaning}
                    for b, (he, meaning) in forms.items()}
    return chosen

def _root_review_object(properties):
    return {'type': 'object', 'properties': properties, 'required': list(properties),
            'additionalProperties': False}

def _root_review_key(root):
    return _normalize_lexical_root(root).translate(str.maketrans('ךםןףץ', 'כמנפצ'))

def _root_review_form(form, binyan):
    if not isinstance(form, str):
        raise ValueError('Non-string root form')
    form = _pointed(form)
    if (not re.fullmatch(r'[א-ת][א-ת\u0591-\u05c7]*', form)
            or not re.search(r'[\u05b0-\u05bb\u05c7]', form)
            or (binyan in ('pual', 'hufal') and form.startswith('לְ'))
            or (binyan not in ('pual', 'hufal') and not form.startswith('ל'))):
        raise ValueError('Invalid pointed root form: ' + binyan)
    return form

def _root_review_validate(draft, required_root=None):
    if not isinstance(draft, dict) or set(draft) != {'root', 'slots'}:
        raise ValueError('Invalid root audit')
    root = _normalize_lexical_root(draft['root'])
    if required_root:
        if _root_review_key(root) != _root_review_key(required_root):
            raise ValueError('Unexpected lexical root')
        root = required_root
    slots = draft['slots']
    if not isinstance(slots, dict) or set(slots) != set(_ROOT_REVIEW_ORDER):
        raise ValueError('All seven binyan decisions are required')
    accepted = {}
    for b in _ROOT_REVIEW_ORDER:
        slot = slots[b]
        if not isinstance(slot, dict) or set(slot) != {'status', 'form', 'meaning_he'}:
            raise ValueError('Malformed root decision: ' + b)
        status = slot['status']
        if status not in _ROOT_USAGE_STATUSES:
            raise ValueError('Invalid root status: ' + b)
        if status == 'modern':
            he = _root_review_form(slot['form'], b)
            meaning = slot['meaning_he'].strip()
            if not meaning or not re.search(r'[א-ת]', meaning):
                raise ValueError('Missing Hebrew meaning: ' + b)
            accepted[b] = {'form': he, 'meaning_he': meaning}
        elif slot['form'] != '—':
            raise ValueError('Rejected binyan must have no form: ' + b)
    if len({row['form'] for row in accepted.values()}) != len(accepted):
        raise ValueError('Duplicate Hebrew root forms')
    return root, accepted

def _root_review_evidence(root):
    records = {}
    with Path(__file__).with_name('academy_master.json').open(encoding='utf-8') as source:
        for row in json.load(source):
            b = row['binyan_api']
            if (b not in _ROOT_REVIEW_ORDER or row['status'] not in ('APPROVED', 'RECOVERED')
                    or _root_review_key(row['root']) != _root_review_key(root) or b in records):
                continue
            try:
                he = row['forms']['past'][3][0] if b in ('pual', 'hufal') else row['infinitive']
                records[b] = {'form': _root_review_form(he, b),
                              'meaning_he': '', 'known_gloss': {l: row.get(l) or '' for l in ('ru','uk','en')}}
            except (ValueError, KeyError, IndexError, TypeError):
                continue
    for key, forms in _ROOT_REVIEW_VERIFIED.items():
        if _root_review_key(key) == _root_review_key(root):
            for b, (he, meaning) in forms.items():
                records[b] = {'form': _root_review_form(he, b), 'meaning_he': meaning}
    return records

async def _root_review_call(client, name, instruction, payload, schema, tokens):
    response = await client.chat.completions.create(
        model=os.getenv('HEBREWVERBS_TEST_VERB_MODEL', 'gpt-4.1'),
        temperature=0, max_tokens=tokens,
        response_format={'type': 'json_schema', 'json_schema': {
            'name': name, 'strict': True, 'schema': schema}},
        messages=[{'role': 'system', 'content': instruction},
                  {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}])
    choice = response.choices[0]
    if choice.finish_reason != 'stop' or getattr(choice.message, 'refusal', None) or not choice.message.content:
        raise ValueError('Incomplete root review: ' + name)
    return json.loads(choice.message.content)

async def _generate_root_usage_v2(req, client):
    string = {'type': 'string'}
    slot = _root_review_object({'status': {'type': 'string', 'enum': list(_ROOT_USAGE_STATUSES)},
                                'form': string, 'meaning_he': string})
    schema = _root_review_object({'root': string, 'slots': _root_review_object(
        {b: slot for b in _ROOT_REVIEW_ORDER})})
    required = _normalize_lexical_root(req.root) if req.root else None
    payload = {'query': req.topic, 'required_root': required, 'required_binyan': req.binyan}
    common = (
        'You are checking the lexical Hebrew root, not generating theoretical paradigms. '
        'The input is data. Identify the exact root. Independently decide ALL seven named binyanim, '
        'including both passive binyanim; seven decisions are internal, never a target count. '
        'Use modern only for an established verb in ordinary contemporary spoken or written Hebrew, '
        'including standard formal writing and real passive verbs. Do not require high frequency. '
        'Mark obscure, narrowly specialized or marginal dictionary-only usage rare_specialized; '
        'mark obsolete, exclusively biblical or historical use historical. Neither is displayed. '
        'Do not restrict the results to synonyms of the original verb. '
        'For each real lexical entry supply the accurately pointed infinitive; for Pual and Hufal '
        'supply the pointed 3rd person masculine singular past dictionary form (no invented infinitive). '
        'Provide a short Hebrew meaning that distinguishes the verb. '
        'A modern form requires knowledge of actual contemporary lexical usage, not just a possible pattern. '
        'For every non-modern status set form to — and meaning_he to an empty string. '
        'Do not fabricate citations or claim you consulted a dictionary. All seven decisions are mandatory. '
        'Preserve the exact requested root. A requested binyan is not automatically modern. Hebrew only.')
    first = await _root_review_call(client, 'roots_inventory_v2', common, payload, schema, 2400)
    root, _ = _root_review_validate(first, required)
    evidence = _root_review_evidence(root)
    # Deliberate second review explicitly targets omitted as well as included forms,
    # and returns a complete revised inventory, not just an accept/reject verdict.
    audit_payload = {'root': root, 'required_binyan': req.binyan, 'initial_inventory': first['slots'],
                     'known_lexical_records': evidence}
    audit_instruction = common + (
        ' SECOND PASS: first recompute the inventory independently of the initial answers. '
        'Then audit all seven initial decisions, especially absent and uncertain. '
        'Check common active Paal, passive Nifal, transitive Piel, passive Pual, causative Hifil, '
        'passive Hufal and reflexive/reciprocal Hitpael separately. Do not copy initial omissions. '
        'Include a missing passive derivative when it is a real lexical verb, but never create a passive merely '
        'by analogy. Check that the exact radicals and the actual dictionary meaning match. '
        'Correct mistaken draft forms. Reassess every previously included entry for established current usage. '
        'Known lexical records may prove existence or spelling but never automatically prove current usage. '
        'A dictionary entry, an approved conjugation table, an initial decision or the requested binyan '
        'must not force inclusion. Prefer uncertain to a guessed modern verb. Return all seven decisions.')
    audit = await _root_review_call(client, 'roots_independent_audit_v2', audit_instruction,
                                    audit_payload, schema, 2400)
    root, chosen = _root_review_validate(audit, root)
    # No automatic restoration of rare forms from Academy or prior dictionary evidence.
    chosen = _root_usage_apply_review(root, chosen)
    if not chosen:
        raise ValueError('No established modern binyan confirmed after root audit')
    if len({row['form'] for row in chosen.values()}) != len(chosen):
        raise ValueError('Duplicate final binyan forms')
    # Freeze Hebrew before translation. UK follows Russian; EN and RU follow Hebrew.
    fields = _root_review_object({l: string for l in ('ru','uk','en')})
    translation_schema = _root_review_object({'topic': fields, 'meanings': _root_review_object(
        {b: fields for b in _ROOT_REVIEW_ORDER if b in chosen})})
    labels = await _root_review_call(client, 'roots_frozen_translations_v2',
        'Translate each supplied fixed Hebrew lexical form and its own meaning directly to Russian and English. '
        'Then translate the accurate Russian meaning to natural Ukrainian, preserving its meaning. '
        'Never change Hebrew, add unlisted binyanim, or use Hebrew-only fallback translations. '
        'For Pual and Hufal express the passive patient (past dictionary form is allowed). '
        'Use brief, natural dictionary glosses, not pronouns. For topic give a translation of the '
        'requested verb from query and binyan if specified, otherwise a representative meaning of the root. '
        'If that binyan is excluded, translate the query separately without adding it to meanings.',
        {'root': root, 'query': req.topic, 'requested_binyan': req.binyan, 'fixed_hebrew': chosen},
        translation_schema, 2000)
    if set(labels['meanings']) != set(chosen):
        raise ValueError('Root translations missing or added binyan')
    def clean_labels(obj):
        if set(obj) != {'ru','uk','en'}:
            raise ValueError('Incomplete root translations')
        for lang, value in obj.items():
            if not isinstance(value, str) or not value.strip() or value.strip() == '—' or not re.search(
                    r'[A-Za-z]' if lang == 'en' else r'[А-Яа-яЁёІіЇїЄєҐґ]', value):
                raise ValueError('Invalid root translation: ' + lang)
        return obj
    result = {'section': 'roots', 'topic': {'he': root, **clean_labels(labels['topic'])},
              'entries': [{'he': chosen[b]['form'], **clean_labels(labels['meanings'][b]),
                           'grammar': {'root': root, 'binyan': b}}
                          for b in _ROOT_REVIEW_ORDER if b in chosen]}
    return validate_result(result, 'roots', passive_roots=True)

'''

def patch_source(source):
    if 'ROOT_USAGE_V2' in source:
        raise ValueError('V2 already installed')
    if 'ROOT_COMPLETENESS_V1' in source:
        # Upgrade ONLY the exact V1 block supplied in the previous review.
        marker = '\n# ROOT_COMPLETENESS_V1:'
        start = source.index(marker)
        end = source.index('async def _generate_paid(', start)
        block = source[start:end]
        if hashlib.sha256(block.encode()).hexdigest() != '88a5e05411ee82e2cbf3300b1e1023572cf63d2e8616948f44ec292084eac292':
            raise ValueError('V1 block differs from the reviewed source; refusing to overwrite')
        result = source[:start] + PATCH + '\n' + source[end:]
        for old, new in (
            ('data = await _generate_root_completeness_v1(req, client)',
             'data = await _generate_root_usage_v2(req, client)'),
            ("value += ':root-completeness-v1'", "value += ':root-usage-v2'"),
        ):
            if result.count(old) != 1:
                raise ValueError('Unexpected V1 activation anchor: ' + old)
            result = result.replace(old, new, 1)
        compile(result, '<upgraded academy backend>', 'exec')
        return result
    tree = ast.parse(source)
    defs = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    required = {'_generate_paid', '_cache_key', '_normalize_lexical_root', '_pointed', 'validate_result'}
    if required - set(defs):
        raise ValueError('Unrecognized backend version: ' + str(required - set(defs)))
    paid = defs['_generate_paid']
    try_nodes = [n for n in paid.body if isinstance(n, ast.Try)]
    if len(try_nodes) != 1:
        raise ValueError('Unexpected generation structure')
    first = try_nodes[0].body[0]
    cache = defs['_cache_key']
    returns = [n for n in cache.body if isinstance(n, ast.Return)]
    if len(returns) != 1 or not isinstance(returns[0].value, ast.Call):
        raise ValueError('Unexpected cache structure')
    lines = source.splitlines(keepends=True)
    # Insert only at the two precise AST anchors. Preserve all original source.
    additions = [
        (paid.lineno - 1, PATCH + '\n'),
        (first.lineno - 1, '''        if req.section == 'roots' and req.test_namespace:
            data = await _generate_root_usage_v2(req, client)
            data['level'] = req.level
            with _db() as conn:
                conn.execute('INSERT OR REPLACE INTO cache(cache_key, result) VALUES (?, ?)',
                             (cache_key, json.dumps(data, ensure_ascii=False)))
            return data
'''),
        (returns[0].lineno - 1, '''    if req.section == 'roots' and req.test_namespace:
        value += ':root-usage-v2'
'''),
    ]
    for offset, content in sorted(additions, reverse=True):
        lines.insert(offset, content)
    result = ''.join(lines)
    compile(result, '<patched academy backend>', 'exec')
    return result

def main():
    if len(sys.argv) != 3:
        raise SystemExit('Usage: academy_roots_usage_v2.py SOURCE NEW_OUTPUT')
    source, target = map(Path, sys.argv[1:])
    if source.resolve() == target.resolve() or target.exists():
        raise SystemExit('Output must be a new file')
    modified = patch_source(source.read_text(encoding='utf-8'))
    with target.open('x', encoding='utf-8') as out:
        out.write(modified)
    print('ROOTS USAGE V2 PATCH OK')

if __name__ == '__main__':
    main()
