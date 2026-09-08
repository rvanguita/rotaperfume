from __future__ import annotations

from contextlib import contextmanager

import duckdb

from .config import DB_PATH, VAR_DIR


def connect(*, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    VAR_DIR.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(DB_PATH), read_only=read_only)
    con.execute("SET TimeZone='America/Sao_Paulo'")
    con.execute("SET threads=4")
    return con


@contextmanager
def connection(*, read_only: bool = False):
    con = connect(read_only=read_only)
    try:
        yield con
    finally:
        con.close()


def initialize(con: duckdb.DuckDBPyConnection) -> None:
    for schema in ("bronze", "silver", "gold"):
        con.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")


def query_df(sql: str, params: list | tuple | None = None):
    with connection(read_only=True) as con:
        return con.execute(sql, params or []).fetchdf()
