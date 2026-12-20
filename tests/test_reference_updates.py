import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
import knowledge


class BundledReferenceTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.store=knowledge.KnowledgeStore()

    def test_missing_references_unsafe_links_and_malformed_manual_are_rejected(self):
        original=self.store.data['manual']
        for mutate in (lambda p:p['sources'][0].update(url='javascript:alert(1)'),
                       lambda p:p['content']['topics'][0].update(next=['absent']),
                       lambda p:p['content']['topics'][0].update(steps=[]),
                       lambda p:p['content']['sources'].update(triage=['unsafe','https://evil.test/x']),
                       lambda p:p.update(kind='xid')):
            pack=copy.deepcopy(original);mutate(pack)
            with self.assertRaises(ValueError):knowledge.checked(json.dumps(pack).encode(),'manual')

    def test_newer_cached_references_have_no_effect(self):
        for kind in knowledge.KINDS:
            path=self.root/'knowledge'/kind/'active.json'
            path.parent.mkdir(parents=True)
            pack=dict(self.store.data[kind],version='99.0.0')
            digest=hashlib.sha256(json.dumps(pack,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
            saved=json.dumps({'package':pack,'sha256':digest}).encode()
            path.write_bytes(saved)
            with patch.dict(os.environ,{'GPU_LOG_DATA_DIR':str(self.root)}):
                self.assertEqual(knowledge.KnowledgeStore().data[kind],self.store.data[kind])
            self.assertEqual(path.read_bytes(),saved)

    def test_api_requires_token_and_rejects_cross_origin(self):
        spec=importlib.util.spec_from_file_location('knowledge_test_server',Path(__file__).resolve().parents[1]/'app/server.py')
        server=importlib.util.module_from_spec(spec)
        with patch.dict(os.environ,{'GPU_LOG_DATA_DIR':str(self.root)}):spec.loader.exec_module(server)
        service=server.LocalService(0);service.start();opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            for headers in ({},{'X-Local-Token':server.TOKEN,'Origin':'https://other.test'}):
                request=urllib.request.Request(service.url+'api/knowledge/xid/check',data=b'',headers=headers)
                with self.assertRaises(urllib.error.HTTPError) as error:opener.open(request)
                self.assertEqual(error.exception.code,403)
            with patch('online.download') as updates:
                for path in ('knowledge/xid/check','knowledge/manual/apply','knowledge/manual/import','knowledge/xid/import','online/check-rules','online/apply-rules'):
                    request=urllib.request.Request(service.url+'api/'+path,data=b'',headers={'X-Local-Token':server.TOKEN})
                    with self.assertRaises(urllib.error.HTTPError) as error:opener.open(request)
                    self.assertEqual(error.exception.code,400)
                updates.assert_not_called()
            request=urllib.request.Request(service.url+'api/knowledge/content',headers={'X-Local-Token':server.TOKEN})
            with opener.open(request) as response:self.assertEqual(json.load(response)['packages']['manual'],server.KNOWLEDGE.data['manual'])
        finally:service.close()
