"""Forecast the next month for 8 PSA monthly series against a seasonal-naive baseline.

Implements ADR-002 and the forecast metric of the proposal:

* **Data**: PSA OpenSTAT monthly retail prices, 8 commodities, national
  (``geolocation_code = '00'``). The series runs 2015-01 to 2021-01 (73 priced
  months per commodity; the source prints no values after 2021-01).
* **Horizon**: one month ahead.
* **Baseline**: seasonal-naive with the recent level: the price 12 months before
  the target month times the ratio of the last month to the same month one year
  earlier.
* **Model**: LightGBM on lag, rolling and calendar features plus a one-hot
  commodity id. Rows are pooled across the 8 commodities.
* **Backtest**: rolling origin. At each origin month the model trains on every
  row whose target month is the origin or earlier, forecasts the next month,
  then rolls forward one month. No target month after the origin is in training.
* **Metrics**: WAPE (sum of absolute errors divided by the sum of actuals) and
  MAPE (mean of absolute percentage errors), per commodity and pooled.

The shipped forecast is the model when its pooled WAPE is lower than the
baseline's; otherwise it is the baseline. ``data/forecast/baseline.json`` holds
the committed WAPE for the CI gate: the shipped WAPE must not get worse by more
than 0.02. ``data/forecast/series.csv`` is the committed copy of the 8 monthly
series, so the gate runs without the warehouse or the network.

Run it after the PSA ingest:

    python -m palengke.evaluate.forecast --report reports/forecast.md
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import lightgbm as lgb
import numpy as np

from palengke.config import Settings, get_settings

GEOLOCATION = "00"
HORIZON_MONTHS = 1
FIRST_TARGET_MONTH = date(2017, 1, 1)
LGBM_ROUNDS = 300
LGBM_PARAMS: dict[str, Any] = {
    "objective": "regression",
    "learning_rate": 0.05,
    "num_leaves": 7,
    "min_data_in_leaf": 5,
    "seed": 42,
    "deterministic": True,
    "force_row_wise": True,
    "verbose": -1,
    "num_threads": 1,
}
BASE_FEATURES = ("lag1", "lag2", "lag3", "lag12", "yoy", "roll3", "roll6", "month_sin", "month_cos")
SERIES_COLUMNS = ("commodity_id", "period", "price_php")
WAPE_TOLERANCE = 0.02


# --------------------------------------------------------------------------- #
# Data
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class MonthlySeries:
    """One commodity's observed monthly prices, oldest first."""

    commodity_id: str
    prices: tuple[tuple[date, Decimal], ...]


@dataclass(frozen=True, slots=True)
class ForecastRecord:
    """One backtest forecast: the actual price and both forecasts for one month."""

    commodity_id: str
    target: date
    actual: Decimal
    baseline: Decimal
    model: Decimal


@dataclass(frozen=True, slots=True)
class CommodityScore:
    """Backtest error of both forecasts for one commodity."""

    commodity_id: str
    forecasts: int
    baseline_wape: float
    model_wape: float
    baseline_mape: float
    model_mape: float

    @property
    def wape_gain(self) -> float:
        """Baseline WAPE minus model WAPE. Positive means the model is better."""
        return self.baseline_wape - self.model_wape


