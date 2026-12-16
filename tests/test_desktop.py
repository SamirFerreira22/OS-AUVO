import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import desktop
from tests.test_baixar_os import PDF, task


class DesktopTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.output = root / 'downloads'
        self.enter_patch(patch.object(desktop, 'ROOT', root))
        self.enter_patch(patch('desktop.auvo.load_credentials', return_value=('local', 'local')))
        self.client = self.enter_patch(patch('desktop.auvo.AuvoClient')).return_value
        self.api = desktop.Desktop()

    def enter_patch(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def query(self, *items):
        self.client.iter_tasks.return_value = iter(items)
        return self.api.query('2026-10-09', '2026-10-09', 'done')

    def report(self, result):
        with (self.output / 'relatorios' / result['report']).open(encoding='utf-8-sig') as stream:
            return list(csv.DictReader(stream, delimiter=';'))

    def test_filter_audit_and_private_fields(self):
        item = task(1, '2026-10-08')
        item['checkOutDate'] = '2026-10-09'
        invalid = task(3)
        del invalid['checkOutDate']
        result = self.query(item, task(2, '2026-10-07'), invalid)
        self.assertEqual([row['id'] for row in result['rows']], ['1'])
        self.assertEqual(result['errors'], 1)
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
        self.assertEqual(self.report(result)[0]['resultado'], 'baixado')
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
        result = self.api.process(['1', '2'], True)
        self.assertEqual(result['errors'], 1)
        self.assertEqual([r['resultado'] for r in self.report(result)], ['erro', 'baixado'])
        self.assertIsNone(self.api.progress())

    def test_failed_query_preserves_last_selection_without_exposing_details(self):
        self.query(task(1))
        self.client.iter_tasks.side_effect = RuntimeError('segredo')
        result = self.query(task(2))
        self.assertIn('error', result)
        self.assertNotIn('segredo', result['error'])
        self.assertEqual(self.report(self.api.process(['1'], False))[0]['os_id'], '1')
