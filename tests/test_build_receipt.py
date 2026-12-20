import hashlib
import importlib.util
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import certifi


spec = importlib.util.spec_from_file_location('build_receipt', Path(__file__).resolve().parents[1] / 'tools/build_receipt.py')
receipt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(receipt)


class BuildReceiptTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        for name in ('app/online.py', 'app/web/index.html', 'app/web/assets/app.js', 'app/web/assets/app.css',
                     'app/version.py', 'app/logo.png', 'app/xid_catalog.json',
                     'app/knowledge/manual.json', 'requirements-desktop.txt', 'requirements-build.txt',
                     'tools/build_windows.py', 'tools/package_knowledge.py', 'tools/build_receipt.py', 'tools/privacy_guard.py',
                     'tools/create_icon.py', 'tools/license_bundle.py', 'NOTICE.md', 'LICENSE', '.privacy-policy.json', 'packaging/windows-version.txt',
                     'dist/XidLens.exe'):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'fixture')
        self.ca = Path(certifi.where()).read_bytes()
        self.archive = types.SimpleNamespace(toc={'certifi\\cacert.pem': None}, extract=lambda name: self.ca)
        reader = types.ModuleType('PyInstaller.archive.readers')
        reader.CArchiveReader = lambda name: self.archive
        self.modules = patch.dict('sys.modules', {'PyInstaller.archive.readers': reader})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        receipt.write(self.root)

    def test_preview_receipt_does_not_replace_release(self):
        preview = self.root / 'dist/preview'
        preview.mkdir()
        (preview / 'XidLens.exe').write_bytes(b'preview')
        receipt.write(self.root, preview)
        receipt.verify(self.root, preview)
        receipt.verify(self.root)
        (preview / 'XidLens.exe').write_bytes(b'replaced')
        with self.assertRaisesRegex(ValueError, 'rebuild before packaging'):
            receipt.verify(self.root, preview)
        receipt.verify(self.root)

    def test_accepts_current_build_and_windows_archive_path(self):
        receipt.verify(self.root)
        self.archive.toc = {'certifi/cacert.pem': None}
        receipt.verify(self.root)

    def test_local_runtime_data_does_not_invalidate_build(self):
        path = self.root / 'app/runtime/results/local.json'
        path.parent.mkdir(parents=True)
        path.write_text('{}', encoding='utf-8')
        receipt.verify(self.root)

    def test_rejects_stale_source_and_replaced_executable(self):
        for name in ('app/online.py', 'tools/privacy_guard.py', '.privacy-policy.json', 'dist/XidLens.exe'):
            with self.subTest(name=name):
                path = self.root / name
                path.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError, 'rebuild before packaging'):
                    receipt.verify(self.root)
                path.write_bytes(b'fixture')

    def test_rejects_outdated_dependency_receipt(self):
        path = self.root / 'dist/build-receipt.json'
        value = json.loads(path.read_text(encoding='utf-8'))
        value['certifi_version'] = '2026.7.22'
        path.write_text(json.dumps(value), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'outdated CA dependency'):
            receipt.verify(self.root)

    def test_rejects_changed_frontend_assets_catalog_and_icon_inputs(self):
        for name in ('app/web/index.html', 'app/web/assets/app.js', 'app/web/assets/app.css', 'app/version.py',
                     'app/logo.png', 'app/xid_catalog.json',
                     'app/knowledge/manual.json', 'tools/package_knowledge.py', 'tools/create_icon.py', 'tools/license_bundle.py', 'NOTICE.md', 'LICENSE'):
            with self.subTest(name=name):
                path = self.root / name
                path.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError, 'rebuild before packaging'):
                    receipt.verify(self.root)
                path.write_bytes(b'fixture')

    def test_rejects_added_and_removed_application_files(self):
        added = self.root / 'app/web/assets/extra.css'
        added.write_bytes(b'new asset')
        with self.assertRaisesRegex(ValueError, 'rebuild before packaging'):
            receipt.verify(self.root)
        added.unlink()
        (self.root / 'app/web/assets/app.js').unlink()
        with self.assertRaisesRegex(ValueError, 'rebuild before packaging'):
            receipt.verify(self.root)

    def test_python_bytecode_caches_do_not_invalidate_build(self):
        cached = self.root / 'app/__pycache__/online.cpython-313.pyc'
        cached.parent.mkdir()
        cached.write_bytes(b'local bytecode cache')
        receipt.verify(self.root)

    def test_rejects_missing_or_ambiguous_packaged_ca(self):
        for names in ({}, {'certifi/cacert.pem': None, 'certifi\\cacert.pem': None}):
            with self.subTest(names=names):
                self.archive.toc = names
                with self.assertRaisesRegex(ValueError, 'missing or ambiguous'):
                    receipt.verify(self.root)

    def test_rejects_replaced_packaged_ca(self):
        self.archive.extract = lambda name: b'old CA set'
        with self.assertRaisesRegex(ValueError, 'does not match'):
            receipt.verify(self.root)

    def test_rejects_ca_changed_since_build(self):
        with tempfile.TemporaryDirectory() as folder:
            changed = Path(folder) / 'cacert.pem'
            changed.write_bytes(b'changed CA set')
            with patch('certifi.where', return_value=str(changed)):
                with self.assertRaisesRegex(ValueError, 'does not match'):
                    receipt.verify(self.root)


if __name__ == '__main__':
    unittest.main()
