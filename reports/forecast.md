# Forecast report: seasonal-naive baseline vs LightGBM

Generated: 2026-12-23

Scores the one-month-ahead forecast of the 8 PSA monthly retail price series
(national, geolocation `00`) with a rolling-origin backtest, per ADR-002.

## Setup

| Item | Value |
|---|---|
| Commodities | 8 |
| Horizon | 1 month ahead |
| Origins | 49 (target months 2017-01 to 2021-01) |
| Forecasts scored | 392 |
| Baseline | Seasonal naive with recent level: price 12 months before the target month x (last month / same month one year earlier) |
| Model | LightGBM on lags 1, 2, 3 and 12, year-over-year ratio, 3- and 6-month rolling means, month sine and cosine, and a one-hot commodity id |

At each origin the model trains on every row whose target month is the origin or
earlier, forecasts the next month for every commodity, then rolls forward one
month. No target month after the origin is used in training. The parameters were
fixed before the first run: 300 trees, 7 leaves, learning rate 0.05, minimum 5
rows per leaf, seed 42.

## Result

| Forecast | WAPE | MAPE |
|---|---:|---:|
| Seasonal naive (baseline) | 7.13% | 6.52% |
| LightGBM | 6.19% | 5.65% |

Shipped forecast: **model**. Pooled WAPE differs by 0.94 points (7.13% baseline vs 6.19% model).

## By commodity

| Commodity | Forecasts | Baseline WAPE | Model WAPE | WAPE gain | Baseline MAPE | Model MAPE |
|---|---:|---:|---:|---:|---:|---:|
| `ampalaya` | 49 | 7.83% | 7.82% | +0.01 | 7.67% | 7.27% |
| `cabbage` | 49 | 13.95% | 10.77% | +3.18 | 13.41% | 9.84% |
| `carrots` | 49 | 12.99% | 9.30% | +3.69 | 12.62% | 8.45% |
| `corn_yellow` | 49 | 2.23% | 2.45% | -0.21 | 2.18% | 2.39% |
| `eggplant` | 49 | 8.83% | 9.87% | -1.04 | 8.38% | 9.51% |
| `garlic` | 49 | 4.59% | 3.98% | +0.61 | 4.63% | 4.05% |
| `rice_regular_milled` | 49 | 1.93% | 1.96% | -0.03 | 1.89% | 1.92% |
| `rice_well_milled` | 49 | 1.35% | 1.81% | -0.46 | 1.33% | 1.79% |
| **All 8 (pooled)** | 392 | **7.13%** | **6.19%** | **+0.94** | **6.52%** | **5.65%** |

The model is better than the baseline on 4 of 8 commodities (`ampalaya`, `cabbage`, `carrots`, `garlic`) and worse on 4 (`corn_yellow`, `eggplant`, `rice_regular_milled`, `rice_well_milled`). The ship decision uses the pooled WAPE, as ADR-002 states; the per-commodity
table shows where the model helps and where it does not.

## Gate

CI gate (ADR-003): the shipped WAPE must not get worse than the committed value in
`data/forecast/baseline.json` (6.19% here) by more than
0.02 (2 points). `python -m palengke.evaluate.forecast --check`
applies the gate against the warehouse, and `tests/test_forecast.py` applies it
against the committed series copy `data/forecast/series.csv`.

## Limits

- The PSA monthly series end at 2021-01: the source tables print no value for
  2021-02 to 2021-12. The backtest therefore scores 2017-01 to 2021-01 and does
  not cover the DA daily data from 2026.
- The forecast is statistical, not causal. It does not know about typhoons, fuel
  prices or policy changes.
- Only the national series (geolocation `00`) is scored here. The NCR and
  CALABARZON series are in the warehouse but have missing months.
