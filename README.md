# Palengke

Daily Philippine food price monitor, SRP watch and forecast.

Palengke collects public food price data from the Department of Agriculture, the
Department of Trade and Industry and the Philippine Statistics Authority. It turns
scattered PDFs and statistical tables into one price warehouse, flags prices above
the suggested retail price, detects price spikes, forecasts the next period, and
explains each movement with a citation to the source document.

**Live:** [dashboard](https://m1co0.github.io/palengke-ph/) and [API](https://palengke-api-ecma.onrender.com). The API runs on the Render free plan, so the first request after about 15 minutes without traffic takes about one minute.

**Status:** Phase 1 complete (Day 15 of 15). DA PDF fetch, parse and normalise, PSA OpenSTAT monthly series in DuckDB, DTI SRP bulletins parsed with alias matching, a 30-PDF extraction gold set with an accuracy report, the DA and DTI facts in DuckDB with a data-quality score per run, SRP flags and price-spike alerts with 33 hand-checked events, a rolling-origin forecast backtest that compares a seasonal-naive baseline with LightGBM, a resumable LangGraph pipeline over the whole run, cited answers over RA 7581 and DA/DTI advisories for 10 sample questions, a weekly digest in English, Tagalog and SMS with a groundedness CI gate, a Next.js dashboard published on GitHub Pages, and Prometheus metrics in a Docker image.

## Demo

A 70-second demo video walks through the problem, the pipeline, the measured
results and this week's digest: [palengke-demo.mp4](docs/demo/palengke-demo.mp4).
It is a screen-recording-free text video, so it shows no live app footage.

## Measured results

Every number below comes from a committed report. No number is a target.

| Metric | Value | Report |
|---|---|---|
| Extraction on 30 PDFs (1353 gold rows) | row recall 100.00%, price accuracy 100.00% | [reports/extraction.md](reports/extraction.md) |
| Data quality, 198 DA documents, 46,378 rows | 100.00 / 100 | [reports/quality.md](reports/quality.md) |
| Spike alerts, hand-checked | 32 of 33 confirmed, precision 96.97% | [reports/alerts.md](reports/alerts.md) |
| Forecast WAPE, 49 origins, 392 forecasts | 7.13% seasonal-naive, 6.19% LightGBM | [reports/forecast.md](reports/forecast.md) |
| Cited answers, 10 sample questions | 10 of 10 cited, 15 of 15 sentences grounded | [reports/explain.md](reports/explain.md) |
| Weekly digest, 2026-12-22 to 2026-12-28 | 7 of 7 claims grounded, 0 gate failures | [reports/digest.md](reports/digest.md) |
| Freshness at digest build | 12.75 hours | [reports/digest.md](reports/digest.md) |

## Cost

Hosting and model spend: **$0**. The project calls no paid API and no LLM. The
dashboard is static HTML on GitHub Pages. The API is one small container on the
Render free plan. The digest, metrics and RAG run from committed files
and local packages.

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

CI has three jobs. `quality` runs lint, format, types, the digest groundedness gate,
unit tests and the forecast WAPE gate on the committed monthly series. `eval` fetches
the 27 DA PDFs and 3 DTI bulletins of the gold set with the polite fetchers, then
runs the extraction gate and the full test suite on them. The raw PDFs stay out of
git and are restored from the Actions cache when the gold list does not change.
`docker` builds the API image, starts the container and checks that `/`, `/health`,
`/version` and `/metrics` return 200, so a missing runtime library fails CI.

A `daily` workflow (`.github/workflows/daily.yml`) runs at 06:00 Manila time
(22:00 UTC). It runs the whole pipeline with the 28 newest DA PDFs, rebuilds
`data/digest/digest.json` and `reports/digest.md`, applies the groundedness gate,
commits the new files and dispatches the Pages deploy. When the claims and
prices match the committed digest, and only `generated_at` changed, it skips the
commit and the Pages dispatch; the dashboard footer says that the shown build
time is then the last content change. A failed run stops before the commit, so the
dashboard keeps the last good digest. Start it by hand from Actions -> daily ->
Run workflow.

| Endpoint | Purpose |
|---|---|
| `GET /` | Name, version, disclaimer and the endpoint list. |
| `GET /health` | Liveness. No database call. |
| `GET /version` | Name, version and environment. |
| `GET /metrics` | Prometheus gauges: digest freshness, groundedness, DQ score, forecast WAPE. |

The dashboard lives in `dashboard/` (Next.js 15): `cd dashboard && npm install &&
npm run dev` serves it on `http://127.0.0.1:3000` from the committed
`data/digest/digest.json`.

## Deploy

- **Dashboard (GitHub Pages).** `.github/workflows/pages.yml` builds the static
export (`dashboard/out/`) and publishes it. One-time setup: in the repository,
set Settings -> Pages -> Build and deployment -> Source to "GitHub Actions".
The site then lives at the dashboard link above (base path = repository name).
The Pages base path is derived from the repository name in the workflow, and
the only repo URL in code is `REPO_URL` in `src/palengke/config.py`, so a future
rename needs at most that one constant.
- **API (Render).** The live API is at https://palengke-api-ecma.onrender.com.
It runs the root `Dockerfile` on the Render free plan (region Singapore, health
check `/health`) from the `render.yaml` Blueprint. The image carries the digest
and forecast files, not the warehouse, so the data-quality gauge is not
exposed on the host. On the free plan the service sleeps after about 15 minutes
without traffic, so the first request takes about one minute. `fly.toml` holds
the same settings for Fly.io if you prefer it.
- **Neon Postgres.** Not needed by the deployed API. It stays the target if the
checkpoints or the RAG corpus move off local files.

See [docs/adr/007-deploy.md](docs/adr/007-deploy.md). The static export was
built and checked locally, and it is live on GitHub Pages. The Docker image was
built and run locally with Docker Desktop. On 2026-12-28 the live API returned
200 from `/`, `/health`, `/version` and `/metrics`. Live `/metrics` showed
groundedness 1 (7 of 7 claims), freshness 12.75 hours and WAPE 0.0619, with
no data-quality gauge.

## Project layout

```
src/palengke/       application code (config, API, pipeline modules)
dashboard/          Next.js 15 dashboard for the weekly digest
tests/              pytest suite
docs/               proposal and architecture decision records
docs/adr/           one file per important technical decision
docs/demo/          demo video
infra/initdb/       Postgres bootstrap SQL
.github/workflows/  CI (quality, eval, docker), Pages deploy, daily pipeline
Dockerfile          API image (Fly.io, Render)
fly.toml            Fly.io free-plan config
render.yaml         Render free-plan blueprint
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
`python -m palengke.evaluate.extraction`. Day 9 loads the DA daily PDFs (198 at
the latest refresh) and the 3 DTI SRP bulletins into DuckDB (`python -m palengke.warehouse.facts`) and scores
the DA facts against the four ADR-003 checks
(`python -m palengke.evaluate.quality --report reports/quality.md`); see
[reports/quality.md](reports/quality.md) and [docs/schema.md](docs/schema.md). Day 10
adds the SRP check and the price-spike alerts
(`python -m palengke.evaluate.alerts --report reports/alerts.md`): 33 spike events
were checked against their source pages and 32 were confirmed, precision 96.97%.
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
by a bilingual speaker. Day 15 adds the deploy config: static Next.js export
published on GitHub Pages, the API `Dockerfile` with `fly.toml` and
`render.yaml`, a `GET /` endpoint that carries the disclaimer, the demo video in
`docs/demo/` and this final README; see [docs/adr/007-deploy.md](docs/adr/007-deploy.md).

## Limitations

- A digest week is the last 7 DA editions, not 7 calendar days.
- The forecast is statistical, not causal. It does not know about typhoons, fuel
  prices or policy changes, and it is not a prediction of inflation.
- The Tagalog digest comes from fixed templates and is not yet reviewed by a
  bilingual speaker.
- The digest does not forecast; the PSA monthly series end at 2021-01.
- The daily workflow refreshes the digest at 06:00 Manila time. It commits
  only when the digest content changed, not when only the build time changed. If
  a data source fails, the run stops before the commit and the dashboard keeps
  the last good digest.
- SRP matching is approximate: an SRP applies to a brand and pack size, not to a
  loose market good.
- Prices are DA market observations. They can be delayed, incomplete or wrong.

## Disclaimer

Palengke is an independent, non-commercial research project. It is **not** an official
service of the Department of Agriculture, the Department of Trade and Industry or the
Philippine Statistics Authority, and it is not affiliated with them. Always check the
official source before making a purchase, business or policy decision. Prices in this
project may be delayed, incomplete or wrong.

## Attribution

Source data belongs to DA, DTI and PSA. This repository stores derived tables only, not
copies of source PDFs. Quoted figures keep a link to the source document and page.
