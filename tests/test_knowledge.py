import hashlib
import json
import re
from pathlib import Path
import tempfile
import unittest
from test_catalog import catalog, rule
import knowledge

class BuiltinKnowledgeTests(unittest.TestCase):
    def test_search_catalog_matches_parser_default(self):
        root=Path(__file__).resolve().parents[1]
        library=json.loads((root/'app/knowledge/xid.json').read_text(encoding='utf-8'))['content']
        self.assertEqual(library['cn']['codes'],catalog.DEFAULT['codes'])
        self.assertEqual(set(library['cn']['codes']),set(library['en']['codes']))
        self.assertEqual(len(library['cn']['codes']),172)
        self.assertNotIn('audit',library)

    def test_bilingual_index_preserves_diagnostic_fields(self):
        root=Path(__file__).resolve().parents[1]
        pack=knowledge.checked((root/'app/knowledge/xid.json').read_bytes(),'xid')
        data=pack['content']
        self.assertEqual(data['cn'],catalog.DEFAULT)
        self.assertEqual(len(set(data['unused'])),63)
        # Secondary action keys can contain translated qualifiers.
        def keys(entry):
            return [re.findall(r'[A-Z][A-Z_]+[0-9]*', a['key']) for a in entry['actions']]

        for code,item in data['cn']['codes'].items():
            other=data['en']['codes'][code]
            self.assertEqual(item['symbol'],other['symbol'])
            self.assertEqual(keys(item),keys(other),code)
            self.assertEqual(bool(item['association154']),bool(other['association154']))
            self.assertTrue(item['title'] and other['title'])
            self.assertEqual(bool(item['description']),bool(other['description']))
        for lang in ('cn','en'):
            bare={code for code,entry in data[lang]['codes'].items()
                  if not entry['actions'] and not entry['description']}
            self.assertEqual(bare,{'162','167','169','171','172'})
        # Only identifiers, status values and bit patterns. Prose and row order can change.
        rows=data['extra']['Xid 144-150 Decode'][1:]
        self.assertEqual(len(rows),95)
        facts=sorted([[row[i] for i in (0,1,2,3,4,6,7)] for row in rows])
        self.assertEqual(hashlib.sha256(json.dumps(facts).encode()).hexdigest(),
                         'd19c5244906327e6c1d9618cb7d598b9be63d9476d72e02a50834abf471675a8')

    def test_reference_packaging_rejects_unmarked_or_imported_content(self):
        from tools.package_knowledge import release_package
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'test.json'
            for kind in knowledge.KINDS:
                original=root/'app/knowledge'/(kind+'.json')
                with self.assertRaises(ValueError):release_package(original,kind)
                pack=dict(schema=1,kind=kind,version='1.0.0',updatedAt='2026-01-01',
                          sources=[dict(title='Test',url='https://docs.nvidia.com/')],
                          license='AGPL-3.0-only',notice='Test fixture')
                if kind=='xid':
                    example=rule()
                    example['file']='XidLens fixture'
                    example['codes']['79'].update(sheet='',row=None)
                    pack['content']=dict(cn=example,en=example,unused=[],
                        extra={name:[['example']] for name in ('Xid 144-150 Decode','Customer User Guide')})
                else:
                    topic=dict(id='test',group='test',title='Test',sub='',scope='',refs=['test'],
                               related=[],next=[],steps=[['Step','Check']])
                    pack['content']=dict(topics=[topic],en=[topic],sources={'test':['Test','https://docs.nvidia.com/']})
                path.write_text(json.dumps(pack),encoding='utf8')
                pack=release_package(path,kind)
                self.assertEqual(pack['license'],'AGPL-3.0-only')
                path.write_text(json.dumps(dict(pack,notice='')),encoding='utf8')
                with self.assertRaises(ValueError):release_package(path,kind)
                if kind=='xid':
                    pack['content']['en']['codes']['79']['row']=2
                    path.write_text(json.dumps(pack),encoding='utf8')
                    with self.assertRaises(ValueError):release_package(path,kind)

    def test_old_builtin_selection_tracks_current_defaults(self):
        with tempfile.TemporaryDirectory() as folder:
            store=catalog.CatalogStore(folder)
            store.apply(rule('Obsolete'),origin='builtin')
            self.assertEqual(catalog.CatalogStore(folder).snapshot()['codes'],catalog.DEFAULT['codes'])

    def test_older_cached_packages_cannot_override_bundled_content(self):
        with tempfile.TemporaryDirectory() as folder:
            original=knowledge.KnowledgeStore(folder)
            for kind,pack in original.data.items():
                old=dict(pack,version='0.9.0')
                for key in ('license','notice'):old.pop(key,None)
                body=json.dumps(old,ensure_ascii=False,sort_keys=True).encode()
                saved=dict(package=old,sha256=hashlib.sha256(body).hexdigest())
                path=original.root/kind/'active.json'
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps(saved),encoding='utf8')
            loaded=knowledge.KnowledgeStore(folder)
            self.assertEqual(loaded.data,original.data)
            self.assertFalse(any(loaded.warning.values()))

    def test_bundled_edition_ignores_newer_cache_without_rewriting_it(self):
        with tempfile.TemporaryDirectory() as folder:
            store=knowledge.KnowledgeStore(folder)
            for kind in knowledge.KINDS:
                store.save(kind,dict(store.data[kind],version='2.0.1'))
            local=knowledge.KnowledgeStore(folder,bundled_only=True)
            for kind,version in [('xid','1.0.0'),('manual','1.2.0')]:
                self.assertEqual(local.data[kind]['version'],version)
                with self.assertRaises(ValueError):local.start(kind,'check')
                self.assertEqual(knowledge.KnowledgeStore(folder).data[kind]['version'],'2.0.1')

    def test_builtin_manual_validates_and_cross_references_xid_catalog(self):
        root=Path(__file__).resolve().parents[1]
        codes=set(json.loads((root/'app/knowledge/xid.json').read_text(encoding='utf-8'))['content']['cn']['codes'])
        manual=knowledge.checked((root/'app/knowledge/manual.json').read_bytes(),'manual')['content']
        ids=[t['id'] for t in manual['topics']]
        self.assertEqual(ids,[t['id'] for t in manual['en']])
        for required in ('overview','start','triage','collect','triage-xid','reset','diag','network','13','health','xid-intro','xid-working','xid-catalog','48','mem-rma'):
            self.assertIn(required,ids)
        for lang_topics in (manual['topics'],manual['en']):
            for topic in lang_topics:
                self.assertTrue(set(topic['related'])<=codes,topic['id'])
                self.assertTrue(set(topic.get('extracts',[]))<=codes,topic['id'])
                for branch in topic.get('branches',[]):
                    self.assertIn(branch['code'],codes,topic['id'])
            triage=next(t for t in lang_topics if t['id']=='triage')
            self.assertEqual([f['id'] for f in triage.get('figures',[])],['triage-fig1','triage-fig2','triage-fig3'])
            self.assertEqual([f['step'] for f in triage.get('figures',[])],[0,1,2])

    def test_manual_figures_validation_rejects_invalid_entries(self):
        root=Path(__file__).resolve().parents[1]
        base=json.loads((root/'app/knowledge/manual.json').read_text(encoding='utf-8'))
        for bad_figures in ([], [{'id':'bad id!','step':0,'caption':'x'}], [{'id':'ok','step':99,'caption':'x'}], [{'id':'ok','step':True,'caption':'x'}]):
            pack=json.loads(json.dumps(base))
            pack['content']['topics'][2]['figures']=bad_figures
            with self.assertRaises(ValueError):
                knowledge.checked(json.dumps(pack).encode('utf-8'),'manual')

    def test_empty_legacy_rules_upgrade_without_overwriting_file(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'rules/active.json';path.parent.mkdir()
            old=json.dumps({'catalog':{'file':'official-reference-links','sha256':'','codes':{}},'importedAt':''})
            path.write_text(old,encoding='utf-8')
            store=catalog.CatalogStore(folder)
            self.assertEqual(store.snapshot()['codes'],catalog.DEFAULT['codes'])
            self.assertEqual(path.read_text(encoding='utf-8'),old)

    def test_custom_rules_survive_upgrade_and_reset_restores_chinese(self):
        with tempfile.TemporaryDirectory() as folder:
            store=catalog.CatalogStore(folder)
            store.import_file(json.dumps(rule('Custom')).encode(),'custom.json')
            loaded=catalog.CatalogStore(folder)
            self.assertEqual(loaded.snapshot()['codes']['79']['title'],'Custom')
            loaded.reset()
            self.assertEqual(catalog.CatalogStore(folder).snapshot()['codes'],catalog.DEFAULT['codes'])
