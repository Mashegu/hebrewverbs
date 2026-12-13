"""Reviewed conjugations for the two meanings of print and passive upgrade."""
import json
import re
import unicodedata
from pathlib import Path


def _search_key(text):
    key = ' '.join(unicodedata.normalize('NFC', text).casefold().split())
    key = key.strip(' «»"“”.,!?…').replace('ё', 'е')
    return re.sub(r'^(?:я|ты|ти|он|она|оно|він|вона|воно|мы|ми|вы|ви|они|вони|i|you|he|she|it|we|they)\s+', '', key)


def _keys(text):
    key = _search_key(text)
    if not key or key == '—':
        return set()
    if re.search(r'[\u05d0-\u05ea]', key):
        bare = ''.join(char for char in unicodedata.normalize('NFD', key)
                       if not unicodedata.combining(char))
        return {key, bare}
    return {key}


def _pual_plene(table):
    words = set()
    for row in (table['topic'], *table['forms']):
        pointed = unicodedata.normalize('NFD', row['he'])
        if '\u05bb' in pointed:
            words.add(''.join(char for char in pointed.replace('\u05bb', 'ו')
                              if not unicodedata.combining(char)))
    return words


def _aliases(table):
    keys = set()
    for row in (table['topic'], table['infinitive'], *table['forms']):
        for lang in ('he', 'ru', 'uk', 'en'):
            for word in re.split(r'[,;/]', row[lang]):
                keys.update(_keys(word))
    if table['binyan'] == 'hufal':
        keys.add('הודפס')
    if table['binyan'] == 'pual':
        keys.update(_pual_plene(table))
        keys.update({'am upgraded', 'is upgraded', 'are upgraded', 'be upgraded',
                     'has been upgraded', 'have been upgraded', 'had been upgraded'})
    return keys


_TABLES = json.loads(Path(__file__).with_suffix('.json').read_text(encoding='utf-8'))
_INDEX = [(table, _aliases(table), _pual_plene(table) if table['binyan']=='pual' else set())
          for table in _TABLES]


def find_printing_conjugation(req):
    if req.section != 'verbs' or not req.test_namespace:
        return None
    query = _search_key(req.topic)
    if req.binyan is None and query in {'upgraded', 'שדרג'}:
        return None
    matches = [table for table, keys, plene in _INDEX if query in keys
               and req.root in (None, table['root'])
               and req.binyan in (None, table['binyan'])
               and (table['binyan'] != 'pual' or req.binyan is not None
                    or not re.fullmatch(r'[א-ת]+', query) or query in plene)]
    if len(matches) == 1:
        return {**matches[0], 'level': req.level}
    return None
