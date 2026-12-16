#!/usr/bin/env python3
"""Baixa PDFs originais do Auvo por período e status ManualFinished."""

import argparse
import csv
import http.client
import http.cookiejar
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from contextlib import closing, contextmanager, nullcontext, suppress
from datetime import date, datetime, timedelta
from itertools import count
from pathlib import Path

ROOT = Path(__file__).resolve().parent
API_BASE = 'https://api.auvo.com.br/v2'
DATE_REFERENCES = ('conclusao', 'agendamento', 'agendamento-ou-conclusao')
PDF_INDEX = '.os_auvo_pdfs.sqlite3'
REPORT_FIELDS = (
    'os_id', 'data_agendada', 'unidade', 'data_inicio', 'data_conclusao',
    'criterio_periodo', 'data_referencia', 'arquivo', 'arquivo_anterior',
    'resultado', 'observacao', 'erro',
)
DATE_FIELDS = {
    'taskDate': ('data_agendada', 'O.S sem data agendada válida (taskDate).'),
    'checkInDate': ('data_inicio', 'O.S sem data válida no campo Início (checkInDate).'),
    'checkOutDate': ('data_conclusao', 'O.S sem data válida de conclusão (checkOutDate).'),
}


class AuvoError(Exception):
    """Erro com mensagem segura para exibição, sem respostas privadas."""


def parse_date(value: str) -> date:
    value = value.strip()
    for fmt in ('%d/%m/%Y', '%Y-%m-%d'):
        with suppress(ValueError):
            return datetime.strptime(value, fmt).date()
    raise ValueError('Data inválida. Use DD/MM/AAAA, por exemplo 09/10/2026.')


def env_value(value: str, number: int) -> str:
    # Preservar os caracteres literais das credenciais, inclusive # entre aspas.
    value = value.strip()
    if not value.startswith(('"', "'")):
        return re.split(r'\s+#', value, maxsplit=1)[0].rstrip()
    literal, closing, tail = value[1:].partition(value[0])
    if not closing or (tail.strip() and not tail.lstrip().startswith('#')):
        raise AuvoError(f'Aspas ou comentário inválidos na linha {number} do .env.')
    return literal


