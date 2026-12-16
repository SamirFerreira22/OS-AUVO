import csv
import json
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import desktop
from tests.test_baixar_os import PDF, task


class DesktopTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.output = root / 'downloads'
        (root / '.env').write_text('API_KEY=default-key\nTOKEN=default-token\n', encoding='utf-8')
        self.enter_patch(patch.dict(os.environ, {}, clear=True))
        self.enter_patch(patch.object(desktop, 'ROOT', root))
        self.client_factory = self.enter_patch(patch('desktop.auvo.AuvoClient'))
        self.client = self.client_factory.return_value
        self.api = desktop.Desktop()

    def enter_patch(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def query(self, *items, report_csv=False):
        self.client.iter_tasks.return_value = iter(items)
        return self.api.query('2026-10-09', '2026-10-09', 'done', report_csv)

    def report(self, result):
        with (self.output / 'relatorios' / result['report']).open(encoding='utf-8-sig') as stream:
            return list(csv.DictReader(stream, delimiter=';'))

    def test_query_uses_explicit_env_instead_of_the_default_file(self):
        env = self.output.parent / 'credentials' / '.env'
        env.parent.mkdir()
        env.write_text('API_KEY=selected-key\nTOKEN=selected-token\n', encoding='utf-8-sig')
        webview = Mock()
        with patch.dict(sys.modules, {'webview': webview}):
            desktop.main(['--env', str(env)])
        self.api = webview.create_window.call_args.kwargs['js_api']

        self.assertEqual([row['id'] for row in self.query(task(1))['rows']], ['1'])
        self.client_factory.assert_called_once_with('selected-key', 'selected-token')

    def test_packaged_query_loads_env_next_to_the_executable(self):
        installation = self.output.parent / 'Outra pasta'
        installation.mkdir()
        (installation / '.env').write_text('API_KEY=portable-key\nTOKEN=portable-token\n', encoding='utf-8')
        with patch.object(sys, 'frozen', True, create=True), patch.object(
                sys, 'executable', str(installation / 'OS_Auvo.exe')):
            packaged = runpy.run_path(desktop.__file__)
        self.api = packaged['Desktop']()

        self.assertEqual([row['id'] for row in self.query(task(1))['rows']], ['1'])
        self.client_factory.assert_called_once_with('portable-key', 'portable-token')

    def test_packaged_webview_is_selected_before_opening_the_window(self):
        runtime = self.output.parent / 'WebView2'
        runtime.mkdir()
        (runtime / 'msedgewebview2.exe').touch()
        webview = Mock(settings={})

        def open_window(*args, **kwargs):
            selected = webview.settings.get('WEBVIEW2_RUNTIME_PATH')
            self.assertEqual(selected, str(runtime))

        webview.create_window.side_effect = open_window
        with patch.dict(sys.modules, {'webview': webview}), patch.object(
                sys, 'getwindowsversion', return_value=Mock(build=22631), create=True):
            desktop.main([])
        webview.create_window.assert_called_once()

    def test_filter_audit_and_private_fields(self):
        item = task(1, '2026-10-08')
        item['checkOutDate'] = '2026-10-09'
        invalid = task(3)
        del invalid['checkOutDate']
        result = self.query(item, task(2, '2026-10-07'), invalid, report_csv=True)
        self.assertEqual([row['id'] for row in result['rows']], ['1'])
        self.assertEqual(result['errors'], 1)
        self.assertEqual(result['failures'][0]['id'], '3')
        self.assertNotIn('chave=', json.dumps(result))
        self.assertEqual([row['resultado'] for row in self.report(result)],
                         ['listado', 'fora_periodo', 'erro'])
        self.assertIn('08.10.pdf', result['rows'][0]['file'])
        self.client.download_pdf.assert_not_called()

    def test_selection_download_and_export(self):
        def download(item, path, overwrite):
            self.assertFalse(overwrite)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(PDF)
            return True

        self.client.download_pdf.side_effect = download
        self.query(task(1), task(2))
        result = self.api.process(['2'], True)
        self.assertEqual([row['saved'] for row in result['rows']], [False, True])
        self.assertNotIn('report', result)
        self.assertFalse((self.output / 'relatorios').exists())
        self.assertEqual([r['os_id'] for r in self.report(self.api.process(['1'], False))], ['1'])
        self.client.download_pdf.assert_called_once()
        self.assertTrue(self.query(task(2))['rows'][0]['saved'])

    def test_invalid_ids_cannot_trigger_download(self):
        self.query(task(1))
        for ids in (['1', '2'], [], ['1', '1'], ['../a']):
            self.assertIn('error', self.api.process(ids, True))
        self.client.download_pdf.assert_not_called()

    def test_missing_metadata_and_individual_failure(self):
        missing = task(1)
        del missing['checkInDate']
        self.assertIn('PENDENTE_NOMENCLATURA', self.query(missing, task(2))['rows'][0]['file'])
        self.client.download_pdf.side_effect = [desktop.auvo.AuvoError('Falha'), True]
        result = self.api.process(['1', '2'], True, True)
        self.assertEqual(result['errors'], 1)
        self.assertEqual(result['failures'], [{'id': '1', 'message': 'Falha'}])
        self.assertEqual([r['resultado'] for r in self.report(result)], ['erro', 'baixado'])
        self.assertIsNone(self.api.progress())

    def test_optional_report_failure_keeps_the_query_results(self):
        with patch('desktop.auvo.write_report', side_effect=PermissionError):
            result = self.query(task(1), report_csv=True)
        self.assertEqual([row['id'] for row in result['rows']], ['1'])
        self.assertIn('report_error', result)
        self.assertEqual(self.report(self.api.process(['1'], False))[0]['os_id'], '1')

    def test_failed_query_preserves_last_selection_without_exposing_details(self):
        self.query(task(1))
        self.client.iter_tasks.side_effect = RuntimeError('segredo')
        result = self.query(task(2))
        self.assertIn('error', result)
        self.assertNotIn('segredo', result['error'])
        self.assertEqual(self.report(self.api.process(['1'], False))[0]['os_id'], '1')
