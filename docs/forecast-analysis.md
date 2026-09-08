# Previsão de faturamento de três meses — relatório analítico

Gerado em 2026-09-07 11:44 UTC · data de referência 2026-08-31 · histórico 2024-09 → 2026-08 (24 observações mensais).

## 1. Resumo executivo

- **Modelo selecionado:** Decomposição clássica + tendência linear (`decomposition_linear_trend`), escolhido pelo menor WAPE entre os candidatos que passam nos guardrails.
- **Total previsto para três meses:** R$ 17,639,227.02 (R$ 5,604,205.17 / R$ 6,347,885.75 / R$ 5,687,136.09).
- **Acurácia no backtest (selecionado):** WAPE 9.8%, MAPE 8.1%, MASE 0.722, viés -7.0%, cobertura 80% 75.8%.
- **Faixa P05–P95 do total de três meses:** R$ 17,141,392.88 – R$ 21,300,780.04 (bootstrap de resíduos com semente fixa, 5000 amostragens).

> Há apenas 24 observações mensais (dois ciclos sazonais). Trate isto como um insumo de planejamento com incerteza explícita, não como meta de vendas.

## 2. Metodologia

- **Série:** receita líquida mensal de `gold.receita_mensal` (mesma fonte da previsão de produção em `gold.forecast_faturamento_3m`).
- **Modelos:** seis baselines transparentes reaproveitados sem alteração de `rota_perfume.forecast` mais sete adições defensáveis para amostra pequena (seasonal-naive com crescimento, decomposição clássica + tendência linear, Holt amortecido sobre a série dessazonalizada, o método Theta, uma tendência de Fourier com dois harmônicos, um ensemble por mediana do subconjunto robusto e uma regressão Ridge sobre regressores exógenos — tendência linear, dois pares anuais de Fourier, um indicador de mês de pico do setor (abril/junho/outubro), a contagem de dias úteis do mês e o valor de pipeline de CRM aberto no mês anterior).
- **Backtest:** origem móvel com janela expansível, primeira origem em 12 meses, horizontes 1–3 — 33 previsões fora da amostra por modelo, esquema idêntico ao do módulo base.
- **Seleção:** menor WAPE entre os modelos que passam nos guardrails (MASE ≤ 1, |viés| ≤ 12%, cobertura 80% ≥ 50%); recua para o ensemble por mediana e, então, para o seasonal-naive.
- **Comparação de modelos:** um teste de Diebold–Mariano par a par (perda por erro absoluto, variância de longo prazo de Bartlett, correção de amostra pequena de Harvey–Leybourne–Newbold) verifica se a vantagem do modelo selecionado sobre cada rival é estatisticamente real.
- **Intervalos de previsão:** conformal por partição, por horizonte, sobre os resíduos de backtest do modelo selecionado. Com ~10 resíduos por horizonte o nível 95% satura, então a banda de 95% fica perto do pior erro de backtest e a cobertura é aproximada; a tabela de calibração reporta a cobertura empírica em cada nível nominal.

## 3. Receita mensal histórica e crescimento

| Mês | Receita | Var. mensal % | Var. anual % | Média móvel 3m | Soma móvel 12m | Participação nos 12m |
| --- | --- | --- | --- | --- | --- | --- |
| 2024-09-01 | R$ 6,041,869.55 | — | — | — | — | — |
| 2024-10-01 | R$ 4,589,878.21 | -24.0% | — | — | — | — |
| 2024-11-01 | R$ 5,186,834.51 | 13.0% | — | R$ 5,272,860.76 | — | — |
| 2024-12-01 | R$ 2,674,440.99 | -48.4% | — | R$ 4,150,384.57 | — | — |
| 2025-01-01 | R$ 2,348,125.39 | -12.2% | — | R$ 3,403,133.63 | — | — |
| 2025-02-01 | R$ 2,445,912.48 | 4.2% | — | R$ 2,489,492.95 | — | — |
| 2025-03-01 | R$ 3,875,881.79 | 58.5% | — | R$ 2,889,973.22 | — | — |
| 2025-04-01 | R$ 6,242,442.57 | 61.1% | — | R$ 4,188,078.95 | — | — |
| 2025-05-01 | R$ 4,096,394.77 | -34.4% | — | R$ 4,738,239.71 | — | — |
| 2025-06-01 | R$ 5,299,000.47 | 29.4% | — | R$ 5,212,612.60 | — | — |
| 2025-07-01 | R$ 3,404,663.97 | -35.7% | — | R$ 4,266,686.40 | — | — |
| 2025-08-01 | R$ 3,549,829.40 | 4.3% | — | R$ 4,084,497.95 | R$ 49,755,274.10 | 7.1% |
| 2025-09-01 | R$ 4,061,587.27 | 14.4% | -32.8% | R$ 3,672,026.88 | R$ 47,774,991.82 | 8.5% |
| 2025-10-01 | R$ 7,015,776.84 | 72.7% | 52.9% | R$ 4,875,731.17 | R$ 50,200,890.45 | 14.0% |
| 2025-11-01 | R$ 5,118,571.17 | -27.0% | -1.3% | R$ 5,398,645.09 | R$ 50,132,627.11 | 10.2% |
| 2025-12-01 | R$ 2,966,608.50 | -42.0% | 10.9% | R$ 5,033,652.17 | R$ 50,424,794.62 | 5.9% |
| 2026-01-01 | R$ 2,464,039.29 | -16.9% | 4.9% | R$ 3,516,406.32 | R$ 50,540,708.52 | 4.9% |
| 2026-02-01 | R$ 2,847,212.27 | 15.6% | 16.4% | R$ 2,759,286.69 | R$ 50,942,008.31 | 5.6% |
| 2026-03-01 | R$ 4,118,430.21 | 44.6% | 6.3% | R$ 3,143,227.26 | R$ 51,184,556.73 | 8.0% |
| 2026-04-01 | R$ 6,170,660.16 | 49.8% | -1.1% | R$ 4,378,767.55 | R$ 51,112,774.32 | 12.1% |
| 2026-05-01 | R$ 4,277,446.50 | -30.7% | 4.4% | R$ 4,855,512.29 | R$ 51,293,826.05 | 8.3% |
| 2026-06-01 | R$ 5,837,029.95 | 36.5% | 10.2% | R$ 5,428,378.87 | R$ 51,831,855.53 | 11.3% |
| 2026-07-01 | R$ 3,911,944.09 | -33.0% | 14.9% | R$ 4,675,473.51 | R$ 52,339,135.65 | 7.5% |
| 2026-08-01 | R$ 3,759,247.70 | -3.9% | 5.9% | R$ 4,502,740.58 | R$ 52,548,553.95 | 7.2% |

