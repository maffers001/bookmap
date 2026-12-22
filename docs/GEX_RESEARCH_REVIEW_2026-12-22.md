# GEX investigations: findings and next steps

**Date:** 2026-12-22  
**Scope:** EXP-0119 / H117, EXP-0120 / H118, EXP-0121 / H119, plus two later exploratory calculations on the same ledgers.  
**Status:** documentation review. This is not a new experiment, not a data purchase, and not a trading change.

**Recommendation:** Keep unchanged CFADE as the research benchmark. Pause MAT filter and exit tuning. Treat daily GEX as a rejected or inconclusive day-type selector on this sample. Investigate intraday options exposure later only as a possible explanation for when fades work, not as a proven trading filter.

All three studies used the same 148 discovery sessions from 2 March 2026 through 13 November 2026, including March and June. Results below are NQ chart points. They are not three independent confirmations. There is no parquet after 131126, so none of these results is a holdout confirmation.

## 1. What we learned

### EXP-0119 — daily GEX did not rescue MAT

Source: [results/EXP-0119/verdict.md](../results/EXP-0119/verdict.md).  
GEX input: public SqueezeMetrics DIX/GEX, latest close strictly before the session date, trailing 252-close inclusive rank. Low tercile is rank `<= 1/3`. High tercile is rank `>= 2/3`.

Primary claim: frozen MAT continues better on low prior-close SPX GEX days.

- 148/148 sessions joined. Low / high / falling days: 61 / 43 / 67.
- Causal MAT @60s day-mean on low-GEX days: **+0.13** versus other days **−0.03** (day-bootstrap CI −0.68 to +1.01).
- Same-day, same-side random control on those low-GEX days: **+0.41**. Low-GEX MAT was below that control.
- Extra one-session lag also failed the matched bar.
- Low-GEX MFE/MAE @60s: **17.19 / 16.51** versus **14.31 / 13.83** on other days. Larger moves in both directions, not better continuation.
- Primary Stage 2 was not run.

The original matched control was flawed: it matched day and side, then sampled any complete-horizon timestamp in the session. That defect later motivated the five-minute controls in EXP-0120. EXP-0119 itself already failed because low-GEX MAT did not beat the same-day control that was used.

Secondary checks cannot replace the primary test:

- Falling-GEX MAT: Stage 1 point-estimate pass, then costed Stage 2 fail. Filtered n=1870 net **−1679.25** avg **−0.90** versus unfiltered avg **−0.31**.
- High-GEX CFADE: Stage 1 point-estimate pass on ungated exhaust events, then costed Stage 2 fail. Filtered n=156 net **+183.50** avg **+1.18** versus unfiltered n=586 net **+1028.25** avg **+1.75**. Random-day mean average was **+1.73**. Two-tick filtered net **+115.75**.

The eight standalone XML GEX flags were descriptive only and were not used to choose a rule.

### EXP-0120 — MAT had an entry problem

Source: [results/EXP-0120/verdict.md](../results/EXP-0120/verdict.md).  
This was a MAT profitability diagnosis, not independent GEX evidence.

- One-tick MAT reconciled to **4038** trades, gross **−243.50**, commission **1009.50**, net **−1253.00**.
- Zero-tick net **+59.12**; two-tick net **−1996.38**. The book is barely positive only before slippage.
- Raw 60s paired lift versus same-day, same-side, same five-minute controls: **−1.85** (CI −2.18 to −1.51).
- Gate-eligible lift **−3.65**; executed lift **−2.87**.
- Raw day-mean signal **+0.04** versus control **+1.89**.
- March **−1787.50**; June **+850.62**. Dropping March leaves **+534.50**, so the headline loss is month-dependent.
- Decision: pause exit tuning. Fresh data is required before any MAT change.

This does not establish that reversing MAT would be profitable. A timing control that beats the signal is not itself a strategy.

### EXP-0121 — CFADE beat local controls in both regimes

Source: [results/EXP-0121/verdict.md](../results/EXP-0121/verdict.md) and [results/EXP-0121/summary.json](../results/EXP-0121/summary.json).

Primary population: frozen CFADE events that pass independent ER60 `<= 0.30`. CFADE stayed `against_m04` + ER60 `<= 0.30`, vol RR SL1R/TP2R clip 4–40.

- Unchanged one-tick CFADE reconciled to **586** trades, gross **1174.75**, commission **146.50**, net **+1028.25**, average **+1.75**.
- Two-tick unfiltered net **+740.50** on 587 trades.
- High / other days: **43 / 105**. Gated 60s-complete signal days: **39 / 102**. One high-GEX gated event and two other-day gated events had incomplete 60s horizons and were dropped from the event study.
- High-GEX gated CFADE @60s day-mean **+2.36** versus other days **+0.41** (diff **+1.94**, CI **−3.41 to +6.96**). The other-days contrast is inconclusive.
- High-GEX paired lift versus same-window controls: **+4.68** (CI **+0.47 to +8.60**). Other-days paired lift: **+3.49** (CI **+1.38 to +5.72**).
- Frozen Stage 1 bars passed on the point-estimate other-days comparison plus the high-GEX window-lift CI. Confirmation still requires fresh data because the other-days CI includes zero.
- Extra-lag check stayed in the same direction and cannot replace the primary join.
- Costed high-GEX book: n=**156** net **+183.50** avg **+1.18**. Unfiltered average **+1.75**. Random-day mean average in this rerun **+1.84**. Two-tick filtered net **+115.75**. March filtered **−73.50**; June filtered **+112.50**.

