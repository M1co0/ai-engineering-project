# Palengke

Daily Philippine food price monitor, SRP watch and forecast.

Palengke collects public food price data from the Department of Agriculture, the
Department of Trade and Industry and the Philippine Statistics Authority. It turns
scattered PDFs and statistical tables into one price warehouse, flags prices above
the suggested retail price, detects price spikes, forecasts the next period, and
explains each movement with a citation to the source document.

**Status:** Phase 1 (Day 14 of 15). DA PDF fetch, parse and normalise, PSA OpenSTAT monthly series in DuckDB, DTI SRP bulletins parsed with alias matching, a 30-PDF extraction gold set with an accuracy report, the DA and DTI facts in DuckDB with a data-quality score per run, SRP flags and price-spike alerts with 32 hand-checked events, a rolling-origin forecast backtest that compares a seasonal-naive baseline with LightGBM, a resumable LangGraph pipeline over the whole run, cited answers over RA 7581 and DA/DTI advisories for 10 sample questions (groundedness 100%, 15 of 15 answer sentences), and a weekly digest in English, Tagalog and SMS with 7 of 7 claims grounded, a Next.js dashboard and Prometheus metrics.

## The problem

Food price data in the Philippines is public but hard to use. The DA publishes a new
price PDF almost every day. DTI publishes SRP bulletins as large PDF posters. PSA
publishes long monthly series in a statistical database. A household, a student
researcher or a local reporter cannot easily answer three simple questions:

1. Is this price fair compared with the SRP?
2. Is this price rising faster than usual?
3. Where does this number come from?

Palengke answers these three questions and shows its evidence.

## What it will do

- **Ingest** daily DA price PDFs, DTI SRP bulletins and PSA monthly series.
- **Clean** the data: units, duplicates, missing markets, outliers, and a
  data-quality score for every ingest run.
- **Flag** prices above SRP and price spikes against a rolling baseline.
- **Forecast** the next period per commodity, next to a seasonal-naive baseline.
- **Explain** a movement with citations from DA/DTI documents and RA 7581.
- **Publish** a weekly digest in English and Tagalog, plus an SMS-length version.

## Architecture (target)

```
DA daily PDFs ─┐
DTI SRP PDFs ──┼─> ingest ─> extract ─> validate ─> warehouse (DuckDB/Parquet)
PSA PXWeb API ─┘                                      │
                                                      ├─> SRP check, spike alerts
                                                      ├─> forecast + backtest
RA 7581 / advisories ─> RAG corpus (pgvector) ────────┴─> explain with citations
                                                              │
                                                      weekly digest + dashboard
```

Planned stack: FastAPI, DuckDB + Parquet, Postgres + pgvector, LangGraph, LightGBM,
Langfuse, Next.js. See [docs/PROPOSAL.md](docs/PROPOSAL.md) for the full plan.

## Data sources

