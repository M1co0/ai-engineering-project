.DEFAULT_GOAL := help
.PHONY: help install dev lint fmt typecheck test check fetch parse normalize psa srp srp-parse facts gold gold-check quality alerts forecast forecast-check pipeline pipeline-status rag explain explain-ask digest digest-check metrics up down logs

help: ## Show available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "%-12s %s\n", $$1, $$2}'

install: ## Create the venv and install dependencies
	uv sync

dev: ## Run the API with reload on 127.0.0.1:8000
	uv run uvicorn palengke.main:app --reload --host 127.0.0.1 --port 8000

lint: ## Lint with ruff
	uv run ruff check .

fmt: ## Format with ruff
	uv run ruff format .

typecheck: ## Type check with pyright
	uv run pyright

test: ## Run the test suite
	uv run pytest

fetch: ## Download the newest DA daily price PDFs into data/raw
	uv run python -m palengke.ingest.da_prices

parse: ## Parse the newest cached DA PDFs and print sample rows
	uv run python -m palengke.extract.da_price_tables --limit 5 --sample 20

normalize: ## Normalise the newest cached DA PDFs and print sample rows
	uv run python -m palengke.extract.normalize --limit 5 --sample 20

psa: ## Fetch PSA OpenSTAT monthly series into DuckDB
	uv run python -m palengke.ingest.psa_openstat --since 2015

srp: ## Fetch the DTI SRP bulletins into data/raw/dti
	uv run python -m palengke.ingest.dti_srp

srp-parse: ## Parse the cached DTI SRP bulletins and print sample rows
	uv run python -m palengke.extract.dti_srp --sample 15

facts: ## Load the normalised DA and DTI rows into DuckDB
	uv run python -m palengke.warehouse.facts

gold: ## Score the parsers against the gold set and write the report
	uv run python -m palengke.evaluate.extraction --report reports/extraction.md

gold-check: ## Score the parsers against the gold set and apply the baseline gate
	uv run python -m palengke.evaluate.extraction

quality: ## Score the DA daily facts and write the data-quality report
	uv run python -m palengke.evaluate.quality --report reports/quality.md

alerts: ## Run the SRP check and the price-spike alerts, then write the report
	uv run python -m palengke.evaluate.alerts --report reports/alerts.md

forecast: ## Backtest the one-month forecast and write the forecast report
	uv run python -m palengke.evaluate.forecast --report reports/forecast.md

forecast-check: ## Apply the forecast WAPE gate against the committed baseline
	uv run python -m palengke.evaluate.forecast --check

pipeline: ## Run the resumable LangGraph pipeline (fetch, facts, quality, alerts, forecast)
	uv run python -m palengke.pipeline run

pipeline-status: ## Show the saved state of a pipeline run (RUN_ID=...)
	uv run python -m palengke.pipeline status --run-id $(RUN_ID)

rag: ## Fetch missing RAG sources and rebuild the committed corpus
	uv run python -m palengke.explain.rag build

explain: ## Answer the 10 sample questions and write reports/explain.md
	uv run python -m palengke.explain.rag report --report reports/explain.md

explain-ask: ## Ask one question with citations (QUESTION="...")
	uv run python -m palengke.explain.rag ask "$(QUESTION)"

digest: ## Build the weekly digest (EN, TL, SMS), write data/digest/digest.json and reports/digest.md
	uv run python -m palengke.digest.weekly --write-digest data/digest/digest.json --report reports/digest.md

digest-check: ## Apply the groundedness gate to the committed weekly digest
	uv run python -m palengke.digest.weekly --check

metrics: ## Print the Prometheus metrics
	uv run python -m palengke.metrics

check: lint typecheck test ## Run every check that CI runs

up: ## Start Postgres and Langfuse
	docker compose up -d

down: ## Stop the local services
	docker compose down

logs: ## Follow service logs
	docker compose logs -f
