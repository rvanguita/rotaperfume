# Runtime local da Rota do Perfume: constrói o lakehouse DuckDB no primeiro start
# e depois serve o dashboard Streamlit. Nenhum serviço de nuvem é usado em runtime;
# o único acesso de rede é ao PyPI durante o build.
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 1) Camada de dependências - cacheada até o lock mudar.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-install-project --no-dev

# 2) Camada do projeto - código, app, dados versionados e config.
COPY src ./src
COPY app.py README.md ./
COPY config ./config
COPY data ./data
COPY docker/entrypoint.sh ./docker/entrypoint.sh
RUN uv sync --frozen --no-dev \
    && chmod +x docker/entrypoint.sh \
    && useradd --uid 1000 --create-home app \
    && mkdir -p /app/var /app/docs \
    && chown -R app:app /app

USER app
EXPOSE 8501
ENTRYPOINT ["docker/entrypoint.sh"]
