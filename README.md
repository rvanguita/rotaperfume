# Rota do Perfume — Execução Local

Implementação **100% local** do lakehouse, do modelo de propensão de compra, do dashboard e
do fluxo de feedback comercial. Nenhum comando acessa o Databricks ou qualquer outro serviço
de nuvem. Hospedado em
[github.com/rvanguita/rotaperfume](https://github.com/rvanguita/rotaperfume).

## Início rápido

```bash
make bootstrap   # instala o ambiente Python 3.12 travado (uv sync)
make pipeline    # reconstrói o DuckDB, as features de ML, o modelo e a fila
make test        # roda a suíte de testes
make check       # pipeline + validação + testes + lint (rode antes de entregar)
make app         # sobe o dashboard Streamlit localmente
```

## Estrutura do projeto

| Caminho | Conteúdo |
| --- | --- |
| `src/rota_perfume/` | O pacote: `pipeline`, `raw`, `transforms`, `features`, `model`, `queue`, `forecast`, `forecast_analysis`, `assistant`, `writeback`, `metadata`, `cli`. |
| `app.py` | O dashboard Streamlit (todas as páginas em um módulo). |
| `config/assistants.json` | Perguntas curadas e SQL do assistente. |
| `data/crm/`, `data/erp/` | Fixtures CSV de origem (anomalias intencionais preservadas). |
| `docker/`, `docker-compose.yml` | Runtime em container para o `make run`. |
| `docs/` | `execution-report.md` e o relatório `forecast-analysis.*`. |
| `tests/` | Testes de pipeline, contrato de dados, previsão, app e segurança. |
| `var/` | Gerado: lakehouse DuckDB, cópias em `var/raw/`, registro do MLflow (fora do Git). |

## Arquitetura

![Arquitetura do projeto: fluxo medalhão bronze → silver → gold com os consumidores, e a esteira de 17 tarefas do rota pipeline](docs/arquitetura.svg)

```
┌────────────────── rota pipeline · make pipeline / 1º start do container · 17 tarefas ──────────────────┐
│                                                                                                        │
│  data/{crm,erp}/*.csv ──► var/raw ──► bronze ──► silver ──► gold ──► forecast_faturamento              │
│                                                    │                                                   │
│                                                    ├──► ml_features ──► ml_modelo ──► ml_fila          │
│                                                    │                                                   │
│                                                    └──► auditoria_de_metadado (exige COMMENT)          │
│                                                                                                        │
└───────────────────┬────────────────────────────────────────────────────────────────────────────────────┘
                    │ manual · fora do make check:  rota forecast-analysis
              ┌─────▼────────────────────────────────────────┐
              │  gold.forecast_faturamento_avancado_*        │
              │  docs/forecast-analysis.{md,html,json}       │
              └──────────────────────────────────────────────┘

  grava tudo em  var/lakehouse_rotaperfume.duckdb   ·   var/mlflow.db + var/mlruns/  (MLflow)

  MLflow registry ──modelo propensao_compra@prod──► gold.fila_semanal ◄──── Streamlit :8501 dashboard
                                                                                               │
                        gold.* (DuckDB)  ──leitura─────────────────────────────────────────────┘

  aba "Acompanhamento" ──write-back──► gold.retorno_ligacao ──► gold.fila_semanal_status  (ainda não entra no treino)
  aba "Perguntar" ──pergunta livre──► Ollama :11434 (opcional)

  make check = pipeline → validação → pytest → ruff   ·   CI (GitHub Actions) em cada PR p/ main
```

Os CSVs de origem entram como **bronze** (cópia crua), ganham contratos no **silver** e são
servidos no **gold** (dimensões, `fato_vendas`, marts e views). Sobre o gold rodam o modelo
de propensão + a fila semanal, a previsão de faturamento, o assistente curado e o dashboard
Streamlit — tudo em DuckDB local, sem nuvem. O `rota pipeline` executa as 17 tarefas nessa
ordem e termina na auditoria de metadados, que falha se um objeto `gold` ficar sem `COMMENT`,
ou uma coluna das 31 tabelas e views do contrato de metadados. O bloco acima resume os
componentes e as portas (`:8501` Streamlit, `:11434` Ollama opcional). A página
**Acompanhamento** grava o desfecho das ligações em `gold.retorno_ligacao`, e a view
`gold.fila_semanal_status` mostra o último desfecho de cada contato da fila.

## O pipeline

O pipeline lê os CSVs em `data`, copia-os para `var/raw` e cria
`var/lakehouse_rotaperfume.duckdb`. Ele segue a arquitetura medalhão **bronze → silver →
gold**: o bronze preserva os dados de origem, o silver aplica os contratos e o gold serve
os usuários. Os totais de controle são 313.551 linhas de origem, 3.000 clientes após a
deduplicação, 191.080 linhas de fato e R$ 102.303.828,05 de receita líquida.

Para rodar um único estágio, use `uv run rota pipeline --task ml_modelo`. Artefatos e o
registro do MLflow também ficam em `var/`.

## Modelo de propensão e fila semanal

Um modelo local de scikit-learn prioriza os clientes com maior chance de comprar em sete
dias. A **fila semanal** (`gold.fila_semanal`) combina score, carteira atual, motivo e
produto sugerido para os 200 contatos mais quentes, e a página `Acompanhamento` registra o
desfecho de cada ligação. Esse retorno ainda não entra no treino: o alvo do modelo,
`comprou_em_7d`, vem do histórico de pedidos.

## Previsão de faturamento

A previsão **básica** roda no `make pipeline`: seis modelos transparentes de série
temporal com backtest de origem móvel, seleção por menor WAPE e intervalos empíricos,
materializados em `gold.forecast_faturamento_*`.

`uv run rota forecast-analysis` (ou `make forecast-analysis`) constrói uma **previsão
avançada de três meses no nível de cientista de dados**: um conjunto maior de modelos
(incluindo uma regressão Ridge sobre regressores de calendário e de pipeline de CRM), um
backtest de origem móvel com intervalos conformais, um teste de Diebold–Mariano do modelo
selecionado contra cada rival, uma curva de calibração dos intervalos, uma análise
exploratória, cenários, oito tabelas `gold.forecast_faturamento_avancado_*` e um relatório
em `docs/forecast-analysis.md` com um acompanhante interativo `docs/forecast-analysis.html`
e um payload legível por máquina `docs/forecast-analysis.json`. Ela é separada do
`make check` e não altera as tabelas de produção `gold.forecast_faturamento_*` que o app e
o assistente usam.

## Rodar com Docker

```bash
make run          # docker compose up --build
```

O primeiro start roda o pipeline completo (~30–60 s) e depois serve o dashboard em
`http://localhost:8501`. `var/` é um volume montado, então o lakehouse persiste e os starts
seguintes pulam o pipeline. Use `make stop` (`docker compose down`) para parar. A imagem não
constrói nada contra serviço de nuvem; só o build busca pacotes no PyPI.

O assistente sempre responde às perguntas curadas. Para perguntas livres, inicie o Ollama e,
opcionalmente, baixe o `qwen2.5-coder:3b`; defina `OLLAMA_MODEL` para usar outro modelo.

## O dashboard

- **`Início`** — produtos de dados do projeto, catálogo comercial, canais de venda e
  métricas de cabeçalho do conjunto de dados.
- **`Visão Geral de Vendas`** — resultados realizados de `gold.fato_vendas` com filtros de
  ano, segmento e cidade.
- **`Previsão de Faturamento`** — compara seis modelos transparentes por backtest de origem
  móvel e apresenta a previsão de três meses com intervalos empíricos de 80% e 95% e um
  ranking de modelos auditável.
- **`Análise de Previsão`** — o estudo avançado: KPIs, gráfico de leque com bandas
  conformais, ranking, teste de Diebold–Mariano, calibração dos intervalos, cenários e o
  backtest do modelo selecionado.
- **`Equipe de Vendas`** — desempenho da força de vendas nos últimos 12 meses: atingimento
  de meta por vendedor e por região, receita frente à capacidade de meta, cobertura vs.
  valor por conta, mix de canais e um placar por vendedor, fechando com insights
  automáticos.
- **`Insights Operacionais`** — separa recebíveis vencidos e a vencer, resume o funil de
  CRM, quantifica a receita recente exposta a risco de estoque e prioriza carteiras
  deixadas com vendedores desligados.
- **`Recompra & Insights`** — a curva de recompra acumulada e a curva de recorrência por
  coorte, cada uma como um total em destaque mais uma linha por segmento de cliente, com
  filtros de segmento e de coorte e insights comerciais acionáveis até M+12.
- **`Fila Semanal`** — a prioridade prevista da semana; o score não é receita realizada.
- **`Perguntar`** — perguntas com SQL visível; responde às perguntas curadas e, com o
  Ollama, a perguntas livres.
- **`Acompanhamento`** — quantos contatos da fila foram concluídos e quantos converteram.

As estimativas de receita e conversão da fila usam probabilidades calibradas; os acertos
históricos no top 200 seguem rotulados como resultado de validação, não como previsão.

## Idioma

Todo o texto voltado a pessoas — documentação, docstrings, comentários, o dashboard, o
relatório de previsão, as perguntas curadas e os `COMMENT`s das tabelas gold — está em
português do Brasil. Identificadores de código Python e nomes de função de teste permanecem
em inglês; os identificadores de banco (`receita`, `vendedor`, `pedidos`, …) fazem parte do
contrato de dados e são preservados.

## Antes de entregar

Rode `make check`. Ele reconstrói o pipeline, valida os contratos de dados, roda a suíte de
regressão e confere lint e formatação.

O reset é seguro por padrão: `uv run rota reset` apenas lista os alvos. Use `--confirm` para
remover só os artefatos locais em `var/`.