## 4. Estatísticas descritivas da série

| Métrica | Valor | Detalhe |
| --- | --- | --- |
| observacoes | 24.000 | monthly points |
| inicio | — | 2024-09 |
| fim | — | 2026-08 |
| media | R$ 4,262,659.50 | R$/month |
| mediana | R$ 4,078,991.02 | R$/month |
| desvio_padrao | R$ 1,348,393.15 | R$/month |
| coef_variacao | 0.316 | dimensionless |
| minimo | R$ 2,348,125.39 | 2025-01 |
| maximo | R$ 7,015,776.84 | 2025-10 |
| ultimo_valor | R$ 3,759,247.70 | 2026-08 |
| soma_12m | R$ 52,548,553.95 | trailing 12 months |
| soma_12m_anterior | R$ 49,755,274.10 | months 13-24 back |
| crescimento_12m_pct | 5.6% | trailing vs prior 12m |

## 5. Componentes da decomposição sazonal

| Mês | Mês calend. | Observado | Tendência | Sazonal (mult.) | Sazonal (adit.) | Resíduo | Resíduo z | Outlier |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2024-09-01 | 9 | R$ 6,041,869.55 | R$ 3,943,664.06 | 1.231 | R$ 918,281.24 | R$ 1,179,924.25 | 2.43 | sim |
| 2024-10-01 | 10 | R$ 4,589,878.21 | R$ 3,968,448.16 | 1.388 | R$ 1,653,430.68 | R$ -1,032,000.63 | -2.26 | sim |
| 2024-11-01 | 11 | R$ 5,186,834.51 | R$ 3,993,232.25 | 1.237 | R$ 988,637.50 | R$ 204,964.76 | 0.36 | não |
| 2024-12-01 | 12 | R$ 2,674,440.99 | R$ 4,018,016.34 | 0.672 | R$ -1,370,913.50 | R$ 27,338.14 | -0.01 | não |
| 2025-01-01 | 1 | R$ 2,348,125.39 | R$ 4,042,800.44 | 0.569 | R$ -1,819,525.23 | R$ 124,850.18 | 0.19 | não |
| 2025-02-01 | 2 | R$ 2,445,912.48 | R$ 4,067,584.53 | 0.620 | R$ -1,606,368.46 | R$ -15,303.59 | -0.10 | não |
| 2025-03-01 | 3 | R$ 3,875,881.79 | R$ 4,063,761.08 | 0.937 | R$ -263,591.78 | R$ 75,712.49 | 0.09 | não |
| 2025-04-01 | 4 | R$ 6,242,442.57 | R$ 4,082,328.43 | 1.449 | R$ 1,924,127.87 | R$ 235,986.28 | 0.43 | não |
| 2025-05-01 | 5 | R$ 4,096,394.77 | R$ 4,180,563.23 | 0.962 | R$ -157,012.31 | R$ 72,843.85 | 0.08 | não |
| 2025-06-01 | 6 | R$ 5,299,000.47 | R$ 4,189,892.57 | 1.274 | R$ 1,207,025.55 | R$ -97,917.65 | -0.28 | não |
| 2025-07-01 | 7 | R$ 3,404,663.97 | R$ 4,206,895.96 | 0.832 | R$ -723,579.38 | R$ -78,652.62 | -0.24 | não |
| 2025-08-01 | 8 | R$ 3,549,829.40 | R$ 4,228,446.53 | 0.828 | R$ -750,512.19 | R$ 71,895.05 | 0.08 | não |
| 2025-09-01 | 9 | R$ 4,061,587.27 | R$ 4,255,273.54 | 1.231 | R$ 918,281.24 | R$ -1,111,967.51 | -2.43 | sim |
| 2025-10-01 | 10 | R$ 7,015,776.84 | R$ 4,262,388.79 | 1.388 | R$ 1,653,430.68 | R$ 1,099,957.37 | 2.26 | sim |
| 2025-11-01 | 11 | R$ 5,118,571.17 | R$ 4,266,941.68 | 1.237 | R$ 988,637.50 | R$ -137,008.02 | -0.36 | não |
| 2025-12-01 | 12 | R$ 2,966,608.50 | R$ 4,296,903.40 | 0.672 | R$ -1,370,913.50 | R$ 40,618.60 | 0.01 | não |
| 2026-01-01 | 1 | R$ 2,464,039.29 | R$ 4,340,457.97 | 0.569 | R$ -1,819,525.23 | R$ -56,893.45 | -0.19 | não |
| 2026-02-01 | 2 | R$ 2,847,212.27 | R$ 4,370,320.40 | 0.620 | R$ -1,606,368.46 | R$ 83,260.33 | 0.10 | não |
| 2026-03-01 | 3 | R$ 4,118,430.21 | R$ 4,389,777.74 | 0.937 | R$ -263,591.78 | R$ -7,755.75 | -0.09 | não |
| 2026-04-01 | 4 | R$ 6,170,660.16 | R$ 4,414,561.83 | 1.449 | R$ 1,924,127.87 | R$ -168,029.54 | -0.43 | não |
| 2026-05-01 | 5 | R$ 4,277,446.50 | R$ 4,439,345.92 | 0.962 | R$ -157,012.31 | R$ -4,887.11 | -0.08 | não |
| 2026-06-01 | 6 | R$ 5,837,029.95 | R$ 4,464,130.02 | 1.274 | R$ 1,207,025.55 | R$ 165,874.39 | 0.28 | não |
| 2026-07-01 | 7 | R$ 3,911,944.09 | R$ 4,488,914.11 | 0.832 | R$ -723,579.38 | R$ 146,609.36 | 0.24 | não |
| 2026-08-01 | 8 | R$ 3,759,247.70 | R$ 4,513,698.20 | 0.828 | R$ -750,512.19 | R$ -3,938.31 | -0.08 | não |

