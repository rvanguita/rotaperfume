# Relatório de execução local

Executado em 2026-09-07T12:10:21+00:00.

| Tarefa | Status | Segundos | Resultado |
|---|---:|---:|---|
| `raw_conferencia` | SUCESSO | 0.120 | `{"produtos": 292, "pedidos": 28729, "itens_pedido": 197724, "pagamentos": 27772, "estoque": 8400, "clientes": 3040, "vendedores": 42, "carteira": 3637, "oportunidades": 5979, "visitas": 37936}` |
| `bronze_ingestao` | SUCESSO | 1.045 | `{"produtos": 292, "pedidos": 28729, "itens_pedido": 197724, "pagamentos": 27772, "estoque": 8400, "clientes": 3040, "vendedores": 42, "carteira": 3637, "oportunidades": 5979, "visitas": 37936}` |
| `silver_clientes` | SUCESSO | 0.157 | `—` |
| `silver_pedidos` | SUCESSO | 0.094 | `—` |
| `silver_itens_produtos` | SUCESSO | 0.164 | `—` |
| `silver_crm_financeiro` | SUCESSO | 0.216 | `—` |
| `gold_dimensoes` | SUCESSO | 0.123 | `—` |
| `gold_fato_vendas` | SUCESSO | 0.475 | `—` |
| `gold_marts` | SUCESSO | 0.132 | `—` |
| `testes` | SUCESSO | 0.038 | `{"receita_silver": 102303828.05, "receita_gold": 102303828.05, "cnpj_duplicados": 0, "datas_nulas": 0, "receita_negativa_invalida": 0, "linhas_fato": 191080, "pedidos_orfaos": 0, "clientes_orfaos": 0, "receita_mart": 102303828.05, "cnpj_invalidos": 0}` |
| `metricas_de_negocio` | SUCESSO | 0.621 | `—` |
| `forecast_faturamento` | SUCESSO | 0.273 | `{"modelo": "seasonal_naive_12m", "meses": 3, "previsao_total": 16195935.28, "wape": 10.326071306724762, "mape": 9.847810595694769}` |
| `ml_features` | SUCESSO | 0.358 | `{"treino": 2815, "pontuacao": 2816, "positivos": 285, "taxa_base": 0.10124333925399645}` |
| `ml_modelo` | SUCESSO | 15.857 | `{"versao": "22", "auc": 0.8856106623945886, "lift_top200": 4.099035087719298, "acertos_top200": 83, "brier_score": 0.07007116227391821, "calibration_gap": 0.010518520344400387, "auc_recencia": 0.3577309035889905, "auc_valor": 0.6098391295641147, "auc_atraso": 0.7721113410319739}` |
| `ml_fila` | SUCESSO | 0.157 | `{"contatos": 200, "vendedores": 35, "receita_esperada": 397553.84165870165}` |
| `gold_retorno_ligacao` | SUCESSO | 0.145 | `—` |
| `auditoria_de_metadado` | SUCESSO | 0.038 | `{"objetos_gold": 41, "objetos_sem_comment": 0, "colunas_sem_comment": 0}` |
