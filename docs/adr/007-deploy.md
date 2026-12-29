# ADR-007: Deploy the dashboard as a static site and the API as one container

Status: accepted (Day 15). Date: 2026-12-27.

## Context

Day 15 needs a public URL, a demo video and a final README. The project must
stay at zero cost and keep the source PDFs and the DuckDB warehouse out of
public hosting. The dashboard reads only the committed `data/digest/digest.json`.
The API has no required database: `/`, `/health`, `/version` and `/metrics` work
from the committed digest and forecast files.

## Decision

- **Dashboard: GitHub Pages, static export.** `next.config.mjs` sets
  `output: "export"`. `next build` writes `dashboard/out/` (HTML, CSS, JS).
  `.github/workflows/pages.yml` builds it with `NEXT_PUBLIC_BASE_PATH` set to
  the repository name (`/${{ github.event.repository.name }}`) and publishes it
  with `actions/deploy-pages`, so a repo rename needs no edit there. The crawler
  user agent URL comes from one constant, `REPO_URL` in `src/palengke/config.py`. The page reads the digest at build time, so a change
  to `data/digest/digest.json` triggers a new deploy. No server and no account
  beyond the repository are needed. One-time setup: in the repository, set
  Settings -> Pages -> Build and deployment -> Source to "GitHub Actions".
- **API: one Docker image, run on Fly.io or Render.** The root `Dockerfile`
  installs the OpenMP runtime (`libgomp1`, needed by LightGBM), the project
  with `uv sync --frozen --no-dev`, and starts uvicorn on
  port 8080. `fly.toml` and `render.yaml` hold the free-tier settings and the
  `/health` check. The image copies `data/digest` and `data/forecast`, not the
  warehouse, so the data-quality gauge is left out on the host. The API is
  deployed: Render built the `render.yaml` Blueprint from this repo and serves
  the container on the free plan at https://palengke-api-ecma.onrender.com.
  `fly.toml` stays as the Fly.io alternative.
- **Daily refresh: GitHub Actions schedule.** `.github/workflows/daily.yml` runs
  at 22:00 UTC (06:00 Manila). It runs the LangGraph pipeline with the 28 newest
  DA PDFs, rebuilds the digest and the report, applies the groundedness gate,
  commits `data/digest/digest.json` and `reports/digest.md`, then dispatches
  `pages.yml` with `gh workflow run`. The digest file carries `generated_at`, so
  the workflow compares the new digest JSON with the committed one after it
  removes `generated_at`. When the rest is equal, it skips the commit and the
  Pages dispatch. When a claim, a price or a source row differs, it commits.
  The dispatch is needed because a commit made with `GITHUB_TOKEN` does not
  trigger push workflows. A failed run stops before the commit and the
  dashboard keeps the last good digest. The first
  version used 14 PDFs, which is enough for the week-on-week moves but not for
  the 14-edition spike baseline, so the run missed one spike claim; 28 PDFs
  cover both weeks and the baseline.
- **API image check in CI.** The `docker` job in `ci.yml` builds the image,
  starts the container and requires 200 from `/`, `/health`, `/version` and
  `/metrics`. A missing runtime library such as `libgomp1` fails CI.
- **API root.** `GET /` returns the name, version, description, disclaimer and
  the endpoint list, so the disclaimer is in the API itself (PROPOSAL section 11).
- **Postgres + Neon.** The brief names Neon as the managed Postgres target. The
  deployed API does not use Postgres, so this ADR does not wire Neon in. It stays
  the target if the LangGraph checkpoints or the RAG corpus move off local files.

## Limits

- The dashboard shows the digest of the last commit. The daily workflow
  refreshes it at 06:00 Manila time; a scheduled run is not tested on every
  data-source change. When only `generated_at` changed, the workflow skips the
  commit, so the dashboard freshness time stays at the last content change. The
  dashboard footer says this in plain words.
- The `docker` job in CI builds and runs the image locally on the runner; it
  does not push the image to a registry.
- The API image was built and run locally with Docker Desktop, and the
  `docker` job in CI does the same on every push. The live API was checked on
  2026-12-28: `/`, `/health`, `/version` and `/metrics` each returned 200, and
  `/metrics` showed groundedness 1 (7 of 7 claims), freshness 12.75 hours and
  WAPE 0.0619. The static export was built and checked locally. Render redeploys
  on each new commit to `main`, including the digest commits from the daily
  workflow.
- The Render free plan sleeps the service after about 15 minutes without
  traffic. The first request after that takes about one minute; the checks
  above saw one 502 and 20 seconds of retry before the first 200. The free
  plan also gives no uptime guarantee.
- No secret is stored in the repository. Hosting tokens stay in the user's
  account or in GitHub Secrets.