## 6. Perfil dos fatores sazonais

| Mês calend. | Fator mult. | Fator adit. | Sem tendência A1 | Sem tendência A2 | Dispersão |
| --- | --- | --- | --- | --- | --- |
| 1 | 0.569 | R$ -1,819,525.23 | 0.581 | 0.568 | 0.013 |
| 2 | 0.620 | R$ -1,606,368.46 | 0.601 | 0.651 | 0.050 |
| 3 | 0.937 | R$ -263,591.78 | 0.954 | 0.938 | 0.016 |
| 4 | 1.449 | R$ 1,924,127.87 | 1.529 | 1.398 | 0.131 |
| 5 | 0.962 | R$ -157,012.31 | 0.980 | 0.964 | 0.016 |
| 6 | 1.274 | R$ 1,207,025.55 | 1.265 | 1.308 | 0.043 |
| 7 | 0.832 | R$ -723,579.38 | 0.809 | 0.871 | 0.062 |
| 8 | 0.828 | R$ -750,512.19 | 0.840 | 0.833 | 0.007 |
| 9 | 1.231 | R$ 918,281.24 | 1.532 | 0.954 | 0.578 |
| 10 | 1.388 | R$ 1,653,430.68 | 1.157 | 1.646 | 0.489 |
| 11 | 1.237 | R$ 988,637.50 | 1.299 | 1.200 | 0.099 |
| 12 | 0.672 | R$ -1,370,913.50 | 0.666 | 0.690 | 0.025 |

## 7. Diagnósticos de autocorrelação

| Lag | ACF | ±banda | PACF | Significativo |
| --- | --- | --- | --- | --- |
| 1 | 0.249 | 0.400 | 0.249 | não |
| 2 | -0.109 | 0.400 | -0.183 | não |
| 3 | -0.556 | 0.400 | -0.527 | sim |
| 4 | -0.391 | 0.400 | -0.234 | não |
| 5 | 0.006 | 0.400 | 0.036 | não |
| 6 | 0.294 | 0.400 | -0.023 | não |
| 7 | 0.243 | 0.400 | -0.154 | não |
| 8 | -0.116 | 0.400 | -0.321 | não |
| 9 | -0.285 | 0.400 | -0.219 | não |
| 10 | -0.195 | 0.400 | -0.111 | não |
| 11 | 0.109 | 0.400 | -0.102 | não |
| 12 | 0.371 | 0.400 | 0.012 | não |
| 13 | 0.213 | 0.400 | -0.141 | não |

## 8. Testes de estacionariedade (indicativos)

| Teste | Especificação | Estatística | 1% | 5% | 10% | Conclusão |
| --- | --- | --- | --- | --- | --- | --- |
| ADF | constante | -3.267 | -3.750 | -3.000 | -2.630 | estacionária (raiz unitária rejeitada a 5%); n=24: poder muito baixo, apenas indicativo |
| ADF | constante + tendência | -3.265 | -4.380 | -3.600 | -3.240 | raiz unitária não rejeitada a 5%; n=24: poder muito baixo, apenas indicativo |
| KPSS | nível | 0.048 | 0.739 | 0.463 | 0.347 | estacionariedade não rejeitada a 5%; n=24: poder muito baixo, apenas indicativo |
| KPSS | tendência | 0.045 | 0.216 | 0.146 | 0.119 | estacionariedade não rejeitada a 5%; n=24: poder muito baixo, apenas indicativo |