| Source | Used for | Notes |
|---|---|---|
| [DA Price Monitoring](https://www.da.gov.ph/price-monitoring/) | Daily Price Index PDFs, weekly averages | Public government documents. Attribute DA. Do not redistribute the PDFs. |
| [DA Price Watch](http://bantaypresyo.da.gov.ph/) | Daily prices per major market | Public. Rate-limited fetching only. |
| [DTI e-Presyo](https://www.dti.gov.ph/konsyumer/e-presyo) | SRP bulletins for basic necessities | Public PDFs. Attribute DTI. |
| [PSA OpenSTAT](https://openstat.psa.gov.ph/Database/Economic-and-Financial-Statistics/Prices/Retail-Prices) | Monthly retail price series | Public statistical tables (PXWeb API). Attribute PSA. |
| [RA 7581, Price Act](https://lawphil.net/statutes/repacts/ra1992/ra_7581_1992.html) | Rules for SRP and price freezes | Public statute text. |
| [PSA PSGC](https://psa.gov.ph/classification/psgc) | Region, province and city codes | Public reference data. |

## Quickstart

```bash
# 1. Install dependencies (uv is required: https://docs.astral.sh/uv/)
uv sync

# 2. Optional local services: Postgres + pgvector, Langfuse
cp .env.example .env
docker compose up -d

# 3. Run the checks
uv run ruff check .
uv run pyright
uv run pytest

# 4. Start the API on 127.0.0.1:8000
uv run uvicorn palengke.main:app --reload --host 127.0.0.1 --port 8000
```

`make check` runs the same three checks as CI. On Windows, use the `uv run` commands
directly if `make` is not installed.

CI has two jobs. `quality` runs lint, format, types, the digest groundedness gate,
unit tests and the forecast WAPE gate on the committed monthly series. `eval` fetches
the 27 DA PDFs and 3 DTI bulletins of the gold set with the polite fetchers, then
runs the extraction gate and the full test suite on them. The raw PDFs stay out of
git and are restored from the Actions cache when the gold list does not change.

| Endpoint | Purpose |
|---|---|
| `GET /health` | Liveness. No database call. |
| `GET /version` | Name, version and environment. |
| `GET /metrics` | Prometheus gauges: digest freshness, groundedness, DQ score, forecast WAPE. |

The dashboard lives in `dashboard/` (Next.js 15): `cd dashboard && npm install &&
npm run dev` serves it on `http://127.0.0.1:3000` from the committed
`data/digest/digest.json`.

## Project layout

```
src/palengke/       application code (config, API, pipeline modules)
dashboard/          Next.js 15 dashboard for the weekly digest
tests/              pytest suite
docs/               proposal and architecture decision records
docs/adr/           one file per important technical decision
infra/initdb/       Postgres bootstrap SQL
.github/workflows/  CI: lint, format, types, tests, gold gate
```

## Roadmap

Days 3-15 add the DA fetcher, PDF extraction, PSA client, SRP parsing, gold-set
evaluation, data-quality layer, SRP and spike alerts, forecast with backtest,
LangGraph pipeline, RAG explanations, and the deployed dashboard. The full schedule
with acceptance criteria is in [docs/PROPOSAL.md](docs/PROPOSAL.md). Day 7 adds
the DTI SRP fetcher (`python -m palengke.ingest.dti_srp`) and parser
(`python -m palengke.extract.dti_srp`); see [docs/schema.md](docs/schema.md). Day 8
adds the 30-PDF extraction gold set under `data/gold/` and the accuracy report in
[reports/extraction.md](reports/extraction.md), written by
`python -m palengke.evaluate.extraction`. Day 9 loads 190 DA daily PDFs and the
3 DTI SRP bulletins into DuckDB (`python -m palengke.warehouse.facts`) and scores
the DA facts against the four ADR-003 checks
(`python -m palengke.evaluate.quality --report reports/quality.md`); see
[reports/quality.md](reports/quality.md) and [docs/schema.md](docs/schema.md). Day 10
adds the SRP check and the price-spike alerts
(`python -m palengke.evaluate.alerts --report reports/alerts.md`): 32 spike events
were checked against their source pages and 31 were confirmed, precision 96.88%.
See [reports/alerts.md](reports/alerts.md). Day 11 backtests the one-month-ahead
forecast of the 8 PSA monthly series over 49 rolling origins
(`python -m palengke.evaluate.forecast --report reports/forecast.md`): the
seasonal-naive baseline has WAPE 7.13% and LightGBM 6.19%, so the model ships.
See [reports/forecast.md](reports/forecast.md). Day 12 puts the fetch, facts,
quality, alerts and forecast steps in one LangGraph graph with a SQLite checkpoint
(`python -m palengke.pipeline run`). A failed run resumes on the same `--run-id`
and does not repeat finished steps; see [docs/adr/004-pipeline-checkpoints.md](docs/adr/004-pipeline-checkpoints.md). Day 13 adds the explanation layer over 8 public documents (RA 7581, four DA advisories and three DTI SRP bulletins, 109 chunks) with BM25 retrieval and extractive answers that carry a citation on every sentence
(`python -m palengke.explain.rag ask "..."` or `report --report reports/explain.md`). All 10 sample questions get a cited answer that resolves to the expected chunk; see [reports/explain.md](reports/explain.md) and [docs/adr/005-rag-explanations.md](docs/adr/005-rag-explanations.md). Day 14 adds the weekly digest in English, Tagalog and SMS
(`python -m palengke.digest.weekly --report reports/digest.md`) for the last 7 DA
editions, 2026-12-14 to 2026-12-20: 7 claims, 7 of 7 with a source row, 0 gate
failures. `python -m palengke.digest.weekly --check` is the groundedness CI gate;
see [reports/digest.md](reports/digest.md) and
[docs/adr/006-digest-and-metrics.md](docs/adr/006-digest-and-metrics.md). The same
day adds `GET /metrics` (Prometheus gauges) and the Next.js dashboard in
`dashboard/`. The Tagalog text is a template translation and is not yet reviewed
by a bilingual speaker.

## Disclaimer

Palengke is an independent, non-commercial research project. It is **not** an official
service of the Department of Agriculture, the Department of Trade and Industry or the
Philippine Statistics Authority, and it is not affiliated with them. Always check the
official source before making a purchase, business or policy decision. Prices in this
project may be delayed, incomplete or wrong.

## Attribution

Source data belongs to DA, DTI and PSA. This repository stores derived tables only, not
copies of source PDFs. Quoted figures keep a link to the source document and page.
