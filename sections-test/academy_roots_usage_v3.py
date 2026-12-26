"""Roots-only V3 upgrade. Requires the exact V2 block; creates a new output file."""
import ast
import hashlib
import sys
from pathlib import Path

PATCH = r'''
# ROOT_USAGE_V3: audit all patterns internally; expose established contemporary usage only.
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

def _root_review_decisions(draft, required_root=None, expected=None):
    """Reject wrong ROOT globally, but isolate malformed decisions to individual slots."""
    if not isinstance(draft, dict) or not isinstance(draft.get('root'), str):
        raise ValueError('Invalid root audit')
    root = _normalize_lexical_root(draft['root'])
    if required_root:
        if _root_review_key(root) != _root_review_key(required_root):
            raise ValueError('Unexpected lexical root')
        root = required_root
    expected = tuple(expected or _ROOT_REVIEW_ORDER)
    slots = draft.get('slots')
    if not isinstance(slots, dict):
        slots = {}
    decisions, issues = {}, {}
    for b in expected:
        try:
            slot = slots.get(b)
            if not isinstance(slot, dict) or set(slot) != {'status', 'form', 'meaning_he'}:
                raise ValueError('Malformed or missing decision')
            status = slot['status']
            if status not in _ROOT_USAGE_STATUSES:
                raise ValueError('Invalid status')
            if status == 'modern':
                he = _root_review_form(slot['form'], b)
                meaning = slot['meaning_he']
                if not isinstance(meaning, str) or not re.search(r'[א-ת]', meaning):
                    raise ValueError('Missing Hebrew meaning')
                decisions[b] = {'status':status,'form':he,'meaning_he':meaning.strip()}
            else:
                if slot['form'] != '—' or slot['meaning_he'] != '':
                    raise ValueError('Excluded binyan must have an empty form and meaning')
                decisions[b] = {'status':status,'form':'—','meaning_he':''}
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            issues[b] = str(exc)[:160]
    # A form cannot belong to two binyanim. Neither ambiguous slot is trusted.
    seen = {}
    for b, row in decisions.items():
        if row['status'] == 'modern':
            seen.setdefault(row['form'], []).append(b)
    for bins in seen.values():
        if len(bins)>1:
            for b in bins:
                decisions.pop(b,None)
                issues[b]='Duplicate Hebrew form across binyanim'
    return root, decisions, issues

def _root_review_parse_or_unresolved(draft, root, expected=None):
    expected = tuple(expected or _ROOT_REVIEW_ORDER)
    try:
        return _root_review_decisions(draft, root, expected)
    except (ValueError, TypeError, KeyError, AttributeError):
        if root is None:
            raise
        return root, {}, {b:'Wrong or invalid root; re-evaluate' for b in expected}

def _root_review_is_modern(row):
    return bool(row and row.get('status') == 'modern')

def _root_review_equivalent(a,b):
    if not a or not b:
        return False
    if _root_review_is_modern(a) != _root_review_is_modern(b):
        return False
    if _root_review_is_modern(a):
        return a['form']==b['form']
    return a['status']!='uncertain' and b['status']!='uncertain'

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

async def _generate_root_usage_v3(req, client):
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
    common += (
        ' An adjective or passive participle alone is not a new verb. In particular, do not '
        'report a Paal adjective as an infinitive. If no genuine verbal infinitive exists, mark '
        'the active binyan absent or uncertain. Test the exact root, not a similar spelling. '
        'Look for common causative, passive and reflexive counterparts, not just synonyms.')
    first = None
    try:
        first = await _root_review_call(client, 'roots_inventory_v3', common, payload, schema, 2400)
        root, first_rows, first_issues = _root_review_parse_or_unresolved(first, required)
    except (ValueError, TypeError, KeyError, AttributeError):
        # If known, use the required root and audit independently; never accept a different root.
        if required is not None:
            root, first_rows, first_issues = required, {}, {b:'Initial response invalid' for b in _ROOT_REVIEW_ORDER}
        else:
            first = await _root_review_call(client, 'roots_inventory_retry_v3', common, payload, schema, 2400)
            root, first_rows, first_issues = _root_review_decisions(first)
    evidence = _root_review_evidence(root)
    audit_payload = {'root':root,'required_binyan':req.binyan,
                     'initial_inventory':first_rows,'invalid_initial_slots':first_issues,
                     'known_lexical_records':evidence}
    audit_instruction = common + (
        ' SECOND PASS: reconstruct all seven decisions independently. Pay special attention to '
        'omitted common Hifil causatives, real Nifal/Pual/Hufal verbs and invalid initial slots. '
        'Explain each modern lexical sense in Hebrew, not just its morphological possibility. '
        'Academy records may support spelling or existence, never force inclusion. '
        'Do not include adjective-only, historical, rare specialized or invented derivatives.')
    try:
        audit = await _root_review_call(client, 'roots_independent_audit_v3', audit_instruction,
                                       audit_payload, schema, 2400)
        root, second_rows, second_issues = _root_review_parse_or_unresolved(audit, root)
    except (ValueError, TypeError, KeyError, AttributeError):
        second_rows, second_issues = {}, {b:'Audit response invalid' for b in _ROOT_REVIEW_ORDER}

    # Independent decisions are combined only after validation. Recheck all disagreements,
    # invalid/missing second-pass slots, uncertain judgments, and contradicted lexical evidence.
    # If a bad initial slot was repaired by the second pass, it does not poison the whole root.
    disputed = []
    for b in _ROOT_REVIEW_ORDER:
        one,two=first_rows.get(b),second_rows.get(b)
        if (b in second_issues or not two or two['status']=='uncertain'
                or (one and not _root_review_equivalent(one,two))
                or (b in first_issues and not _root_review_is_modern(two))
                or (b in evidence and not _root_review_is_modern(two) and not
                    (one and one['status']==two.get('status') and two.get('status') in ('historical','rare_specialized')))
                or (req.binyan==b and not _root_review_is_modern(two))):
            disputed.append(b)

    repaired, repair_issues = {}, {}
    if disputed:
        repair_schema=_root_review_object({'root':string, 'slots':_root_review_object({b:slot for b in disputed})})
        review_payload={'root':root, 'required_binyan':req.binyan,
                        'slots_to_recheck':disputed,
                        'first_decisions':first_rows,'second_decisions':second_rows,
                        'first_errors':first_issues,'second_errors':second_issues,
                        'known_lexical_records':evidence}
        try:
            repair=await _root_review_call(client,'roots_targeted_repair_v3', common + (
                ' FINAL TARGETED REVIEW: return only slots_to_recheck. Decide each separately. '
                'Review the exact lexical root and correct any failed form; not all slots must exist. '
                'For a common active causative independently recall its actual infinitive and meaning. '
                'If both reviews disagree, prefer a demonstrably established modern sense, otherwise uncertain. '
                'Do not approve a form merely because Academy lists it. Never manufacture a verb.'),
                review_payload,repair_schema,2400)
            _,repaired,repair_issues=_root_review_parse_or_unresolved(repair,root,disputed)
        except (ValueError, TypeError, KeyError, AttributeError):
            repair_issues={b:'Targeted review invalid' for b in disputed}

    chosen,unresolved={},set()
    for b in _ROOT_REVIEW_ORDER:
        if b in disputed:
            row=repaired.get(b)
            if not row or row['status']=='uncertain':
                # Keep an independently valid preceding pair if they agree on the same real form;
                # otherwise omit this unresolved slot, not its valid neighbors.
                one,two=first_rows.get(b),second_rows.get(b)
                if _root_review_is_modern(one) and _root_review_is_modern(two) and _root_review_equivalent(one,two):
                    row=two
                else:
                    row=None
                unresolved.add(b)
        else:
            row=second_rows.get(b)
        if _root_review_is_modern(row):
            chosen[b]={'form':row['form'],'meaning_he':row['meaning_he']}

    # Preserve the previously user-approved, reviewed educational inventory for קשר only.
    # No new root-specific exceptions are introduced. General roots use the above algorithm.
    reviewed=_root_usage_apply_review(root,chosen)
    if reviewed is not chosen:
        chosen=reviewed
        unresolved.clear()
    # Resolve cross-pass duplicates too: omit ambiguous forms rather than losing all other entries.
    groups={}
    for b,row in chosen.items():
        groups.setdefault(row['form'],[]).append(b)
    for bins in groups.values():
        if len(bins)>1:
            for b in bins:
                chosen.pop(b)
                unresolved.add(b)
    if not chosen:
        raise ValueError('No established modern binyan confirmed after all reviews')
    if unresolved:
        logger.warning('Root audit incomplete root=%s slots=%s; not caching',root,','.join(sorted(unresolved)))
    # Freeze Hebrew before translation. UK follows Russian; EN and RU follow Hebrew.
    fields = _root_review_object({l: string for l in ('ru','uk','en')})
    translation_schema = _root_review_object({'topic': fields, 'meanings': _root_review_object(
        {b: fields for b in _ROOT_REVIEW_ORDER if b in chosen})})
    labels = await _root_review_call(client, 'roots_frozen_translations_v3',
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
    result = validate_result(result, 'roots', passive_roots=True)
    result['root_review_version'] = 3
    if unresolved:
        result['root_review_unresolved'] = [b for b in _ROOT_REVIEW_ORDER if b in unresolved]
    return result

'''


