# ADR-006: Weekly digest, groundedness gate, dashboard and metrics

- Status: accepted
- Date: 2026-12-26
- Deciders: project author

## Context

The proposal sets three targets for Day 14: a weekly digest in English and
Tagalog plus a 160-character SMS form, a Next.js dashboard, and Prometheus
metrics. ADR-003 adds one CI gate to this work: the percent of digest claims
without a source row must stay at 0.

The project must stay zero-cost and run without an API key. A language model
for translation would add cost and would make the Tagalog text hard to check.
A claim is only useful if a reader can open the source PDF page and find the
printed price.

## Decision

1. **Digest week.** A week is the last 7 DA price editions in the warehouse,
   compared with the 7 editions before it. The DA does not print on every day,
   so a calendar week would be ragged. The report says this instead of calling
   it a calendar week.
2. **Claims.** The digest lists the 3 largest average rises, the 3 largest
   average falls (per commodity id and unit, needs at least 3 priced days in
   both weeks), and every price-spike event that starts in the week. Each
   sentence is a claim with an id (`c01`...), an English text, a Tagalog text
   and its source rows (document id, date, page, commodity, specification,
   unit, printed price).
3. **No language model.** English and Tagalog come from fixed templates. The
   Tagalog is a template translation. The report and the dashboard state that
   it is not yet reviewed by a bilingual speaker. The SMS form is built from
   the same claims and is cut to 160 characters or less.
4. **Groundedness gate (ADR-003).** `python -m palengke.digest.weekly --check`
   reads `data/digest/digest.json` and fails when any claim has no source row,
   when a row lacks a document id, page or positive price, when a price claim
   does not match both weekly averages recomputed from its rows, or when a
   spike claim has no row that repeats the flagged price. It runs in the CI
   `quality` job and in `tests/test_digest.py`. The committed digest holds the
   evidence rows, so the gate needs no warehouse and no network.
5. **Prometheus metrics.** `GET /metrics` returns the text exposition format
   with gauges only: digest freshness in hours (from the latest DA edition date
   to the digest update time), digest claim counts, a 1/0 grounded flag, the
   latest data-quality score, and the shipped forecast WAPE. Values are read
   from the committed digest JSON, the forecast baseline JSON and the DuckDB
   `dq_runs` table. A missing file leaves the metric out; the endpoint never
   fails on a fresh checkout.
6. **Dashboard.** `dashboard/` is a Next.js 15 app that reads the committed
   `data/digest/digest.json` at build time and renders English, Tagalog, SMS,
   the stat cards and the claim-to-source table. It shows the disclaimer and
   the DA attribution. No accounts and no user data.

## Consequences

Positive:

- Every digest sentence can be checked against printed source rows in one
  command, in CI and on a laptop.
- No API cost, no key, and the same input always gives the same output.
- The dashboard shows the same numbers as the gate.

Negative:

- Template text is less natural than a reviewed translation.
- Averages group by commodity id and unit, so origin, brand and specification
  can share one average. The report says this.
- Changes to the digest templates change the committed digest and report, so
  both need a rebuild in the same commit.

## Alternatives considered

- **LLM-written digest and translation.** Better prose, but adds cost, a second
  source of unverified text, and a new failure mode. Deferred.
- **A negative claim ("no price was above SRP").** It has no single source row,
  so the gate would have to trust it. Not included as a claim.
- **Dashboard fetching the API at runtime.** Adds a server dependency for a
  static weekly page. The committed JSON is enough for Day 14; Day 15 can point
  the dashboard at a deployed API if needed.
