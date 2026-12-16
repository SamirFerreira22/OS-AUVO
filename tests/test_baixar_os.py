import contextlib
import csv
import io
import json
import os
import tempfile
import unittest
import urllib.error
import urllib.parse
from datetime import date
from pathlib import Path
from unittest.mock import patch

import baixar_os as auvo

NOV_24 = date(2026, 11, 24)
PDF = b'%PDF-1.4\n1 0 obj <<>> endobj\ntrailer <<>>\nstartxref\n0\n%%EOF\n'


def task(number=1, day='2026-10-09'):
    return {'taskID': number, 'taskDate': day + 'T10:00:00', 'finished': True,
            'customerDescription': f'{1000 + number:04d}-1100000-Escola de teste',
            'checkInDate': day + 'T10:05:00',
            'checkOutDate': day + 'T11:00:00',
            'taskStatus': 5, 'taskUrl': 'https://app.auvo.com.br/Informacoes/OSDigital/abc?chave=secret'}


class Response(io.BytesIO):
    def __init__(self, data, url='https://app.auvo.com.br/Informacoes/OSDigital/abc?chave=secret'):
        super().__init__(data)
        self.url = url
        self.headers = {'Content-Length': str(len(data))}

    def geturl(self):
        return self.url


def json_response(value):
    return Response(json.dumps(value).encode())