def patch_source(source):
    if 'ROOT_USAGE_V3' in source:
        raise ValueError('V3 already installed')
    start=source.index('\n# ROOT_USAGE_V2:')
    end=source.index('async def _generate_paid(',start)
    if hashlib.sha256(source[start:end].encode()).hexdigest() != 'f3149ad5082b9fb0b225abcb46348d027cf6c283cde8b49c91c98e15f732cfab':
        raise ValueError('V2 block differs from reviewed source; refusing upgrade')
    result=source[:start]+PATCH+'\n'+source[end:]
    replacements=[
        ("value += ':root-usage-v2'", "value += ':root-usage-v3'"),
        ("""            data = await _generate_root_usage_v2(req, client)
            data['level'] = req.level
            with _db() as conn:
                conn.execute('INSERT OR REPLACE INTO cache(cache_key, result) VALUES (?, ?)',
                             (cache_key, json.dumps(data, ensure_ascii=False)))
            return data
""", """            data = await _generate_root_usage_v3(req, client)
            data['level'] = req.level
            if not data.get('root_review_unresolved'):
                with _db() as conn:
                    conn.execute('INSERT OR REPLACE INTO cache(cache_key, result) VALUES (?, ?)',
                                 (cache_key, json.dumps(data, ensure_ascii=False)))
            return data
"""),
        # Do not publish an incomplete automatic bundle or overwrite a previously saved list.
        ("            value = _bundle_binyanim(await _bundle_generate(req, request), root, data)\n",
         """            reviewed_roots = await _bundle_generate(req, request)
            if reviewed_roots.get('root_review_unresolved'):
                logger.warning('Incomplete root bundle root=%s; not storing', root)
                return
            value = _bundle_binyanim(reviewed_roots, root, data)
"""),
    ]
    for before,after in replacements:
        if result.count(before)!=1:
            raise ValueError('Unexpected V2 activation/bundle anchor: '+before.splitlines()[0])
        result=result.replace(before,after,1)
    # For audited V3 results, use only audited entries, without legacy root/selected-binyan injection.
    parsed=ast.parse(result)
    bundle=next((n for n in parsed.body if isinstance(n,ast.FunctionDef) and n.name=='_bundle_binyanim'),None)
    if bundle is None:
        raise ValueError('Missing bundle function')
    snippet=ast.get_source_segment(result,bundle)
    anchor="    if root == 'תפר':\n"
    if snippet.count(anchor)!=1:
        raise ValueError('Unexpected legacy binyan bundle structure')
    updated=snippet.replace(anchor, """    if result.get('root_review_version') == 3:
        if result.get('root_review_unresolved'):
            raise ValueError('Incomplete audited binyan bundle')
        order=('paal','nifal','piel','pual','hifil','hufal','hitpael')
        return personal_storage.BinyanList(
            root=root,bins=[bins[b] for b in order if b in bins]
        ).model_dump(exclude_defaults=True)
"""+anchor,1)
    if result.count(snippet)!=1:
        raise ValueError('Bundle source ambiguity')
    result=result.replace(snippet,updated,1)
    compile(result,'<roots V3 upgrade>','exec')
    return result

def main():
    if len(sys.argv)!=3:
        raise SystemExit('Usage: academy_roots_usage_v3.py V2_SOURCE NEW_OUTPUT')
    source,target=map(Path,sys.argv[1:])
    if target.exists() or source.resolve()==target.resolve():
        raise SystemExit('Output must be a new file')
    updated=patch_source(source.read_text(encoding='utf-8'))
    with target.open('x',encoding='utf-8') as out:
        out.write(updated)
    print('ROOTS USAGE V3 PATCH OK')

if __name__=='__main__':
    main()
