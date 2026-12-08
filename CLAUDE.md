# Market Regime & Portfolio Risk Monitor

## Purpose
Data pipeline + analytics + Tableau dashboard that answers three questions for a long-term
investor in US-listed ETFs (Wall Street only):
1. What macro/market regime are we in? (calm / tension / stress)
2. How risky is my portfolio, and where does the risk come from?
3. Would rebalancing help, and how do alternative allocation strategies behave per regime?

Audience of the repo: recruiters / hiring managers for remote data, BI and AI roles.
Everything must be reproducible, tested, documented and demoable in 2 minutes.

## Scope v1
IN: daily data ingestion, DuckDB warehouse, risk metrics, regime classification,
allocation strategies + backtest, CSV exports for Tableau Public, CI, README, docs.
OUT: real-time data, order execution, broker integrations, personal/real portfolio data,
investment advice. Include a disclaimer in README: educational project, not financial advice.

## Universe (config/universe.yaml, editable)
Core ETFs: SPY, QQQ, IWM (equity), EFA, VWO (intl equity), TLT, IEF, LQD (bonds), GLD (gold),
XLE, XLK, XLF, XLV (sectors). Cap the universe at ~15 tickers in v1 (free API limits).
Optional later: S&P 500 constituents.

## Data sources
- Prices (daily, adjusted): Twelve Data free plan (`/time_series`, `adjust=all`) behind a
  `PriceProvider` interface (decision: docs/decisions/0001-price-provider.md).
  Limit 8 req/min: space calls ~8 s apart (~100 s for 13 tickers). Cache raw responses.
  Ingestion is idempotent. `adjust=all` re-adjusts the whole history after each dividend/split,
  so prices are reloaded in full per ticker on every run (`replace_prices`: delete + insert in
  one transaction; an empty response deletes nothing). Key: `TWELVEDATA_API_KEY`.
- Macro (FRED API, free key; series list in config/macro.yaml): DGS10, DGS2, T10Y2Y, DGS3MO,
  FEDFUNDS, CPIAUCSL, UNRATE, NFCI, STLFSI4 (Fed financial stress indices). FRED revises data,
  so macro loads are incremental with a 90-day overlap window (re-fetch from last stored date
  minus 90 days, then upsert); NFCI and STLFSI4 revise their whole past, so they are re-fetched
  in full every run (`overlap_days: full`). Key: `FRED_API_KEY`.
- VIXCLS (Cboe) and BAMLH0A0HYM2 (ICE, only 3 years on FRED) are copyrighted: never ingested,
  published or used by regimes (the config loader rejects them). They are replaced by NFCI and
  the realized volatility of SPY (decision: docs/decisions/0002-macro-series-licensing.md).
- SEC EDGAR is NOT in v1 (future extension).
- Secrets only via `.env` (never committed). Provide `.env.example`.

## Architecture
ingest (Python) -> DuckDB warehouse -> metrics / regimes / portfolio modules -> `data/exports/*.csv`
-> Tableau Public dashboard. Tableau Public reads files only, so CSV exports are the contract.

Repo layout:
```
config/            universe.yaml, macro.yaml, macro_lags.yaml, data_quality.yaml,
                   price_adjustments.yaml, portfolio.example.yaml, regime_rules.yaml,
                   regime_model.yaml
src/mrm/ingest/    providers, FRED client, incremental loaders
src/mrm/storage/   duckdb schema + helpers
src/mrm/quality/   data quality checks (`mrm check`), NYSE/federal calendar
src/mrm/metrics/   returns, vol, drawdown, VaR/CVaR, correlations, risk contribution
src/mrm/regimes/   rules-based v1, Gaussian HMM v2 (point-in-time), comparison
src/mrm/portfolio/ equal weight, min-variance / max-Sharpe, HRP, backtest engine
src/mrm/export/    builds the Tableau CSV marts
tests/             pytest, no network (fixtures / mocked responses)
data/              raw + warehouse.duckdb are gitignored; data/exports/ is committed
dashboards/tableau/ screenshots, workbook link, data dictionary
docs/              architecture.md, methodology.md, data_dictionary.md, decisions/ (ADRs)
.github/workflows/ ci.yml (lint+tests), daily_update.yml (scheduled refresh)
```