@dataclass(frozen=True, slots=True)
class BacktestResult:
    """One rolling-origin backtest over the pooled monthly series."""

    generated_on: date
    geolocation: str
    horizon_months: int
    origins: int
    commodities: tuple[CommodityScore, ...]
    records: tuple[ForecastRecord, ...]

    @property
    def forecast_count(self) -> int:
        """Number of forecasts scored."""
        return len(self.records)

    @property
    def baseline_wape(self) -> float:
        """Pooled WAPE of the seasonal-naive baseline."""
        return _wape([(float(r.actual), float(r.baseline)) for r in self.records])

    @property
    def model_wape(self) -> float:
        """Pooled WAPE of the LightGBM model."""
        return _wape([(float(r.actual), float(r.model)) for r in self.records])

    @property
    def baseline_mape(self) -> float:
        """Mean absolute percentage error of the baseline."""
        return _mape([(float(r.actual), float(r.baseline)) for r in self.records])

    @property
    def model_mape(self) -> float:
        """Mean absolute percentage error of the model."""
        return _mape([(float(r.actual), float(r.model)) for r in self.records])

    @property
    def shipped(self) -> str:
        """Which forecast ships: ``model`` when its pooled WAPE is lower."""
        return "model" if self.model_wape < self.baseline_wape else "baseline"

    @property
    def shipped_wape(self) -> float:
        """Pooled WAPE of the shipped forecast."""
        return self.model_wape if self.shipped == "model" else self.baseline_wape

    @property
    def wape_gain(self) -> float:
        """Baseline WAPE minus model WAPE on the pooled forecasts."""
        return self.baseline_wape - self.model_wape

    @property
    def better_commodities(self) -> tuple[str, ...]:
        """Commodity ids where the model WAPE is lower than the baseline WAPE."""
        return tuple(c.commodity_id for c in self.commodities if c.model_wape < c.baseline_wape)


def month_number(period: date) -> int:
    """Turn a month into a running integer, so month arithmetic is simple."""
    return period.year * 12 + period.month - 1


def month_from_number(number: int) -> date:
    """Turn the running month integer back into the first day of that month."""
    return date(number // 12, number % 12 + 1, 1)


def month_label(period: date) -> str:
    """Format a month as ``YYYY-MM``."""
    return f"{period.year:04d}-{period.month:02d}"


def load_monthly_series(
    settings: Settings, *, geolocation: str = GEOLOCATION
) -> list[MonthlySeries]:
    """Read the stored PSA monthly prices for one geolocation, observed months only."""
    path = settings.warehouse_path
    if not path.is_file():
        msg = (
            f"no warehouse at {path}; run python -m palengke.ingest.psa_openstat --since 2015 first"
        )
        raise ValueError(msg)
    import duckdb

    try:
        with duckdb.connect(str(path), read_only=True) as con:
            rows = con.execute(
                """
                SELECT commodity_id, period, price_php
                FROM psa_monthly_prices
                WHERE geolocation_code = ? AND price_php IS NOT NULL
                ORDER BY commodity_id, period
                """,
                [geolocation],
            ).fetchall()
    except duckdb.CatalogException as exc:
        msg = (
            f"psa_monthly_prices is missing in {path}; "
            "run python -m palengke.ingest.psa_openstat --since 2015"
        )
        raise ValueError(msg) from exc

    grouped: dict[str, list[tuple[date, Decimal]]] = {}
    for commodity_id, period, price_php in rows:
        grouped.setdefault(commodity_id, []).append((period, price_php))
    if not grouped:
        msg = (
            f"psa_monthly_prices has no rows for geolocation {geolocation}; "
            "run python -m palengke.ingest.psa_openstat --since 2015"
        )
        raise ValueError(msg)
    return [MonthlySeries(commodity_id=cid, prices=tuple(grouped[cid])) for cid in sorted(grouped)]


def load_series_csv(path: Path) -> list[MonthlySeries]:
    """Read the committed monthly series copy from CSV."""
    if not path.is_file():
        msg = f"no series file at {path}"
        raise ValueError(msg)
    grouped: dict[str, list[tuple[date, Decimal]]] = {}
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or ()) != SERIES_COLUMNS:
            msg = f"{path}: expected columns {SERIES_COLUMNS}, got {reader.fieldnames}"
            raise ValueError(msg)
        for line_number, raw in enumerate(reader, start=2):
            commodity_id = (raw["commodity_id"] or "").strip()
            try:
                period = date.fromisoformat((raw["period"] or "").strip())
                price = Decimal((raw["price_php"] or "").strip())
            except Exception as exc:  # noqa: BLE001 - report the line, not the parser
                msg = f"{path}:{line_number}: bad period or price"
                raise ValueError(msg) from exc
            if not commodity_id or period.day != 1:
                msg = f"{path}:{line_number}: commodity_id and first-of-month period are required"
                raise ValueError(msg)
            grouped.setdefault(commodity_id, []).append((period, price))
    return [
        MonthlySeries(commodity_id=cid, prices=tuple(sorted(grouped[cid])))
        for cid in sorted(grouped)
    ]