def load_credentials(path: Path) -> tuple[str, str]:
    path = path.absolute()
    try:
        content = path.read_text(encoding='utf-8-sig')
    except FileNotFoundError:
        content = None
    except OSError as exc:
        raise AuvoError(f'Não foi possível ler "{path}". Confira as permissões do arquivo.') from exc
    except UnicodeError as exc:
        raise AuvoError(f'Não foi possível ler "{path}". Salve o arquivo em UTF-8.') from exc

    values = {}
    for number, line in enumerate((content or '').splitlines(), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        key, separator, value = line.removeprefix('export ').partition('=')
        if not separator:
            raise AuvoError(f'Linha {number} do .env inválida; use NOME=valor.')
        values[key.strip()] = env_value(value, number)

    def get(*names: str) -> str:
        for source in (os.environ, values):
            for name in names:
                if value := source.get(name):
                    return value
        return ''

    key = get('AUVO_API_KEY', 'API_KEY')
    token = get('AUVO_API_TOKEN', 'API_TOKEN', 'TOKEN')
    if not key or not token:
        if content is None:
            raise AuvoError(
                f'Arquivo de configuração não encontrado em "{path}". '
                'Crie o arquivo com API_KEY e TOKEN ou defina AUVO_API_KEY e AUVO_API_TOKEN no ambiente.'
            )
        raise AuvoError(
            f'Informe API_KEY e TOKEN em "{path}" ou defina AUVO_API_KEY e AUVO_API_TOKEN no ambiente.'
        )
    return key, token


def task_date(task: dict, field: str) -> date:
    with suppress(ValueError):
        day = date.fromisoformat(str(task.get(field)).partition('T')[0])
        if field == 'taskDate' or day.year != 1:
            return day
    raise AuvoError(DATE_FIELDS[field][1])


def task_id(task: dict) -> str:
    value = str(task.get('taskID', ''))
    if not re.fullmatch(r'[1-9][0-9]*', value):
        raise AuvoError('O.S sem identificador numérico válido (taskID).')
    return value


def customer_unit(task: dict) -> str:
    name = task.get('customerDescription')
    name = unicodedata.normalize('NFKC', name) if isinstance(name, str) else ''
    # Ignorar marcas iniciais sem aceitar o cadastro longo ou números do endereço.
    match = re.match(r'^[\W_]*([0-9]{4})(?=\D|$)', name)
    if match:
        return match.group(1)
    plain = ''.join(char for char in unicodedata.normalize('NFKD', name)
                    if not unicodedata.combining(char))
    alias = ' '.join(re.findall(r'[a-z0-9]+', plain.casefold()))
    if alias in ('secretaria de educacao', 'sec'):
        return 'SEC'
    raise AuvoError('Nome do cliente sem código de unidade de quatro dígitos ou identificação reconhecida (SEC).')


def period_day(task: dict, date_reference: str, start: date, end: date) -> date:
    if date_reference == 'agendamento':
        return task_date(task, 'taskDate')
    if date_reference == 'conclusao':
        return task_date(task, 'checkOutDate')
    if date_reference != 'agendamento-ou-conclusao':
        raise AuvoError('Critério de período inválido.')
    available = []
    for field in ('checkOutDate', 'taskDate'):
        with suppress(AuvoError):
            day = task_date(task, field)
            if start <= day <= end:
                return day
            available.append(day)
    if available:
        return available[0]
    raise AuvoError('O.S sem data válida de agendamento ou conclusão para conferir o período.')


def pdf_folder(output: Path, day: date) -> Path:
    return output / str(day.year) / f'O.S_{day:%d-%m}'


def pdf_path(output: Path, task: dict, *, folder_day: date | None = None) -> Path:
    folder_day = folder_day or task_date(task, 'taskDate')
    started = task_date(task, 'checkInDate')
    identifier = task_id(task)
    unit = customer_unit(task)
    path = pdf_folder(output, folder_day) / f'O.S {unit} {started:%d.%m}.pdf'
    return identified_path(path, identifier) if unit == 'SEC' else path


def has_pdf_owner(row: dict) -> bool:
    # A migração continua válida mesmo se --sobrescrever falhar em seguida.
    status = row.get('resultado')
    migrated = status == 'erro' and row.get('arquivo_anterior')
    return bool(row.get('arquivo') and row.get('os_id') and (
        status in ('baixado', 'existente', 'renomeado') or migrated
    ))


def legacy_owners(output: Path) -> dict[Path, str]:
    owners = {}
    relocated = defaultdict(set)
    for report in sorted((output / 'relatorios').glob('*.csv')):
        # Sem comprovação de identidade, um nome ocupado recebe sufixo.
        with (
            suppress(OSError, UnicodeError, csv.Error),
            report.open(encoding='utf-8-sig', newline='') as stream,
        ):
            for row in csv.DictReader(stream, delimiter=';'):
                if not has_pdf_owner(row):
                    continue
                path = Path(row['arquivo'])
                if path.suffix.lower() != '.pdf':
                    continue
                resolved = path.resolve()
                if resolved.is_relative_to(output):
                    if resolved.is_file():
                        owners[resolved] = row['os_id']
                elif path.is_absolute() and len(path.parts) >= 4:
                    year, day, filename = path.parts[-3:]
                    if re.fullmatch(r'[0-9]{4}', year) and re.fullmatch(r'O\.S_[0-9]{2}-[0-9]{2}', day):
                        local = (output / year / day / filename).resolve()
                        if local.is_relative_to(output) and local.is_file():
                            relocated[local].add(row['os_id'])
    for path, identifiers in relocated.items():
        if len(identifiers) == 1:
            owners.setdefault(path, next(iter(identifiers)))
    return owners


def recorded_owners(output: Path) -> dict[Path, str]:
    root = output.resolve()
    index = root / PDF_INDEX
    if index.exists():
        try:
            with closing(sqlite3.connect(index.as_uri() + '?mode=ro', uri=True)) as db:
                if db.execute('PRAGMA user_version').fetchone()[0]:
                    return {root / path: identifier for path, identifier in
                            db.execute('SELECT caminho, os_id FROM pdfs')}
        except sqlite3.Error:
            raise AuvoError('Não foi possível ler o índice de PDFs da pasta de destino.') from None
    return legacy_owners(root)


@contextmanager
def open_pdf_index(output: Path):
    root = output.resolve()
    index = root / PDF_INDEX
    try:
        root.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(index)) as db:
            with db:
                db.execute('BEGIN IMMEDIATE')
                if not db.execute('PRAGMA user_version').fetchone()[0]:
                    db.execute('CREATE TABLE pdfs (caminho TEXT PRIMARY KEY, os_id TEXT NOT NULL) WITHOUT ROWID')
                    db.executemany('INSERT INTO pdfs VALUES (?, ?)', (
                        (path.relative_to(root).as_posix(), identifier)
                        for path, identifier in legacy_owners(root).items()
                    ))
                    db.execute('PRAGMA user_version = 1')
            yield db
    except sqlite3.Error:
        raise AuvoError('Não foi possível atualizar o índice de PDFs da pasta de destino.') from None