## Stack & conventions
- Python 3.12, `uv` for env/deps, `pyproject.toml`. DuckDB, pandas, numpy, scipy, scikit-learn.
  Add libraries only with a one-line justification in docs/decisions/.
- `ruff` (lint+format) and `pytest`. Type hints on public functions. Small pure functions.
- Code, comments, docstrings, commit messages, README and docs: ENGLISH.
- Conventional commits (feat:, fix:, docs:, test:, chore:). One logical change per commit.
- Never commit: `.env`, API keys, `*.duckdb`, raw API dumps, notebooks with outputs holding keys.

## Data model (DuckDB)
Tables: raw_prices, raw_macro, dim_asset, ingest_log, dq_results, price_adjustments,
macro_publication_lags, macro_release_overrides, fact_returns, fact_risk_metrics,
fact_correlations, fact_regimes, fact_regimes_v2, fact_backtest_equity, fact_backtest_summary.
Views: price_adjustment_status, prices_clean, macro_asof.
Every table and view documented in docs/data_dictionary.md.

Layers: `raw_*` (provider data, written only by ingestion) -> `*_clean` (documented, reversible
corrections from config, no imputation) -> `*_asof` (point-in-time, publication lags).
**Everything after ingestion reads `*_clean` / `*_asof`, never `raw_*`**: read prices from
`prices_clean` (call `mrm.storage.clean.prepare_clean_prices(con)` first). Corrections go in
`config/price_adjustments.yaml` with derivation, sources and an ADR (see ADR 0003); never edit
`raw_prices`. Read macro from `macro_asof`: long format (trade_date, series_id, value,
value_date, is_filled, available_date, age_days) on the `prices_clean` trading days, all 9
series of macro.yaml. A value is used only after its release: `available_date < trade_date`,
`available_date = obs_date + lag_days` or a documented override (`config/macro_lags.yaml`,
ADR 0005; lag 0 for the daily Treasury series = strict `obs_date < trade_date`). Forward-fill
only forward, NULL before a series starts. It reads `raw_macro` directly (documented
exception: no `macro_clean`). Every series in macro.yaml needs an entry in macro_lags.yaml.
Revisions are NOT removed (FRED latest vintage); NFCI before 2011-06 and STLFSI4 before 2022-11
are reconstructions.

## Status
- Phase 1.6 done: `macro_asof` for the daily Treasury series.
- Phase 2.1 done: risk metrics (`src/mrm/metrics`) into fact_returns, fact_risk_metrics,
  fact_correlations (local only; nothing exported yet).
- Phase 3.0 done: publication lags (ADR 0005, `config/macro_lags.yaml`): CPIAUCSL 56,
  UNRATE 41, FEDFUNDS 44, NFCI 6, STLFSI4 6 days plus 8 ALFRED-dated overrides; all 9 series
  in `macro_asof`, the 4 daily series row-identical to Phase 1.6. Never join `raw_macro` to
  prices on `obs_date`.
- Phase 3.1 done: rules-based regimes v1 (ADR 0006, `config/regime_rules.yaml`) into
  `fact_regimes` (local only): NFCI calm < 0 <= tension < 1 <= stress, STLFSI4 robustness,
  flags curve_inverted (T10Y2Y < 0) and unemployment_rising (Sahm >= 0.50 pp). ALFRED vintages
  stay out of scope (revision look-ahead documented). Thresholds are a priori: never tune them
  on results.
