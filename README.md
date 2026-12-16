# Baixar O.S finalizadas manualmente do Auvo

O script baixa os **PDFs originais do Auvo**, filtra somente **finalizadas
manualmente** e usa, por padrão, a **data de conclusão do atendimento**
(`checkOutDate`) para o período e para as pastas. As duas datas informadas estão
incluídas. O critério escolhido aparece no terminal e no CSV.

Exemplo: uma O.S agendada e iniciada em 23/11, mas concluída em 24/11, entra na
consulta de **24/11**. A API filtra originalmente pela data agendada, por isso o
script amplia a consulta e confere localmente a conclusão de cada atendimento.

## Como executar no Windows

1. Mantenha o arquivo `.env` nesta pasta com os campos `API_KEY` e `TOKEN`.
   As credenciais já existentes podem ser mantidas. Login (`USER`) e senha
   (`PASSWORD`) não são usados: o acesso é feito pela API.
2. Dê dois cliques em **baixar_os.bat**.
3. Digite a data inicial e a final em **DD/MM/AAAA**.
4. Aguarde o resumo. O programa informa cada O.S baixada, existente ou com erro.

Requer Python **3.10 ou superior**, sem instalação de pacotes adicionais.
O `.bat` procura o launcher `py` e, neste computador, também reconhece o Python
disponibilizado pelo Codex. Se o Python estiver somente no PATH, use o terminal:

```powershell
python baixar_os.py
```

Para informar o período diretamente:

```powershell
python baixar_os.py --inicio 09/10/2026 --fim 19/10/2026
```

Para escolher outro critério:

```powershell
# Conclusão do atendimento (padrão, também no .bat)
python baixar_os.py --inicio 24/11/2026 --fim 24/11/2026 --data-referencia conclusao

# Comportamento anterior: somente a data agendada
python baixar_os.py --inicio 24/11/2026 --fim 24/11/2026 --data-referencia agendamento

# Incluir se a data agendada OU a conclusão estiver no período
python baixar_os.py --inicio 24/11/2026 --fim 24/11/2026 --data-referencia agendamento-ou-conclusao
```

A conclusão corresponde ao término registrado em `checkOutDate`; o filtro
`ManualFinished` continua sendo aplicado. No modo combinado, a pasta usa a
conclusão quando ela está no período; nos demais casos, usa a data agendada.
Quando a data necessária ao critério está ausente ou inválida, a O.S é
registrada como erro para conferência.

Neste computador, se `python` abrir a Microsoft Store ou não estiver configurado:

```powershell
& "$env:USERPROFILE\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" baixar_os.py --inicio 09/10/2026 --fim 19/10/2026
```

## Organização dos arquivos

```text
downloads/
  2026/
    O.S_09-10/
      O.S 1032 09.10.pdf
      ...
    O.S_10-10/
      ...
  relatorios/
    execucao_20261020_....csv
```

O ano evita misturar datas de anos diferentes. O nome do PDF segue
**`O.S <unidade> <dia>.<mês>.pdf`**, por exemplo **`O.S 1012 11.09.pdf`**.
A unidade é o código de quatro dígitos no início de **Nome do cliente**
(`customerDescription`), e a data vem de **Início** (`checkInDate`). A data do
nome pode diferir da pasta, que usa a referência escolhida para o período.
Por exemplo, a O.S 82896948 da unidade 1030, iniciada em 23/11 e concluída em
24/11, fica em `2026/O.S_24-11/O.S 1030 23.11.pdf`.

Pontuação e marcas de formatação antes do código são toleradas: por exemplo,
`?1013-1176660-CE Professora Noêmia Rego` é identificado como unidade **1013**.
**SECRETARIA DE EDUCAÇÃO** é identificada como **SEC**, inclusive com variações
de maiúsculas, acentos e espaços. Nesse caso o nome sempre inclui o número da
O.S: **`O.S SEC 11.09 (OS 123).pdf`**. A data continua vindo do campo Início.

Quando há mais de uma O.S da mesma unidade com o mesmo início dentro da mesma
pasta, cada uma recebe o ID para evitar colisão: `O.S 1012 11.09 (OS 80957810).pdf`.
Se um nome já pertencer a outra O.S, ele também será diferenciado pelo ID.
Nome do cliente sem código ou identificação reconhecida, ou Início ausente,
geram um nome provisório **`OS_<ID>_PENDENTE_NOMENCLATURA.pdf`**, com aviso no
CSV, para permitir o download mesmo com cadastro incompleto. Pastas de dias sem
PDFs não são criadas.

