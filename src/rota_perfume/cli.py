from __future__ import annotations

import argparse
import shutil

from .config import REPORT_PATH, VAR_DIR
from .forecast_analysis import build_forecast_analysis
from .metadata import audit_metadata
from .pipeline import TASKS, markdown_report, run
from .transforms import quality_tests


def main() -> None:
    parser = argparse.ArgumentParser(prog="rota")
    sub = parser.add_subparsers(dest="command", required=True)
    pipeline = sub.add_parser("pipeline", help="Roda o pipeline local")
    pipeline.add_argument("--task", choices=list(TASKS))
    sub.add_parser("validate", help="Roda as checagens de qualidade e a auditoria de metadados")
    sub.add_parser(
        "forecast-analysis",
        help="Constrói a análise avançada da previsão de faturamento de três meses",
    )
    reset = sub.add_parser("reset", help="Lista ou remove os artefatos locais")
    reset.add_argument("--confirm", action="store_true")
    args = parser.parse_args()
    if args.command == "pipeline":
        results = run(args.task)
        if not args.task:
            REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
            REPORT_PATH.write_text(markdown_report(results), encoding="utf-8")
    elif args.command == "forecast-analysis":
        print(build_forecast_analysis()["resumo"])
    elif args.command == "validate":
        print({"quality": quality_tests(), "metadata": audit_metadata()})
    elif args.command == "reset":
        print(f"Alvo local: {VAR_DIR}")
        if args.confirm and VAR_DIR.exists():
            shutil.rmtree(VAR_DIR)
            print("Artefatos locais removidos; os dados de origem e o código foram preservados.")
        elif not args.confirm:
            print("Apenas simulação. Use --confirm para remover os artefatos.")
