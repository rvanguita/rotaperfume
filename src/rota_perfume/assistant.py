from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from dataclasses import dataclass

import pandas as pd
import requests

from .config import PROJECT_ROOT
from .database import connection

CONFIG_PATH = PROJECT_ROOT / "config" / "assistants.json"
FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|copy|attach|detach|install|load|pragma|call|export|import)\b",
    re.IGNORECASE,
)


@dataclass
class Answer:
    text: str
    sql: str | None
    data: pd.DataFrame
    mode: str
    question_id: str


def load_profiles() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def deterministic_id(text: str) -> str:
    return hashlib.md5(text.encode("utf-8"), usedforsecurity=False).hexdigest()


def _normalize(text: str) -> str:
    text = "".join(
        c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\W+", " ", text).strip()


def _curated_sql(question: str, profile: dict) -> str | None:
    normalized = _normalize(question)
    for sample, sql in profile["questions"].items():
        candidate = _normalize(sample)
        if normalized == candidate or all(
            word in normalized for word in candidate.split() if len(word) > 3
        ):
            return sql
    return None


def _validate_sql(sql: str, allowed_sources: list[str]) -> str:
    sql = sql.strip().removesuffix(";").strip()
    if not re.match(r"^(select|with)\b", sql, re.IGNORECASE) or FORBIDDEN.search(sql) or ";" in sql:
        raise ValueError("O assistente só pode rodar uma consulta SELECT somente leitura.")
    referenced = re.findall(r"\b(?:from|join)\s+([a-zA-Z_][\w.]*)", sql, re.IGNORECASE)
    allowed = {source.lower() for source in allowed_sources}
    cte_names = {
        name.lower()
        for name in re.findall(r"(?:\bwith|,)\s*([a-zA-Z_]\w*)\s+as\s*\(", sql, re.IGNORECASE)
    }
    if any(
        source.lower() not in allowed and source.lower() not in cte_names for source in referenced
    ):
        raise ValueError(f"Fonte fora do profile selecionado: {referenced}")
    return sql


def _ollama_sql(question: str, profile: dict) -> str:
    model = os.getenv("OLLAMA_MODEL", "qwen2.5-coder:3b")
    prompt = f"""Você converte perguntas em SQL do DuckDB. Retorne apenas JSON {{\"sql\": \"...\"}}.
Use SELECT apenas, limite resultados detalhados a 100 linhas e use apenas estas fontes:
{json.dumps(profile["sources"], ensure_ascii=False)}
Regras: receita inclui devoluções negativas; churn é mais de 90 dias sem compra; os meses de pico são abril, junho e outubro.
Pergunta: {question}"""
    response = requests.post(
        "http://127.0.0.1:11434/api/generate",
        json={"model": model, "prompt": prompt, "stream": False, "format": "json"},
        timeout=45,
    )
    response.raise_for_status()
    return json.loads(response.json()["response"])["sql"]


def ask(question: str, profile_name: str = "direcao") -> Answer:
    profiles = load_profiles()
    if profile_name not in profiles:
        raise ValueError(f"Profile desconhecido: {profile_name}")
    profile = profiles[profile_name]
    sql = _curated_sql(question, profile)
    mode = "SQL curado"
    if sql is None:
        try:
            sql = _ollama_sql(question, profile)
            mode = "Ollama local"
        except Exception as exc:  # noqa: BLE001 - o Ollama é um processo local externo opcional
            return Answer(
                text=(
                    f"Perguntas livres estão indisponíveis: {exc}. Escolha uma pergunta "
                    "sugerida ou inicie o Ollama."
                ),
                sql=None,
                data=pd.DataFrame(),
                mode="Fallback offline",
                question_id=deterministic_id(question),
            )
    sql = _validate_sql(sql, profile["sources"])
    with connection(read_only=True) as con:
        data = con.execute(sql).fetchdf()
    if data.empty:
        text = "A consulta não retornou dados. Isso pode ser válido para o filtro atual."
    elif "registradas" in data.columns and int(data.iloc[0]["registradas"]) == 0:
        text = "Nenhuma ligação foi registrada ainda; não trate a fila como atividade concluída."
    elif "receita_esperada" in data.columns:
        text = (
            f"A fila vale aproximadamente R$ {float(data.iloc[0]['receita_esperada']):,.2f}; "
            "isto é uma estimativa, não receita realizada."
        )
    elif "lift_top200" in data.columns:
        row = data.iloc[0]
        text = (
            f"O lift do top 200 é {float(row['lift_top200']):.2f}×, com "
            f"{int(row['acertos_top200'])} acertos históricos fora da amostra."
        )
    else:
        text = f"Consulta concluída com {len(data)} linha(s)."
    return Answer(text=text, sql=sql, data=data, mode=mode, question_id=deterministic_id(question))
