# Diretrizes do repositório

## Estrutura do projeto e organização dos módulos

Uma implementação totalmente local que roda a partir da raiz do repositório:
`src/rota_perfume/` contém o pacote (pipeline, features, modelo, previsão, assistente,
write-back), `app.py` é o dashboard Streamlit, `config/assistants.json` configura o
assistente curado e as fixtures CSV ficam em `data/crm/` e `data/erp/`. Os artefatos gerados
(o lakehouse DuckDB, o registro do MLflow, as cópias cruas) vão para `var/`; o relatório de
previsão vai para `docs/`.

## Comandos de desenvolvimento e validação

Rode os comandos do projeto a partir da raiz do repositório:

```bash
uv sync                                # instala o ambiente Python 3.12 travado
make pipeline                          # reconstrói DuckDB, features de ML, modelo e fila
make test                              # roda os testes de dados, assistente e write-back
make app                               # serve o app Streamlit localmente
```

O fluxo local não pode chamar o Databricks.

## Estilo de código e nomenclatura

Todo o texto voltado a pessoas — documentação, docstrings, comentários, a UI do Streamlit
(`app.py`), o relatório `docs/forecast-analysis.*`, as perguntas curadas
(`config/assistants.json`) e os `COMMENT`s das tabelas/colunas `gold` — é escrito em
português do Brasil. Identificadores de código Python (nomes de função e variável) e nomes
de função de teste permanecem em inglês. Preserve os valores de origem em português e os
identificadores de banco que fazem parte do contrato de dados. Use UTF-8, títulos concisos,
blocos de código com a linguagem marcada e quebre a prosa numa largura legível.

Para mudanças em CSV, mantenha os delimitadores por vírgula, a ordem do cabeçalho e a
compatibilidade com CRLF. Não normalize anomalias intencionais como variações de data,
quantidades negativas ou registros quase duplicados.

## Diretrizes de teste

Rode `make pipeline && make test`. Para edições de fixture, faça o parse do CSV completo,
confirme que toda linha bate com a largura do cabeçalho e atualize as contagens fixas nos
testes.

## Diretrizes de commit e pull request

Use commits curtos e no imperativo, como `docs: esclarece validação do silver` ou
`data: estende fixture de visitas do CRM`. Os pull requests devem identificar o dataset ou
a área afetada, listar a validação e apontar mudanças em contagens de linha ou em
identificadores de recurso. Inclua capturas de tela só para mudanças renderizadas no
dashboard ou no app.

## Segurança e configuração

Nunca faça commit de credenciais, tokens, URLs de workspace privado ou `.databrickscfg`.
Trate exemplos de reset, destroy e deploy como potencialmente destrutivos; verifique o
workspace e o profile antes, e nunca adicione aprovação automática.
