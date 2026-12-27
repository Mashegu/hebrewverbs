"""HebrewVerbs Roots V5.2: guarded upgrade of the V5.1 backend."""
import hashlib
import sys
from pathlib import Path

SOURCE_SHA256 = '3987e5819cd263197f81cae1b055436c6a4831eb8a181600cc1a44aaa1d6aeed'
REPLACEMENTS = [(":root-usage-v5.1'", ":root-usage-v5.2'"), ("if result.get('root_review_version') in (5, 5.1):", "if result.get('root_review_version') in (5, 5.1, 5.2):"), ('# ROOT_USAGE_V51: generate seven hypothetical forms, select lexical usage in context, then translate.', '# ROOT_USAGE_V52: preserve well-formed lexical decisions; context is optional translation support.'), ("            if not isinstance(slot, dict) or set(slot) != {'status', 'form', 'meaning_he', 'usage_example_he'}:\n                raise ValueError('Malformed or missing decision')", "            if not isinstance(slot, dict) or 'status' not in slot:\n                raise ValueError('Malformed or missing decision')"), ("                example = slot['usage_example_he']\n                if not isinstance(example, str) or not example.strip():\n                    raise ValueError('Missing Hebrew usage context')\n                example = _pointed(example)\n                # Require a real sentence-shaped context containing the exact pointed citation form\n                # as a standalone word. This catches malformed output, not lexical attestation.\n                words = re.findall(r'[א-ת][א-ת֑-ׇ]*', example)\n                if len(words) < 3 or he not in words:\n                    raise ValueError('Usage example does not contain the exact pointed verb')", "                # The context is optional support, not a condition for accepting a modern\n                # lexical decision. Reject the context alone when its formatting or form differs.\n                raw_example = slot.get('usage_example_he')\n                example = _pointed(raw_example) if isinstance(raw_example, str) else ''\n                words = re.findall(r'[א-ת][א-ת\\u0591-\\u05bd\\u05bf\\u05c1\\u05c2\\u05c4\\u05c5\\u05c7]*', example)\n                if len(words) < 3 or he not in words:\n                    example = ''\n                    logger.info('Root V5.2 context omitted root=%s binyan=%s; retaining form and meaning',root,b)"), ("                if slot['form'] != '—' or slot['meaning_he'] != '' or slot['usage_example_he'] != '':\n                    raise ValueError('Excluded binyan must have an empty form, meaning and context')\n                decisions[b] = {'status':status,'form':'—','meaning_he':'','usage_example_he':''}", "                # An explicit exclusion remains an exclusion even if the model supplies\n                # placeholder text or a hypothetical form. Do not publish any of that content.\n                decisions[b] = {'status':status,'form':'—','meaning_he':'','usage_example_he':''}"), ('async def _generate_root_usage_v51(req, client):', 'async def _generate_root_usage_v52(req, client):'), ("'roots_identity_v51'", "'roots_identity_v52'"), ("'roots_seven_candidates_v51'", "'roots_seven_candidates_v52'"), ("'roots_select_used_v51'", "'roots_select_used_v52'"), ("'roots_frozen_translations_v51'", "'roots_frozen_translations_v52'"), ("        logger.info('Root V5.1 decision root=%s binyan=%s status=%s form=%s',root,b,\n                    row['status'] if row else 'unresolved',row['form'] if row else '—')", "        logger.info('Root V5.2 decision root=%s binyan=%s status=%s form=%s reason=%s',root,b,\n                    row['status'] if row else 'unresolved',row['form'] if row else '—',\n                    issues.get(b, 'model uncertain' if row and row['status']=='uncertain' else '-'))"), ('Root V5.1 incomplete', 'Root V5.2 incomplete'), ("        'Use the sentence only to disambiguate the lexical meaning of that form; translate the verb, not the entire sentence. '", "        'Use a nonempty sentence only to disambiguate the lexical meaning of that form; translate the verb, not the entire sentence. '\n        'If usage_example_he is empty, rely on the supplied pointed lexical form and its own Hebrew definition. '\n        'An empty example must not suppress a selected modern verb or lead to a missing translation. '"), ("result['root_review_version'] = 5.1\n", "result['root_review_version'] = 5.2\n"), ('await _generate_root_usage_v51(req, client)', 'await _generate_root_usage_v52(req, client)')]

def patch_source(source):
    if hashlib.sha256(source.encode('utf-8')).hexdigest() != SOURCE_SHA256:
        raise ValueError('V5.1 source differs from the verified version; no changes made')
    result = source
    for before, after in REPLACEMENTS:
        if result.count(before) != 1:
            raise ValueError('Unexpected V5.1 anchor: ' + before[:100])
        result = result.replace(before, after, 1)
    compile(result, '<roots V5.2 upgrade>', 'exec')
    return result

def main():
    if len(sys.argv) != 3:
        raise SystemExit('Usage: academy_roots_usage_v52.py V5.1_SOURCE NEW_OUTPUT')
    src, dst = map(Path, sys.argv[1:])
    if dst.exists() or src.resolve() == dst.resolve():
        raise SystemExit('Output must be a new file')
    output = patch_source(src.read_text(encoding='utf-8'))
    with dst.open('x', encoding='utf-8') as f:
        f.write(output)
    print('ROOTS USAGE V5.2 PATCH OK')

if __name__ == '__main__':
    main()
