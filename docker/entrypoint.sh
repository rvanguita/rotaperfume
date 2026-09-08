#!/usr/bin/env sh
# Constrói o lakehouse local no primeiro start e depois serve o dashboard.
set -e

if [ ! -f var/lakehouse_rotaperfume.duckdb ]; then
  echo "Lakehouse não encontrado - rodando o pipeline completo (uma vez)..."
  uv run rota pipeline
else
  echo "Lakehouse encontrado - pulando o pipeline."
fi

exec uv run streamlit run app.py \
  --server.address=0.0.0.0 \
  --server.port=8501 \
  --server.headless=true