## 9. Ranking de modelos (geral)

| Modelo | Família | k | Obs | MAE | RMSE | MAPE % | sMAPE % | WAPE % | MASE | Viés % | Cob. 80% | Cob. 95% | Largura rel. | Guardrails | Selecionado |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Decomposição clássica + tendência linear | Decomposição | 3 | 33 | R$ 423,141.68 | R$ 845,672.03 | 8.1% | 9.2% | 9.8% | 0.722 | -7.0% | 75.8% | 90.9% | 0.212 | sim | sim |
| Ingênuo sazonal (12 meses) | Ingênuo | 1 | 33 | R$ 445,919.53 | R$ 749,692.16 | 9.8% | 10.3% | 10.3% | 0.761 | -7.0% | 72.7% | 84.8% | 0.246 | sim | não |
| Ensemble por mediana (subconjunto robusto) | Ensemble | 0 | 33 | R$ 455,827.30 | R$ 906,331.83 | 8.8% | 10.0% | 10.6% | 0.778 | -7.7% | 75.8% | 90.9% | 0.240 | sim | não |
| Método Theta | Theta | 3 | 33 | R$ 475,563.92 | R$ 928,318.74 | 9.2% | 10.5% | 11.0% | 0.811 | -7.9% | 75.8% | 90.9% | 0.266 | sim | não |
| Ingênuo sazonal com crescimento | Ingênuo | 2 | 33 | R$ 500,917.65 | R$ 971,744.99 | 10.2% | 11.2% | 11.6% | 0.855 | -4.2% | 75.8% | 87.9% | 0.285 | sim | não |
| Holt amortecido sobre a série dessazonalizada | Suavização exponencial | 4 | 33 | R$ 584,583.75 | R$ 1,011,243.79 | 11.8% | 13.1% | 13.5% | 0.997 | -6.1% | 75.8% | 90.9% | 0.352 | sim | não |
| Ridge sobre regressores de calendário + pipeline CRM | Regressão (exógena) | 9 | 33 | R$ 646,464.79 | R$ 927,019.39 | 13.7% | 14.8% | 15.0% | 1.103 | -7.2% | 75.8% | 90.9% | 0.447 | não | não |
| Tendência com dois pares anuais de Fourier | Regressão | 6 | 33 | R$ 889,198.58 | R$ 1,293,770.16 | 18.8% | 21.6% | 20.6% | 1.517 | -11.3% | 78.8% | 90.9% | 0.712 | não | não |
| Tendência linear | Regressão | 2 | 33 | R$ 1,328,370.91 | R$ 1,614,866.14 | 33.1% | 30.9% | 30.8% | 2.266 | -4.0% | 72.7% | 87.9% | 1.084 | não | não |
| Média móvel de três meses | Suavização | 1 | 33 | R$ 1,632,004.01 | R$ 1,898,157.47 | 41.4% | 38.0% | 37.8% | 2.784 | -1.3% | 72.7% | 84.8% | 1.336 | não | não |
| Último valor | Ingênuo | 1 | 33 | R$ 1,720,778.53 | R$ 2,082,547.34 | 43.3% | 38.5% | 39.8% | 2.936 | 0.6% | 75.8% | 87.9% | 1.330 | não | não |
| Tendência com termos de Fourier anuais | Regressão | 4 | 33 | R$ 1,754,364.95 | R$ 2,365,609.44 | 38.8% | 48.7% | 40.6% | 2.993 | -17.6% | 72.7% | 90.9% | 1.223 | não | não |
| Drift | Regressão | 2 | 33 | R$ 1,862,185.67 | R$ 2,256,045.31 | 45.8% | 43.2% | 43.1% | 3.177 | -4.5% | 75.8% | 87.9% | 1.388 | não | não |

## 10. Ranking de modelos por horizonte