def write_report(output: Path, prefix: str, rows) -> str:
    folder = output / 'relatorios'
    folder.mkdir(parents=True, exist_ok=True)
    report = folder / f'{prefix}_{datetime.now():%Y%m%d_%H%M%S_%f}.csv'
    with report.open('x', encoding='utf-8-sig', newline='') as stream:
        writer = csv.DictWriter(stream, delimiter=';', fieldnames=REPORT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return report.name


def identified_path(path: Path, identifier: str) -> Path:
    suffix = f' (OS {identifier})'
    if path.stem.endswith(suffix):
        return path
    return path.with_name(f'{path.stem}{suffix}.pdf')


def plan_pdf_paths(
    output: Path, tasks: list[dict], *, folder_dates: dict[str, date] | None = None,
    owners: dict[Path, str] | None = None,
) -> dict[str, Path]:
    folder_dates = folder_dates or {}
    bases = {}
    for item in tasks:
        identifier = task_id(item)
        folder_day = folder_dates.get(identifier) or task_date(item, 'taskDate')
        try:
            bases[identifier] = pdf_path(output, item, folder_day=folder_day)
        except AuvoError:
            # Nomenclatura pendente não deve impedir um download já selecionado.
            bases[identifier] = pdf_folder(output, folder_day) / f'OS_{identifier}_PENDENTE_NOMENCLATURA.pdf'
    # Planejar o período inteiro antes de aplicar --limite evita colisões ocultas.
    resolved = {identifier: path.resolve() for identifier, path in bases.items()}
    counts = Counter(str(path).casefold() for path in resolved.values())
    if owners is None:
        owners = recorded_owners(output)
    paths = {}
    for identifier, path in bases.items():
        target = resolved[identifier]
        duplicate = counts[str(target).casefold()] > 1
        other_owner = path.exists() and owners.get(target) != identifier
        paths[identifier] = identified_path(path, identifier) if duplicate or other_owner else path
    return paths


def migrate_legacy_pdf(output: Path, task: dict, destination: Path, owners: dict[Path, str]) -> Path | None:
    if destination.exists():
        return None
    identifier = task_id(task)
    names = (f'OS_{identifier}.pdf', f'OS_{identifier}_PENDENTE_NOMENCLATURA.pdf')
    candidates = [destination.with_name(name) for name in names]
    with suppress(AuvoError):
        base = pdf_path(output, task)
        if base.parent != destination.parent:
            candidates.extend(base.with_name(name) for name in names)
        candidates.append(identified_path(base, identifier))
        if owners.get(base.resolve()) == identifier:
            candidates.append(base)
    for source in candidates:
        if source == destination or not source.is_file() or not valid_pdf(source):
            continue
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            # No Windows, rename recusa um destino existente, sem substituir.
            source.rename(destination)
            return source
        except OSError:
            raise AuvoError(
                'Não foi possível renomear o PDF existente. Confira se ele está aberto em outro programa.'
            ) from None
    return None


def valid_pdf(path: Path) -> bool:
    try:
        with path.open('rb') as stream:
            if stream.read(5) != b'%PDF-':
                return False
            size = stream.seek(0, os.SEEK_END)
            stream.seek(max(0, size - 4096))
            return b'%%EOF' in stream.read()
    except OSError:
        return False


def existing_pdf(path: Path) -> bool:
    if not path.exists():
        return False
    if not valid_pdf(path):
        raise AuvoError('O arquivo existente não parece ser um PDF completo. Use --sobrescrever para substituí-lo.')
    return True


def check_url(url: str, *, auvo_only: bool = False) -> urllib.parse.SplitResult:
    with suppress(ValueError):
        parts = urllib.parse.urlsplit(url if isinstance(url, str) else '')
        if (
            parts.scheme == 'https' and parts.hostname and parts.username is None
            and parts.port in (None, 443) and (not auvo_only or parts.hostname == 'app.auvo.com.br')
        ):
            return parts
    raise AuvoError('Endereço de relatório ou download inválido ou não permitido.')


def make_request(url: str, *, data=None, headers=None, auvo_only=False) -> urllib.request.Request:
    check_url(url, auvo_only=auvo_only)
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
    except (ValueError, OSError, http.client.HTTPException):
        raise AuvoError('O Auvo retornou uma resposta JSON inválida ou incompleta.') from None


def task_filters(start: date, end: date, date_reference: str) -> dict:
    if date_reference not in DATE_REFERENCES:
        raise AuvoError('Critério de período inválido.')
    if date_reference == 'agendamento':
        return {'startDate': start.isoformat(), 'endDate': end.isoformat(), 'status': 2}
    # A API filtra taskDate. A conclusão precisa ser conferida localmente.
    query = {'startDate': '1753-01-01', 'endDate': '9999-12-31', 'status': 2}
    # No modo combinado, uma O.S agendada no período pode ter sido atualizada antes dele.
    if date_reference == 'conclusao':
        previous = start - timedelta(days=1) if start > date.min else start
        query['dateLastUpdate'] = previous.isoformat()
    return query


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
        filters = json.dumps(task_filters(start, end, date_reference))
        seen = set()
        expected_total = None
        for page in count(1):
            data = self._api('/tasks', {'paramFilter': filters, 'page': page, 'pageSize': 100, 'order': 'asc'})
            items = data.get('entityList')
            metadata = data.get('pagedSearchReturnData', {})
            total = metadata.get('totalItems') if isinstance(metadata, dict) else None
            if not isinstance(items, list) or type(total) is not int or total < 0:
                raise AuvoError('Resposta da API sem lista ou total de paginação válido.')
            if expected_total is not None and total != expected_total:
                raise AuvoError(
                    'Consulta alterada durante a paginação: o total de O.S mudou. '
                    'Execute novamente para conferir todas.'
                )
            expected_total = total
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
                raise AuvoError(
                    'Consulta incompleta: a API parou de retornar O.S antes do total informado. Execute novamente.'
                )

    def _pdf_request(self, task: dict) -> urllib.request.Request:
        report = make_request(task.get('taskUrl'), auvo_only=True)
        max_size = 20 * 1024 * 1024
        with self.web_http.open(report) as response:
            final_url = response.geturl()
            parts = check_url(final_url, auvo_only=True)
            html = response.read(max_size + 1)
        if len(html) > max_size:
            raise AuvoError('O HTML do relatório excede o limite de 20 MB.')
        html = html.decode('utf-8-sig')
        match = re.search(r'<html\b[^>]*>(.*)</html>', html, re.I | re.S)
        content = match.group(1) if match else html
        guid = parts.path.rstrip('/').rsplit('/', 1)[-1]
        if not re.fullmatch(r'[A-Za-z0-9_-]+', guid):
            raise AuvoError('Identificador do relatório digital inválido.')
        key = urllib.parse.parse_qs(parts.query).get('chave', [''])[0]
        request = make_request(
            'https://app.auvo.com.br/informacoes/DownloadPdfOs/' + guid,
            data=urllib.parse.urlencode({'htmlContent': content, 'chave': key}).encode(),
            headers={
                'Content-Type': 'application/x-www-form-urlencoded',
                'X-Requested-With': 'XMLHttpRequest',
                'Referer': final_url,
            },
        )
        url = read_json(self.web_http.open(request)).get('url')
        if not isinstance(url, str) or not url:
            raise AuvoError('O Auvo não disponibilizou o endereço do PDF para esta O.S.')
        # O PDF pode vir de outro domínio, sem Authorization nem Referer.
        return make_request(urllib.parse.urljoin('https://app.auvo.com.br', url))

    def download_pdf(self, task: dict, path: Path, overwrite: bool = False) -> bool:
        if not overwrite and existing_pdf(path):
            return False
        temporary = None
        try:
            request = self._pdf_request(task)
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                prefix=path.stem + '_', suffix='.part', dir=path.parent, delete=False,
            ) as stream:
                temporary = Path(stream.name)
                with self.web_http.open(request, timeout=120) as response:
                    length = response.headers.get('Content-Length', '')
                    shutil.copyfileobj(response, stream, length=128 * 1024)
                if length.isdecimal() and stream.tell() != int(length):
                    raise AuvoError('Download incompleto: tamanho diferente do informado pelo servidor.')
            if not valid_pdf(temporary):
                raise AuvoError('Download rejeitado: o arquivo não é PDF ou está incompleto.')
            if not overwrite and existing_pdf(path):
                return False
            temporary.replace(path)
            return True
        except urllib.error.HTTPError as error:
            code = error.code
            error.close()
            raise AuvoError(f'Acesso ao relatório digital recusado (HTTP {code}).') from None
        except (OSError, http.client.HTTPException, UnicodeError):
            raise AuvoError(
                'Falha ao ler, baixar ou gravar o PDF. Confira a conexão, o espaço e as permissões da pasta.'
            ) from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def prepare_tasks(items, start: date, end: date, date_reference: str):
    rows, selected, folder_dates = [], [], {}
    for item in items:
        row = {'criterio_periodo': date_reference}
        rows.append((item, row))
        for field, (column, _) in DATE_FIELDS.items():
            with suppress(AuvoError):
                row[column] = task_date(item, field).strftime('%d/%m/%Y')
        try:
            row['os_id'] = task_id(item)
            day = period_day(item, date_reference, start, end)
        except AuvoError as exc:
            row.update(resultado='erro', erro=str(exc))
            continue

        row['data_referencia'] = day.strftime('%d/%m/%Y')
        if start <= day <= end:
            selected.append(item)
            folder_dates[row['os_id']] = day
        else:
            row['resultado'] = 'fora_periodo'
            row['observacao'] = f'Data de referência {day:%d/%m/%Y} fora de {start:%d/%m/%Y} a {end:%d/%m/%Y}.'
    return rows, selected, folder_dates