def write_series_csv(series: Sequence[MonthlySeries], path: Path) -> None:
    """Write the observed monthly series to CSV, oldest first per commodity."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(SERIES_COLUMNS)
        for item in sorted(series, key=lambda s: s.commodity_id):
            for period, price in sorted(item.prices):
                writer.writerow([item.commodity_id, period.isoformat(), f"{price:.2f}"])


# --------------------------------------------------------------------------- #
# Baseline, features and metrics
# --------------------------------------------------------------------------- #
def seasonal_naive(prices: dict[int, float], target: int) -> float | None:
    """Baseline: the price one year ago, scaled by the last year-over-year move.

    For target month ``t``: ``price[t-12] * price[t-1] / price[t-13]``. Return
    None when any of the three months is missing or the older one is zero.
    """
    same_month_last_year = prices.get(target - 12)
    last_month = prices.get(target - 1)
    year_ago = prices.get(target - 13)
    if same_month_last_year is None or last_month is None or year_ago is None or year_ago == 0:
        return None
    return same_month_last_year * last_month / year_ago


def target_features(prices: dict[int, float], target: int) -> dict[str, float] | None:
    """Lags, rolling means and calendar terms for one target month. None if short."""
    history = [prices.get(target - lag) for lag in range(1, 14)]
    if any(value is None for value in history):
        return None
    past = [float(value) for value in history if value is not None]
    month = target % 12 + 1
    return {
        "lag1": past[0],
        "lag2": past[1],
        "lag3": past[2],
        "lag12": past[11],
        "yoy": past[0] / past[12],
        "roll3": (past[0] + past[1] + past[2]) / 3,
        "roll6": sum(past[:6]) / 6,
        "month_sin": math.sin(2 * math.pi * month / 12),
        "month_cos": math.cos(2 * math.pi * month / 12),
    }


def _wape(pairs: Sequence[tuple[float, float]]) -> float:
    """Weighted absolute percentage error: sum(|actual - forecast|) / sum(actual)."""
    actuals = sum(actual for actual, _ in pairs)
    if actuals <= 0:
        return 0.0
    return sum(abs(actual - forecast) for actual, forecast in pairs) / actuals


def _mape(pairs: Sequence[tuple[float, float]]) -> float:
    """Mean absolute percentage error."""
    if not pairs:
        return 0.0
    return sum(abs(actual - forecast) / actual for actual, forecast in pairs) / len(pairs)


# --------------------------------------------------------------------------- #
# Backtest
# --------------------------------------------------------------------------- #
def run_backtest(
    series: Sequence[MonthlySeries],
    *,
    first_target: date = FIRST_TARGET_MONTH,
    generated_on: date | None = None,
) -> BacktestResult:
    """Run the rolling-origin backtest for horizon 1 month and return the scores."""
    if not series:
        msg = "no monthly series to forecast"
        raise ValueError(msg)

    commodity_ids = sorted(item.commodity_id for item in series)
    one_hot = tuple(f"is_{cid}" for cid in commodity_ids)
    feature_names = BASE_FEATURES + one_hot

    price_maps: dict[str, dict[int, float]] = {}
    features: dict[tuple[str, int], dict[str, float]] = {}
    targets: dict[tuple[str, int], float] = {}
    for item in sorted(series, key=lambda s: s.commodity_id):
        prices = {month_number(period): float(price) for period, price in item.prices}
        price_maps[item.commodity_id] = prices
        for target in sorted(prices):
            terms = target_features(prices, target)
            if terms is None:
                continue
            for cid, column in zip(commodity_ids, one_hot, strict=True):
                terms[column] = 1.0 if cid == item.commodity_id else 0.0
            features[(item.commodity_id, target)] = terms
            targets[(item.commodity_id, target)] = prices[target]

    if not targets:
        msg = "no series is long enough to forecast; 13 months of history are needed"
        raise ValueError(msg)

    first_number = month_number(first_target)
    last_number = max(target for _, target in targets)
    origins = [
        target - HORIZON_MONTHS
        for target in range(first_number, last_number + 1)
        if any((cid, target) in targets for cid in commodity_ids)
    ]

    records: list[ForecastRecord] = []
    for origin in origins:
        target = origin + HORIZON_MONTHS
        train_keys = [(cid, number) for (cid, number) in features if number <= origin]
        if not train_keys:
            continue
        x_train = np.array(
            [[features[key][name] for name in feature_names] for key in train_keys], dtype=float
        )
        y_train = np.array([targets[key] for key in train_keys], dtype=float)
        booster = lgb.train(
            LGBM_PARAMS, lgb.Dataset(x_train, label=y_train), num_boost_round=LGBM_ROUNDS
        )
        for cid in commodity_ids:
            key = (cid, target)
            if key not in targets:
                continue
            baseline = seasonal_naive(price_maps[cid], target)
            if baseline is None:
                continue
            x_row = np.array([[features[key][name] for name in feature_names]], dtype=float)
            raw = booster.predict(x_row)
            prediction = max(float(np.asarray(raw, dtype=float).ravel()[0]), 0.0)
            records.append(
                ForecastRecord(
                    commodity_id=cid,
                    target=month_from_number(target),
                    actual=Decimal(f"{targets[key]:.2f}"),
                    baseline=Decimal(f"{baseline:.2f}"),
                    model=Decimal(f"{prediction:.2f}"),
                )
            )

    scores: list[CommodityScore] = []
    for cid in commodity_ids:
        rows = [record for record in records if record.commodity_id == cid]
        if not rows:
            continue
        base_pairs = [(float(r.actual), float(r.baseline)) for r in rows]
        model_pairs = [(float(r.actual), float(r.model)) for r in rows]
        scores.append(
            CommodityScore(
                commodity_id=cid,
                forecasts=len(rows),
                baseline_wape=_wape(base_pairs),
                model_wape=_wape(model_pairs),
                baseline_mape=_mape(base_pairs),
                model_mape=_mape(model_pairs),
            )
        )

    return BacktestResult(
        generated_on=generated_on or datetime.now(UTC).date(),
        geolocation=GEOLOCATION,
        horizon_months=HORIZON_MONTHS,
        origins=len(origins),
        commodities=tuple(scores),
        records=tuple(records),
    )


# --------------------------------------------------------------------------- #
# Baseline and gate
# --------------------------------------------------------------------------- #
def series_path(settings: Settings) -> Path:
    """Committed copy of the monthly series used by the CI gate."""
    return settings.data_dir / "forecast" / "series.csv"


def baseline_path(settings: Settings) -> Path:
    """Committed WAPE baseline for the forecast gate."""
    return settings.data_dir / "forecast" / "baseline.json"


def write_baseline(result: BacktestResult, path: Path) -> None:
    """Write the committed WAPE baseline from a backtest result."""
    payload = {
        "day": 11,
        "metric": "wape",
        "shipped": result.shipped,
        "geolocation": result.geolocation,
        "horizon_months": result.horizon_months,
        "origins": result.origins,
        "forecasts": result.forecast_count,
        "baseline_wape": round(result.baseline_wape, 4),
        "model_wape": round(result.model_wape, 4),
        "shipped_wape": round(result.shipped_wape, 4),
        "tolerance": WAPE_TOLERANCE,
        "note": (
            "Committed baseline for the forecast gate (ADR-002, ADR-003). The shipped "
            "WAPE must not get worse than shipped_wape by more than tolerance. Change "
            "these numbers only with an ADR amendment."
        ),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")


def load_baseline(path: Path) -> dict[str, Any]:
    """Read the committed WAPE baseline."""
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def baseline_failures(
    result: BacktestResult, baseline: dict[str, Any], *, tolerance: float | None = None
) -> list[str]:
    """Return a message when the shipped WAPE is worse than the committed floor."""
    allowed = float(baseline.get("tolerance", WAPE_TOLERANCE)) if tolerance is None else tolerance
    committed = float(baseline["shipped_wape"])
    floor = committed + allowed
    current = result.shipped_wape
    if current > floor:
        return [
            f"shipped WAPE {current:.4f} is above the gate {floor:.4f} "
            f"(committed {committed:.4f} + tolerance {allowed:.2f})"
        ]
    return []


# --------------------------------------------------------------------------- #
# Markdown report
# --------------------------------------------------------------------------- #
def _percent(value: float) -> str:
    return f"{value * 100:.2f}%"


def render_report(result: BacktestResult, *, include_generated: bool = True) -> str:
    """Render the forecast report as Markdown."""
    first_targets = sorted({record.target for record in result.records})
    first_month = first_targets[0] if first_targets else None
    last_month = first_targets[-1] if first_targets else None
    lines: list[str] = ["# Forecast report: seasonal-naive baseline vs LightGBM"]
    if include_generated:
        lines.extend(["", f"Generated: {result.generated_on.isoformat()}"])
    lines.extend(
        [
            "",
            "Scores the one-month-ahead forecast of the 8 PSA monthly retail price series",
            "(national, geolocation `00`) with a rolling-origin backtest, per ADR-002.",
            "",
            "## Setup",
            "",
            "| Item | Value |",
            "|---|---|",
            f"| Commodities | {len(result.commodities)} |",
            f"| Horizon | {result.horizon_months} month ahead |",
            f"| Origins | {result.origins} (target months "
            f"{month_label(first_month) if first_month else 'n/a'} to "
            f"{month_label(last_month) if last_month else 'n/a'}) |",
            f"| Forecasts scored | {result.forecast_count} |",
            "| Baseline | Seasonal naive with recent level: price 12 months before the target "
            "month x (last month / same month one year earlier) |",
            "| Model | LightGBM on lags 1, 2, 3 and 12, year-over-year ratio, 3- and 6-month "
            "rolling means, month sine and cosine, and a one-hot commodity id |",
            "",
            "At each origin the model trains on every row whose target month is the origin or",
            "earlier, forecasts the next month for every commodity, then rolls forward one",
            "month. No target month after the origin is used in training. The parameters were",
            "fixed before the first run: 300 trees, 7 leaves, learning rate 0.05, minimum 5",
            "rows per leaf, seed 42.",
            "",
            "## Result",
            "",
            "| Forecast | WAPE | MAPE |",
            "|---|---:|---:|",
            f"| Seasonal naive (baseline) | {_percent(result.baseline_wape)} | "
            f"{_percent(result.baseline_mape)} |",
            f"| LightGBM | {_percent(result.model_wape)} | {_percent(result.model_mape)} |",
            "",
            f"Shipped forecast: **{result.shipped}**. Pooled WAPE differs by "
            f"{abs(result.wape_gain) * 100:.2f} points "
            f"({_percent(result.baseline_wape)} baseline vs {_percent(result.model_wape)} model).",
            "",
            "## By commodity",
            "",
            "| Commodity | Forecasts | Baseline WAPE | Model WAPE | WAPE gain | Baseline MAPE "
            "| Model MAPE |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
    )
    for score in result.commodities:
        lines.append(
            f"| `{score.commodity_id}` | {score.forecasts} | "
            f"{_percent(score.baseline_wape)} | {_percent(score.model_wape)} | "
            f"{score.wape_gain * 100:+.2f} | {_percent(score.baseline_mape)} | "
            f"{_percent(score.model_mape)} |"
        )
    lines.append(
        f"| **All {len(result.commodities)} (pooled)** | {result.forecast_count} | "
        f"**{_percent(result.baseline_wape)}** | **{_percent(result.model_wape)}** | "
        f"**{result.wape_gain * 100:+.2f}** | **{_percent(result.baseline_mape)}** | "
        f"**{_percent(result.model_mape)}** |"
    )
    better = result.better_commodities
    worse = tuple(c.commodity_id for c in result.commodities if c.model_wape >= c.baseline_wape)
    lines.extend(
        [
            "",
            f"The model is better than the baseline on {len(better)} of "
            f"{len(result.commodities)} commodities"
            + (f" ({', '.join(f'`{cid}`' for cid in better)})" if better else "")
            + f" and worse on {len(worse)}"
            + (f" ({', '.join(f'`{cid}`' for cid in worse)})" if worse else "")
            + ". The ship decision uses the pooled WAPE, as ADR-002 states; the per-commodity",
            "table shows where the model helps and where it does not.",
            "",
            "## Gate",
            "",
            "CI gate (ADR-003): the shipped WAPE must not get worse than the committed value in",
            f"`data/forecast/baseline.json` ({_percent(result.shipped_wape)} here) by more than",
            f"{WAPE_TOLERANCE:.2f} (2 points). `python -m palengke.evaluate.forecast --check`",
            "applies the gate against the warehouse, and `tests/test_forecast.py` applies it",
            "against the committed series copy `data/forecast/series.csv`.",
            "",
            "## Limits",
            "",
            "- The PSA monthly series end at 2021-01: the source tables print no value for",
            "  2021-02 to 2021-12. The backtest therefore scores 2017-01 to 2021-01 and does",
            "  not cover the DA daily data from 2026.",
            "- The forecast is statistical, not causal. It does not know about typhoons, fuel",
            "  prices or policy changes.",
            "- Only the national series (geolocation `00`) is scored here. The NCR and",
            "  CALABARZON series are in the warehouse but have missing months.",
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
def main(argv: Sequence[str] | None = None) -> int:
    """Run the forecast backtest, write the report and apply the gate."""
    parser = argparse.ArgumentParser(
        prog="python -m palengke.evaluate.forecast",
        description="Backtest the one-month-ahead forecast against a seasonal-naive baseline.",
    )
    parser.add_argument("--report", type=Path, help="Write the Markdown report to this path.")
    parser.add_argument(
        "--series",
        type=Path,
        help="Read the monthly series from this CSV instead of the warehouse.",
    )
    parser.add_argument("--json", action="store_true", help="Print the summary as JSON.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Apply the forecast gate against data/forecast/baseline.json.",
    )
    parser.add_argument(
        "--write-series",
        type=Path,
        help="Write the warehouse monthly series to this CSV and do not backtest.",
    )
    parser.add_argument(
        "--write-baseline",
        type=Path,
        help="Write the WAPE baseline JSON from this run.",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    try:
        series = (
            load_series_csv(args.series)
            if args.series is not None
            else load_monthly_series(settings)
        )
        if args.write_series is not None:
            write_series_csv(series, args.write_series)
            print(f"wrote {args.write_series}: {len(series)} commodities")
            return 0
        result = run_backtest(series)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.write_baseline is not None:
        write_baseline(result, args.write_baseline)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(render_report(result), encoding="utf-8", newline="\n")

    if args.json:
        payload = {
            "commodities": len(result.commodities),
            "origins": result.origins,
            "forecasts": result.forecast_count,
            "baseline_wape": round(result.baseline_wape, 4),
            "model_wape": round(result.model_wape, 4),
            "baseline_mape": round(result.baseline_mape, 4),
            "model_mape": round(result.model_mape, 4),
            "shipped": result.shipped,
            "shipped_wape": round(result.shipped_wape, 4),
        }
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"{len(result.commodities)} commodities, {result.origins} origins, "
            f"{result.forecast_count} forecasts"
        )
        print(
            f"baseline WAPE {_percent(result.baseline_wape)}  "
            f"model WAPE {_percent(result.model_wape)}  shipped: {result.shipped}"
        )

    baseline_file = settings.data_dir / "forecast" / "baseline.json"
    if args.series is not None:
        baseline_file = args.series.parent / "baseline.json"
    if args.check and baseline_file.is_file():
        failures = baseline_failures(result, load_baseline(baseline_file), tolerance=WAPE_TOLERANCE)
        for failure in failures:
            print(f"GATE FAILED: {failure}", file=sys.stderr)
        if failures:
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
