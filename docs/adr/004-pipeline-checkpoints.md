# ADR-004: LangGraph pipeline with SQLite checkpoints for local and CI runs

- Status: accepted
- Date: 2026-12-24
- Deciders: project author

## Context

The daily run is a chain of steps: fetch DA, DTI and PSA data, build the price
facts, score data quality, run the alerts and backtest the forecast. Each step
already runs as its own command and is idempotent. The problem is what happens
when a later step fails: a network error on the forecast or a bad warehouse
write should not force a full re-fetch on the next attempt.

ADR-001 names Postgres + pgvector for LangGraph checkpoints. Postgres is the
target for the deployed service, but local work and the CI `quality` job have no
database server. The pipeline must run with zero cost and no Docker.

## Decision

- Orchestrate the steps with **LangGraph** (`StateGraph`) in
  `src/palengke/pipeline/graph.py`. The graph is one linear path of seven steps,
  with one checkpoint after each step.
- Save checkpoints with **`langgraph-checkpoint-sqlite`** (`SqliteSaver`) in
  `data/checkpoints/pipeline.sqlite` (gitignored). The thread id is the run id.
- **Resume on the same run id.** A step that raises stops the run and the
  checkpoint keeps the finished steps. Running the same `--run-id` again starts
  at the failed step. A new run id runs every step again, and the idempotent
  steps keep the warehouse free of duplicates.
- **Postgres stays the deployment store.** When the service is deployed, swap
  `SqliteSaver` for the Postgres checkpointer in `open_saver`; the graph and the
  step code do not change.

## Amendment (Day 13)

An eighth step, `explain`, appends the cited answers for the ten sample questions
(`palengke.explain.rag`). It reads the committed corpus and does not use the
network. The graph, checkpoint and resume behaviour do not change.

## Consequences

Positive:

- A failed run resumes without repeating finished steps. A test covers it.
- Works offline, in CI and on a laptop with no extra service.
- The run state is one SQLite file, easy to inspect and delete.

Negative:

- Two checkpoint implementations over time: SQLite now, Postgres at deploy.
- A SQLite file is single-host. That is fine for a single batch job.

## Alternatives considered

- **Postgres checkpointer now.** Correct for the deploy target, but adds a
  running database to every local run and to CI. Rejected for Day 12.
- **No checkpointer, rerun from the start.** Simple, but the acceptance criteria
  ask for a resumable run.
- **Custom JSON state file.** Works, but loses the LangGraph graph, edges and
  replay behaviour, and the project already chose LangGraph.
