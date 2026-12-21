# ADR-003: Data-quality score, 30-PDF gold set, and CI gates

- Status: accepted
- Date: 2026-12-12
- Deciders: project author

## Context

Most of the risk in this project is not the model. It is the input. Government PDFs
change layout, mix units (per kilo, per piece, per bundle), use different names for
the same fish (`galunggong`, `Galunggong, Local, Medium`), and sometimes omit a market
for the day. A pipeline that silently ingests a wrong column is worse than one that
stops.

We also need a way to show quality that a reviewer can check in under five minutes.

## Decision

1. **Every ingest run computes a data-quality score** from four checks:
   - completeness: markets and commodities expected versus found,
   - outliers: price more than 3x the 30-day median,
   - duplicates: same commodity, market and date,
   - unit conflicts: the same commodity reported in two units on the same day.
   Score is 0-100, stored with the run, and shown on the dashboard.
2. **A hand-labelled gold set of 30 PDFs** covers the formats seen since 2023,
   including at least 5 broken or unusual files. Each PDF's rows and prices are
   checked by hand once and committed as CSV under `data/gold/`.
3. **CI gates** on four checks:
   - lint, format, types, unit tests (always),
   - extraction accuracy on the gold set must not drop by more than 1 point,
   - forecast WAPE must not get worse than the committed baseline by more than 0.02,
   - percent of digest claims without a source row must stay at 0.
4. **The gold set and reports are versioned** in git. A change in accuracy is visible
   in the diff.

## Consequences

Positive:

- Regressions are caught before they reach the dashboard.
- Reviewers can reproduce the headline numbers from committed files.
- Failures are loud and attributable, not silent.

Negative:

- Hand-labelling 30 PDFs takes most of a day.
- Gate thresholds need occasional adjustment as coverage grows; each change is an ADR
  amendment, not a silent edit.
- Extra compute in CI. Small: the gold set is 30 files and the forecast is a few
  thousand rows.

## Amendment: 2026-12-21

The extraction baseline in `data/gold/baseline.json` was raised from 96.90% to
100.00% for row recall and exact accuracy (price accuracy was already 100.00%,
tolerance stays 0.01). Cause: the parser now reads the 5-column table layout used
on pages 1 and 3 of seven DA PDFs, which closes all 42 missing gold rows. The CI
eval job now fetches the gold-set PDFs and applies this gate on every push.

## Alternatives considered

- **No gold set, trust the LLM output.** Rejected: not measurable.
- **Synthetic test PDFs only.** They do not reproduce real layout drift. Used as
  extra unit tests, not as the gold set.
- **External eval SaaS.** Adds cost and a dependency for a solo project. Rejected.
