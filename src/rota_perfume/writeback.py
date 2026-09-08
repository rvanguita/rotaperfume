from __future__ import annotations

import re
from datetime import UTC, date, datetime

from pydantic import BaseModel, Field, field_validator

from .database import connection


class ReturnPayload(BaseModel):
    cliente_id: int = Field(gt=0)
    vendedor: str = Field(min_length=1, max_length=200)
    status: str
    comentario: str = Field(default="", max_length=500)
    referencia: date

    @field_validator("status")
    @classmethod
    def valid_status(cls, value: str) -> str:
        allowed = {"vendeu", "vai_pensar", "sem_interesse", "nao_atendeu"}
        if value not in allowed:
            raise ValueError(f"status deve ser um de: {', '.join(sorted(allowed))}")
        return value

    @field_validator("vendedor")
    @classmethod
    def valid_seller(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("o vendedor não pode ficar vazio")
        return value


def register_return(payload: ReturnPayload | dict, user_email: str) -> None:
    raw_payload = payload.model_dump() if isinstance(payload, ReturnPayload) else payload
    item = ReturnPayload.model_validate(raw_payload)
    user_email = user_email.strip()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", user_email):
        raise ValueError("Informe um e-mail local válido")
    with connection() as con:
        assignment = con.execute(
            """SELECT 1 FROM gold.fila_semanal
               WHERE cliente_id=? AND vendedor=? AND _referencia=? LIMIT 1""",
            [item.cliente_id, item.vendedor, item.referencia],
        ).fetchone()
        if assignment is None:
            raise ValueError("Cliente, vendedor e data de referência não batem com a fila atual")
        con.execute(
            """
            INSERT INTO gold.retorno_ligacao
            (cliente_id, vendedor, status, comentario, registrado_em, registrado_por, _referencia)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
            [
                item.cliente_id,
                item.vendedor,
                item.status,
                item.comentario,
                datetime.now(UTC),
                user_email,
                item.referencia,
            ],
        )
