"""Correct strong-root comparisons without altering stored Hebrew spellings."""
import argparse
import ast
import unicodedata
from pathlib import Path

OLD = """    # Weak/guttural and repeated radicals require lexical review, not literal matching.
    if len(root) != 3 or any(c in 'אהחערוינ' for c in root) or len(set(root)) != 3:
        return
    finals = str.maketrans('ךםןףץ', 'כמנפצ')
    for tense, words in hebrew.items():
"""
NEW = """    # Weak/guttural and repeated radicals require lexical review, not literal matching.
    # Compare root and conjugated form using the same medial-letter alphabet.
    finals = str.maketrans('ךםןףץ', 'כמנפצ')
    root = root.translate(finals)
    if len(root) != 3 or any(c in 'אהחערוינ' for c in root) or len(set(root)) != 3:
        return
    for tense, words in hebrew.items():
"""

def extracted(source):
    tree = ast.parse(source)
    nodes = [n for n in tree.body if getattr(n, 'name', None) in ('_bare_he', '_validate_strong_root_forms')]
    if len(nodes) != 2:
        raise ValueError('Expected exactly two validator helpers')
    ns = {'unicodedata': unicodedata}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), '<validator>', 'exec'), ns)
    return ns['_validate_strong_root_forms']

def test(source):
    check = extracted(source)
    for root, variants in [
        ('קפץ', ['קוֹפֵץ', 'קוֹפֶצֶת', 'קוֹפְצִים', 'קוֹפְצוֹת', 'קָפַצְתִּי']),
        ('קפצ', ['קוֹפֵץ', 'קוֹפְצִים']),
        ('שפך', ['שׁוֹפֵךְ', 'שׁוֹפְכִים']),
        ('סתם', ['סוֹתֵם', 'סוֹתְמִים']),
        ('שטף', ['שׁוֹטֵף', 'שׁוֹטְפִים']),
        ('טמן', ['טוֹמֵן', 'טוֹמְנִים']),
        ('סגר', ['סוֹגֵר', 'סוֹגְרִים']),
    ]:
        check(root, {'forms': variants})
    for root in ('קפץ', 'שפך', 'סתם', 'שטף', 'פקד'):
        try:
            check(root, {'present': ['כּוֹתֵב']})
        except ValueError:
            continue
        raise AssertionError('Incorrect root accepted: ' + root)
    print('FINAL LETTERS REGRESSION OK')

def patch(source):
    if source.count(OLD) != 1:
        raise ValueError('Expected one exact source anchor; nothing changed')
    result = source.replace(OLD, NEW, 1)
    compile(result, '<patched backend>', 'exec')
    test(result)
    return result

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = patch(args.source.read_bytes().decode('utf-8'))
    with args.output.open('xb') as f:
        f.write(result.encode('utf-8'))
    print('FINAL LETTERS V1 PATCH OK')