Decision: day-type descriptive only. No keep-gate. Positive returns on selected days are not evidence that selecting those days adds value.

### Interpretation across the three studies

CFADE timing looks more promising than daily GEX selection. MAT raw bursts lose to local-window controls; CFADE fades beat them on both high-GEX and other days. Daily high GEX did not improve CFADE expectancy versus the unfiltered book or versus random day selection.

## 2. Exploratory calculations, not preregistered

These two calculations were made after EXP-0121 to answer holding-time and incremental-lift questions. They use existing ledgers only. They are not registered hypotheses and cannot promote a filter.

### Holding times

From `results/EXP-0120/trade_ledger_slip1.parquet` and `results/EXP-0121/trade_ledger_slip1.parquet`, duration is `exit_ts_ns - signal_ts_ns` on the one-tick executed book.

| Book | Trades | p10 | Median | p90 | Share closed within 60s |
|---|---:|---:|---:|---:|---:|
| MAT slip1 | 4038 | 6.9 s | 69.0 s | 273.7 s | 45% |
| CFADE slip1 | 586 | 1.9 s | 108.7 s | 461.7 s | 34% |

About 90% of MAT trades finish within 4.6 minutes. About 90% of CFADE trades finish within 7.7 minutes. The research window is Chicago 08:30–11:00, so these holds sit in the morning session, not in the last hours before expiry.

### Incremental high-GEX lift after local controls

From gated rows in `results/EXP-0121/signal_ledger.parquet` with complete 60s labels and a same-window control:

1. For each signal day, average `ret_60000 - control_ret`.
2. Average those day lifts within high-GEX days and within other days.
3. Subtract the two group means.
4. Bootstrap days, not trades: 2000 draws, seed 121, resample high-GEX day lifts and other-day lifts separately.

Result: high-GEX lift **+4.68**, other-days lift **+3.49**, incremental difference **+1.19**, 95% day-bootstrap CI **−3.54 to +5.59**. The interval includes zero. High GEX has not been shown to add predictive value beyond the local CFADE timing effect.

## 3. What the daily series misses

Our loader is [research/features/gex.py](../research/features/gex.py). For session day D it uses the latest GEX close strictly before D and holds that reading fixed through the Chicago 08:30–11:00 window. Same-day GEX is never used. The cached public file has columns `date,price,dix,gex` only. Snapshot coverage used in these studies: 2011-05-02 to 2026-12-21, sha256 `db87f0c93ff6021f7a3dfa489120c98b7558d871363f8061f807d58f5a79a441`.

