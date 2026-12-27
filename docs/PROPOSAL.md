# Palengke: daily Philippine food price monitor, SRP watch and forecast

Status: approved plan, Phase 1 complete (Day 15 of 15).
Owner: solo build, 15 working days, one meaningful commit per day.

## 1. Problem

Food prices in the Philippines are public data, but they are not usable data.

- The DA posts a **Daily Price Index PDF** almost every day, plus weekly averages and
  seasonal guides.
- DTI publishes **SRP bulletins** as large A3 PDF posters for basic necessities and
  prime commodities.
- PSA publishes **monthly retail price series** for agricultural commodities by region
  and province, in a statistical database with its own query interface.

A resident in Cogeo, Antipolo cannot tell whether ₱65 per kilo for galunggong is fair.
A student journalist cannot see a spike forming before it hits the news. A small
canteen owner cannot compare a supplier price with the SRP. The data exists, but
someone has to join three sources, clean them and explain them every day.

## 2. Users and jobs to be done

| User | Job | What Palengke gives them |
|---|---|---|
| Household buyer | "Is this price fair?" | Price vs SRP, with the source page |
| Student researcher / journalist | "What changed this week?" | Spike list, weekly digest, citation |
| Small food business | "What will next month cost?" | Forecast with an error range and a baseline |
| Data-curious engineer | "Can I see the pipeline?" | Open repo, gold set, eval reports |

## 3. Scope

In scope for v1:

1. Daily and weekly DA price PDFs (retail, selected agri-fishery commodities).
2. DTI SRP bulletins for basic necessities and prime commodities.
3. PSA OpenSTAT monthly retail prices for long-history comparison.
4. A price warehouse, data-quality score, SRP flags, spike alerts.
5. Forecast with a seasonal-naive baseline and rolling-origin backtest.
6. Explanation layer over RA 7581 and DA/DTI advisories, with citations.
7. Weekly digest in English and Tagalog, plus a 160-character SMS form.
8. Dashboard with price cards, sparklines and a forecast band.

Out of scope for v1: fuel prices, retail store-level scraping, mobile app, user
accounts, real-time streaming, price prediction for individual stores.

## 4. Data sources

| Source | Access | Fields | Licence / notes |
|---|---|---|---|
| DA Price Monitoring page | HTML index with dated PDF links | Date, commodity, specification, unit, price | Government publication. Attribute DA. Do not redistribute PDFs. |
| DA Daily Price Index PDFs | Direct PDF | Same as above, per region | Same |
| DA Price Watch (`bantaypresyo.da.gov.ph`) | HTML tables | Market, commodity, price range | Same, polite crawling only |
| DTI e-Presyo SRP bulletins | Direct PDF links on S3 | Item, brand, pack size, SRP | Government publication. Attribute DTI. |
| PSA OpenSTAT | PXWeb JSON API | Region, commodity, period, price | Government statistics. Attribute PSA. |
| RA 7581 (Price Act) | Public statute text | SRP and price-freeze rules | Public domain statute |
| PSA PSGC | Reference tables | Region / province / city codes | Public reference data |

Rules we follow:

- Identify the client with a real contact address in the `User-Agent`.
- At most one request per second per host, no parallel crawling.
- Cache every response; never fetch the same URL twice in a run.
- Store derived rows, not copies of source PDFs.
- Keep the source URL and page number on every price row.

## 5. HuggingFace tasks used

| Task | Where it is used | Priority |
|---|---|---|
| Table Question Answering | Reading price tables when rule parsing fails | Must |
| Time Series Forecasting | Next-period price per commodity | Must |
| Summarization | Daily PDF to a three-line summary | Must |
| Text Classification | Tagging rows as food, fuel, input, seasonal | Should |
| Document Question Answering | RAG over RA 7581 and DA/DTI advisories | Must |
| Translation | English digest to Tagalog | Should |

## 6. Architecture

```
                 ┌──────────────┐
DA PDFs ────────▶│  ingest      │──▶ raw cache (data/raw, gitignored)
DTI SRP PDFs ───▶│  (fetch +    │
PSA PXWeb API ──▶│   manifest)  │
                 └──────┬───────┘
                        ▼
                 ┌──────────────┐   ┌──────────────────────┐
                 │  extract     │──▶│ DuckDB + Parquet      │
                 │  tables/rules│   │ price warehouse       │
                 └──────┬───────┘   └──────────┬───────────┘
                        ▼                      │
                 ┌──────────────┐              │
                 │  validate    │──▶ DQ score  │
                 └──────┬───────┘              │
                        ▼                      ▼
                 ┌────────────────────────────────────────┐
                 │ analysis: SRP check, spike detection,  │
                 │ forecast (baseline + LightGBM)         │
                 └───────────────┬────────────────────────┘
                                 ▼
                 ┌────────────────────────────────────────┐
                 │ explain: RAG over RA 7581 / advisories │
                 │ every claim carries a source id        │
                 └───────────────┬────────────────────────┘
                                 ▼
                 weekly digest (EN/TL/SMS) + Next.js dashboard
```