| Modelo | H | Obs | MAE | RMSE | WAPE % | MASE | Viés % |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Último valor | 1 | 12 | R$ 1,437,907.10 | R$ 1,663,137.98 | 32.8% | 2.453 | -0.4% |
| Último valor | 2 | 11 | R$ 1,750,890.71 | R$ 2,235,178.40 | 39.7% | 2.987 | -0.1% |
| Último valor | 3 | 10 | R$ 2,027,100.84 | R$ 2,344,622.15 | 48.9% | 3.458 | 2.7% |
| Média móvel de três meses | 1 | 12 | R$ 1,431,868.32 | R$ 1,810,409.74 | 32.7% | 2.443 | -1.4% |
| Média móvel de três meses | 2 | 11 | R$ 1,875,142.72 | R$ 2,062,903.30 | 42.5% | 3.199 | -2.8% |
| Média móvel de três meses | 3 | 10 | R$ 1,604,714.27 | R$ 1,809,883.61 | 38.7% | 2.738 | 0.6% |
| Drift | 1 | 12 | R$ 1,496,435.85 | R$ 1,726,258.54 | 34.2% | 2.553 | -2.9% |
| Drift | 2 | 11 | R$ 1,916,955.44 | R$ 2,412,011.11 | 43.5% | 3.270 | -5.1% |
| Drift | 3 | 10 | R$ 2,240,838.69 | R$ 2,611,628.58 | 54.0% | 3.823 | -5.9% |
| Tendência linear | 1 | 12 | R$ 1,227,945.70 | R$ 1,548,386.23 | 28.0% | 2.095 | -4.6% |
| Tendência linear | 2 | 11 | R$ 1,490,625.93 | R$ 1,767,664.39 | 33.8% | 2.543 | -5.9% |
| Tendência linear | 3 | 10 | R$ 1,270,400.65 | R$ 1,513,808.01 | 30.6% | 2.167 | -1.1% |
| Tendência com termos de Fourier anuais | 1 | 12 | R$ 1,535,187.60 | R$ 1,973,134.10 | 35.1% | 2.619 | -13.2% |
| Tendência com termos de Fourier anuais | 2 | 11 | R$ 1,904,271.49 | R$ 2,678,862.42 | 43.2% | 3.249 | -19.7% |
| Tendência com termos de Fourier anuais | 3 | 10 | R$ 1,852,480.57 | R$ 2,429,261.71 | 44.7% | 3.160 | -20.8% |
| Ingênuo sazonal (12 meses) | 1 | 12 | R$ 586,161.33 | R$ 946,855.69 | 13.4% | 1.000 | -5.3% |
| Ingênuo sazonal (12 meses) | 2 | 11 | R$ 459,423.06 | R$ 788,376.38 | 10.4% | 0.784 | -9.8% |
| Ingênuo sazonal (12 meses) | 3 | 10 | R$ 262,775.50 | R$ 308,533.03 | 6.3% | 0.448 | -5.7% |
| Ingênuo sazonal com crescimento | 1 | 12 | R$ 683,810.30 | R$ 1,299,201.46 | 15.6% | 1.167 | -2.4% |
| Ingênuo sazonal com crescimento | 2 | 11 | R$ 509,160.63 | R$ 909,140.93 | 11.6% | 0.869 | -8.0% |
| Ingênuo sazonal com crescimento | 3 | 10 | R$ 272,379.18 | R$ 425,970.90 | 6.6% | 0.465 | -2.1% |
| Decomposição clássica + tendência linear | 1 | 12 | R$ 414,900.89 | R$ 857,249.86 | 9.5% | 0.708 | -6.0% |
| Decomposição clássica + tendência linear | 2 | 11 | R$ 502,431.33 | R$ 1,035,921.19 | 11.4% | 0.857 | -8.8% |
| Decomposição clássica + tendência linear | 3 | 10 | R$ 345,812.01 | R$ 545,649.29 | 8.3% | 0.590 | -6.1% |
| Holt amortecido sobre a série dessazonalizada | 1 | 12 | R$ 598,784.17 | R$ 1,079,805.84 | 13.7% | 1.022 | -4.5% |
| Holt amortecido sobre a série dessazonalizada | 2 | 11 | R$ 645,874.62 | R$ 1,168,878.36 | 14.7% | 1.102 | -8.6% |
| Holt amortecido sobre a série dessazonalizada | 3 | 10 | R$ 500,123.28 | R$ 687,419.19 | 12.1% | 0.853 | -5.4% |
| Método Theta | 1 | 12 | R$ 478,279.07 | R$ 982,962.61 | 10.9% | 0.816 | -6.8% |
| Método Theta | 2 | 11 | R$ 558,156.34 | R$ 1,098,338.23 | 12.7% | 0.952 | -9.9% |
| Método Theta | 3 | 10 | R$ 381,454.10 | R$ 597,845.81 | 9.2% | 0.651 | -6.9% |
| Tendência com dois pares anuais de Fourier | 1 | 12 | R$ 778,587.21 | R$ 1,176,872.18 | 17.8% | 1.328 | -7.6% |
| Tendência com dois pares anuais de Fourier | 2 | 11 | R$ 1,027,586.80 | R$ 1,461,347.36 | 23.3% | 1.753 | -13.5% |
| Tendência com dois pares anuais de Fourier | 3 | 10 | R$ 869,705.18 | R$ 1,229,858.78 | 21.0% | 1.484 | -13.6% |
| Ensemble por mediana (subconjunto robusto) | 1 | 12 | R$ 452,726.09 | R$ 974,688.22 | 10.3% | 0.772 | -6.8% |
| Ensemble por mediana (subconjunto robusto) | 2 | 11 | R$ 541,471.94 | R$ 1,062,794.04 | 12.3% | 0.924 | -9.7% |
| Ensemble por mediana (subconjunto robusto) | 3 | 10 | R$ 365,339.67 | R$ 572,921.07 | 8.8% | 0.623 | -6.6% |
| Ridge sobre regressores de calendário + pipeline CRM | 1 | 12 | R$ 593,062.86 | R$ 919,881.96 | 13.5% | 1.012 | -5.5% |
| Ridge sobre regressores de calendário + pipeline CRM | 2 | 11 | R$ 751,205.65 | R$ 1,071,960.14 | 17.0% | 1.282 | -8.9% |
| Ridge sobre regressores de calendário + pipeline CRM | 3 | 10 | R$ 595,332.16 | R$ 745,973.54 | 14.4% | 1.016 | -7.3% |

