from __future__ import annotations

import json
import time
from collections import OrderedDict
from collections.abc import Callable
from datetime import UTC, datetime

from .features import build_features
from .forecast import build_revenue_forecast
from .metadata import audit_metadata
from .model import train_model
from .queue import build_queue, ensure_return_table
from .raw import confer_raw, ingest_bronze
from .transforms import (
    gold_dimensoes,
    gold_fato_vendas,
    gold_marts,
    gold_metricas,
    quality_tests,
    silver_clientes,
    silver_crm_financeiro,
    silver_itens_produtos,
    silver_pedidos,
)

TASKS: OrderedDict[str, Callable] = OrderedDict(
    [
        ("raw_conferencia", confer_raw),
        ("bronze_ingestao", ingest_bronze),
        ("silver_clientes", silver_clientes),
        ("silver_pedidos", silver_pedidos),
        ("silver_itens_produtos", silver_itens_produtos),
        ("silver_crm_financeiro", silver_crm_financeiro),
        ("gold_dimensoes", gold_dimensoes),
        ("gold_fato_vendas", gold_fato_vendas),
        ("gold_marts", gold_marts),
        ("testes", quality_tests),
        ("metricas_de_negocio", gold_metricas),
        ("forecast_faturamento", build_revenue_forecast),
        ("ml_features", build_features),
        ("ml_modelo", train_model),
        ("ml_fila", build_queue),
        ("gold_retorno_ligacao", ensure_return_table),
        ("auditoria_de_metadado", audit_metadata),
    ]
)


def run(task: str | None = None) -> list[dict]:
    selected = [(task, TASKS[task])] if task else list(TASKS.items())
    results = []
    for name, func in selected:
        started = time.perf_counter()
        print(f"▶ {name}", flush=True)
        output = func()
        elapsed = time.perf_counter() - started
        result = {
            "task": name,
            "status": "SUCESSO",
            "seconds": round(elapsed, 3),
            "output": output,
        }
        results.append(result)
        print(f"✓ {name} ({elapsed:.2f}s) {output or ''}", flush=True)
    return results


def markdown_report(results: list[dict]) -> str:
    lines = [
        "# Relatório de execução local",
        "",
        f"Executado em {datetime.now(UTC).isoformat(timespec='seconds')}.",
        "",
        "| Tarefa | Status | Segundos | Resultado |",
        "|---|---:|---:|---|",
    ]
    for item in results:
        output = (
            json.dumps(item["output"], ensure_ascii=False, default=str)
            if item["output"] is not None
            else "—"
        )
        lines.append(
            f"| `{item['task']}` | {item['status']} | {item['seconds']:.3f} | `{output}` |"
        )
    return "\n".join(lines) + "\n"
