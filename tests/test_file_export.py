import codecs
import json
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'app'))
from file_export import save_export


class FileExportTests(unittest.TestCase):
    def desktop(self):
        spec = importlib.util.spec_from_file_location('desktop_test', Path(__file__).resolve().parents[1] / 'app/desktop.py')
        desktop = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'webview': MagicMock(), 'server': MagicMock()}):
            spec.loader.exec_module(desktop)
        actions = desktop.DesktopActions(None)
        actions._window = MagicMock()
        return actions, desktop.server

    def test_desktop_original_export_is_atomic_and_cancel_does_not_read(self):
        actions, server = self.desktop()
        dialog = actions._window.create_file_dialog
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'GPU原始日志.txt'
            target.write_bytes(b'keep me')
            dialog.return_value = None
            self.assertFalse(actions.save_original('case', 'expected'))
            server.export_original.assert_not_called()
            dialog.return_value = (str(target),)
            def write(key, expected, stream):
                self.assertEqual(key, 'case')
                stream.write(b'raw\r\nlog')
                if expected != 'expected':
                    raise ValueError('changed')
            server.export_original.side_effect = write
            with self.assertRaisesRegex(ValueError, 'changed'):
                actions.save_original('case', 'stale')
            self.assertEqual(target.read_bytes(), b'keep me')
            self.assertEqual(list(Path(folder).iterdir()), [target])
            self.assertTrue(actions.save_original('case', 'expected'))
            self.assertEqual(target.read_bytes(), b'raw\r\nlog')
            self.assertEqual(dialog.call_args.kwargs['save_filename'], target.name)

    def test_desktop_brief_export_with_native_dialog_selection(self):
        actions, _ = self.desktop()
        dialog = actions._window.create_file_dialog
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'GPU事件简报.txt'
            with self.assertRaises(ValueError):
                actions.save_text('../' + target.name, 'invalid')
            dialog.assert_not_called()
            dialog.return_value = None
            self.assertFalse(actions.save_text(target.name, 'cancelled'))
            self.assertFalse(target.exists())
            dialog.return_value = (str(target),)
            self.assertTrue(actions.save_text(target.name, 'GPU 2 · Xid 79 × 2'))
            self.assertEqual(dialog.call_args.kwargs['save_filename'], target.name)
            self.assertEqual(target.read_text(encoding='utf-8-sig'), 'GPU 2 · Xid 79 × 2')
            target = Path(folder) / 'GPU设备清单.csv'
            dialog.return_value = (str(target),)
            self.assertTrue(actions.save_text(target.name, '设备,SN\r\n0,00123'))
            self.assertEqual(target.read_bytes(), codecs.BOM_UTF8 + '设备,SN\r\n0,00123'.encode())
            target = Path(folder) / 'GPU完整报告.json'
            dialog.return_value = (str(target),)
            self.assertTrue(actions.save_text(target.name, '{}'))
            self.assertEqual(target.read_text(encoding='utf-8-sig'), '{}')

    def test_exact_utf8_bom_and_line_endings_for_all_formats(self):
        with tempfile.TemporaryDirectory() as folder:
            for name,text in [('设备.tsv','SN\tUUID\r\n显卡一\tGPU-DEMO'),
                              ('摘要.txt','日志：样例\nXid 79'),
                              ('记录.json',json.dumps({'标题':'样例'},ensure_ascii=False))]:
                with self.subTest(name=name):
                    target=Path(folder)/name
                    save_export(target,text)
                    self.assertEqual(target.read_bytes(),codecs.BOM_UTF8+text.encode('utf-8'))
    def test_failed_write_preserves_old_file_and_cleans_pending_file(self):
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/'已有.tsv';target.write_bytes(b'old export')
            with patch('file_export.os.fsync',side_effect=OSError('disk full')):
                with self.assertRaises(OSError):save_export(target,'new data')
            self.assertEqual(target.read_bytes(),b'old export')
            self.assertEqual(list(Path(folder).iterdir()),[target])
    def test_failed_replace_preserves_old_file_and_success_replaces_it(self):
        with tempfile.TemporaryDirectory() as folder:
            target=Path(folder)/'已有.json';target.write_bytes(b'old export')
            with patch.object(Path,'replace',side_effect=PermissionError('locked')):
                with self.assertRaises(PermissionError):save_export(target,'new data')
            self.assertEqual(target.read_bytes(),b'old export')
            self.assertEqual(list(Path(folder).iterdir()),[target])
            save_export(target,'new data')
            self.assertEqual(target.read_text(encoding='utf-8-sig'),'new data')
    def test_missing_directory_does_not_leave_a_file(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(OSError):save_export(Path(folder)/'missing'/'export.txt','data')
            self.assertEqual(list(Path(folder).iterdir()),[])
