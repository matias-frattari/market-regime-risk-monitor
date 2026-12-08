# ADR 0008: Downstream use of regimes v2 (v1 primary, v2 descriptive stress contrast)

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

Phase 4 (allocation strategies, backtest, performance per regime) needs one regime signal. Two
are stored locally:

- v1, the rules on NFCI level in `fact_regimes` (ADR 0006)
- v2, the Gaussian HMM in `fact_regimes_v2` (ADR 0007), whose only variant valid for performance
  comparisons is `point_in_time`

ADR 0007 defined v2 and reported its first run. It did not say how v2 is used downstream.
Step 3.3 added `mrm regimes-v2-diagnose`, which describes the stored point-in-time states
without refitting anything.

**This decision was taken after seeing the results:** the ADR 0007 first run and the output of
`mrm regimes-v2-diagnose`. It is not an a-priori choice like the thresholds of ADR 0006 or the
hyperparameters of ADR 0007. It decides only how each signal is used. It changes no threshold,
no hyperparameter, no code and no data. `config/regime_rules.yaml` and
`config/regime_model.yaml` stay as committed with ADR 0006 and ADR 0007.

## Decision

1. **v1 `regime` is the primary regime signal.** Phase 4 per-regime tables group by v1. As with
   every regime here, the label of day `t` is acted on from `t + 1` (ADR 0007, No look-ahead).
2. **v2 is a descriptive stress / no-stress contrast.** In Phase 4 the `point_in_time` label is
   read as two classes: `stress`, and `no stress` = `calm` ∪ `tension`. It may appear next to v1
   as a descriptive column or table, with the SPY-volatility circularity stated beside it
   (ADR 0007).
3. **v2 does not decide anything.** v2 never selects weights, triggers or skips a rebalance,
   switches strategies or enters any backtest logic. Its three-state labels are not used as
   groups in performance tables.
4. **`full_sample` is unchanged.** It is smoothed and descriptive only, and it never enters
   performance comparisons (ADR 0007).
5. **Nothing stored changes.** `fact_regimes_v2` keeps its three states and probabilities. The
   binary reading is applied when Phase 4 reads or exports the table, not written back.

## Evidence

All figures below come from `uv run mrm regimes-v2-diagnose` on the warehouse of the ADR 0007
first run, plus a read-only count of `fact_regimes` on the same days. They cover 4,125 labelled
point-in-time days, 2010-07-02..2026-11-24, in 17 refit segments. The means are over the labelled
days of each state, not HMM emission means.

| PIT state | days | share | SPY 60d vol mean (median) | NFCI mean | T10Y2Y mean | T10Y2Y < 0 |
|---|---|---|---|---|---|---|
| calm | 1,198 | 29.0% | 13.6% (12.0%) | −0.57 | +1.985 | 0.00% |
| tension | 2,537 | 61.5% | 13.8% (12.6%) | −0.49 | +0.57 | 11.55% |
| stress | 390 | 9.5% | 28.4% (25.2%) | −0.18 | −0.22 | 64.87% |

The exact calm T10Y2Y mean is 1.985. The diagnose command rounds it to 1.98; ADR 0007 prints
1.99. It is the same value.

1. **`calm` and `tension` are not separated by volatility.** Their mean SPY volatilities are
   13.6% and 13.8%. They differ mainly on the yield curve (+1.985 vs +0.57 pp), much less on
   NFCI (−0.57 vs −0.49). The three-state ordering by volatility (ADR 0007) therefore does not
   give an intermediate-stress state. `tension` reads as "normal volatility, flatter curve".
2. **`stress` does separate on volatility, but rests on 3 episodes.**

   | start | end | days | vol | ends the trading day before a refit |
   |---|---|---|---|---|
   | 2020-03-13 | 2020-07-07 | 80 | 51.6% | yes |
   | 2022-05-11 | 2023-07-10 | 291 | 21.6% | yes |
   | 2025-05-13 | 2025-06-09 | 19 | 34.3% | no |

   No episode starts on a refit day. Two of the three end on the last day before a refit.
3. **No point-in-time label before 2010-07-02.** The warm-up is
   `window + (zscore_min_obs − 1) + min_train_days` = 875 trading days with the committed config,
   2007-01-11..2010-07-01 (ADR 0007). v2 does not label the 2008–09 crisis.

## Observation, not proof

