"""Gera o ZIP portátil a partir do executável compilado na raiz."""

import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
WEBVIEW2_CATALOG = 'https://developer.microsoft.com/microsoft-edge/api/webview2'


def main():
    executable = ROOT / 'OS_Auvo.exe'
    if not executable.is_file():
        raise SystemExit('Compile OS_Auvo.exe antes de gerar o pacote portátil.')

    with urlopen(WEBVIEW2_CATALOG, timeout=60) as response:
        versions = json.load(response)
    latest = max(versions, key=lambda release: tuple(map(int, release['version'].split('.'))))
    url = next(build['url'] for build in latest['builds'] if build['architecture'] == 'x64')
    source = urlsplit(url)
    if source.scheme != 'https' or not (source.hostname or '').endswith('.delivery.mp.microsoft.com'):
        raise SystemExit('O catálogo retornou um endereço inesperado para o WebView2.')

    output = ROOT / 'build' / 'OS_Auvo-Windows-x64.zip'
    output.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        work = Path(folder)
        cabinet = work / 'WebView2.cab'
        print(f'Baixando WebView2 x64 {latest["version"]} da Microsoft...', flush=True)
        with urlopen(url, timeout=120) as response, cabinet.open('wb') as stream:
            shutil.copyfileobj(response, stream)
        extracted = work / 'runtime'
        extracted.mkdir()
        expand = Path(os.environ['SystemRoot']) / 'System32' / 'expand.exe'
        subprocess.run([str(expand), str(cabinet), '-F:*', str(extracted)],
                       check=True, stdout=subprocess.DEVNULL)
        runtime = next(extracted.rglob('msedgewebview2.exe'), None)
        if runtime is None:
            raise SystemExit('O pacote da Microsoft não contém msedgewebview2.exe.')

        package = work / 'OS_Auvo'
        package.mkdir()
        shutil.move(runtime.parent, package / 'WebView2')
        shutil.copyfile(executable, package / executable.name)
        shutil.copyfile(ROOT / '.env.example', package / '.env')
        archive = shutil.make_archive(str(work / output.stem), 'zip', work, package.name)
        Path(archive).replace(output)
    print(f'Pacote criado em {output}')


if __name__ == '__main__':
    main()