## 11. Comparação de modelos (Diebold–Mariano vs. selecionado)

| Modelo rival | Pares | Dif. média de perda (R$) | Estatística DM | p-valor | Conclusão |
| --- | --- | --- | --- | --- | --- |
| Drift | 33 | R$ -1,439,043.99 | -5.057 | 0.000 | selecionado significativamente melhor; amostra pequena, aproximação normal |
| Tendência com termos de Fourier anuais | 33 | R$ -1,331,223.27 | -4.867 | 0.000 | selecionado significativamente melhor; amostra pequena, aproximação normal |
| Tendência linear | 33 | R$ -905,229.24 | -4.780 | 0.000 | selecionado significativamente melhor; amostra pequena, aproximação normal |
| Média móvel de três meses | 33 | R$ -1,208,862.34 | -4.638 | 0.000 | selecionado significativamente melhor; amostra pequena, aproximação normal |
| Último valor | 33 | R$ -1,297,636.85 | -4.576 | 0.000 | selecionado significativamente melhor; amostra pequena, aproximação normal |
| Tendência com dois pares anuais de Fourier | 33 | R$ -466,056.90 | -3.823 | 0.000 | selecionado significativamente melhor; amostra pequena, aproximação normal |
| Ridge sobre regressores de calendário + pipeline CRM | 33 | R$ -223,323.11 | -3.177 | 0.001 | selecionado significativamente melhor; amostra pequena, aproximação normal |
| Holt amortecido sobre a série dessazonalizada | 33 | R$ -161,442.07 | -2.672 | 0.008 | selecionado significativamente melhor; amostra pequena, aproximação normal |
| Método Theta | 33 | R$ -52,422.25 | -1.737 | 0.082 | sem diferença significativa a 5%; amostra pequena, aproximação normal |
| Ensemble por mediana (subconjunto robusto) | 33 | R$ -32,685.63 | -1.156 | 0.247 | sem diferença significativa a 5%; amostra pequena, aproximação normal |
| Ingênuo sazonal com crescimento | 33 | R$ -77,775.97 | -0.970 | 0.332 | sem diferença significativa a 5%; amostra pequena, aproximação normal |
| Ingênuo sazonal (12 meses) | 33 | R$ -22,777.85 | -0.242 | 0.809 | sem diferença significativa a 5%; amostra pequena, aproximação normal |

## 12. Backtest de origem móvel do modelo selecionado

