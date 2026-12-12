# ADR-001: DuckDB and Parquet for prices, Postgres and pgvector for documents

- Status: accepted
- Date: 2026-12-12
- Deciders: project author

## Context

Palengke stores two very different kinds of data.

1. **Price facts.** Many narrow rows, mostly append-only, scanned by date range and
   commodity. A year of daily prices across about 20 commodities and a few regions is
   in the millions of rows. Queries aggregate: median price per week, change versus
   the previous week, forecast input windows.
2. **Documents and run state.** Source PDFs metadata, text chunks, embeddings,
   extracted claims, evaluation results, and LangGraph checkpoints. These need
   transactions, unique constraints and vector search.

A single Postgres instance could hold both, but every analytics query would compete
with API traffic, and a columnar scan over millions of rows is not what row storage is
good at. A separate cloud warehouse is not acceptable: the project must cost nothing
and run on a laptop.

## Decision

- Store price facts as **Parquet** files, partitioned by `year/month`, queried through
  **DuckDB** from the API and the batch jobs.
- Store documents, chunks, embeddings, claims, evaluation runs and graph checkpoints
  in **Postgres 16 + pgvector**.
- Keep a thin **`PriceStore` interface** in `src/palengke/warehouse/` so the storage
  layer can be replaced without touching analysis code.

## Consequences

Positive:

- Analytics queries run on a columnar engine with no server to operate.
- Parquet files are portable, inspectable and cheap to rebuild from raw sources.
- One compose file starts everything a developer needs.
- The interface keeps the door open for ClickHouse or Postgres-only later.

Negative:

- Two stores means two backup paths and two schemas to keep consistent.
- DuckDB writes need a single writer. Ingest runs as one batch job, never in the
  request path, which keeps this simple.
- Joining price facts with document metadata crosses stores. We join in Python on
  small result sets, and document the pattern.

## Alternatives considered

- **Postgres only.** Simplest, but analytics scans slow down the API and require
  careful indexing. Rejected for v1, kept as a fallback if row counts stay small.
- **BigQuery / Snowflake.** Free tiers exist, but the project must run offline and
  cost nothing.
- **SQLite.** Good for small data, poor for wide aggregations over millions of rows.