def process_task(
    client: AuvoClient, item: dict, row: dict, output: Path, owners: dict[Path, str], *,
    list_only: bool, overwrite: bool,
) -> str:
    notes = []
    try:
        row['unidade'] = customer_unit(item)
    except AuvoError as exc:
        notes.append(str(exc))
    if not row.get('data_inicio'):
        notes.append('Início ausente ou inválido; nomenclatura pendente.')
    row['observacao'] = ' '.join(notes)
    if list_only:
        return 'listado'

    path = row['arquivo']
    try:
        previous = migrate_legacy_pdf(output, item, path, owners)
        if previous:
            row['arquivo_anterior'] = previous
            if not overwrite:
                return 'renomeado'
        downloaded = client.download_pdf(item, path, overwrite=overwrite)
        return 'baixado' if downloaded else 'existente'
    except AuvoError as exc:
        row['erro'] = str(exc)
        return 'erro'


def process_indexed_pdf(client, item, row, output, index, *, overwrite):
    root = output.resolve()
    path = row['arquivo']
    identifier = row['os_id']
    with index:
        # Outra instância pode ter gravado o destino desde o planejamento do lote.
        index.execute('BEGIN IMMEDIATE')
        owners = {}
        candidates = {path}
        with suppress(AuvoError):
            candidates.add(pdf_path(output, item))
        for candidate in candidates:
            resolved = candidate.resolve()
            if resolved.is_relative_to(root):
                match = index.execute('SELECT os_id FROM pdfs WHERE caminho = ?',
                                      (resolved.relative_to(root).as_posix(),)).fetchone()
                if match:
                    owners[resolved] = match[0]
        if path.exists() and owners.get(path.resolve()) != identifier:
            path = identified_path(path, identifier)
            row['arquivo'] = path
        if not path.resolve().is_relative_to(root):
            raise AuvoError('O caminho do PDF aponta para fora da pasta de destino.')
        row['resultado'] = process_task(client, item, row, output, owners, list_only=False, overwrite=overwrite)
        if has_pdf_owner(row):
            previous = row.get('arquivo_anterior')
            if previous and previous.resolve().is_relative_to(root):
                index.execute('DELETE FROM pdfs WHERE caminho = ?', (previous.resolve().relative_to(root).as_posix(),))
            index.execute('INSERT OR REPLACE INTO pdfs VALUES (?, ?)',
                          (path.resolve().relative_to(root).as_posix(), identifier))


