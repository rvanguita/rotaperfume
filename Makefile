.PHONY: bootstrap pipeline forecast-analysis validate test lint check app run stop reset

bootstrap:
	uv sync

pipeline:
	uv run rota pipeline

forecast-analysis:
	uv run rota forecast-analysis

validate:
	uv run rota validate

test:
	uv run pytest -q

lint:
	uv run ruff check src tests app.py
	uv run ruff format --check src tests app.py

check:
	$(MAKE) pipeline
	$(MAKE) validate
	$(MAKE) test
	$(MAKE) lint

app:
	uv run streamlit run app.py

run:
	docker compose up --build

stop:
	docker compose down

reset:
	uv run rota reset