class DatesAndFilesTests(unittest.TestCase):
    def test_accepts_brazilian_and_iso_dates_and_rejects_invalid(self):
        self.assertEqual(auvo.parse_date('09/10/2026'), date(2026, 10, 9))
        self.assertEqual(auvo.parse_date('2026-10-19'), date(2026, 10, 19))
        with self.assertRaises(ValueError):
            auvo.parse_date('31/02/2026')

    def test_uses_scheduled_date_and_year_for_folder(self):
        self.assertEqual(auvo.pdf_path(Path('downloads'), task(42)),
                         Path('downloads/2026/O.S_09-10/O.S 1042 09.10.pdf'))

    def test_filename_uses_client_unit_and_actual_start_not_scheduled_date(self):
        item = task(42)
        item['customerDescription'] = '1012-1101234-Escola Exemplo'
        item['checkInDate'] = '2026-09-11T23:59:00'
        self.assertEqual(auvo.pdf_path(Path('downloads'), item),
                         Path('downloads/2026/O.S_09-10/O.S 1012 11.09.pdf'))

    def test_client_unit_accepts_leading_punctuation_and_formatting_marks(self):
        for name in [
            '?1013-1100013-Escola Horizonte - Ala Norte - Vila Exemplo, BA, Brasil',
            ' \ufeff?1013-1100013-Escola Horizonte',
            '?? - [1013]-1100013-Escola Horizonte',
            '_1013-1100013-Escola Horizonte',
        ]:
            with self.subTest(name=name):
                item = task(123)
                item['customerDescription'] = name
                self.assertEqual(auvo.pdf_path(Path('downloads'), item).name,
                                 'O.S 1013 09.10.pdf')

    def test_secretaria_uses_sec_and_preserves_start_date_and_os_number(self):
        for name in ['SECRETARIA DE EDUCAÇÃO', 'secretaria de educacao',
                     '  Secretaria  de\tEducação  ', '?SECRETARIA DE EDUCAC\u0327A\u0303O']:
            with self.subTest(name=name):
                item = task(123)
                item.update(customerDescription=name, checkInDate='2026-09-11T10:00:00')
                self.assertEqual(auvo.pdf_path(Path('downloads'), item),
                                 Path('downloads/2026/O.S_09-10/O.S SEC 11.09 (OS 123).pdf'))

    def test_secretaria_ids_remain_distinct_without_repeating_suffix(self):
        first, second = task(1), task(2)
        first['customerDescription'] = second['customerDescription'] = 'SECRETARIA DE EDUCAÇÃO'
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            path = output / '2026/O.S_09-10/O.S SEC 09.10 (OS 1).pdf'
            path.parent.mkdir(parents=True)
            path.write_bytes(PDF)
            paths = auvo.plan_pdf_paths(output, [first, second])
            self.assertEqual(paths['1'], path)
            self.assertEqual(paths['2'].name, 'O.S SEC 09.10 (OS 2).pdf')

    def test_missing_or_ambiguous_unit_or_start_are_reported(self):
        for name, start in [('Escola sem código', '2026-10-09T10:00:00'),
                            ('1101234-Escola', '2026-10-09T10:00:00'),
                            ('1012-Escola', None), ('1012-Escola', '0001-01-01T00:00:00')]:
            with self.subTest(name=name, start=start):
                item = task()
                item.update(customerDescription=name, checkInDate=start)
                with self.assertRaises(auvo.AuvoError):
                    auvo.pdf_path(Path('downloads'), item)

    def test_same_unit_and_start_keep_both_tasks_in_distinct_paths(self):
        first, second = task(1), task(2)
        first['customerDescription'] = second['customerDescription'] = '1012-Escola'
        paths = auvo.plan_pdf_paths(Path('downloads'), [first, second])
        self.assertEqual(paths['1'].name, 'O.S 1012 09.10 (OS 1).pdf')
        self.assertEqual(paths['2'].name, 'O.S 1012 09.10 (OS 2).pdf')

    def test_existing_name_from_another_task_is_not_mistaken_for_current_task(self):
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder)
            path = output / '2026/O.S_09-10/O.S 1001 09.10.pdf'
            path.parent.mkdir(parents=True)
            path.write_bytes(PDF)
            reports = output / 'relatorios'
            reports.mkdir()
            (reports / 'execucao_1.csv').write_text(
                f'os_id;arquivo;resultado\n99;{path};baixado\n', encoding='utf-8-sig')
            self.assertEqual(auvo.plan_pdf_paths(output, [task(1)])['1'].name,
                             'O.S 1001 09.10 (OS 1).pdf')

    def test_missing_scheduled_date_does_not_fallback_to_today(self):
        with self.assertRaises(auvo.AuvoError):
            auvo.pdf_path(Path('downloads'), {'taskID': 42})

    def test_env_values_are_literal_and_missing_keys_fail_safely(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            env = Path(folder) / '.env'
            env.write_text('API_KEY="abc$literal#hash"\nTOKEN=xyz=123\n', encoding='utf-8')
            self.assertEqual(auvo.load_credentials(env), ('abc$literal#hash', 'xyz=123'))
            env.write_text('PASSWORD=private-password\n', encoding='utf-8')
            with self.assertRaises(auvo.AuvoError) as error:
                auvo.load_credentials(env)
            self.assertNotIn('private-password', str(error.exception))

    def test_env_comments_and_environment_precedence(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'API_KEY': 'env'}, clear=True):
            env = Path(folder) / '.env'
            env.write_text('export AUVO_API_KEY=file # nota\nTOKEN="a#b=c" # nota\n', encoding='utf-8')
            self.assertEqual(auvo.load_credentials(env), ('env', 'a#b=c'))
            for value in ['"sem fim', '"token" texto']:
                env.write_text(f'TOKEN={value}', encoding='utf-8')
                with self.assertRaisesRegex(auvo.AuvoError, 'linha 1'):
                    auvo.load_credentials(env)

    def test_missing_env_reports_the_expected_path(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {}, clear=True):
            env = Path(folder) / '.env'
            with self.assertRaises(auvo.AuvoError) as error:
                auvo.load_credentials(env)
            self.assertIn(str(env), str(error.exception))

    def test_env_with_unsupported_encoding_reports_the_expected_path(self):
        with tempfile.TemporaryDirectory() as folder:
            env = Path(folder) / '.env'
            env.write_text('API_KEY=key\nTOKEN=token\n', encoding='utf-16')
            with self.assertRaises(auvo.AuvoError) as error:
                auvo.load_credentials(env)
            self.assertIn(str(env), str(error.exception))
            self.assertIn('UTF-8', str(error.exception))

    def test_union_prefers_completion_and_falls_back_to_schedule(self):
        item = task()
        start, end = date(2026, 10, 9), date(2026, 10, 10)
        for checkout, expected in [('2026-10-10', end), ('0001-01-01', start), (None, start)]:
            item['checkOutDate'] = checkout
            self.assertEqual(auvo.period_day(item, 'agendamento-ou-conclusao', start, end), expected)

    def test_html_and_truncated_pdf_are_not_valid(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'file.pdf'
            for value, expected in [(PDF, True), (b'<html>login</html>', False), (PDF[:-10], False)]:
                path.write_bytes(value)
                self.assertEqual(auvo.valid_pdf(path), expected)


class ApiTests(unittest.TestCase):
    def test_union_query_does_not_exclude_scheduled_tasks_updated_before_period(self):
        client = auvo.AuvoClient('key', 'secret')
        item = task(1, '2026-11-24')
        item.update(checkOutDate='2026-11-20T10:00:00', dateLastUpdate='2026-11-20T10:00:00')

        def api(path, params):
            filters = json.loads(params['paramFilter'])
            included = not filters.get('dateLastUpdate') or filters['dateLastUpdate'] <= '2026-11-20'
            return {'entityList': [item] if included else [],
                    'pagedSearchReturnData': {'totalItems': 1 if included else 0}}

        with patch.object(client, '_api', side_effect=api):
            found = list(client.iter_tasks(NOV_24, NOV_24, date_reference='agendamento-ou-conclusao'))
        self.assertEqual([t['taskID'] for t in found], [1])

    def test_completion_query_does_not_cut_off_old_scheduled_tasks(self):
        client = auvo.AuvoClient('key', 'secret')
        item = task(900001, '2026-09-01')
        item['checkOutDate'] = '2026-11-24T12:09:49'
        queries = []

        def api(path, params):
            queries.append(json.loads(params['paramFilter']))
            return {'entityList': [item], 'pagedSearchReturnData': {'totalItems': 1}}

        with patch.object(client, '_api', side_effect=api):
            found = list(client.iter_tasks(NOV_24, NOV_24, date_reference='conclusao'))
        self.assertEqual(found[0]['taskID'], 900001)
        self.assertLess(queries[0]['startDate'], '2026-09-01')
        self.assertGreater(queries[0]['endDate'], '2026-11-24')
        self.assertLessEqual(queries[0]['dateLastUpdate'], '2026-11-24')
        self.assertEqual(queries[0]['status'], 2)

    def test_changing_pagination_total_is_not_reported_as_complete(self):
        client = auvo.AuvoClient('key', 'secret')
        pages = [
            {'entityList': [task(1)], 'pagedSearchReturnData': {'totalItems': 3}},
            {'entityList': [task(2)], 'pagedSearchReturnData': {'totalItems': 2}},
        ]
        with patch.object(client, '_api', side_effect=pages), self.assertRaises(auvo.AuvoError):
            list(client.iter_tasks(date(2026, 10, 9), date(2026, 10, 19)))

    def test_paginates_with_manual_filter_and_deduplicates_ids(self):
        client = auvo.AuvoClient('key', 'secret')
        pages = [
            {'entityList': [task(1), task(2)], 'pagedSearchReturnData': {'totalItems': 3}},
            {'entityList': [task(2), task(3)], 'pagedSearchReturnData': {'totalItems': 3}},
        ]
        queries = []

        def api(path, params):
            queries.append(params)
            return pages[len(queries) - 1]

        with patch.object(client, '_api', side_effect=api):
            results = list(client.iter_tasks(date(2026, 10, 9), date(2026, 10, 19)))
        self.assertEqual([t['taskID'] for t in results], [1, 2, 3])
        self.assertEqual([q['page'] for q in queries], [1, 2])
        self.assertEqual(json.loads(queries[0]['paramFilter']),
                         {'startDate': '2026-10-09', 'endDate': '2026-10-19', 'status': 2})

    def test_empty_page_before_total_is_reported_as_incomplete(self):
        client = auvo.AuvoClient('key', 'secret')
        page = {'entityList': [], 'pagedSearchReturnData': {'totalItems': 5}}
        with patch.object(client, '_api', return_value=page), self.assertRaises(auvo.AuvoError):
            list(client.iter_tasks(date(2026, 10, 9), date(2026, 10, 19)))

    def test_expired_bearer_is_renewed_without_printing_credentials(self):
        client = auvo.AuvoClient('key', 'secret')
        client.access_token = 'expired'
        responses = [
            urllib.error.HTTPError('https://api.auvo.com.br/v2/tasks', 401, '', {}, None),
            json_response({'result': {'authenticated': True, 'accessToken': 'renewed'}}),
            json_response({'result': {'entityList': []}}),
        ]
        sent = []

        def open_request(request, **kwargs):
            sent.append(request)
            value = responses.pop(0)
            if isinstance(value, Exception):
                raise value
            return value

        with patch.object(client.api_http, 'open', side_effect=open_request):
            self.assertEqual(client._api('/tasks', {}), {'entityList': []})
        self.assertEqual(sent[-1].get_header('Authorization'), 'Bearer renewed')

    def test_transient_http_failure_is_retried(self):
        http = auvo.Http()
        failure = urllib.error.HTTPError('https://app.auvo.com.br/test', 503, '', {}, None)
        with (
            patch.object(http.opener, 'open', side_effect=[failure, Response(b'ok')]),
            patch('baixar_os.time.sleep'),
            http.open(auvo.make_request('https://app.auvo.com.br/test')) as response,
        ):
            self.assertEqual(response.read(), b'ok')


class DownloadTests(unittest.TestCase):
    def test_downloads_native_pdf_without_bearer_and_can_skip_it(self):
        client = auvo.AuvoClient('key', 'secret')
        html = b'<html><head></head><body>Relatorio</body></html>'
        responses = [
            Response(html),
            json_response(json.dumps({'nome': 'OS.pdf', 'url': 'https://example.com/report.pdf'})),
            Response(PDF),
        ]
        requests = []

        def open_request(request, **kwargs):
            requests.append(request)
            return responses.pop(0)

        with tempfile.TemporaryDirectory() as folder, patch.object(client.web_http, 'open', side_effect=open_request):
            path = Path(folder) / 'OS_1.pdf'
            self.assertTrue(client.download_pdf(task(), path))
            self.assertEqual(path.read_bytes(), PDF)
            self.assertFalse(client.download_pdf(task(), path))
            self.assertFalse(list(Path(folder).glob('*.part')))
        self.assertEqual(len(requests), 3)
        self.assertTrue(all(r.get_header('Authorization') is None for r in requests))
        self.assertEqual(requests[1].full_url, 'https://app.auvo.com.br/informacoes/DownloadPdfOs/abc')
        data = urllib.parse.parse_qs(requests[1].data.decode())
        self.assertEqual(data['chave'], ['secret'])
        self.assertIn('Relatorio', data['htmlContent'][0])

    def test_bad_download_does_not_replace_existing_pdf(self):
        client = auvo.AuvoClient('key', 'secret')
        responses = [
            Response(b'<html>Report</html>'),
            json_response({'url': 'https://example.com/report.pdf'}),
            Response(b'<html>Error</html>'),
        ]
        with tempfile.TemporaryDirectory() as folder, patch.object(client.web_http, 'open', side_effect=responses):
            path = Path(folder) / 'OS_1.pdf'
            path.write_bytes(PDF)
            with self.assertRaises(auvo.AuvoError):
                client.download_pdf(task(), path, overwrite=True)
            self.assertEqual(path.read_bytes(), PDF)
            self.assertFalse(list(Path(folder).glob('*.part')))

    def test_task_url_outside_auvo_is_rejected(self):
        client = auvo.AuvoClient('key', 'secret')
        item = task()
        item['taskUrl'] = 'https://evil.example/abc?chave=secret'
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(auvo.AuvoError):
            client.download_pdf(item, Path(folder) / 'x.pdf')

    def test_wrong_content_length_rejects_even_a_valid_pdf(self):
        client = auvo.AuvoClient('key', 'secret')
        pdf = Response(PDF)
        pdf.headers['Content-Length'] = str(len(PDF) + 1)
        responses = [Response(b'<html>Report</html>'), json_response({'url': '/report.pdf'}), pdf]
        with tempfile.TemporaryDirectory() as folder, patch.object(client.web_http, 'open', side_effect=responses):
            with self.assertRaisesRegex(auvo.AuvoError, 'Download incompleto'):
                client.download_pdf(task(), Path(folder) / 'x.pdf')
            self.assertEqual(list(Path(folder).iterdir()), [])


@contextlib.contextmanager
def simulated_run(*items):
    client = auvo.AuvoClient('key', 'secret')
    with (
        tempfile.TemporaryDirectory() as folder,
        patch.object(client, 'iter_tasks', return_value=items),
        contextlib.redirect_stdout(io.StringIO()),
    ):
        yield client, Path(folder)


def report_rows(output, prefix='execucao'):
    report, = (output / 'relatorios').glob(f'{prefix}_*.csv')
    with report.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream, delimiter=';'))


