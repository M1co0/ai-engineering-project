# ADR-002: Forecast with a seasonal-naive baseline and rolling-origin backtest

- Status: accepted
- Date: 2026-12-12
- Deciders: project author

## Context

The product promise is "what will next week cost?" A model that looks good on one
train/test split proves nothing. Food prices are seasonal, spiky and affected by
supply shocks that no price series predicts. A forecast can easily be worse than
"the same as last year at this time".

## Decision

1. Always compute a **seasonal-naive baseline**: the value from the same period one
   year earlier, adjusted for the recent level (a simple ratio or additive offset).
2. Evaluate with **rolling-origin backtesting**: train on past data, forecast the next
   horizon, roll forward, repeat. Report mean **WAPE** and **MAPE** across origins,
   per commodity.
3. Only ship a model (LightGBM on lag, rolling and calendar features) if it beats the
   baseline on the backtest. If it does not, the API returns the baseline and the
   report says so.
4. Publish the comparison table in `reports/forecast.md`, with the number of origins
   and the horizon.
5. Never report a single-split score, and never tune on the test origins.

## Consequences

Positive:

- The project has a number that means something, and a failure mode that is honest.
- Forecast quality can regress, so CI can gate on WAPE versus the last report.

Negative:

- Rolling-origin backtesting costs more compute than one split. Acceptable: the series
  are small and the run is nightly.
- Weekly aggregation loses daily detail. Daily forecasts on sparse markets are noisy
  and will be reported as low confidence instead.

## Alternatives considered

- **Prophet or SARIMA only.** Heavier and slower; still needs the same baseline to be
  credible. Kept as an optional third model if time allows.
- **Deep learning forecasters.** Not justified by the data size, and not explainable
  to a reviewer.
- **Single train/test split.** Cheap but misleading. Rejected.