The [SqueezeMetrics GEX white paper](https://squeezemetrics.com/download/white_paper.pdf) describes summing gamma exposure across available strikes and expirations, with assumed dealer signs. The public CSV has no expiry breakdown, so we cannot isolate 0DTE or verify the exact expiry mix on each date. The series is an SPX proxy, not Nasdaq-100, not QQQ, and not Build Alpha GEX/GEX500.

That daily reading is a coarse input for trades that typically last about one to two minutes. Intraday gamma can change because of spot, implied volatility, time to expiry, and same-day positioning. Short holds alone do not prove that 0DTE is better. We trade the morning, and [Cboe's 0DTE note](https://www.cboe.com/insights/posts/volatility-insights-evaluating-the-market-impact-of-spx-0-dte-options) shows that large 0DTE volume can still leave small net dealer exposure when buying and selling offset.

Prior-close VIX filtering was already rejected in H65 / EXP-0074. That is adjacent regime evidence, not a GEX result.

## 4. What not to do next

- Do not retune the daily GEX tercile, lookback, or XML flags on these 148 sessions.
- Do not reopen MAT keep-gates or MAT exit tuning on this sample.
- Do not treat EXP-0121 Stage 1 as permission to trade CFADE only on high-GEX days.
- Do not reopen closed CFADE variants in [research/experiments/CFADE_FAMILY_PROTOCOL.yaml](../research/experiments/CFADE_FAMILY_PROTOCOL.yaml): Tier A retunes, uncapped brackets, BE/trail/time-stop exits, day-kill rules, late RTH windows, millisecond lead-lag, standalone level/book fades.
- Do not repeat already closed liquidity tests as if they were new: BBO/top-three agreement (EXP-0054), CFADE microprice/passive timing (EXP-0058), book co-pull/pressure (EXP-0066).
- Do not buy an intraday GEX product until historical availability, delay, and methodology can be checked.
- Do not change live MAT, CFADE, Java, or Bookmap settings from this review.

## 5. Next work, in parallel

The studies below are proposals. They are not registered experiments. Assign new H/EXP numbers only when a freeze is written.

### Track 1 — stronger Bookmap benchmark without buying data

Goal: understand why frozen CFADE already beats time-matched controls, using data we have.

1. Re-read the closed CFADE liquidity tests in [docs/HYPOTHESES.md](HYPOTHESES.md) before proposing any new book filter.
2. Audit depth coverage and timestamps around the existing CFADE events in `results/EXP-0121/signal_ledger.parquet`. Report missing sessions and missing depth at the signal stamp. Do not drop uncovered events silently.
3. If coverage supports it, and only if the test is distinct from EXP-0054 / EXP-0058 / EXP-0066, propose one mechanism: whether aggressive trading that fails to move price against replenishing liquidity predicts stronger fades.
4. Keep [research/correlated/cfade_family.py](../research/correlated/cfade_family.py) fixed. Compare equivalent signals by side, time of day, recent volatility, and trend efficiency (ER60). Define every input from data available by the signal stamp.
5. Stop if coverage is inadequate or the proposed test duplicates prior work.

This track can proceed without options data. It should remain an event study first. Any later P&L comparison must keep one- and two-tick slippage and the 0.25 point round-trip commission, and must not retune CFADE.

### Track 2 — verify intraday options data before committing money

Goal: decide whether a causal intraday GEX study is even possible.

Start with Nasdaq-100 PM-settled [NDXP](https://www.nasdaq.com/NDX_NDXP_Factsheet), which has weekday expirations. Treat QQQ and SPX as distinct alternatives, not substitutes. Candidate inputs, not guaranteed dealer-position feeds:

- [Nasdaq Options Trade Outline](https://www.nasdaq.com/products/data/options/trade-outline)
- [Cboe Open-Close Volume Summary](https://datashop.cboe.com/cboe-options-open-close-volume-summary)
- [Cboe Option Quote Intervals](https://datashop.cboe.com/option-quote-intervals/)

Request sample records and pricing for history overlapping March–November 2026. Check:

- strike, expiry, underlying, and snapshot interval
- whether the product estimates signed dealer exposure or only volume / open interest / Greeks
- venue coverage, especially NDXP versus SPX
- publication delay and whether historical files preserve the delay that a live trader would have faced
- later revisions, busts, and unsettled trades
- whether a live feed exists with the same definition
- whether the vendor merely reprices yesterday's open interest with today's spot, or estimates inventory changes from today's trades

Minimum feasibility bar:

- separate same-day and all-expiry exposures on the **same** underlying
- timestamps showing when each value could have been known
- usable coverage of the Chicago 08:30–11:00 window

A one-minute snapshot delivered 15 minutes later is not a current one-minute signal. If historical availability cannot be reconstructed, or usable coverage is poor, defer the purchase.

## 6. Conditional experiment and stop rules

Only after Track 2 feasibility passes, preregister one primary comparison:

**Does intraday 0DTE exposure improve prediction of frozen CFADE's 60-second return beyond intraday all-expiry exposure and ordinary market conditions?**

Reference points, not substitutes: unfiltered CFADE, and prior-close SPX GEX. Keep these as later, separate hypotheses:

- proximity to significant gamma strikes
- intraday gamma changes or sign flips
- gamma relative to Bookmap liquidity

Required design if the study is later frozen:

- readings available before each signal, including publication delay
- the same eligible CFADE events for every comparison
- Chicago 08:30–11:00 via `research.session_clock`
- five-minute, same-side controls
- day-level uncertainty, not trade-level bootstrap
- sample-size and economically meaningful improvement bars frozen before scoring
- event study first, then net expectancy, retained trades, total net, and drawdown at one- and two-tick slippage
- later unused sessions reserved for chronological confirmation

Stop if there is no incremental benefit over all-expiry intraday exposure and ordinary market conditions. Do not promote any options filter on the 148 discovery days.

Follow [docs/RESEARCH_RULES.md](RESEARCH_RULES.md): event study before P&L, chronological splits, matched baselines, and no live trading in this phase.

## 7. Source index

- Hypotheses: [docs/HYPOTHESES.md](HYPOTHESES.md) H117–H119
- Experiment log: [docs/EXPERIMENT_LOG.md](EXPERIMENT_LOG.md)
- CFADE freeze: [research/correlated/cfade_family.py](../research/correlated/cfade_family.py), [docs/PROFITABLE_STRATEGIES.md](PROFITABLE_STRATEGIES.md)
- GEX join: [research/features/gex.py](../research/features/gex.py)
- Result folders, local and gitignored: `results/EXP-0119/`, `results/EXP-0120/`, `results/EXP-0121/`

The figures in this review are copied from those verdicts and summaries so the note remains readable if the local result files are absent.
