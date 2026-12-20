import hashlib, io, json, os, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from test_parser import parser, SAMPLE
import catalog


def rule(title='示例说明'):
    return {'file':'example.xlsx','sha256':'a'*64,'codes':{'79':{'title':title,'description':'第一段\n\n第二段','row':2,'sheet':'Xids','actions':[{'key':'CHECK','label':'检查','text':'查看原始日志'}]}}}


class CatalogTests(unittest.TestCase):
    def test_invalid_builtin_data_is_rejected(self):
        for raw in (b'{}', b'{', b'{"codes":{"79":{},"79":{}}}', b'{"codes":{"abc":{}}}', b'{"codes":{"79":{"row":0}}}'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                catalog.validate(catalog.read_json(raw))

    def test_source_and_bundled_digests_are_distinct(self):
        path=Path(catalog.__file__).parent/'xid_catalog.json'
        self.assertEqual(parser.CATALOG['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(parser.CATALOG['sourceSha256'], catalog.DEFAULT['sha256'])

    def test_external_file_and_environment_cannot_override_embedded_rules(self):
        with tempfile.TemporaryDirectory() as folder:
            local=Path(folder)/'xid_catalog.local.json'
            local.write_text(json.dumps(rule('Custom')))
            with patch.dict(os.environ, {'XIDLENS_CATALOG':str(local)}):
                data,_=catalog.bundled_catalog()
                self.assertEqual(data,catalog.DEFAULT)
                report=parser.convert(parser.Parser('sample.log').parse(io.BytesIO(SAMPLE.encode())))
                self.assertEqual(next(e for e in report['events'] if e['code']=='79')['title'],'GPU 已从总线掉线')


class CatalogApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib.util, urllib.request
        cls.temp=tempfile.TemporaryDirectory()
        cls.saved=Path(cls.temp.name)/'rules/active.json'
        cls.saved.parent.mkdir()
        cls.raw=json.dumps({'catalog':rule('Custom'),'origin':'imported'}).encode()
        cls.saved.write_bytes(cls.raw)
        spec=importlib.util.spec_from_file_location('catalog_test_server',Path(__file__).resolve().parents[1]/'app/server.py')
        cls.server=importlib.util.module_from_spec(spec)
        with patch.dict(os.environ,{'GPU_LOG_DATA_DIR':cls.temp.name}):spec.loader.exec_module(cls.server)
        cls.service=cls.server.LocalService(0);cls.service.start()
        cls.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    @classmethod
    def tearDownClass(cls):cls.service.close();cls.temp.cleanup()
    def request(self,path,body=None,headers=None):
        import urllib.request
        req=urllib.request.Request(self.service.url+path,data=body,headers=headers if headers is not None else {'X-Local-Token':self.server.TOKEN})
        with self.opener.open(req,timeout=5) as r:return json.load(r)
    def test_catalog_is_read_only_and_old_cache_is_untouched(self):
        import urllib.error
        current=self.request('api/catalog')
        self.assertEqual((current['count'],current['origin']),(172,'builtin'))
        rules=self.request('api/catalog/rules')['rules']
        self.assertEqual(next(r for r in rules if r['code']=='79')['title'],'GPU 已从总线掉线')
        for path in ('api/catalog/import?name=rules.xlsx','api/catalog/import?name=custom.json','api/catalog/reset'):
            with self.assertRaises(urllib.error.HTTPError) as error:self.request(path,json.dumps(rule()).encode())
            self.assertEqual(error.exception.code,400)
        self.assertEqual(self.request('api/catalog'),current)
        self.assertEqual(self.saved.read_bytes(),self.raw)

    def test_api_rules_require_session_and_same_origin(self):
        import urllib.error
        for path,body in [('api/catalog',None),('api/catalog/rules',None),('api/catalog/import?name=rules.json',b'{}'),('api/catalog/reset',b'')]:
            with self.assertRaises(urllib.error.HTTPError) as error:self.request(path,body,headers={})
            self.assertEqual(error.exception.code,403)
        with self.assertRaises(urllib.error.HTTPError) as error:self.request('api/catalog/reset',b'',headers={'X-Local-Token':self.server.TOKEN,'Origin':'https://example.com'})
        self.assertEqual(error.exception.code,403)

    def test_online_api_authentication_and_settings(self):
        import urllib.error
        self.assertTrue(self.request('api/online')['settings']['automatic'])
        for path,body in [('api/online',None),('api/online/check-app',b''),('api/online/enable',b'')]:
            with self.assertRaises(urllib.error.HTTPError) as error:self.request(path,body,headers={})
            self.assertEqual(error.exception.code,403)
        with self.assertRaises(urllib.error.HTTPError) as error:
            self.request('api/online/enable',b'',headers={'X-Local-Token':self.server.TOKEN,'Origin':'https://example.com'})
        self.assertEqual(error.exception.code,403)
        self.assertTrue(self.request('api/online/enable',b'')['settings']['automatic'])
        self.assertFalse(self.request('api/online/disable',b'')['settings']['automatic'])
        self.assertFalse(self.request('api/online/notify-disable',b'')['settings']['notify'])
        self.assertTrue(self.request('api/online/notify-enable',b'')['settings']['notify'])
        with self.assertRaises(urllib.error.HTTPError) as error:self.request('api/online/unknown',b'')
        self.assertEqual(error.exception.code,400)