- Phase 3.2 done: HMM regimes v2 (ADR 0007, `config/regime_model.yaml`) into
  `fact_regimes_v2` (local only, PK trade_date + variant): Gaussian HMM, 3 states, diagonal
  covariance on SPY 60d vol + as-of NFCI + T10Y2Y. Official `point_in_time` variant: expanding
  z-scores, yearly refits on rows before each refit, FILTERED probabilities (never Viterbi or
  smoothed); NULL only in the warm-up `window + zscore_min_obs - 1 + min_train_days` (derive
  it from the config, never hard-code it), so no point-in-time label for 2008-09.
  `full_sample` variant (`is_point_in_time = false`, smoothed) is descriptive only: never use
  it for performance or backtests. Hyperparameters are a priori: never tune them on results.
- Phase 3.3 done: `mrm regimes-v2-diagnose` (read-only) describes the stored PIT states: profile
  per state, stress episodes vs refits, refit segments x state (means of labelled days, not
  emission means). Input for ADR 0008.
- Phase 3.4 done (docs only): ADR 0008, decided after seeing results. v1 is the primary regime
  signal; v2 `point_in_time` is read as stress / no stress (calm + tension), descriptive only,
  never in allocations, rebalancing or backtest logic. Since 2010-07 v1 is calm 4086 / tension 39
  / stress 0 and all v1 stress is 2008-09 on backcast NFCI: per-regime tables cannot support
  conclusions about stress performance. v1 barely reacts to 2020 and 2022 (open limitation,
  thresholds unchanged).
- Next: Phase 4 allocation strategies + backtest, performance per regime grouped by v1 (act on
  the regime of `t` from `t + 1`; print episode/day counts and state the SPY-volatility
  circularity next to any v2 contrast).

## Metric definitions (document formulas in docs/methodology.md)
Daily log/simple returns; annualized vol (252d); rolling 60d vol; max drawdown;
Sharpe (risk-free = DGS3MO); historical and parametric VaR/CVaR at 95%;
correlation matrix (rolling 126d); Euler risk contribution per asset.

## Regimes
v1 rules (config/regime_rules.yaml, thresholds explicit and fixed a priori, ADR 0006): NFCI
level -> calm / tension / stress (STLFSI4 same thresholds, robustness check only), overlay
flags curve_inverted (T10Y2Y) and unemployment_rising (UNRATE, Sahm rule). SPY realized vol is
not used in v1. Read from `macro_asof` (applies the publication lags, ADR 0005).
`nfci_history` marks NFCI as backcast/revised: never real time (latest FRED vintage).
v2 (config/regime_model.yaml, ADR 0007): Gaussian HMM, states ordered by SPY-vol mean after
each fit; `point_in_time` = filtered probabilities with yearly refits (the only variant for
comparisons of performance), `full_sample` = smoothed, descriptive only. `mrm regimes-v2`
reports where v1 and v2 disagree, honestly; agreement is not a validation. Downstream use
(ADR 0008): v1 drives per-regime tables; v2 is only a descriptive stress / no-stress contrast and
never decides allocations or the backtest. Avoid look-ahead
bias: use only information available at each date (row t is known at the close of t).

## Allocation & backtest
Strategies: equal weight, min-variance, max-Sharpe (Markowitz), HRP.
Monthly rebalancing, transaction cost 5 bps, walk-forward estimation window, benchmark SPY
and 60/40 (SPY/IEF). Report performance per regime. State limitations (estimation error,
in-sample bias) in methodology.md.

## Tableau exports (data/exports/)
Small, tidy CSVs: dim_assets, fact_risk_metrics,
fact_correlations, fact_regimes, fact_backtest_equity, fact_backtest_summary.
Never export price series or daily per-ticker returns; export only aggregated metrics and
portfolio backtest curves (licensing of redistributed data, see docs/decisions/0001).
Dashboard pages: 1) Macro Regime, 2) Portfolio Risk, 3) Rebalancing & Backtest.

## How Claude Code must work in this repo
1. For any non-trivial task: propose a short plan first, wait for approval.
2. Write tests with the code. Run `ruff` and `pytest` before declaring done.
3. Keep changes small and surgical; do not rewrite files that already work.
4. Never invent data or results. If an API call fails, report it; do not fabricate fixtures
   that pretend to be real market data (synthetic fixtures must be labeled as such).