Design choices:

- **DuckDB + Parquet** for price facts: columnar scans on millions of rows with no
  server to run. Adopted in ADR-001.
- **Postgres + pgvector** for documents, chunks, claims and LangGraph checkpoints.
  Both stores live in one compose file for local work.
- **Idempotent ingest**: every document has a hash and a status. A re-run never
  duplicates a row.
- **Every number is traceable**: `source_document_id` and `source_page` are required
  columns in the fact table.

## 7. Tech stack

| Layer | Choice | Why |
|---|---|---|
| Language | Python 3.12, uv | Fast installs, locked dependencies |
| API | FastAPI, Pydantic v2 | Typed contracts, OpenAPI for free |
| Warehouse | DuckDB + Parquet | Zero-ops analytics |
| Metadata / RAG | Postgres 16 + pgvector | One database for docs, vectors, checkpoints |
| Orchestration | LangGraph | Explicit graph, resumable state |
| PDF parsing | Docling, pdfplumber, camelot | Different layouts need different tools |
| Forecast | statsmodels baseline, LightGBM | Simple baseline first, tree model second |
| Embeddings | bge-m3 (local) | No vendor lock-in, no per-chunk cost |
| Tracing | Langfuse (self-hosted) | Free, local, prompt versions |
| Metrics | Prometheus | Standard, small footprint |
| UI | Next.js 15 | Dashboard and digest pages |
| CI | GitHub Actions | Lint, types, tests, eval gates |
| Deploy | Fly.io or Render + Neon | Small free tiers |

## 8. Metrics

| Metric | Definition | Where measured |
|---|---|---|
| Extraction accuracy | Row count and price cells correct vs a 30-PDF hand-checked gold set | `reports/extraction.md` |
| Data-quality score | Weighted score: missing markets, outliers, duplicates, unit conflicts | Per ingest run |
| Forecast WAPE | Weighted absolute percentage error, 8 commodities, rolling origin | `reports/forecast.md` |
| Baseline delta | WAPE improvement over seasonal-naive | Same report |
| Alert precision | Share of flagged spikes confirmed by hand on 30 cases | `reports/alerts.md` |
| Groundedness | Share of digest claims with a resolvable source row | Target 100% |
| Freshness | Hours between publication and dashboard update | Prometheus gauge |
| Cost | Hosting and model spend per month | README |

No number goes in the README or on a resume until it is measured and the report is
committed.

## 9. 15-day plan

| Day | Deliverable | Acceptance criteria |
|---|---|---|
| 1 | Repo scaffold, ADRs, CI | CI green, `/health` returns 200 |
| 2 | Docs, compose, settings, tests | ruff, pyright, pytest pass locally |
| 3 | DA PDF fetcher | 30 dated PDFs cached, manifest written, no duplicates on re-run |
| 4 | PDF to text and tables | 5 PDFs parsed, schema agreed, sample rows printed |
| 5 | Row extractor | Unit-normalised rows, tests for edge cases |
| 6 | PSA OpenSTAT client | Monthly series in DuckDB for 8 commodities |
| 7 | DTI SRP parser + alias table | SRP rows match bulletin items for 3 bulletins |
| 8 | Extraction gold set | 30 PDFs labelled, accuracy reported |
| 9 | Data-quality layer | DQ score per run, report committed |
| 10 | SRP + spike alerts | 30 events hand-checked, precision reported |
| 11 | Forecast + backtest | Baseline and model compared, rolling origin |
| 12 | LangGraph pipeline | Resumable run, rerun test passes |
| 13 | RAG explanations | Cited answer for 10 sample questions |
| 14 | Digest, dashboard, metrics | Digest generated, CI gate active |
| 15 | Deploy and document | Public URL, demo video, README final |

## 10. Limitations and honest risks

- PDF layouts change without notice. Any parser needs a fallback and monitoring.
- SRP applies to specific brands and pack sizes, not to loose market goods. Matching
  is approximate and will be reported as such.
- The forecast is statistical, not causal. It does not know about typhoons, fuel
  prices or policy changes, and it should not be read as a prediction of inflation.
- Coverage depends on which markets DA reports on a given day.
- The Tagalog digest is machine-generated from fixed templates. A bilingual
  speaker has not reviewed it yet.

## 11. Ethics and attribution

- Not an official service. A disclaimer appears in the README, the API root and the UI.
- No personal data is collected. No user accounts in v1.
- Source attribution on every figure, with a link to the original document.
- No redistribution of source PDFs; only derived rows and short quotations.