O CSV abre no Excel e informa ID, data agendada, unidade, início, conclusão,
critério escolhido, data de referência, caminho, resultado, observações e erros.
Toda candidata retornada pela consulta aparece no CSV: inclusive `fora_periodo`
com a justificativa, `limite` para as não processadas pelo limite solicitado,
e `erro` para dados obrigatórios ausentes. Cada execução gera seu próprio CSV;
consultas com `--listar` também são registradas. Preserve os CSVs: eles permitem
conferir a qual O.S pertence um nome que não contém o ID.

## Opções úteis

```powershell
# Consultar o período completo sem baixar os PDFs
python baixar_os.py --inicio 09/10/2026 --fim 19/10/2026 --listar

# Baixar apenas uma O.S para testar (execução parcial)
python baixar_os.py --inicio 09/10/2026 --fim 19/10/2026 --limite 1

# Usar outra pasta de destino
python baixar_os.py --inicio 09/10/2026 --fim 19/10/2026 --saida "D:\Ordens de Servico"

# Atualizar arquivos já baixados, por exemplo após edição da O.S
python baixar_os.py --inicio 09/10/2026 --fim 19/10/2026 --sobrescrever

# Ver todas as opções
python baixar_os.py --help
```

Também aceita datas `AAAA-MM-DD` e `--env caminho\outro.env`. A pasta padrão
`downloads` e o `.env` padrão ficam sempre ao lado do script, mesmo se executado
a partir de outro diretório.

## Repetição, falhas e credenciais

- Uma nova execução pula os PDFs existentes que tenham cabeçalho e final de PDF.
  Para atualizar seus conteúdos no Auvo, use `--sobrescrever`.
- PDFs da versão anterior (`OS_<ID>.pdf`) são renomeados automaticamente ao
  executar novamente o período, sem novo download. A alteração aparece como
  `renomeado` no CSV com o caminho anterior. `--listar` apenas apresenta os nomes
  planejados e não renomeia arquivos.
- Arquivos são baixados primeiro em um temporário `.part`. A substituição só
  acontece depois da verificação básica do PDF. Não é uma validação completa
  da estrutura interna ou de todos os anexos do documento.
- Arquivo existente inválido é preservado e reportado; use `--sobrescrever`
  para tentar substituí-lo com um download válido.
- Falhas individuais não impedem o download das demais O.S. Execute novamente
  com o mesmo período para tentar as pendentes.
- Há até quatro tentativas para conexão e HTTP transitório; o token da API é
  renovado se expirar. Falha durante a transferência é registrada para nova
  execução. Uma consulta incompleta não é apresentada como sucesso.
- No modo conclusão, a consulta cobre o histórico aceito pela API e considera
  os registros alterados desde a véspera do início solicitado. O filtro local
  confere o período exato em `checkOutDate`, incluindo atendimentos agendados
  anteriormente. Se o total mudar entre páginas, a consulta é encerrada com erro
  explícito para evitar apresentar um conjunto parcial como completo.
- A consulta reflete o estado atual do Auvo. Evite alterar ou reagendar O.S
  enquanto o período estiver sendo exportado.
- Não compartilhe `.env`. Credenciais, Bearer e links privados não são escritos
  no terminal nem no CSV. As variáveis de ambiente `AUVO_API_KEY` e
  `AUVO_API_TOKEN` (ou `API_KEY`/`API_TOKEN`/`TOKEN`) têm precedência sobre o arquivo.

Códigos de saída: `0` concluído, `1` falha de consulta/download/arquivo,
`2` configuração ou parâmetros inválidos, `130` interrompido pelo usuário.
`--limite` conclui somente a amostra solicitada, não o período inteiro.

## Testes

```powershell
python -m unittest discover -v
```

Referência do filtro e da paginação:
[Documentação oficial Auvo](https://developer.auvo.com.br/openapi/api-reference/tarefas/retrieve-a-list-of-tasks).
O filtro `paramFilter.status=2` corresponde a `ManualFinished`. O status
`taskStatus=5`, sozinho, não distingue finalização automática de manual.
O PDF segue o botão “Download do PDF” do relatório digital; mudanças nessa
interface do Auvo podem exigir ajuste na rota de geração do arquivo.