def print_progress(number: int, row: dict) -> None:
    parts = [
        f'[{number}] O.S {row.get("os_id", "sem ID")}',
        row.get('data_referencia', 'sem data'),
        row['resultado'],
    ]
    if row.get('arquivo'):
        parts.append(row['arquivo'].name)
    if row.get('erro'):
        parts.append(row['erro'])
    if row.get('observacao'):
        parts.append(f'AVISO: {row["observacao"]}')
    print(' | '.join(parts))


def print_summary(counters: Counter, pending_names: int, limit: int | None) -> None:
    print(
        f'Baixados: {counters["baixado"]} | Já existentes: {counters["existente"]} | '
        f'Renomeados: {counters["renomeado"]} | Listados: {counters["listado"]} | Erros: {counters["erro"]}'
    )
    print(
        f'Fora do período: {counters["fora_periodo"]} | Não processadas por limite: {counters["limite"]} | '
        f'Nomenclatura pendente: {pending_names}'
    )
    if counters['limite']:
        print(f'Execução parcial pelo limite de {limit} O.S.')
    if counters.total() == counters['fora_periodo']:
        print('Nenhuma O.S finalizada manualmente encontrada no período informado.')


def run(
    client: AuvoClient, start: date, end: date, output: Path, *,
    overwrite: bool = False, list_only: bool = False, limit: int | None = None,
    date_reference: str = 'agendamento', report_csv: bool = False,
) -> int:
    if start > end:
        raise AuvoError('A data inicial deve ser anterior ou igual à data final.')
    if date_reference not in DATE_REFERENCES:
        raise AuvoError('Critério de período inválido.')
    counters = Counter()
    processed = pending_names = 0
    print(f'Período: {start:%d/%m/%Y} até {end:%d/%m/%Y} (inclusive). Critério: {date_reference}.')
    if date_reference == 'conclusao':
        print('Consultando histórico por atualização para incluir atendimentos agendados em outros dias...')
    elif date_reference == 'agendamento-ou-conclusao':
        print('Consultando histórico para conferir agendamento e conclusão de cada O.S...')
    print('Filtro: finalizadas manualmente. Modo: ' + ('somente listar.' if list_only else 'baixar PDFs.'))
    completed_rows = []
    try:
        items = client.iter_tasks(start, end, date_reference=date_reference)
        rows, selected, dates = prepare_tasks(items, start, end, date_reference)
    except AuvoError as exc:
        counters['erro'] += 1
        completed_rows.append({'resultado': 'erro', 'erro': str(exc)})
        print(f'Falha na consulta: {exc}')
    else:
        with open_pdf_index(output) if selected and not list_only else nullcontext() as index:
            owners = recorded_owners(output) if selected else {}
            paths = plan_pdf_paths(output, selected, folder_dates=dates, owners=owners)
            print(f'Consulta concluída: {len(rows)} O.S candidatas; {len(selected)} no período escolhido.')
            for item, row in rows:
                if 'resultado' not in row:
                    row['arquivo'] = paths[row['os_id']]
                    if limit is not None and processed >= limit:
                        row['resultado'] = 'limite'
                        row['observacao'] = 'Não processada porque o limite solicitado foi atingido.'
                    elif list_only:
                        row['resultado'] = process_task(
                            client, item, row, output, owners, list_only=True, overwrite=False,
                        )
                    else:
                        process_indexed_pdf(client, item, row, output, index, overwrite=overwrite)
                    if row['resultado'] != 'limite':
                        pending_names += bool(row['observacao'])
                status = row['resultado']
                counters[status] += 1
                if status not in ('fora_periodo', 'limite'):
                    processed += 1
                    print_progress(processed, row)
                if report_csv:
                    completed_rows.append(row)
    print_summary(counters, pending_names, limit)
    if report_csv:
        try:
            report = write_report(output, 'consulta' if list_only else 'execucao', completed_rows)
            print(f'Relatório CSV: {(output / "relatorios" / report).resolve()}')
        except (OSError, csv.Error):
            print('Não foi possível salvar o relatório CSV.', file=sys.stderr)
            return 1
    return 1 if counters['erro'] else 0


