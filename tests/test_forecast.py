"""Tests for the Day 11 forecast: baseline, LightGBM backtest, gate and report."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from palengke.config import Settings, get_settings
from palengke.evaluate.forecast import (
    BacktestResult,
    CommodityScore,
    ForecastRecord,
    MonthlySeries,
    baseline_failures,
    baseline_path,
    load_baseline,
    load_monthly_series,
    load_series_csv,
    month_from_number,
    month_number,
    render_report,
    run_backtest,
    seasonal_naive,
    series_path,
    target_features,
    write_series_csv,
)
from palengke.warehouse.duckdb_store import DuckDbPriceStore

REPORT_PATH = Path(__file__).parent.parent / "reports" / "forecast.md"


def monthly_prices(count: int, start: date = date(2015, 1, 1), base: int = 100) -> list[str]:
    """A seasonal series with a gentle trend, one price per month."""
    prices: list[str] = []
    number = month_number(start)
    for offset in range(count):
        month = (number + offset) % 12 + 1
        prices.append(f"{base + 10 * month + 2 * offset:.2f}")
    return prices


def series(commodity_id: str, prices: list[str], start: date = date(2015, 1, 1)) -> MonthlySeries:
    first = month_number(start)
    return MonthlySeries(
        commodity_id=commodity_id,
        prices=tuple(
            (month_from_number(first + offset), Decimal(price))
            for offset, price in enumerate(prices)
        ),
    )


# --------------------------------------------------------------------------- #
# Baseline and features
# --------------------------------------------------------------------------- #
def test_month_number_round_trip() -> None:
    assert month_from_number(month_number(date(2017, 1, 1))) == date(2017, 1, 1)
    assert month_number(date(2017, 2, 1)) == month_number(date(2017, 1, 1)) + 1


def test_seasonal_naive_scales_last_year_by_the_recent_ratio() -> None:
    target = month_number(date(2017, 1, 1))
    prices = {target - 13: 100.0, target - 12: 110.0, target - 1: 120.0}

    assert seasonal_naive(prices, target) == pytest.approx(132.0)


def test_seasonal_naive_needs_all_three_months() -> None:
    target = month_number(date(2017, 1, 1))
    assert seasonal_naive({target - 12: 110.0, target - 1: 120.0}, target) is None
    assert seasonal_naive({target - 13: 0.0, target - 12: 110.0, target - 1: 120.0}, target) is None


def test_target_features_use_the_previous_13_months() -> None:
    target = month_number(date(2017, 1, 1))
    prices = {target - lag: float(100 + lag) for lag in range(1, 14)}

    terms = target_features(prices, target)

    assert terms is not None
    assert terms["lag1"] == 101.0
    assert terms["lag3"] == 103.0
    assert terms["lag12"] == 112.0
    assert terms["yoy"] == pytest.approx(101.0 / 113.0)
    assert terms["roll3"] == pytest.approx(102.0)
    assert terms["roll6"] == pytest.approx(103.5)
    assert terms["month_sin"] == pytest.approx(0.5)
    assert terms["month_cos"] == pytest.approx(0.8660254)


def test_target_features_need_13_prior_months() -> None:
    target = month_number(date(2017, 1, 1))
    prices = {target - lag: float(100 + lag) for lag in range(1, 13)}
    assert target_features(prices, target) is None


# --------------------------------------------------------------------------- #
# Backtest
# --------------------------------------------------------------------------- #
def test_run_backtest_rolls_the_origin_and_scores_both_forecasts() -> None:
    data = [
        series("alpha", monthly_prices(36)),
        series("beta", monthly_prices(36, base=50)),
    ]

    result = run_backtest(data, generated_on=date(2026, 12, 23))

    # Targets 2017-01 to 2017-12: 12 origins, 2 commodities.
    assert result.origins == 12
    assert result.forecast_count == 24
    assert [score.commodity_id for score in result.commodities] == ["alpha", "beta"]
    assert all(score.forecasts == 12 for score in result.commodities)
    assert result.shipped in {"model", "baseline"}
    assert 0.0 <= result.baseline_wape < 1.0
    assert 0.0 <= result.model_wape < 1.0
    assert result.baseline_mape > 0.0
    assert {record.target for record in result.records} == {
        date(2017, month, 1) for month in range(1, 13)
    }


def test_run_backtest_needs_13_months_of_history() -> None:
    with pytest.raises(ValueError, match="13 months"):
        run_backtest([series("short", monthly_prices(8))])


def test_run_backtest_needs_a_series() -> None:
    with pytest.raises(ValueError, match="no monthly series"):
        run_backtest([])


def test_shipped_is_the_baseline_when_the_model_is_worse() -> None:
    result = BacktestResult(
        generated_on=date(2026, 12, 23),
        geolocation="00",
        horizon_months=1,
        origins=1,
        commodities=(
            CommodityScore(
                "alpha", 1, baseline_wape=0.05, model_wape=0.06, baseline_mape=0.05, model_mape=0.06
            ),
        ),
        records=(
            ForecastRecord(
                "alpha", date(2017, 1, 1), Decimal("100.00"), Decimal("95.00"), Decimal("94.00")
            ),
        ),
    )

    assert result.shipped == "baseline"
    assert result.shipped_wape == pytest.approx(0.05)
    assert result.wape_gain == pytest.approx(-0.01)
    assert result.better_commodities == ()


def test_shipped_is_the_model_when_it_is_better() -> None:
    result = BacktestResult(
        generated_on=date(2026, 12, 23),
        geolocation="00",
        horizon_months=1,
        origins=1,
        commodities=(
            CommodityScore(
                "alpha", 1, baseline_wape=0.10, model_wape=0.05, baseline_mape=0.10, model_mape=0.05
            ),
        ),
        records=(
            ForecastRecord(
                "alpha", date(2017, 1, 1), Decimal("100.00"), Decimal("90.00"), Decimal("95.00")
            ),
        ),
    )

    assert result.shipped == "model"
    assert result.shipped_wape == pytest.approx(0.05)
    assert result.wape_gain == pytest.approx(0.05)
    assert result.better_commodities == ("alpha",)


# --------------------------------------------------------------------------- #
# Data loading and the committed series copy
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class PsaRow:
    table_id: str = "0042M4ARP01"
    category: str = "cereals"
    commodity_id: str = "rice_regular_milled"
    commodity: str = "Regular Milled Rice"
    geolocation_code: str = "00"
    geolocation: str = "Philippines"
    year: int = 2015
    month: int = 1
    period: date = date(2015, 1, 1)
    price_php: Decimal | None = Decimal("36.07")
    price_status: str = "observed"
    source_url: str = "https://example.invalid/table"


def test_load_monthly_series_reads_observed_rows_only(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    store = DuckDbPriceStore(settings.warehouse_path)
    store.upsert_psa_rows(
        [
            PsaRow(period=date(2015, 1, 1), month=1),
            PsaRow(period=date(2015, 2, 1), month=2, price_php=None, price_status="missing"),
            PsaRow(period=date(2015, 3, 1), month=3, price_php=Decimal("36.50")),
            PsaRow(geolocation_code="13", geolocation="NCR", price_php=Decimal("99.00")),
        ]
    )

    series_list = load_monthly_series(settings)

    assert len(series_list) == 1
    assert series_list[0].commodity_id == "rice_regular_milled"
    assert series_list[0].prices == (
        (date(2015, 1, 1), Decimal("36.07")),
        (date(2015, 3, 1), Decimal("36.50")),
    )


def test_load_monthly_series_requires_psa_rows(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path)
    with pytest.raises(ValueError, match="run python -m"):
        load_monthly_series(settings)


def test_series_csv_round_trip(tmp_path: Path) -> None:
    data = [series("beta", ["10.00", "20.00"]), series("alpha", ["30.50"])]
    path = tmp_path / "series.csv"

    write_series_csv(data, path)
    loaded = load_series_csv(path)

    assert [item.commodity_id for item in loaded] == ["alpha", "beta"]
    assert loaded[0].prices == ((date(2015, 1, 1), Decimal("30.50")),)
    assert loaded[1].prices == (
        (date(2015, 1, 1), Decimal("10.00")),
        (date(2015, 2, 1), Decimal("20.00")),
    )
    assert path.read_text(encoding="utf-8").startswith("commodity_id,period,price_php\n")


def test_load_series_csv_checks_the_columns_and_values(tmp_path: Path) -> None:
    bad_columns = tmp_path / "columns.csv"
    bad_columns.write_text("id,period,price\nx,2015-01-01,1.00\n", encoding="utf-8")
    with pytest.raises(ValueError, match="expected columns"):
        load_series_csv(bad_columns)

    bad_period = tmp_path / "period.csv"
    bad_period.write_text("commodity_id,period,price_php\nx,2015-01-15,1.00\n", encoding="utf-8")
    with pytest.raises(ValueError, match="first-of-month"):
        load_series_csv(bad_period)

    with pytest.raises(ValueError, match="no series file"):
        load_series_csv(tmp_path / "missing.csv")


# --------------------------------------------------------------------------- #
# Baseline gate
# --------------------------------------------------------------------------- #
def _result_with_shipped_wape(baseline_price: str, model_price: str) -> BacktestResult:
    return BacktestResult(
        generated_on=date(2026, 12, 23),
        geolocation="00",
        horizon_months=1,
        origins=1,
        commodities=(
            CommodityScore(
                "alpha", 1, baseline_wape=0.05, model_wape=0.06, baseline_mape=0.05, model_mape=0.06
            ),
        ),
        records=(
            ForecastRecord(
                "alpha",
                date(2017, 1, 1),
                Decimal("100.00"),
                Decimal(baseline_price),
                Decimal(model_price),
            ),
        ),
    )


def test_gate_passes_within_the_tolerance_and_fails_above_it() -> None:
    result = _result_with_shipped_wape("95.00", "94.00")
    assert result.shipped_wape == pytest.approx(0.05)

    assert baseline_failures(result, {"shipped_wape": 0.05, "tolerance": 0.02}) == []
    assert baseline_failures(result, {"shipped_wape": 0.03, "tolerance": 0.02}) == []

    failures = baseline_failures(result, {"shipped_wape": 0.02, "tolerance": 0.02})
    assert len(failures) == 1
    assert "is above the gate" in failures[0]


# --------------------------------------------------------------------------- #
# Committed series, baseline and report
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def committed_result() -> BacktestResult:
    """Backtest the committed monthly series copy once."""
    settings = get_settings()
    return run_backtest(load_series_csv(series_path(settings)), generated_on=date(2026, 12, 23))


def test_committed_series_has_8_commodities_and_73_months_each() -> None:
    loaded = load_series_csv(series_path(get_settings()))
    assert len(loaded) == 8
    assert all(len(item.prices) == 73 for item in loaded)


def test_committed_baseline_passes_the_gate(committed_result: BacktestResult) -> None:
    baseline = load_baseline(baseline_path(get_settings()))

    assert baseline["shipped"] == committed_result.shipped == "model"
    assert baseline["shipped_wape"] == round(committed_result.shipped_wape, 4)
    assert baseline["forecasts"] == 392
    assert baseline["origins"] == 49
    assert baseline_failures(committed_result, baseline) == []


def test_committed_series_matches_the_warehouse() -> None:
    settings = get_settings()
    try:
        stored = load_monthly_series(settings)
    except ValueError:
        pytest.skip("warehouse has no PSA rows; run python -m palengke.ingest.psa_openstat")
    committed = load_series_csv(series_path(settings))
    assert committed == stored


def test_committed_report_matches_the_warehouse() -> None:
    settings = get_settings()
    try:
        result = run_backtest(load_monthly_series(settings))
    except ValueError:
        pytest.skip("warehouse has no PSA rows; run python -m palengke.ingest.psa_openstat")
    rendered = render_report(result, include_generated=False)
    committed = REPORT_PATH.read_text(encoding="utf-8")

    def without_volatile(text: str) -> list[str]:
        return [
            line.rstrip()
            for line in text.splitlines()
            if not line.startswith("Generated:") and line.strip()
        ]

    assert without_volatile(committed) == without_volatile(rendered)
