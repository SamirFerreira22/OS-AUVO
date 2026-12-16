<h1 align="center">OS Auvo</h1>

<p align="center">Consulte ordens de serviço finalizadas manualmente no Auvo, baixe os PDFs originais e exporte os resultados em CSV.</p>

<p align="center">
  <a href="#como-usar">Como usar</a> ·
  <a href="#como-funciona">Como funciona</a> ·
  <a href="#desenvolvimento">Desenvolvimento</a>
</p>

<p align="center">
  <img src="assets/os-auvo-screenshot.svg" width="960" alt="Tela de consulta do OS Auvo com filtro por data de conclusão, cinco ordens fictícias e botões para baixar PDFs e exportar CSV">
</p>

## Como usar

Você precisa de Windows 10 ou 11 de 64 bits, internet e as credenciais de integração do Auvo. O pacote vem com o aplicativo, o WebView2 e o arquivo `.env` pronto para preencher.

1. Na [página de versões do OS Auvo](https://github.com/SamirFerreira22/OS-AUVO-TOOL/releases), baixe **OS_Auvo-Windows-x64.zip** e escolha **Extrair Tudo**.
2. Abra a pasta **OS_Auvo** que foi extraída. Abra o arquivo **.env** com o Bloco de Notas, cole os valores de `API_KEY` e `TOKEN` do menu **Integração** do Auvo depois dos sinais de igual e salve.
3. Dê dois cliques em **OS_Auvo.exe**, o arquivo com o ícone roxo do Auvo. Escolha o período e clique em **Consultar**.

Marque as ordens e use **Baixar PDFs** ou **Exportar CSV**. Se nenhuma ordem estiver marcada, a ação inclui todos os resultados filtrados, em todas as páginas.

Consultas e downloads têm os relatórios CSV desativados por padrão. Para gravá-los durante a sessão, abra **Ajuda (?)** e marque **Salvar relatórios de consulta e download nesta sessão**. Os erros aparecem na tela e você pode usar **Exportar CSV** a qualquer momento.

## Como funciona

- O período inclui as duas datas. O padrão é a **conclusão** do atendimento. Também é possível consultar por **agendamento** ou por **agendamento ou conclusão**.
- Os PDFs ficam em `downloads/AAAA/O.S_DD-MM/` conforme a data de referência. O nome usa a unidade e a data de início do atendimento. Quando faltam esses dados, o arquivo recebe um nome provisório com o número da O.S.
- A ferramenta preserva PDFs válidos já baixados. O índice `.os_auvo_pdfs.sqlite3` guarda a associação entre cada arquivo e sua O.S. Mantenha esse índice junto dos PDFs ao mudar a pasta de destino.
- Ao usar **Baixar PDFs** pela primeira vez em cada pasta de destino, a ferramenta importa para o índice as associações que consegue recuperar dos CSVs antigos. Mantenha os CSVs na subpasta `relatorios` até essa primeira operação. Depois, você pode arquivá-los ou excluir os que já dispensar.

## Desenvolvimento

- [Downloader e cliente Auvo](baixar_os.py) · [Aplicativo Windows](desktop.py) · [Interface](ui/index.html)
- [Testes do downloader](tests/test_baixar_os.py) · [Testes do aplicativo](tests/test_desktop.py)

Execute os testes com dados simulados na raiz do projeto.

```powershell
python -m unittest discover -v
```

Para gerar `OS_Auvo.exe`, instale o Python 3.14 no Windows e abra a pasta do projeto no PowerShell.

1. Se você baixou o repositório como ZIP, clique com o botão direito no arquivo e escolha **Extrair Tudo**.
2. No Explorador de Arquivos, entre na pasta que contém `README.md` e `desktop.py`. Clique na barra de endereço e copie o caminho completo.
3. Abra o **Windows PowerShell** pelo menu Iniciar. Cole o comando abaixo, substitua o caminho de exemplo pelo caminho copiado e pressione Enter. Mantenha as aspas, especialmente se o caminho tiver espaços.

```powershell
Set-Location -LiteralPath 'C:\Users\SeuNome\Downloads\OS-AUVO-TOOL-develop'
Get-ChildItem -Name README.md, desktop.py
```

Quando os dois nomes aparecerem, cole os comandos a seguir no mesmo PowerShell. O `OS_Auvo.exe` será gerado nessa pasta, onde também deve ficar o `.env`.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt pyinstaller
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --onefile --windowed --distpath . --name OS_Auvo --icon ui/auvo.ico --add-data "ui:ui" desktop.py
```

Para abrir a interface direto do código após instalar as dependências, execute [OS_Auvo.bat](OS_Auvo.bat).

Para gerar o ZIP de distribuição após compilar o executável, rode `python scripts/empacotar.py` na raiz. O script baixa o WebView2 x64 da Microsoft e gera `build/OS_Auvo-Windows-x64.zip`. O GitHub Actions disponibiliza esse pacote nos artefatos e o anexa quando uma versão é publicada.

Para usar o terminal, abra [baixar_os.bat](baixar_os.bat) ou execute o script com Python 3.10 ou superior. Use um `.env` ao lado do script.

```powershell
python baixar_os.py --inicio 01/02/2026 --fim 07/02/2026 --listar
python baixar_os.py --help
```

Use o mesmo comando sem `--listar` para baixar os PDFs.
Acrescente `--relatorio` para salvar um CSV de consulta ou de execução na subpasta `relatorios`.
