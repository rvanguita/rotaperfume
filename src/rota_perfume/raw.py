from __future__ import annotations

import shutil
from datetime import UTC, datetime

import pandas as pd

from .config import EXPECTED_ROWS, RAW_DIR, SOURCE_DATA, SOURCES
from .database import connection, initialize


def _data_rows(path) -> int:
    with path.open("rb") as handle:
        return sum(chunk.count(b"\n") for chunk in iter(lambda: handle.read(1024 * 1024), b"")) - 1


def confer_raw() -> dict[str, int]:
    records = []
    for system, tables in SOURCES.items():
        destination = RAW_DIR / system
        destination.mkdir(parents=True, exist_ok=True)
        for table in tables:
            source = SOURCE_DATA / system / f"{table}.csv"
            if not source.exists():
                raise FileNotFoundError(f"Arquivo obrigatório ausente: {source}")
            target = destination / source.name
            shutil.copy2(source, target)
            rows = _data_rows(target)
            if rows <= 0:
                raise ValueError(f"Arquivo vazio: {target}")
            if rows != EXPECTED_ROWS[table]:
                raise ValueError(f"{table}: esperado {EXPECTED_ROWS[table]}, encontrado {rows}")
            records.append(
                {
                    "sistema": system,
                    "arquivo": target.name,
                    "bytes": target.stat().st_size,
                    "linhas": rows,
                    "conferido_em": datetime.now(UTC),
                }
            )
    frame = pd.DataFrame(records)
    with connection() as con:
        initialize(con)
        con.register("raw_inventory", frame)
        con.execute("CREATE OR REPLACE TABLE bronze._raw_arquivos AS SELECT * FROM raw_inventory")
        con.execute(
            "COMMENT ON TABLE bronze._raw_arquivos IS "
            "'Inventário dos arquivos de origem copiados localmente.'"
        )
    return {row["arquivo"].removesuffix(".csv"): row["linhas"] for row in records}


def ingest_bronze() -> dict[str, int]:
    counts = {}
    with connection() as con:
        initialize(con)
        inventory = {
            r[0]: r[1]
            for r in con.execute("SELECT arquivo, linhas FROM bronze._raw_arquivos").fetchall()
        }
        for system, tables in SOURCES.items():
            for table in tables:
                path = (RAW_DIR / system / f"{table}.csv").as_posix().replace("'", "''")
                con.execute(f"""
                    CREATE OR REPLACE TABLE bronze.{table} AS
                    SELECT *, current_timestamp AS _ingerido_em,
                           '{system}/{table}.csv'::VARCHAR AS _arquivo_origem
                    FROM read_csv('{path}', header=true, all_varchar=true)
                """)
                con.execute(
                    f"COMMENT ON TABLE bronze.{table} IS 'Cópia crua do sistema "
                    f"{system.upper()} sem limpeza ou conversão.'"
                )
                count = con.execute(f"SELECT count(*) FROM bronze.{table}").fetchone()[0]
                if count != inventory[f"{table}.csv"]:
                    raise AssertionError(f"Divergência de contagem de linhas em bronze.{table}")
                counts[table] = count
    return counts