def positive_int(value: str) -> int:
    with suppress(ValueError):
        number = int(value)
        if number > 0:
            return number
    raise argparse.ArgumentTypeError('Informe um número inteiro maior que zero.')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description='Baixa PDFs das O.S finalizadas manualmente no Auvo, por conclusão ou outro critério de data.'
    )
    parser.add_argument('--inicio', help='Data inicial inclusiva: DD/MM/AAAA ou AAAA-MM-DD.')
    parser.add_argument('--fim', help='Data final inclusiva: DD/MM/AAAA ou AAAA-MM-DD.')
    parser.add_argument('--data-referencia', choices=DATE_REFERENCES, default='conclusao',
                        help='Data usada no período e nas pastas (padrão: conclusao / checkOutDate).')
    parser.add_argument('--saida', type=Path, default=ROOT / 'downloads',
                        help='Pasta de destino (padrão: downloads ao lado do script).')
    parser.add_argument('--env', type=Path, default=ROOT / '.env', help='Arquivo .env (padrão: ao lado do script).')
    parser.add_argument('--listar', action='store_true', help='Lista as O.S sem baixar PDFs.')
    parser.add_argument('--relatorio', action='store_true', help='Salva um CSV com os resultados em relatorios.')
    parser.add_argument('--limite', type=positive_int, help='Processa somente as primeiras N O.S (teste parcial).')
    parser.add_argument('--sobrescrever', action='store_true',
                        help='Baixa novamente e substitui PDFs existentes após validar o novo arquivo.')
    args = parser.parse_args(argv)
    try:
        start = parse_date(args.inicio or input('Data inicial (DD/MM/AAAA): '))
        end = parse_date(args.fim or input('Data final (DD/MM/AAAA): '))
        if start > end:
            raise ValueError('A data inicial deve ser anterior ou igual à data final.')
        client = AuvoClient(*load_credentials(args.env))
        return run(
            client, start, end, args.saida.resolve(), overwrite=args.sobrescrever,
            list_only=args.listar, limit=args.limite, date_reference=args.data_referencia, report_csv=args.relatorio,
        )
    except (ValueError, AuvoError) as exc:
        print(f'Erro: {exc}', file=sys.stderr)
        return 2
    except (EOFError, KeyboardInterrupt):
        print('\nExecução interrompida. Execute novamente para continuar pelos PDFs ainda não baixados.',
              file=sys.stderr)
        return 130
    except (OSError, http.client.HTTPException):
        print('Erro de acesso a arquivo ou conexão. Confira a conexão e as permissões da pasta.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
