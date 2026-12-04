"""Prepare test-only update; never restart services or change production."""
import ast, hashlib, json, pathlib, re, shutil, sys
EXPECTED='a7085056c309b1a9578cf30564ffea04d104b774f6e5a62f8cb2bceb5755dbdb'
def transform(s):
    tree=ast.parse(s)
    fn=next(n for n in tree.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='_generate_test_verbs')
    lines=s.splitlines(keepends=True)
    a=next(n for n in fn.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='academy' for t in n.targets))
    lines[a.lineno-1:a.end_lineno]=['    with open(os.path.join(os.path.dirname(__file__), "academy_master.json"), encoding="utf-8") as f:\n        academy = json.load(f)\n    for r in academy:\n        r["infinitive"] = r.get("infinitive") or "—"\n        r["infinitives"] = r.get("infinitives") or []\n        if not r["forms"].get("imperative") and r["binyan_api"] in ("pual", "hufal"):\n            r["forms"]["imperative"] = [["—"] for _ in range(4)]\n']
    s=''.join(lines)
    def sub(old,new):
        nonlocal s
        if s.count(old)!=1: raise ValueError('Unexpected source: '+old[:90])
        s=s.replace(old,new,1)
    start=s.index('    def keys(r):',s.index('async def _generate_test_verbs'))
    end=s.index('    exact_input =',start)
    s=s[:start]+'''    def keys(r):
        return {_bare_he(x).casefold() for x in r['infinitives'] + r['aliases'] + [x for t in ('past','present','future','imperative') for slot in r['forms'].get(t,[]) for x in slot] if x and x != '—'}
    q = _bare_he(req.topic.strip()).casefold()
    matches = [r for r in academy if q in keys(r) and (not req.binyan or req.binyan == r['binyan_api']) and (not req.root or _normalize_lexical_root(req.root) == r['root'])]
'''+s[end:]
    sub("'binyan':'paal', 'infinitive':dict(zip", "'binyan':r['binyan_api'], 'infinitive':dict(zip")
    start=s.index("    if binyan == 'paal':",s.index('async def _generate_test_verbs'))
    end=s.index('    order =',start)
    s=s[:start]+'''    if inf['he'] != '—' and (not inf['he'].startswith('ל') or _bare_he(inf['he']) == inf['he']):
        raise ValueError('Expected pointed infinitive')
    paradigm = None
'''+s[end:]
    start=s.index('    if req.test_namespace',s.index('    identity =',s.index('async def _generate_test_verbs')))
    end=s.index('    elif paradigm:',start)
    s=s[:start]+'''    candidates = [r for r in academy if r['binyan_api'] == binyan]
    exact = exact_input[0] if exact_input else None
    if not exact and inf['he'] != '—':
        found = [r for r in candidates if r['root'] == root and _pointed(inf['he']) in {_pointed(x) for x in r['infinitives']}]
        exact = found[0] if len(found)==1 else None
    if exact:
        identity['academy_reference'] = exact
    else:
        def signature(r):
            return tuple(c if c in 'אהחעויונ' else 'C' for c in r)
        identity['academy_references'] = sorted((r for r in candidates if r['status']=='APPROVED'), key=lambda r: (len(r['root']) != len(root), signature(r['root']) != signature(root), -sum(a==b for a,b in zip(r['root'],root))))[:8]
    if exact:
        inf['he'] = exact['infinitive']
        hebrew = {t:[variants[0] for variants in exact['forms'][t]] for t in order}
'''+s[end:]
    sub("not (tense=='imperative' and word=='—')", "word!='—'")
    sub("if not mp.endswith('ים') or not fp.endswith('ות') or len({w.startswith('מ') for w in (ms,fs,mp,fp)})!=1:","if '—' not in (ms,fs,mp,fp) and (not mp.endswith('ים') or not fp.endswith('ות') or len({w.startswith('מ') for w in (ms,fs,mp,fp)})!=1):")
    sub("            _text_fields(row,tense)\n", "            if row['he']=='—':\n                row={k:'—' for k in TRANSLATIONS}\n            _text_fields(row,tense)\n")
    sub("value += ':academy-eleven-v1'", "value += ':academy-master-v1'")
    s=s.replace('then fully pointed infinitive.', 'then fully pointed infinitive, or — if no infinitive exists.')
    s=s.replace('Use — for genuinely inapplicable imperative slots.', 'Use — for any genuinely nonexistent grammatical form.')
    compile(s,'academy_minimal.py','exec')
    return s

def main():
    p=pathlib.Path('/opt/hebrewverbs-ai/academy_minimal.py')
    raw=p.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=EXPECTED: sys.exit('STOP: unexpected source checksum; no changes')
    data=json.loads(p.with_name('academy_master.json').read_text())
    if len(data)!=108: sys.exit('STOP: unexpected library size')
    new=transform(raw.decode())
    out=p.with_name('academy_minimal_candidate.py')
    out.write_text(new,encoding='utf-8')
    print('Candidate created:',out,'; active file unchanged')
if __name__=='__main__': main()
