import sys, pathlib, hashlib
source=pathlib.Path(sys.argv[1]); target=pathlib.Path(sys.argv[2])
s=source.read_text(encoding="utf-8")
assert hashlib.sha256(s.encode()).hexdigest()=='412ec20ed8a324b1e26e7d75544e5ea673e6390dcfe1f62db17568421de98e1e', "Unexpected V5.2 source"
changes=[("if passive and (form.startswith('ל') or form == _bare_he(form)", "if passive and ((form.startswith('ל') and not _root_passive_lamed(form, grammar['binyan'])) or form == _bare_he(form)"), ('def _root_review_form(form, binyan):', "def _root_passive_lamed(form, binyan):\n    # Pual of a lamed-initial root can begin with lamed + qubuts/shuruq.\n    return binyan == 'pual' and bool(re.match(r'^ל(?:\\u05bb|ו\\u05bc)', unicodedata.normalize('NFD', form)))\n\ndef _root_review_form(form, binyan):"), ("and form.startswith('לְ'))", "and form.startswith('ל') and not _root_passive_lamed(form, binyan))"), ('(5, 5.1, 5.2)', '(5, 5.1, 5.2, 5.3)')]
for a,b in changes:
    assert s.count(a)==1, a
    s=s.replace(a,b)
s=s.replace('root-usage-v5.2','root-usage-v5.3').replace('Root V5.2','Root V5.3').replace('ROOT_USAGE_V52','ROOT_USAGE_V53').replace('_v52','_v53').replace("result['root_review_version'] = 5.2","result['root_review_version'] = 5.3")
compile(s,str(target),'exec')
target.write_text(s,encoding='utf-8')
print('ROOTS USAGE V5.3 PATCH OK')
