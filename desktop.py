"""Interface Windows para a consulta e o download de O.S. do Auvo."""

import argparse
import csv
import os
import re
import subprocess
import sys
from datetime import date, datetime
from functools import wraps
from pathlib import Path
from threading import Lock

import baixar_os as auvo

ROOT = Path(sys.executable).parent if getattr(sys, 'frozen', False) else auvo.ROOT
REFERENCES = dict(done='conclusao', scheduled='agendamento', either='agendamento-ou-conclusao')


def operation(method):
    """Serializa operações e só devolve erros próprios para exibição."""
    @wraps(method)
    def call(self, *args, **kwargs):
        if not self._lock.acquire(blocking=False):
            return {'error': 'Aguarde a operação atual terminar.'}
        try:
            return method(self, *args, **kwargs)
        except auvo.AuvoError as exc:
            return {'error': str(exc)}
        except (ValueError, KeyError, TypeError):
            return {'error': 'Confira o período, o critério e as ordens selecionadas.'}
        except OSError:
            return {'error': 'Confira a conexão e as permissões da pasta de destino.'}
        except Exception:
            return {'error': 'Não foi possível concluir a operação. Tente novamente.'}
        finally:
            self._lock.release()
    return call


class Desktop:
    def __init__(self, env_path=None):
        self._lock = Lock()
        self._env_path = ROOT / '.env' if env_path is None else env_path
        self._output = ROOT / 'downloads'
        self._client = None
        self._items = {}
        self._rows = {}
        self._dates = {}
        self._progress = None

    def progress(self):
        return self._progress

    def _plan(self, output):
        owners = auvo.recorded_owners(output)
        paths = auvo.plan_pdf_paths(output, list(self._items.values()),
                                    folder_dates=self._dates, owners=owners)
        for key, path in paths.items():
            self._rows[key]['arquivo'] = path
        return owners

    def _view(self):
        results = []
        for key, row in self._rows.items():
            unit = row.get('unidade', '')
            name = self._items[key].get('customerDescription')
            name = name.strip() if isinstance(name, str) else ''
            if unit:
                name = re.sub(r'^[\W_]*' + unit + r'(?:\s*[-–]\s*\d{6,})?[\s–-]*',
                              '', name, flags=re.I)
            path = row['arquivo']
            results.append({
                'id': key, 'name': name or ('' if unit else 'Unidade não informada'),
                'unit': unit, 'file': str(path.relative_to(self._output)),
                'saved': auvo.valid_pdf(path), 'note': row.get('observacao', ''),
                'error': row.get('erro', ''),
                'start': row.get('data_inicio'), 'done': row.get('data_conclusao'),
                'scheduled': row.get('data_agendada'),
            })
        return {'rows': results, 'folder': str(self._output)}

    def _report(self, prefix):
        path = self._output / 'relatorios' / f'{prefix}_{datetime.now():%Y%m%d_%H%M%S_%f}.csv'
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    @operation
    def choose_folder(self):
        import webview
        paths = webview.windows[0].create_file_dialog(webview.FileDialog.FOLDER,
            directory=str(self._output if self._output.is_dir() else ROOT), allow_multiple=False)
        if not paths:
            return None
        folder = Path(paths[0]).resolve()
        self._plan(folder)
        self._output = folder
        for row in self._rows.values():
            row.pop('erro', None)
            row.pop('arquivo_anterior', None)
            row['resultado'] = 'listado'
        return self._view()

    @operation
    def query(self, start, end, ref):
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if first > last:
            raise auvo.AuvoError('A data inicial deve ser anterior ou igual à final.')
        criterion = REFERENCES[ref]
        client = auvo.AuvoClient(*auvo.load_credentials(self._env_path))
        candidates = client.iter_tasks(first, last, date_reference=criterion)
        rows, selected, dates = auvo.prepare_tasks(candidates, first, last, criterion)
        output = self._output
        owners = auvo.recorded_owners(output)
        paths = auvo.plan_pdf_paths(output, selected, folder_dates=dates, owners=owners)
        items, records = {}, {}
        report = self._report('consulta')
        with report.open('x', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, delimiter=';', fieldnames=auvo.REPORT_FIELDS)
            writer.writeheader()
            for item, row in rows:
                if 'resultado' not in row:
                    key = row['os_id']
                    row['arquivo'] = paths[key]
                    row['resultado'] = auvo.process_task(client, item, row, output, owners,
                                                         list_only=True, overwrite=False)
                    items[key], records[key] = item, row
                writer.writerow(row)
        self._client, self._items, self._rows, self._dates = client, items, records, dates
        errors = sum(row['resultado'] == 'erro' for _, row in rows)
        return dict(self._view(), errors=errors, report=report.name)

    @operation
    def process(self, ids, download):
        if not ids or not isinstance(download, bool) or not isinstance(ids, list):
            raise auvo.AuvoError('Selecione as ordens que deseja processar.')
        if len(set(ids)) != len(ids) or any(key not in self._rows for key in ids):
            raise auvo.AuvoError('Seleção inválida. Consulte o período novamente.')
        owners = self._plan(self._output)
        report = self._report('execucao' if download else 'selecao')
        failures = 0
        try:
            with report.open('x', encoding='utf-8-sig', newline='') as stream:
                writer = csv.DictWriter(stream, delimiter=';', fieldnames=auvo.REPORT_FIELDS)
                writer.writeheader()
                for number, key in enumerate(ids, 1):
                    row = self._rows[key]
                    if download:
                        self._progress = f'Processando PDF {number} de {len(ids)}'
                        row.pop('erro', None)
                        row.pop('arquivo_anterior', None)
                        row['resultado'] = auvo.process_task(
                            self._client, self._items[key], row, self._output, owners,
                            list_only=False, overwrite=False)
                        auvo.record_owner(owners, row)
                        failures += row['resultado'] == 'erro'
                    writer.writerow(row)
                    stream.flush()
        finally:
            self._progress = None
        return dict(self._view(), errors=failures, report=report.name)


def configure_webview_runtime(settings):
    runtime = ROOT / 'WebView2'
    if not (runtime / 'msedgewebview2.exe').is_file():
        return
    if sys.platform == 'win32' and sys.getwindowsversion().build < 22000:
        # O WebView2 em versão fixa precisa de acesso de leitura para o AppContainer no Windows 10.
        icacls = Path(os.environ['SystemRoot']) / 'System32' / 'icacls.exe'
        subprocess.run([str(icacls), str(runtime), '/grant',
                        '*S-1-15-2-1:(OI)(CI)(RX)', '*S-1-15-2-2:(OI)(CI)(RX)'],
                       check=True, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
    settings['WEBVIEW2_RUNTIME_PATH'] = str(runtime)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env', type=Path, help='Arquivo .env (padrão: ao lado do executável ou script).')
    args = parser.parse_args(argv)

    import webview

    try:
        configure_webview_runtime(webview.settings)
    except (OSError, subprocess.CalledProcessError):
        from ctypes import windll
        windll.user32.MessageBoxW(
            None, 'Não foi possível preparar o WebView2. Extraia o ZIP em uma pasta local '
            'na qual sua conta possa gravar, como Downloads, e abra o OS_Auvo.exe dessa pasta.',
            'OS Auvo', 0x10)
        return 1

    page = Path(__file__).resolve().parent / 'ui' / 'index.html'
    webview.create_window('OS Auvo', page.as_uri(), js_api=Desktop(args.env), width=1280, height=840,
                          min_size=(810, 610), background_color='#F7F6FB', text_select=True)
    webview.start(gui='edgechromium', private_mode=True)


if __name__ == '__main__':
    sys.exit(main())