class RunTests(unittest.TestCase):
    def test_default_download_imports_legacy_owners_without_creating_csvs(self):
        first, second = task(1), task(2)
        selected_day = date(2026, 10, 9)
        with simulated_run(first, second) as (client, output):
            original = auvo.pdf_path(output, first)
            original.parent.mkdir(parents=True)
            original.write_bytes(PDF)
            reports = output / 'relatorios'
            reports.mkdir()
            legacy = reports / 'execucao_anterior.csv'
            old_path = output.parent / 'destino-anterior' / original.relative_to(output)
            legacy.write_text(f'os_id;arquivo;resultado\n1;{old_path};baixado\n', encoding='utf-8-sig')

            def download(item, path, overwrite=False):
                if auvo.existing_pdf(path):
                    return False
                path.write_bytes(PDF)
                return True

            with patch.object(client, 'download_pdf', side_effect=download):
                self.assertEqual(auvo.run(client, selected_day, selected_day, output), 0)
                self.assertEqual(list(reports.iterdir()), [legacy])
                legacy.unlink()
                reports.rmdir()
                self.assertEqual(auvo.run(client, selected_day, selected_day, output), 0)
            new = auvo.pdf_path(output, second)
            self.assertEqual(auvo.recorded_owners(output), {original.resolve(): '1', new.resolve(): '2'})
            self.assertCountEqual(output.rglob('*.pdf'), [original, new])
            self.assertFalse(reports.exists())

    def test_default_listing_does_not_create_output_files(self):
        day = date(2026, 10, 9)
        with simulated_run(task(1)) as (client, output):
            self.assertEqual(auvo.run(client, day, day, output, list_only=True), 0)
            self.assertEqual(list(output.iterdir()), [])

    def test_reads_history_once_and_recognizes_new_owner_before_migration(self):
        first, second = task(1), task(2)
        second.update(customerDescription=first['customerDescription'], checkOutDate='2026-10-10')
        with (
            simulated_run(first, second) as (client, output),
            patch('baixar_os.recorded_owners', wraps=auvo.recorded_owners) as history,
        ):
            base = auvo.pdf_path(output, first)
            reports = output / 'relatorios'
            reports.mkdir()
            (reports / 'old.csv').write_text(f'os_id;arquivo;resultado\n2;{base};baixado\n', encoding='utf-8')

            def download(item, path, overwrite=False):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(PDF)
                return True

            with patch.object(client, 'download_pdf', side_effect=download):
                result = auvo.run(client, date(2026, 10, 9), date(2026, 10, 10), output, date_reference='conclusao')
            self.assertEqual(result, 0)
            self.assertEqual(base.read_bytes(), PDF)
            self.assertEqual((output / '2026/O.S_10-10' / base.name).read_bytes(), PDF)
            history.assert_called_once_with(output)

    def test_corrected_metadata_migrates_provisional_pdf_without_downloading(self):
        item = task(1, '2026-11-24')
        with simulated_run(item) as (client, output), patch.object(client, 'download_pdf') as download:
            previous = output / '2026/O.S_24-11/OS_1_PENDENTE_NOMENCLATURA.pdf'
            previous.parent.mkdir(parents=True)
            previous.write_bytes(PDF)
            self.assertEqual(auvo.run(client, NOV_24, NOV_24, output, date_reference='conclusao'), 0)
            renamed = previous.with_name('O.S 1001 24.11.pdf')
            self.assertEqual(renamed.read_bytes(), PDF)
            self.assertFalse(previous.exists())
            download.assert_not_called()

    def test_completion_day_includes_task_started_on_previous_day(self):
        item = task(900001, '2026-11-23')
        item.update(customerDescription='1234-1100001-Escola Jardim',
                    checkInDate='2026-11-23T16:24:42', checkOutDate='2026-11-24T12:09:49')
        responses = [Response(b'<html>Relatorio</html>'),
                     json_response({'url': 'https://example.com/report.pdf'}), Response(PDF)]
        with simulated_run(item) as (client, output), patch.object(client.web_http, 'open', side_effect=responses):
            self.assertEqual(auvo.run(client, NOV_24, NOV_24, output, date_reference='conclusao',
                                      report_csv=True), 0)
            path = output / '2026/O.S_24-11/O.S 1234 23.11.pdf'
            self.assertEqual(path.read_bytes(), PDF)
            row, = report_rows(output)
            self.assertEqual(row['criterio_periodo'], 'conclusao')
            self.assertEqual(row['data_agendada'], '23/11/2026')
            self.assertEqual(row['data_conclusao'], '24/11/2026')

    def test_outside_period_is_logged_and_missing_reference_date_is_an_error(self):
        outside = task(1, '2026-11-23')
        invalid = task(2, '2026-11-24')
        invalid['checkOutDate'] = None
        with simulated_run(outside, invalid) as (client, output), patch.object(client, 'download_pdf') as download:
            self.assertEqual(auvo.run(client, NOV_24, NOV_24, output, date_reference='conclusao',
                                      report_csv=True), 1)
            download.assert_not_called()
            rows = report_rows(output)
            self.assertEqual([r['resultado'] for r in rows], ['fora_periodo', 'erro'])
            self.assertTrue(rows[0]['observacao'])

    def test_naming_failure_still_downloads_selected_os_with_pending_label(self):
        item = task(123, '2026-11-24')
        item.update(customerDescription='Cliente de cadastro diferente', checkInDate=None)
        responses = [Response(b'<html>Relatorio</html>'),
                     json_response({'url': 'https://example.com/report.pdf'}), Response(PDF)]
        with simulated_run(item) as (client, output), patch.object(client.web_http, 'open', side_effect=responses):
            self.assertEqual(auvo.run(client, NOV_24, NOV_24, output, date_reference='conclusao',
                                      report_csv=True), 0)
            self.assertEqual((output / '2026/O.S_24-11/OS_123_PENDENTE_NOMENCLATURA.pdf').read_bytes(), PDF)
            row, = report_rows(output)
            self.assertEqual(row['resultado'], 'baixado')
            self.assertTrue(row['observacao'])

    def test_union_keeps_scheduled_day_even_if_completion_is_later(self):
        item = task(1, '2026-11-24')
        item['checkOutDate'] = '2026-11-25T10:00:00'
        with simulated_run(item) as (client, output):
            result = auvo.run(
                client, NOV_24, NOV_24, output, date_reference='agendamento-ou-conclusao', list_only=True,
                report_csv=True,
            )
            self.assertEqual(result, 0)
            row, = report_rows(output, 'consulta')
            self.assertEqual(row['resultado'], 'listado')
            self.assertIn('O.S_24-11', row['arquivo'])

    def test_incomplete_query_logs_failure_without_saving_partial_results(self):
        def incomplete():
            yield task()
            raise auvo.AuvoError('Consulta incompleta.')

        with simulated_run() as (client, output), patch.object(client, 'download_pdf') as download:
            client.iter_tasks.return_value = incomplete()
            self.assertEqual(auvo.run(client, date(2026, 10, 9), date(2026, 10, 19), output, report_csv=True), 1)
            download.assert_not_called()
            row, = report_rows(output)
            self.assertEqual(row['resultado'], 'erro')
            self.assertEqual(row['erro'], 'Consulta incompleta.')

    def test_cli_uses_completion_as_default(self):
        with (
            patch('baixar_os.load_credentials', return_value=('key', 'secret')),
            patch('baixar_os.run', return_value=0) as run,
        ):
            self.assertEqual(auvo.main(['--inicio', '24/11/2026', '--fim', '24/11/2026']), 0)
            self.assertEqual(run.call_args.kwargs['date_reference'], 'conclusao')
            self.assertFalse(run.call_args.kwargs['report_csv'])

    def test_irregular_client_names_reach_native_pdf_download_and_save(self):
        first, second = task(123), task(456)
        first['customerDescription'] = '?1013-1100013-Escola Horizonte - Ala Norte'
        second['customerDescription'] = 'SECRETARIA DE EDUCAÇÃO'
        responses = []
        for _ in range(2):
            responses.extend([Response(b'<html>Relatorio</html>'),
                              json_response({'url': 'https://example.com/report.pdf'}), Response(PDF)])
        with (
            simulated_run(first, second) as (client, output),
            patch.object(client.web_http, 'open', side_effect=responses),
        ):
            self.assertEqual(auvo.run(client, date(2026, 10, 9), date(2026, 10, 19), output), 0)
            self.assertEqual((output / '2026/O.S_09-10/O.S 1013 09.10.pdf').read_bytes(), PDF)
            self.assertEqual((output / '2026/O.S_09-10/O.S SEC 09.10 (OS 456).pdf').read_bytes(), PDF)
            self.assertEqual(auvo.run(client, date(2026, 10, 9), date(2026, 10, 19), output), 0)
            self.assertEqual(len(list(output.glob('**/*.pdf'))), 2)

    def test_filters_scheduled_date_inclusively_and_records_partial_failure(self):
        items = [task(1), task(2, '2026-10-19'), task(3, '2026-10-20'), task(4)]

        def download(item, path, overwrite=False):
            if item['taskID'] == 2:
                raise auvo.AuvoError('Falha de rede.')
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(PDF)
            return True

        with simulated_run(*items) as (client, output), patch.object(client, 'download_pdf', side_effect=download):
            result = auvo.run(client, date(2026, 10, 9), date(2026, 10, 19), output, report_csv=True)
            self.assertEqual(result, 1)
            self.assertTrue((output / '2026/O.S_09-10/O.S 1004 09.10.pdf').exists())
            self.assertFalse((output / '2026/O.S_20-10/O.S 1003 20.10.pdf').exists())
            rows = report_rows(output)
            self.assertEqual([r['resultado'] for r in rows], ['baixado', 'erro', 'fora_periodo', 'baixado'])

    def test_legacy_pdf_is_renamed_without_redownloading_and_is_resumable(self):
        with simulated_run(task(1)) as (client, output), patch.object(client, 'download_pdf') as download:
            legacy = output / '2026/O.S_09-10/OS_1.pdf'
            legacy.parent.mkdir(parents=True)
            legacy.write_bytes(PDF)
            self.assertEqual(auvo.run(client, date(2026, 10, 9), date(2026, 10, 19), output, report_csv=True), 0)
            renamed = legacy.with_name('O.S 1001 09.10.pdf')
            self.assertEqual(renamed.read_bytes(), PDF)
            self.assertFalse(legacy.exists())
            download.assert_not_called()
            paths = auvo.plan_pdf_paths(output, [task(1)])
            self.assertEqual(paths['1'], renamed)
            row, = report_rows(output)
            self.assertEqual(row['resultado'], 'renomeado')
            self.assertEqual(row['unidade'], '1001')
            self.assertEqual(row['data_inicio'], '09/10/2026')

    def test_listing_does_not_rename_existing_files(self):
        with simulated_run(task(1)) as (client, output), patch.object(client, 'download_pdf') as download:
            legacy = output / '2026/O.S_09-10/OS_1.pdf'
            legacy.parent.mkdir(parents=True)
            legacy.write_bytes(PDF)
            self.assertEqual(auvo.run(client, date(2026, 10, 9), date(2026, 10, 19), output, list_only=True), 0)
            self.assertTrue(legacy.exists())
            download.assert_not_called()

    def test_legacy_refresh_failure_keeps_identity_for_next_run(self):
        with simulated_run(task(1)) as (client, output):
            legacy = output / '2026/O.S_09-10/OS_1.pdf'
            legacy.parent.mkdir(parents=True)
            legacy.write_bytes(PDF)
            with patch.object(client, 'download_pdf', side_effect=auvo.AuvoError('Falha de conexão.')):
                self.assertEqual(auvo.run(client, date(2026, 10, 9), date(2026, 10, 19), output, overwrite=True), 1)
            renamed = legacy.with_name('O.S 1001 09.10.pdf')
            self.assertEqual(renamed.read_bytes(), PDF)
            self.assertEqual(auvo.plan_pdf_paths(output, [task(1)])['1'], renamed)
            self.assertEqual(auvo.run(client, date(2026, 10, 9), date(2026, 10, 19), output), 0)
            self.assertEqual(list(output.glob('**/*.pdf')), [renamed])

    def test_limit_does_not_download_more_than_requested(self):
        with (
            simulated_run(task(1), task(2)) as (client, output),
            patch.object(client, 'download_pdf', return_value=True) as download,
        ):
            self.assertEqual(auvo.run(client, date(2026, 10, 9), date(2026, 10, 19), output, limit=1,
                                      report_csv=True), 0)
            self.assertEqual(download.call_count, 1)
            rows = report_rows(output)
            self.assertEqual([row['resultado'] for row in rows], ['baixado', 'limite'])
            self.assertTrue(rows[1]['arquivo'])

    def test_inverted_dates_fail_before_authentication(self):
        with patch('baixar_os.load_credentials') as credentials, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(auvo.main(['--inicio', '19/10/2026', '--fim', '09/10/2026']), 2)
            credentials.assert_not_called()


if __name__ == '__main__':
    unittest.main()