| Corte | Mês previsto | H | Realizado | Previsto | Erro | Erro abs. % | Dentro 80% | Dentro 95% |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2025-08-01 | 2025-09-01 | 1 | R$ 4,061,587.27 | R$ 3,758,283.79 | R$ 303,303.48 | 7.5% | sim | sim |
| 2025-09-01 | 2025-10-01 | 1 | R$ 7,015,776.84 | R$ 4,168,188.17 | R$ 2,847,588.67 | 40.6% | não | não |
| 2025-08-01 | 2025-10-01 | 2 | R$ 7,015,776.84 | R$ 3,698,593.16 | R$ 3,317,183.68 | 47.3% | não | não |
| 2025-10-01 | 2025-11-01 | 1 | R$ 5,118,571.17 | R$ 5,396,941.40 | R$ -278,370.23 | 5.4% | sim | sim |
| 2025-09-01 | 2025-11-01 | 2 | R$ 5,118,571.17 | R$ 4,643,269.75 | R$ 475,301.42 | 9.3% | não | sim |
| 2025-08-01 | 2025-11-01 | 3 | R$ 5,118,571.17 | R$ 3,638,902.54 | R$ 1,479,668.63 | 28.9% | não | não |
| 2025-11-01 | 2025-12-01 | 1 | R$ 2,966,608.50 | R$ 2,919,714.95 | R$ 46,893.55 | 1.6% | sim | sim |
| 2025-10-01 | 2025-12-01 | 2 | R$ 2,966,608.50 | R$ 2,776,885.35 | R$ 189,723.15 | 6.4% | sim | sim |
| 2025-09-01 | 2025-12-01 | 3 | R$ 2,966,608.50 | R$ 2,359,605.47 | R$ 607,003.03 | 20.5% | não | sim |
| 2025-12-01 | 2026-01-01 | 1 | R$ 2,464,039.29 | R$ 2,530,464.36 | R$ -66,425.07 | 2.7% | sim | sim |
| 2025-11-01 | 2026-01-01 | 2 | R$ 2,464,039.29 | R$ 2,535,347.86 | R$ -71,308.57 | 2.9% | sim | sim |
| 2025-10-01 | 2026-01-01 | 3 | R$ 2,464,039.29 | R$ 2,432,945.58 | R$ 31,093.71 | 1.3% | sim | sim |
| 2026-01-01 | 2026-02-01 | 1 | R$ 2,847,212.27 | R$ 2,601,140.05 | R$ 246,072.22 | 8.6% | sim | sim |
| 2025-12-01 | 2026-02-01 | 2 | R$ 2,847,212.27 | R$ 2,615,170.44 | R$ 232,041.83 | 8.1% | sim | sim |
| 2025-11-01 | 2026-02-01 | 3 | R$ 2,847,212.27 | R$ 2,612,492.72 | R$ 234,719.55 | 8.2% | sim | sim |
| 2026-02-01 | 2026-03-01 | 1 | R$ 4,118,430.21 | R$ 4,155,323.08 | R$ -36,892.87 | 0.9% | sim | sim |
| 2026-01-01 | 2026-03-01 | 2 | R$ 4,118,430.21 | R$ 4,099,249.47 | R$ 19,180.74 | 0.5% | sim | sim |
| 2025-12-01 | 2026-03-01 | 3 | R$ 4,118,430.21 | R$ 4,105,910.31 | R$ 12,519.90 | 0.3% | sim | sim |
| 2026-03-01 | 2026-04-01 | 1 | R$ 6,170,660.16 | R$ 6,700,194.94 | R$ -529,534.78 | 8.6% | não | sim |
| 2026-02-01 | 2026-04-01 | 2 | R$ 6,170,660.16 | R$ 6,694,458.02 | R$ -523,797.86 | 8.5% | não | sim |
| 2026-01-01 | 2026-04-01 | 3 | R$ 6,170,660.16 | R$ 6,596,446.42 | R$ -425,786.26 | 6.9% | sim | sim |
| 2026-04-01 | 2026-05-01 | 1 | R$ 4,277,446.50 | R$ 4,281,361.55 | R$ -3,915.05 | 0.1% | sim | sim |
| 2026-03-01 | 2026-05-01 | 2 | R$ 4,277,446.50 | R$ 4,314,205.60 | R$ -36,759.10 | 0.9% | sim | sim |
| 2026-02-01 | 2026-05-01 | 3 | R$ 4,277,446.50 | R$ 4,310,543.34 | R$ -33,096.84 | 0.8% | sim | sim |
| 2026-05-01 | 2026-06-01 | 1 | R$ 5,837,029.95 | R$ 5,549,372.31 | R$ 287,657.64 | 4.9% | sim | sim |
| 2026-04-01 | 2026-06-01 | 2 | R$ 5,837,029.95 | R$ 5,548,635.65 | R$ 288,394.30 | 4.9% | sim | sim |
| 2026-03-01 | 2026-06-01 | 3 | R$ 5,837,029.95 | R$ 5,595,100.24 | R$ 241,929.71 | 4.1% | sim | sim |
| 2026-06-01 | 2026-07-01 | 1 | R$ 3,911,944.09 | R$ 3,582,423.92 | R$ 329,520.17 | 8.4% | não | sim |
| 2026-05-01 | 2026-07-01 | 2 | R$ 3,911,944.09 | R$ 3,565,607.34 | R$ 346,336.75 | 8.9% | sim | sim |
| 2026-04-01 | 2026-07-01 | 3 | R$ 3,911,944.09 | R$ 3,565,172.87 | R$ 346,771.22 | 8.9% | sim | sim |
| 2026-07-01 | 2026-08-01 | 1 | R$ 3,759,247.70 | R$ 3,761,884.60 | R$ -2,636.90 | 0.1% | sim | sim |
| 2026-06-01 | 2026-08-01 | 2 | R$ 3,759,247.70 | R$ 3,732,530.46 | R$ 26,717.24 | 0.7% | sim | sim |
| 2026-05-01 | 2026-08-01 | 3 | R$ 3,759,247.70 | R$ 3,713,716.43 | R$ 45,531.27 | 1.2% | sim | sim |

## 13. Previsão de três meses

| Mês | H | Ano anterior | Previsão | Var. anual % | Var. mensal % | Lim. inf. 80% | Lim. sup. 80% | Lim. inf. 95% | Lim. sup. 95% | Largura % do ponto |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-09-01 | 1 | R$ 4,061,587.27 | R$ 5,604,205.17 | 38.0% | 49.1% | R$ 4,881,499.23 | R$ 6,326,911.11 | R$ 2,756,616.51 | R$ 8,451,793.84 | 101.6% |
| 2026-10-01 | 2 | R$ 7,015,776.84 | R$ 6,347,885.75 | -9.5% | 13.3% | R$ 5,570,143.73 | R$ 7,125,627.78 | R$ 3,030,702.08 | R$ 9,665,069.43 | 104.5% |
| 2026-11-01 | 3 | R$ 5,118,571.17 | R$ 5,687,136.09 | 11.1% | -10.4% | R$ 4,992,866.51 | R$ 6,381,405.68 | R$ 4,207,467.47 | R$ 7,166,804.72 | 52.0% |

## 14. Calibração dos intervalos de previsão

| Nível nominal % | Empírico % | Lacuna de calibração (pp) | Largura média | Largura rel. | Obs |
| --- | --- | --- | --- | --- | --- |
| 50 | 54.5% | -4.5 | R$ 552,039.76 | 0.142 | 33 |
| 60 | 63.6% | -3.6 | R$ 665,937.00 | 0.171 | 33 |
| 70 | 75.8% | -5.8 | R$ 827,594.32 | 0.213 | 33 |
| 80 | 87.9% | -7.9 | R$ 1,418,012.71 | 0.367 | 33 |
| 90 | 90.9% | -0.9 | R$ 4,816,525.18 | 1.256 | 33 |
| 95 | 90.9% | 4.1 | R$ 4,816,525.18 | 1.256 | 33 |

## 15. Reconciliação da previsão

