"""Prometheus metrics for the Palengke service (Day 14).

Small text exposition at ``GET /metrics`` in the Prometheus 0.0.4 format. No
client library is needed: the service only exposes gauges, read from the files
the project already produces.

- `palengke_digest_freshness_hours`: hours from the latest DA edition to the digest update.
- `palengke_digest_claims_total`: claims in the weekly digest.
- `palengke_digest_claims_with_source`: claims with at least one source row.
- `palengke_digest_grounded`: 1 when the groundedness gate passes, else 0.
- `palengke_data_quality_score`: latest DQ score (0-100) from the DuckDB `dq_runs` table.
- `palengke_forecast_shipped_wape`: shipped forecast WAPE (fraction) from the baseline JSON.

The digest metrics and the forecast metric read `data/digest/digest.json` and
`data/forecast/baseline.json`.

A missing file is not an error: the metric is left out, so the endpoint works
on a fresh checkout.

    python -m palengke.metrics
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from dataclasses import dataclass

from palengke.config import Settings, get_settings
from palengke.digest.weekly import digest_path, freshness_hours, grounding_failures, load_digest
from palengke.evaluate.forecast import baseline_path, load_baseline
from palengke.warehouse.duckdb_store import DuckDbPriceStore


@dataclass(frozen=True, slots=True)
class Metric:
    """One gauge sample."""

    name: str
    help: str
    value: float


def collect_metrics(settings: Settings | None = None) -> list[Metric]:
    """Read the current gauge values from the committed files and the warehouse."""
    active = settings or get_settings()
    metrics: list[Metric] = []

    path = digest_path(active)
    if path.is_file():
        try:
            digest = load_digest(path)
        except ValueError:
            digest = None
        if digest is not None:
            failures = grounding_failures(digest)
            metrics.extend(
                [
                    Metric(
                        "palengke_digest_freshness_hours",
                        "Hours from the latest DA edition date to the digest update time.",
                        freshness_hours(digest),
                    ),
                    Metric(
                        "palengke_digest_claims_total",
                        "Number of claims in the weekly digest.",
                        float(len(digest.claims)),
                    ),
                    Metric(
                        "palengke_digest_claims_with_source",
                        "Number of digest claims with at least one source row.",
                        float(digest.claims_with_source),
                    ),
                    Metric(
                        "palengke_digest_grounded",
                        "1 when every digest claim has a resolvable source row, else 0.",
                        1.0 if not failures else 0.0,
                    ),
                ]
            )

    baseline_file = baseline_path(active)
    if baseline_file.is_file():
        try:
            baseline = load_baseline(baseline_file)
        except (OSError, ValueError, KeyError):
            baseline = None
        if baseline is not None and "shipped_wape" in baseline:
            metrics.append(
                Metric(
                    "palengke_forecast_shipped_wape",
                    "Shipped one-month forecast WAPE from the backtest (fraction).",
                    float(baseline["shipped_wape"]),
                )
            )

    if active.warehouse_path.is_file():
        try:
            latest = DuckDbPriceStore(active.warehouse_path).latest_dq_run()
        except Exception:  # noqa: BLE001 - a broken warehouse must not break /metrics
            latest = None
        if latest is not None and latest.get("score") is not None:
            metrics.append(
                Metric(
                    "palengke_data_quality_score",
                    "Latest data-quality score for the DA daily facts (0-100).",
                    float(str(latest["score"])),
                )
            )

    return metrics


def render_prometheus(metrics: Sequence[Metric]) -> str:
    """Render the samples in the Prometheus text exposition format."""
    lines: list[str] = []
    for metric in metrics:
        lines.append(f"# HELP {metric.name} {metric.help}")
        lines.append(f"# TYPE {metric.name} gauge")
        lines.append(f"{metric.name} {metric.value:.6g}")
    return "\n".join(lines) + ("\n" if lines else "")


def main(argv: Sequence[str] | None = None) -> int:
    """Print the current metrics in the Prometheus text format."""
    parser = argparse.ArgumentParser(
        prog="python -m palengke.metrics",
        description="Print the Palengke Prometheus metrics.",
    )
    parser.parse_args(argv)
    settings = get_settings()
    text = render_prometheus(collect_metrics(settings))
    if not text:
        print("no metrics yet; build the digest first", file=sys.stderr)
        return 1
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
