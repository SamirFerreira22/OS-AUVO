#!/usr/bin/env python3
"""Baixa PDFs originais do Auvo por período e status ManualFinished."""

from __future__ import annotations

import argparse
import csv
import http.client
import http.cookiejar
import json
import os
import re
import socket
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path


ROOT = Path(__file__).resolve().parent
API_BASE = 'https://api.auvo.com.br/v2'
DATE_REFERENCES = ('conclusao', 'agendamento', 'agendamento-ou-conclusao')


class AuvoError(Exception):
    """Erro com mensagem segura para exibição, sem respostas privadas."""


def parse_date(value: str) -> date:
    for fmt in ('%d/%m/%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(value.strip(), fmt).date()
        except ValueError:
            pass
    raise ValueError('Data inválida. Use DD/MM/AAAA, por exemplo 09/10/2026.')


def load_credentials(path: Path) -> tuple[str, str]:
    values = {}
    if path.is_file():
        for number, line in enumerate(path.read_text(encoding='utf-8-sig').splitlines(), 1):
            line = line.strip()
            if not line or line.startswith('#'):
                continue
            if line.startswith('export '):
                line = line[7:].lstrip()
            if '=' not in line:
                raise AuvoError(f'Linha {number} do .env inválida; use NOME=valor.')
            key, value = line.split('=', 1)
            value = value.strip()
            if value.startswith(('"', "'")):
                closing = value.find(value[0], 1)
                if closing < 0 or value[closing + 1:].strip().lstrip('#').strip() and not value[closing + 1:].strip().startswith('#'):
                    raise AuvoError(f'Aspas ou comentário inválidos na linha {number} do .env.')
                value = value[1:closing]
            else:
                value = re.split(r'\s+#', value, maxsplit=1)[0].rstrip()
            values[key.strip()] = value
    # Não expandir $, #, %, barras ou outras sequências de credenciais.
    def get(*names):
        return next((os.environ[n] for n in names if os.environ.get(n)), None) or next(
            (values[n] for n in names if values.get(n)), '')

    key = get('AUVO_API_KEY', 'API_KEY')
    token = get('AUVO_API_TOKEN', 'API_TOKEN', 'TOKEN')
    if not key or not token:
        raise AuvoError('Informe API_KEY e TOKEN no .env ao lado do script (ou AUVO_API_KEY e AUVO_API_TOKEN no ambiente).')
    return key, token


def scheduled_date(task: dict) -> date:
    try:
        return date.fromisoformat(str(task['taskDate']).split('T', 1)[0])
    except (ValueError, KeyError, TypeError):
        raise AuvoError('O.S sem data agendada válida (taskDate).') from None


def task_id(task: dict) -> str:
    value = str(task.get('taskID', ''))
    if not re.fullmatch(r'[1-9][0-9]*', value):
        raise AuvoError('O.S sem identificador numérico válido (taskID).')
    return value


def customer_unit(task: dict) -> str:
    name = task.get('customerDescription')
    name = unicodedata.normalize('NFKC', name) if isinstance(name, str) else ''
    # Ignorar pontuação/marcas antes do código, sem capturar o cadastro longo
    # ou números que apareçam apenas no endereço do cliente.
    match = re.match(r'^[\W_]*([0-9]{4})(?=\D|$)', name)
    if match:
        return match.group(1)
    plain = ''.join(char for char in unicodedata.normalize('NFKD', name)
                    if not unicodedata.combining(char))
    alias = ' '.join(re.findall(r'[a-z0-9]+', plain.casefold()))
    if alias in ('secretaria de educacao', 'sec'):
        return 'SEC'
    if not match:
        raise AuvoError('Nome do cliente sem código de unidade de quatro dígitos ou identificação reconhecida (SEC).')


def start_date(task: dict) -> date:
    try:
        day = date.fromisoformat(str(task['checkInDate']).split('T', 1)[0])
        if day.year == 1:
            raise ValueError()
        return day
    except (ValueError, KeyError, TypeError):
        raise AuvoError('O.S sem data válida no campo Início (checkInDate).') from None


def completion_date(task: dict) -> date:
    try:
        day = date.fromisoformat(str(task['checkOutDate']).split('T', 1)[0])
        if day.year == 1:
            raise ValueError()
        return day
    except (ValueError, KeyError, TypeError):
        raise AuvoError('O.S sem data válida de conclusão (checkOutDate).') from None


def period_day(task: dict, date_reference: str, start: date, end: date) -> date:
    if date_reference == 'agendamento':
        return scheduled_date(task)
    if date_reference == 'conclusao':
        return completion_date(task)
    if date_reference != 'agendamento-ou-conclusao':
        raise AuvoError('Critério de período inválido.')
    available = []
    for reader in (completion_date, scheduled_date):
        try:
            day = reader(task)
        except AuvoError:
            continue
        available.append(day)
        if start <= day <= end:
            return day
    if available:
        return available[0]
    raise AuvoError('O.S sem data válida de agendamento ou conclusão para conferir o período.')


def pdf_path(output: Path, task: dict, *, folder_day: date | None = None) -> Path:
    folder_day = folder_day or scheduled_date(task)
    started = start_date(task)
    identifier = task_id(task)
    unit = customer_unit(task)
    name = f'O.S {unit} {started:%d.%m}.pdf'
    path = output / str(folder_day.year) / folder_day.strftime('O.S_%d-%m') / name
    return identified_path(path, identifier) if unit == 'SEC' else path


def recorded_owners(output: Path) -> dict[Path, str]:
    owners = {}
    for report in sorted((output / 'relatorios').glob('*.csv')):
        try:
            with report.open(encoding='utf-8-sig', newline='') as stream:
                for row in csv.DictReader(stream, delimiter=';'):
                    # A migração já preservou o PDF, mesmo se a atualização
                    # solicitada por --sobrescrever falhou depois dela.
                    migrated_before_error = row.get('resultado') == 'erro' and bool(row.get('arquivo_anterior'))
                    owned = row.get('resultado') in ('baixado', 'existente', 'renomeado') or migrated_before_error
                    if owned and row.get('arquivo') and row.get('os_id'):
                        owners[Path(row['arquivo']).resolve()] = row['os_id']
        except (OSError, UnicodeError, csv.Error):
            # Sem comprovação de identidade, um nome ocupado recebe sufixo.
            continue
    return owners


def identified_path(path: Path, identifier: str) -> Path:
    suffix = f' (OS {identifier})'
    if path.stem.endswith(suffix):
        return path
    return path.with_name(f'{path.stem}{suffix}.pdf')


def plan_pdf_paths(output: Path, tasks: list[dict], *, folder_dates: dict[str, date] | None = None) -> dict[str, Path]:
    bases = {}
    for item in tasks:
        identifier = task_id(item)
        folder_day = folder_dates.get(identifier) if folder_dates is not None else None
        try:
            bases[identifier] = pdf_path(output, item, folder_day=folder_day)
        except AuvoError:
            # Nomenclatura pendente não deve impedir um download já selecionado.
            folder_day = folder_day or scheduled_date(item)
            bases[identifier] = (output / str(folder_day.year) / folder_day.strftime('O.S_%d-%m')
                                 / f'OS_{identifier}_PENDENTE_NOMENCLATURA.pdf')
    counts = Counter(str(p.resolve()).casefold() for p in bases.values())
    owners = recorded_owners(output)
    paths = {}
    for identifier, path in bases.items():
        # Planejar todo o período antes de aplicar --limite evita colisões ocultas.
        duplicate = counts[str(path.resolve()).casefold()] > 1
        other_owner = path.exists() and owners.get(path.resolve()) != identifier
        paths[identifier] = identified_path(path, identifier) if duplicate or other_owner else path
    return paths


def migrate_legacy_pdf(output: Path, task: dict, destination: Path) -> Path | None:
    if destination.exists():
        return None
    identifier = task_id(task)
    candidates = [destination.with_name(f'OS_{identifier}.pdf'),
                  destination.with_name(f'OS_{identifier}_PENDENTE_NOMENCLATURA.pdf')]
    try:
        base = pdf_path(output, task)
    except AuvoError:
        base = None
    if base is not None:
        candidates.extend([base.with_name(f'OS_{identifier}.pdf'),
                           base.with_name(f'OS_{identifier}_PENDENTE_NOMENCLATURA.pdf'),
                           identified_path(base, identifier)])
        if recorded_owners(output).get(base.resolve()) == identifier:
            candidates.append(base)
    for source in candidates:
        if source != destination and source.is_file() and valid_pdf(source):
            try:
                destination.parent.mkdir(parents=True, exist_ok=True)
                # No Windows, rename recusa um destino existente, sem substituir.
                source.rename(destination)
                return source
            except OSError:
                raise AuvoError('Não foi possível renomear o PDF existente. Confira se ele está aberto em outro programa.') from None
    return None


def valid_pdf(path: Path) -> bool:
    try:
        with path.open('rb') as stream:
            if stream.read(5) != b'%PDF-':
                return False
            stream.seek(0, 2)
            size = stream.tell()
            stream.seek(max(0, size - 4096))
            return b'%%EOF' in stream.read()
    except OSError:
        return False


def check_url(url: str, *, auvo_only: bool = False):
    try:
        parts = urllib.parse.urlsplit(url)
        valid = (parts.scheme == 'https' and parts.hostname and not parts.username
                 and not parts.password and parts.port in (None, 443))
        if auvo_only:
            valid = valid and parts.hostname == 'app.auvo.com.br'
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise AuvoError('Endereço de relatório ou download inválido ou não permitido.')
    return parts


def make_request(url: str, *, data=None, headers=None) -> urllib.request.Request:
    check_url(url)
    return urllib.request.Request(url, data=data, headers={'User-Agent': 'AuvoOSDownloader/1.0', **(headers or {})})


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = check_url(newurl)
        old = urllib.parse.urlsplit(req.full_url)
        same_origin = (new.scheme, new.netloc) == (old.scheme, old.netloc)
        if req.has_header('Authorization') and not same_origin:
            raise AuvoError('Redirecionamento da API para outro servidor bloqueado.')
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        if redirected is not None and not same_origin:
            redirected.remove_header('Referer')
        return redirected


class Http:
    def __init__(self):
        self.opener = urllib.request.build_opener(
            SafeRedirect(), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.last_request = 0.0

    def open(self, request, *, timeout=90):
        for attempt in range(4):
            time.sleep(max(0.0, 0.2 - (time.monotonic() - self.last_request)))
            self.last_request = time.monotonic()
            try:
                return self.opener.open(request, timeout=timeout)
            except urllib.error.HTTPError as error:
                code = error.code
                if code == 401:
                    raise  # A API renova o Bearer uma vez; nunca exibir o erro bruto.
                rate_limited = code == 429
                if code == 403:
                    rate_limited = b'rate limit' in error.read(4096).lower()
                retry_after = error.headers.get('Retry-After', '') if error.headers else ''
                error.close()
                if attempt == 3 or not (rate_limited or code in (408, 500, 502, 503, 504)):
                    raise AuvoError(f'Falha HTTP {code} no Auvo ou no download.') from None
                delay = min(30, max(1, int(retry_after))) if retry_after.isdigit() else 2 ** (attempt + 1)
                time.sleep(delay)
            except (urllib.error.URLError, OSError, http.client.HTTPException):
                if attempt == 3:
                    raise AuvoError('Falha de conexão após 4 tentativas. Tente executar novamente.') from None
                time.sleep(2 ** (attempt + 1))
        raise AuvoError('Não foi possível concluir a requisição.')


def read_json(response):
    try:
        with response:
            value = json.loads(response.read().decode('utf-8-sig'))
        # O endpoint web retorna, em algumas versões, JSON dentro de uma string JSON.
        if isinstance(value, str):
            value = json.loads(value)
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, UnicodeError, OSError, http.client.HTTPException):
        raise AuvoError('O Auvo retornou uma resposta JSON inválida ou incompleta.') from None


class AuvoClient:
    def __init__(self, key: str, token: str):
        self.key, self.token = key, token
        self.access_token = ''
        self.api_http = Http()
        self.web_http = Http()  # Nunca recebe o Bearer da API.

    def login(self):
        body = json.dumps({'apiKey': self.key, 'apiToken': self.token}).encode()
        request = make_request(API_BASE + '/login', data=body, headers={'Content-Type': 'application/json'})
        try:
            data = read_json(self.api_http.open(request)).get('result', {})
        except urllib.error.HTTPError as error:
            error.close()
            raise AuvoError('Autenticação recusada. Confira API_KEY e TOKEN.') from None
        if not isinstance(data, dict) or not data.get('authenticated') or not data.get('accessToken'):
            raise AuvoError('Autenticação recusada. Confira API_KEY e TOKEN.')
        self.access_token = data['accessToken']

    def _api(self, path: str, params: dict):
        if not self.access_token:
            self.login()
        url = API_BASE + path + ('?' + urllib.parse.urlencode(params) if params else '')
        for attempt in range(2):
            request = make_request(url, headers={'Authorization': 'Bearer ' + self.access_token})
            try:
                payload = read_json(self.api_http.open(request))
                result = payload.get('result')
                if not isinstance(result, dict):
                    raise AuvoError('Resposta da API sem resultado válido.')
                return result
            except urllib.error.HTTPError as error:
                error.close()
                if attempt == 1:
                    raise AuvoError('Autenticação expirou ou foi recusada mesmo após renovação.') from None
                self.login()

    def iter_tasks(self, start: date, end: date, *, date_reference='agendamento'):
        if date_reference not in DATE_REFERENCES:
            raise AuvoError('Critério de período inválido.')
        query = {'startDate': start.isoformat(), 'endDate': end.isoformat(), 'status': 2}
        if date_reference != 'agendamento':
            # startDate/endDate filtram taskDate na API, não checkOutDate.
            # Usar todo o intervalo histórico aceito pela API, sem janela fixa
            # de dias anteriores, e reduzir pelos registros atualizados desde
            # a véspera. O período de conclusão é conferido localmente.
            query.update(startDate='1753-01-01', endDate='9999-12-31')
            if date_reference == 'conclusao':
                query['dateLastUpdate'] = (start - timedelta(days=1) if start > date.min else start).isoformat()
            # No modo combinado, não restringir por atualização: pode haver
            # O.S agendada no período, mas encerrada/alterada antes dele.
        filters = json.dumps(query)
        seen = set()
        page = 1
        expected_total = None
        while True:
            data = self._api('/tasks', {'paramFilter': filters, 'page': page, 'pageSize': 100, 'order': 'asc'})
            items = data.get('entityList')
            metadata = data.get('pagedSearchReturnData', {})
            total = metadata.get('totalItems') if isinstance(metadata, dict) else None
            if not isinstance(items, list) or type(total) is not int or total < 0:
                raise AuvoError('Resposta da API sem lista ou total de paginação válido.')
            if expected_total is None:
                expected_total = total
            elif total != expected_total:
                raise AuvoError('Consulta alterada durante a paginação: o total de O.S mudou. Execute novamente para conferir todas.')
            previous = len(seen)
            for item in items:
                if not isinstance(item, dict):
                    raise AuvoError('A API retornou um registro de O.S inválido.')
                identifier = task_id(item)
                if identifier not in seen:
                    seen.add(identifier)
                    yield item
            if len(seen) >= total:
                return
            if len(seen) == previous:
                raise AuvoError('Consulta incompleta: a API parou de retornar O.S antes do total informado. Execute novamente.')
            page += 1

    def download_pdf(self, task: dict, path: Path, overwrite: bool = False) -> bool:
        if path.exists() and not overwrite:
            if valid_pdf(path):
                return False
            raise AuvoError('O arquivo existente não parece ser um PDF completo. Use --sobrescrever para substituí-lo.')
        report_url = task.get('taskUrl')
        check_url(report_url, auvo_only=True)
        temporary = None
        try:
            with self.web_http.open(make_request(report_url)) as response:
                final_url = response.geturl()
                parts = check_url(final_url, auvo_only=True)
                html = response.read(20 * 1024 * 1024 + 1)
            if len(html) > 20 * 1024 * 1024:
                raise AuvoError('O HTML do relatório excede o limite de 20 MB.')
            html = html.decode('utf-8-sig')
            match = re.search(r'<html\b[^>]*>(.*)</html>', html, re.I | re.S)
            content = match.group(1) if match else html
            guid = parts.path.rstrip('/').split('/')[-1]
            if not re.fullmatch(r'[A-Za-z0-9_-]+', guid):
                raise AuvoError('Identificador do relatório digital inválido.')
            key = urllib.parse.parse_qs(parts.query).get('chave', [''])[0]
            route = 'https://app.auvo.com.br/informacoes/DownloadPdfOs/' + guid
            form = urllib.parse.urlencode({'htmlContent': content, 'chave': key}).encode()
            request = make_request(route, data=form, headers={
                'Content-Type': 'application/x-www-form-urlencoded',
                'X-Requested-With': 'XMLHttpRequest', 'Referer': final_url})
            data = read_json(self.web_http.open(request))
            download_url = data.get('url')
            if not isinstance(download_url, str) or not download_url:
                raise AuvoError('O Auvo não disponibilizou o endereço do PDF para esta O.S.')
            download_url = urllib.parse.urljoin('https://app.auvo.com.br', download_url)
            check_url(download_url)
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(prefix=path.stem + '_', suffix='.part', dir=path.parent, delete=False) as stream:
                temporary = Path(stream.name)
                # Cookies são limitados ao domínio; sem Authorization nem Referer no PDF.
                with self.web_http.open(make_request(download_url), timeout=120) as response:
                    length = response.headers.get('Content-Length', '')
                    count = 0
                    while chunk := response.read(128 * 1024):
                        stream.write(chunk)
                        count += len(chunk)
                if length.isdigit() and count != int(length):
                    raise AuvoError('Download incompleto: tamanho diferente do informado pelo servidor.')
            if not valid_pdf(temporary):
                raise AuvoError('Download rejeitado: o arquivo não é PDF ou está incompleto.')
            if path.exists() and not overwrite:
                if valid_pdf(path):
                    return False
                raise AuvoError('Já existe um arquivo neste caminho. Use --sobrescrever.')
            os.replace(temporary, path)
            return True
        except urllib.error.HTTPError as error:
            code = error.code
            error.close()
            raise AuvoError(f'Acesso ao relatório digital recusado (HTTP {code}).') from None
        except (OSError, http.client.HTTPException, UnicodeError):
            raise AuvoError('Falha ao ler, baixar ou gravar o PDF. Confira a conexão, o espaço e as permissões da pasta.') from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def run(client: AuvoClient, start: date, end: date, output: Path, *, overwrite=False, list_only=False, limit=None, date_reference='agendamento') -> int:
    if start > end:
        raise AuvoError('A data inicial deve ser anterior ou igual à data final.')
    if date_reference not in DATE_REFERENCES:
        raise AuvoError('Critério de período inválido.')
    counters = dict.fromkeys(('baixado', 'existente', 'renomeado', 'listado', 'erro', 'fora_periodo', 'limite'), 0)
    processed = 0
    selected_total = 0
    consulted_total = 0
    pending_names = 0
    reports = output / 'relatorios'
    reports.mkdir(parents=True, exist_ok=True)
    report = reports / ('execucao_' + datetime.now().strftime('%Y%m%d_%H%M%S_%f') + '.csv')
    print(f'Período: {start:%d/%m/%Y} até {end:%d/%m/%Y} (inclusive). Critério: {date_reference}.')
    if date_reference == 'conclusao':
        print('Consultando histórico por atualização para incluir atendimentos agendados em outros dias...')
    elif date_reference == 'agendamento-ou-conclusao':
        print('Consultando histórico para conferir agendamento e conclusão de cada O.S...')
    print('Filtro: finalizadas manualmente. Modo: ' + ('somente listar.' if list_only else 'baixar PDFs.'))
    try:
        with report.open('w', encoding='utf-8-sig', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=['os_id', 'data_agendada', 'unidade', 'data_inicio', 'data_conclusao',
                                                       'criterio_periodo', 'data_referencia', 'arquivo', 'arquivo_anterior',
                                                       'resultado', 'observacao', 'erro'], delimiter=';')
            writer.writeheader()
            stream.flush()
            try:
                if date_reference == 'agendamento':
                    items = list(client.iter_tasks(start, end))
                else:
                    items = list(client.iter_tasks(start, end, date_reference=date_reference))
                consulted_total = len(items)
                decisions, selected, folder_dates = [], [], {}
                for item in items:
                    try:
                        identifier = task_id(item)
                        day = period_day(item, date_reference, start, end)
                    except AuvoError as exc:
                        decisions.append((item, None, str(exc)))
                        continue
                    decisions.append((item, day, ''))
                    if start <= day <= end:
                        selected.append(item)
                        folder_dates[identifier] = day
                selected_total = len(selected)
                paths = plan_pdf_paths(output, selected, folder_dates=folder_dates)
                print(f'Consulta concluída: {consulted_total} O.S candidatas; {selected_total} no período escolhido.')
                for item, day, selection_error in decisions:
                    row = {'criterio_periodo': date_reference, 'arquivo': '', 'arquivo_anterior': '',
                           'unidade': '', 'observacao': '', 'erro': selection_error}
                    try:
                        row['os_id'] = task_id(item)
                    except AuvoError:
                        row['os_id'] = ''
                    for key, reader in [('data_agendada', scheduled_date), ('data_inicio', start_date),
                                        ('data_conclusao', completion_date)]:
                        try:
                            row[key] = reader(item).strftime('%d/%m/%Y')
                        except AuvoError:
                            row[key] = ''
                    row['data_referencia'] = day.strftime('%d/%m/%Y') if day else ''
                    if selection_error:
                        status = 'erro'
                    elif not start <= day <= end:
                        status = 'fora_periodo'
                        row['observacao'] = f'Data de referência {day:%d/%m/%Y} fora de {start:%d/%m/%Y} a {end:%d/%m/%Y}.'
                    elif limit is not None and processed >= limit:
                        status = 'limite'
                        row['observacao'] = 'Não processada porque o limite solicitado foi atingido.'
                        row['arquivo'] = str(paths[row['os_id']])
                    else:
                        notes = []
                        try:
                            row['unidade'] = customer_unit(item)
                        except AuvoError as exc:
                            notes.append(str(exc))
                        if not row['data_inicio']:
                            notes.append('Início ausente ou inválido; nomenclatura pendente.')
                        row['observacao'] = ' '.join(notes)
                        pending_names += bool(notes)
                        path = paths[row['os_id']]
                        row['arquivo'] = str(path)
                        try:
                            if list_only:
                                status = 'listado'
                            else:
                                previous_path = migrate_legacy_pdf(output, item, path) or ''
                                row['arquivo_anterior'] = str(previous_path)
                                if previous_path and not overwrite:
                                    status = 'renomeado'
                                else:
                                    downloaded = client.download_pdf(item, path, overwrite=overwrite)
                                    status = 'baixado' if downloaded else 'existente'
                        except AuvoError as exc:
                            status, row['erro'] = 'erro', str(exc)
                    counters[status] += 1
                    if status not in ('fora_periodo', 'limite'):
                        processed += 1
                        print(f'[{processed}] O.S {row["os_id"] or "sem ID"} | {row["data_referencia"] or "sem data"} | {status}'
                              + (f' | {Path(row["arquivo"]).name}' if row['arquivo'] else '')
                              + (f' | {row["erro"]}' if row['erro'] else '')
                              + (f' | AVISO: {row["observacao"]}' if row['observacao'] else ''))
                    row['resultado'] = status
                    writer.writerow(row)
                    stream.flush()
            except AuvoError as exc:
                counters['erro'] += 1
                writer.writerow({'resultado': 'erro', 'erro': str(exc)})
                print(f'Falha na consulta: {exc}')
    finally:
        print(f'Relatório da execução: {report.resolve()}')
    print(f'Baixados: {counters["baixado"]} | Já existentes: {counters["existente"]} | Renomeados: {counters["renomeado"]} | Listados: {counters["listado"]} | Erros: {counters["erro"]}')
    print(f'Fora do período: {counters["fora_periodo"]} | Não processadas por limite: {counters["limite"]} | Nomenclatura pendente: {pending_names}')
    if counters['limite']:
        print(f'Execução parcial pelo limite de {limit} O.S. Consulte o CSV para identificar as não processadas.')
    if not selected_total and not counters['erro']:
        print('Nenhuma O.S finalizada manualmente encontrada no período informado.')
    return 1 if counters['erro'] else 0


def positive_int(value):
    try:
        number = int(value)
        if number > 0:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError('Informe um número inteiro maior que zero.')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Baixa PDFs das O.S finalizadas manualmente no Auvo, por conclusão ou outro critério de data.')
    parser.add_argument('--inicio', help='Data inicial inclusiva: DD/MM/AAAA ou AAAA-MM-DD.')
    parser.add_argument('--fim', help='Data final inclusiva: DD/MM/AAAA ou AAAA-MM-DD.')
    parser.add_argument('--data-referencia', choices=DATE_REFERENCES, default='conclusao',
                        help='Data usada no período e nas pastas (padrão: conclusao / checkOutDate).')
    parser.add_argument('--saida', type=Path, default=ROOT / 'downloads', help='Pasta de destino (padrão: downloads ao lado do script).')
    parser.add_argument('--env', type=Path, default=ROOT / '.env', help='Arquivo .env (padrão: ao lado do script).')
    parser.add_argument('--listar', action='store_true', help='Lista as O.S e gera CSV sem baixar PDFs.')
    parser.add_argument('--limite', type=positive_int, help='Processa somente as primeiras N O.S (teste parcial).')
    parser.add_argument('--sobrescrever', action='store_true', help='Baixa novamente e substitui PDFs existentes após validar o novo arquivo.')
    args = parser.parse_args(argv)
    try:
        start = parse_date(args.inicio or input('Data inicial (DD/MM/AAAA): '))
        end = parse_date(args.fim or input('Data final (DD/MM/AAAA): '))
        if start > end:
            raise ValueError('A data inicial deve ser anterior ou igual à data final.')
        credentials = load_credentials(args.env)
        client = AuvoClient(*credentials)
        return run(client, start, end, args.saida.resolve(), overwrite=args.sobrescrever, list_only=args.listar,
                   limit=args.limite, date_reference=args.data_referencia)
    except (ValueError, AuvoError) as exc:
        print(f'Erro: {exc}', file=sys.stderr)
        return 2
    except (EOFError, KeyboardInterrupt):
        print('\nExecução interrompida. Execute novamente para continuar pelos PDFs ainda não baixados.', file=sys.stderr)
        return 130
    except (OSError, http.client.HTTPException):
        print('Erro de acesso a arquivo ou conexão. Confira a conexão e as permissões da pasta.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
