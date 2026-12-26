"""Offline regression tests. No live API, DB or server changes."""
import asyncio
import re
import tempfile
from types import SimpleNamespace
from pathlib import Path
from academy_roots_usage_v2 import PATCH, patch_source
from unittest import TestCase, main

BASE = """def _normalize_lexical_root(root):
    return root
def _pointed(form):
    return form
def validate_result(data, section, passive_roots=False):
    return data
def _cache_key(req):
    value = 'original'
    return str(value)
async def _generate_paid(req, client):
    try:
        return 'original'
    except Exception:
        raise
"""

class RootsUsageTest(TestCase):
    def namespace(self):
        ns = dict(re=re, _normalize_lexical_root=lambda x: x,
                  _pointed=lambda x: x, validate_result=lambda data, *a, **kw: data)
        exec(PATCH, ns)
        return ns

    def test_clean_install_and_scope(self):
        mod = patch_source(BASE)
        ns = {}
        exec(mod, ns)
        for section, test, expected in [('roots',True,'original:root-usage-v2'),
                                         ('roots',False,'original'),
                                         ('verbs',True,'original'),('examples',True,'original')]:
            req = SimpleNamespace(section=section,test_namespace=test)
            self.assertEqual(ns['_cache_key'](req),expected)
            if section != 'roots' or not test:
                self.assertEqual(asyncio.run(ns['_generate_paid'](req,None)),'original')
        with self.assertRaisesRegex(ValueError, 'already installed'):
            patch_source(mod)

    def test_filter_only_modern(self):
        ns=self.namespace()
        order=ns['_ROOT_REVIEW_ORDER']
        slots={b:dict(status='absent',form='—',meaning_he='') for b in order}
        slots['paal']=dict(status='modern',form='לִכְתּוֹב',meaning_he='לכתוב')
        slots['hufal']=dict(status='modern',form='הֻכְתַּב',meaning_he='נאמר לכותב')
        slots['piel']=dict(status='historical',form='—',meaning_he='')
        slots['nifal']=dict(status='rare_specialized',form='—',meaning_he='')
        slots['pual']=dict(status='uncertain',form='—',meaning_he='')
        root,chosen=ns['_root_review_validate'](dict(root='כתב',slots=slots))
        self.assertEqual(set(chosen),{'paal','hufal'})
        self.assertEqual(ns['_root_usage_apply_review'](root,chosen),chosen)
        slots['nifal']['form']='לְהִכָּתֵב'
        with self.assertRaises(ValueError):
            ns['_root_review_validate'](dict(root=root,slots=slots))

    def generate(self, root, slots, evidence, requested=None):
        ns=self.namespace()
        ns['_root_review_evidence']=lambda root:evidence
        async def call(client,name,instruction,payload,schema,tokens):
            if name.startswith('roots_frozen_translations'):
                row=dict(ru='значение',uk='значення',en='meaning')
                return dict(topic=row,meanings={b:row for b in payload['fixed_hebrew']})
            return dict(root=root,slots=slots)
        ns['_root_review_call']=call
        req=SimpleNamespace(root=root,topic=root,binyan=requested)
        return asyncio.run(ns['_generate_root_usage_v2'](req,None))

    def test_kesher_regression(self):
        ns=self.namespace()
        slots={b:dict(status='absent',form='—',meaning_he='') for b in ns['_ROOT_REVIEW_ORDER']}
        # Simulate the original false positive and an omitted real passive.
        slots['hifil']=dict(status='modern',form='לְהַקְשִׁיר',meaning_he='לחבר')
        slots['hufal']=dict(status='modern',form='הֻקְשַׁר',meaning_he='חובר')
        evidence={'hifil':{'form':'לְהַקְשִׁיר','meaning_he':'לחבר'}}
        res=self.generate('קשר',slots,evidence,requested='hifil')
        self.assertEqual([e['grammar']['binyan'] for e in res['entries']],
                         ['paal','nifal','piel','pual','hitpael'])
        self.assertEqual(res['entries'][3]['he'],'קֻשַּׁר')

    def test_no_old_record_restoration(self):
        ns=self.namespace()
        slots={b:dict(status='absent',form='—',meaning_he='') for b in ns['_ROOT_REVIEW_ORDER']}
        slots['paal']=dict(status='modern',form='לִכְתּוֹב',meaning_he='לכתוב')
        slots['hufal']=dict(status='modern',form='הֻכְתַּב',meaning_he='נאמר לכותב')
        slots['piel']=dict(status='rare_specialized',form='—',meaning_he='')
        evidence={'piel':{'form':'לְכַתֵּב','meaning_he':'לכתב'}}
        res=self.generate('כתב',slots,evidence)
        self.assertEqual([e['grammar']['binyan'] for e in res['entries']],['paal','hufal'])

if __name__=='__main__':
    main(verbosity=2)