**11 of the 17 refit segments hold a single state** (segments 0, 2, 3, 5, 6, 7, 8, 12, 13, 15,
16). This is recorded as an observation only. HMM states are persistent by design, a segment is
just 252 trading days, and a calm year or a long stress spell can fill one segment with no
artifact involved. The two stress episodes that end the day before a refit point the same way,
but three episodes cannot separate a refit artifact from coincidence. This ADR does not rely on
either fact as proof of a refit artifact. The decision stands on evidence 1–3 above.

## Consequences

1. **Under v1, Phase 4 has no useful per-regime contrast from July 2010.** On the 4,125 days
   from 2010-07-02 to 2026-11-24, v1 is `calm` 4,086, `tension` 39 and `stress` 0. Per-regime
   tables for that period are effectively single-regime tables.
2. **All v1 `stress` falls in one period.** It runs 2008-09-12..2009-05-28 (178 days). Every one
   of those days has `nfci_history = 'backcast'`: the NFCI values were reconstructed and not
   available in real time (ADR 0006, Limitations 1–2). The v1 `stress` group in any per-regime
   table is therefore one episode, measured on a revised, reconstructed index.
3. **Per-regime tables do not support conclusions about performance in stress.** One v1 episode
   on a backcast index, plus three v2 episodes with SPY-volatility circularity, is not enough
   evidence for any claim of the form "strategy X does better in stress". Phase 4 reports these
   tables as descriptive, with episode and day counts printed next to them, and states this
   limitation in `docs/methodology.md`.
4. **The v2 contrast is partly mechanical for SPY-heavy portfolios.** SPY volatility is a v2
   input (ADR 0007, Circularity), so any v2 table carries that caveat.
5. **No 2008 contrast from v2.** For 2008–09 only v1 has point-in-time labels. The `full_sample`
   variant covers those years in hindsight only and stays out of performance tables.

## Open limitation: v1 barely reacts to 2020 and 2022

- **2020.** v1 is `tension` on 39 days (2020-03-20..2020-05-14) and `calm` on the rest of the
  year. It is never `stress`.
- **2022 and 2023.** v1 is `calm` on every trading day: 251 days in 2022 and 250 in 2023,
  including the rate shock and the March 2023 bank failures.

This is a property of the a-priori NFCI thresholds (ADR 0006, Expected distribution). It is
recorded as an open limitation and **the thresholds are not changed**. Changing them after seeing
these years would be tuning on results. The v2 stress / no-stress contrast is shown next to v1
precisely so that these years are not described by v1 alone.

## Alternatives considered

- **(a) Three-state v2 as the regime signal.** Rejected. `calm` and `tension` have nearly the same
  volatility (13.6% vs 13.8%) and differ mainly on the curve, so the middle state is not an
  intermediate-stress regime. v2 also has no labels before 2010-07-02.
- **(b) Binary v2 (stress / no stress) as the signal that drives allocations or the backtest.**
  Rejected. It rests on 3 episodes (two of them end the day before a refit), it has no 2008
  coverage, and SPY volatility is one of its inputs, so a v2-driven strategy on SPY-heavy
  portfolios would partly trade on its own asset's volatility. It is kept as a descriptive
  contrast only.
- **(c) Retuning v2 hyperparameters** (number of states, refit frequency, features,
  standardisation) to get better-separated states. Rejected. That would be tuning on results,
  which ADR 0007 forbids. A different v2 needs a new ADR with hyperparameters fixed a priori.

## What would reopen this decision

- **A longer SPY history** (a data change, not a hyperparameter change, ADR 0007) that gives
  point-in-time v2 labels for 2008–09 with the committed config.
- **A new v2 under its own ADR.** That ADR must fix its hyperparameters **and its acceptance
  criteria before the model is run**: for example, minimum volatility separation between
  states, a minimum number of stress episodes, and how many state changes may coincide with
  refits. Those criteria are checked once against the new output. They are not adjusted after
  looking at `mrm regimes-v2-diagnose` or at any earlier result, including the figures in this
  ADR.
- **ALFRED vintages** for NFCI (ADR 0005, ADR 0006). They would change v1, and with it the
  premise that v1 is the more trustworthy primary signal.
- **v1 turning out unusable in Phase 4.** This is a reason to revisit the decision through a new
  ADR. It does not by itself promote v2 to a decision signal.

## Scope

This ADR is documentation only: no code, config, model, schema or data changes. It cites only
state-level aggregates and day counts. It contains no prices and no daily per-ticker returns.
