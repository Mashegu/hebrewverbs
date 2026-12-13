"""Reviewed Modern Hebrew conjugations for the two meanings of 'print'."""
import json
import re
import unicodedata
from pathlib import Path


def _search_key(text):
    key = ' '.join(unicodedata.normalize('NFC', text).casefold().split())
    key = key.strip(' «»"“”.,!?…').replace('ё', 'е')
    return re.sub(r'^(?:я|ты|ти|он|она|він|вона|мы|ми|вы|ви|они|вони|i|you|he|she|we|they)\s+', '', key)


def _keys(text):
    key = _search_key(text)
    if not key or key == '—':
        return set()
    if re.search(r'[\u05d0-\u05ea]', key):
        bare = ''.join(char for char in unicodedata.normalize('NFD', key)
                       if not unicodedata.combining(char))
        return {key, bare}
    return {key}


def _aliases(table):
    keys = set()
    for row in (table['topic'], table['infinitive'], *table['forms']):
        for lang in ('he', 'ru', 'uk', 'en'):
            for word in re.split(r'[,;/]', row[lang]):
                keys.update(_keys(word))
    if table['binyan'] == 'hufal':
        keys.add('הודפס')
    return keys


_TABLES = json.loads(Path(__file__).with_suffix('.json').read_text(encoding='utf-8'))
_INDEX = [(table, _aliases(table)) for table in _TABLES]


def find_printing_conjugation(req):
    if req.section != 'verbs' or not req.test_namespace:
        return None
    query = _search_key(req.topic)
    matches = [table for table, keys in _INDEX if query in keys
               and req.root in (None, table['root'])
               and req.binyan in (None, table['binyan'])]
    if len(matches) == 1:
        return {**matches[0], 'level': req.level}
    return None