| Componente | Valor | Detalhe |
| --- | --- | --- |
| previsao_total_3m | R$ 17,639,227.02 | sum of the three monthly points |
| realizado_3m_anterior | R$ 13,508,221.74 | last three observed months |
| mesmos_3_meses_ano_anterior | R$ 12,253,493.84 | Sep-Nov one year earlier |
| variacao_anual_implicita_pct | 44.0% | forecast vs same three months prior year |
| run_rate_anualizado | R$ 70,556,908.08 | three-month average x 12 |

## 16. Tabela de cenários

| Cenário | Método | Sep | Oct | Nov | Total 3 meses | Premissa |
| --- | --- | --- | --- | --- | --- | --- |
| Base | Banda estatística | R$ 5,604,205.17 | R$ 6,347,885.75 | R$ 5,687,136.09 | R$ 17,639,227.02 | conformal 80% band around the Decomposição clássica + tendência linear point forecast |
| Base | Premissa de crescimento | R$ 4,289,606.31 | R$ 7,409,645.20 | R$ 5,405,929.69 | R$ 17,105,181.19 | prior-year month x (1 + g[+0.056] +/- s[0.191]) |
| Base | Combinado | R$ 4,946,905.74 | R$ 6,878,765.48 | R$ 5,546,532.89 | R$ 17,372,204.11 | mean of the statistical-band and growth-assumption values |
| Otimista | Banda estatística | R$ 6,326,911.11 | R$ 7,125,627.78 | R$ 6,381,405.68 | R$ 19,833,944.57 | conformal 80% band around the Decomposição clássica + tendência linear point forecast |
| Otimista | Premissa de crescimento | R$ 5,064,550.70 | R$ 8,748,244.26 | R$ 6,382,544.92 | R$ 20,195,339.89 | prior-year month x (1 + g[+0.056] +/- s[0.191]) |
| Otimista | Combinado | R$ 5,695,730.91 | R$ 7,936,936.02 | R$ 6,381,975.30 | R$ 20,014,642.23 | mean of the statistical-band and growth-assumption values |
| Pessimista | Banda estatística | R$ 4,881,499.23 | R$ 5,570,143.73 | R$ 4,992,866.51 | R$ 15,444,509.47 | conformal 80% band around the Decomposição clássica + tendência linear point forecast |
| Pessimista | Premissa de crescimento | R$ 3,514,661.92 | R$ 6,071,046.13 | R$ 4,429,314.45 | R$ 14,015,022.50 | prior-year month x (1 + g[+0.056] +/- s[0.191]) |
| Pessimista | Combinado | R$ 4,198,080.58 | R$ 5,820,594.93 | R$ 4,711,090.48 | R$ 14,729,765.99 | mean of the statistical-band and growth-assumption values |

## 17. Distribuição do total de três meses (bootstrap)

| Quantil | Total 3 meses | vs. base % |
| --- | --- | --- |
| P05 | R$ 17,141,392.88 | -2.8% |
| P10 | R$ 17,362,752.41 | -1.6% |
| P25 | R$ 17,694,782.35 | 0.3% |
| P50 | R$ 18,120,553.65 | 2.7% |
| P75 | R$ 18,864,919.06 | 6.9% |
| P90 | R$ 20,920,040.85 | 18.6% |
| P95 | R$ 21,300,780.04 | 20.8% |

## 18. Previsão avançada vs. modelo base

| Mês | Previsão base | Previsão avançada | Diferença | Diferença % |
| --- | --- | --- | --- | --- |
| 2026-09-01 | R$ 4,061,587.27 | R$ 5,604,205.17 | R$ 1,542,617.90 | 38.0% |
| 2026-10-01 | R$ 7,015,776.84 | R$ 6,347,885.75 | R$ -667,891.09 | -9.5% |
| 2026-11-01 | R$ 5,118,571.17 | R$ 5,687,136.09 | R$ 568,564.92 | 11.1% |

## 19. Limitações

- Apenas 24 observações mensais (dois ciclos sazonais): cada estimativa sazonal por mês calendário é a média de dois pontos; Holt-Winters de 12 estados e SARIMA sazonal não são identificáveis e ficam deliberadamente de fora.
- O único direcionador exógeno é o pipeline de CRM. O valor de pipeline aberto antecede a receita em cerca de um mês (ciclo ≈ 36 dias), então o regressor é imputado pela sua média além do horizonte 1 e o modelo exógeno se apoia em tendência e sazonalidade nos horizontes 2–3. Campanhas de marketing, mudanças de preço, inflação, demanda macro e churn de carteira/vendedor continuam não modelados, e uma quebra estrutural não seria antecipada.
- Os p-valores de Diebold–Mariano usam uma aproximação normal sobre 33 pontos de backtest sobrepostos; como os testes ADF/KPSS, são indicativos, não confirmatórios.
- Os intervalos de previsão são livres de distribuição, mas aproximados: ~10 resíduos por horizonte, o nível 95% satura no pior erro de backtest e a permutabilidade dos resíduos é questionável sob tendência.
- Os meses de 2024-09 e 2024-10 são mantidos (volume de pedidos ~2x e depois ~0,5x do normal); eles afetam as primeiras origens do backtest e as colunas de variação anual.
- É um insumo de planejamento com incerteza explícita, não uma meta de vendas ou um compromisso.