5. Update docs/ and the Commands section below whenever behavior changes.
6. Ask before adding dependencies, changing the data model, or touching CI.

## Definition of done (project)
`git clone` + documented commands reproduce the warehouse and exports; CI green;
data refreshed on a schedule; README with problem, method, results, screenshots and a
live Tableau Public link; methodology and limitations documented.

## Commands (fill in as they are built)
- setup: `uv sync` (warehouse path: `MRM_DB_PATH`, default `data/warehouse.duckdb`)
- ingest prices: `uv run python -m mrm.ingest.prices [--tickers SPY,TLT] [--dry-run]`
  (~8 s between tickers, ~100 s for the full universe; `--dry-run` calls the API but writes nothing)
- ingest macro: `uv run python -m mrm.ingest.macro [--series DGS10,NFCI] [--dry-run]`
  (~1 s between series; `--dry-run` calls the API, requests full history, writes nothing)
- `uv run mrm ingest prices|macro [...]` is an alias of the two `python -m` commands above
  (same options and exit codes)
- clean layer: `prepare_clean_prices(con)` creates the schema and syncs config/price_adjustments.yaml
  and config/macro_lags.yaml (run by `mrm check`, `mrm metrics`, `mrm regimes` and
  `mrm regimes-v2`; invalid
  config -> exit 2)
- data quality: `uv run mrm check [--no-save]` (thresholds in config/data_quality.yaml; prints
  the report by severity, appends to `dq_results`; exit 1 only on critical findings)
- risk metrics: `uv run mrm metrics [--portfolio PATH] [--dry-run]` (= `python -m mrm.metrics.run`;
  reads prices_clean (rows off the NYSE calendar are discarded and counted) + DGS3MO from
  macro_asof, full rebuild of the fact_* metric tables in one
  transaction; portfolio from `config/portfolio.yaml` if present, else `portfolio.example.yaml`;
  prints counts and date ranges only, plus a warning listing other portfolios whose rows are older
  than the asset rows; exit 1 no data / holding without prices, 2 config error)
- regimes: `uv run mrm regimes [--dry-run]` (= `python -m mrm.regimes.run`; rules in
  config/regime_rules.yaml; prepares the clean layer, reads NFCI/STLFSI4/T10Y2Y/UNRATE from
  macro_asof on NYSE trading days, full rebuild of fact_regimes in one transaction; prints
  aggregates only: shares per regime/flag, changes per year, NFCI vs STLFSI4 agreement, NULLs
  with reasons, stale NFCI runs; exit 1 no data, 2 config error)
- regimes v2: `uv run mrm regimes-v2 [--dry-run]` (= `python -m mrm.regimes.run_v2`;
  hyperparameters in config/regime_model.yaml; prepares the clean layer, reads SPY from
  prices_clean and NFCI/T10Y2Y (+ v1 inputs) from macro_asof on NYSE trading days, builds the
  point_in_time and full_sample variants, recomputes v1 in memory (does not write fact_regimes),
  full rebuild of fact_regimes_v2 in one transaction; prints aggregates only: NULLs with
  reasons, fit log, shares, episodes, changes per year, v1 x v2 confusion matrices, agreement
  per year, dated windows; ~10 s; exit 1 no data / too short for a first fit, 2 config error)
- regimes v2 diagnostics: `uv run mrm regimes-v2-diagnose` (= `python -m mrm.regimes.run_diagnose_v2`;
  opens the warehouse read-only and reads only `fact_regimes_v2` point_in_time rows: no refit, no
  clean-layer sync, nothing written; prints profile per state, stress episodes with
  starts/ends-on-refit and reaches-end flags, refit segments (from train_end_date) x state; exit 1
  no warehouse / no labelled PIT rows)
- test: `uv run ruff check . && uv run ruff format --check . && uv run pytest`
- export: TBD
