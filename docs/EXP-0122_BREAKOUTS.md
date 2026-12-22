# EXP-0122 · Which NQ highs are worth buying?

**Discovery verdict:** the tested pre-break Bookmap features did not improve the
price-only ranking. Low prior-close SPX GEX is a lead for a five-minute
barrier study, not a validated filter. This tests one definition of a break,
not every bar length, session or entry method. No fills, costs or P&L were simulated.

## What was tested

The [frozen protocol](../research/experiments/EXP-0122.yaml) starts with price,
not a Bookmap signal. On each of the 148 EXP-0119 discovery sessions, build
bars from the primary NQ tape starting at 08:30 Chicago. Take the first print
one tick or more above the high of the preceding 100 complete bars. Do not
require the breakout bar to close above it. Suppress repeat candidates for 60s.
The primary 15s bars need 25 minutes of history; the one-minute sensitivity
needs 100 minutes. Both stop at 11:00; neither uses overnight history.

A **confirmed swing** here is a rolling high whose most recent occurrence
has two strictly lower highs on each side, all known before the break. It is
a subset of the rolling highs, not every local pivot. All prices in the
analysis are NQ points (four ticks per point).

- **Price:** time, age of high, swing flag, 5s/60s approach moves and 5m range.
- **Bookmap:** add the last 5s of NQ and ES buyer-initiated volume shares,
  NQ volume rate relative to the preceding 30s, and net reductions divided
  by gross changes in displayed asks from the high through two points above it.
  Only successive updates at the same tick inside those 5s count. No changes
  score zero. Reductions do not distinguish executions from cancellations.
  The entire trigger timestamp is excluded.
- **GEX:** add a low-day flag (bottom third of the trailing 252 closes at
  the latest close strictly before the session). This is SqueezeMetrics SPX,
  not intraday NQ or 0DTE positioning.

Measure from the first print at least 250ms after detection, not the level
itself. Require five minutes of remaining tape. Record 10s/60s/300s returns,
favorable/adverse excursions and which barrier was touched first. A run means
+20 before −10 within five minutes; neither hit counts as a miss. Paths can
overlap, so bootstrap whole days. No signal before the reference print is
credited to the outcome.

## Does order flow select better breakouts?

There were 1,564 complete 15s-bar events across 141 days (42 incomplete).
One lacked flow. Fit four fixed ridge models on the **same 875** March–July
events. Rank the **same 688** August–13 November events on 60 days without
refitting. The top third is a retrospective comparison at equal count, not a
cutoff available for live decisions. Both periods have been used by other
experiments and are discovery only.

**Event-weighted 60s return:** all later breaks +0.74 pts, top 229 by price
+0.14, price + Bookmap +0.11, price + GEX +0.11, all three +0.15.
Price and Bookmap selections shared 193 events. The incremental Bookmap
effect was **−0.03 pts** (paired day bootstrap 95% interval −1.20 to +1.20).
Adding GEX to Bookmap changed only seven selections, +0.04 pts (−0.41 to
+0.40). Intervals condition on the trained models and selections. There is
no evidence the ranking itself beat taking all breaks. The one-minute check
also failed: 108 later events, 36 selected, Bookmap minus price −0.23
(−1.90 to +1.53); Bookmap covered only 14 days.

**Equal weight per active day** answers a different question: the typical
day's mean 60s return was −2.55 in training and +0.13 later (later 95%
interval −1.44 to +1.85). Later, confirmed highs returned +1.08 vs −1.11
for other highs; training was −1.80 vs −2.66. Displayed asks *not* thinning
was a relatively rare exception (66 later events on 35 days, +3.35 vs
−0.05 when thinning). These are descriptive differences on different sets
of days, not evidence of an executable rule.

The same-day, same-five-minute-block long control averaged +4.56 later,
versus +0.13 at breaks. **Do not infer a fade edge.** Sampling blocks
because they contain a breakout also selects the rally *into* that high.
Earlier control entries can capture that rally. Use this as a timing
diagnostic, not a feasible alternative trade or a causal estimate. The
equal-count model comparison above does not use these controls.

## Does low GEX mean the move runs?

Later, the day-averaged run rate was **37.6% on 19 low-GEX days vs 28.1%
on 41 other days**. Training was 29.6% vs 24.5%. A post-hoc day bootstrap
puts the later gap at +9.5 percentage points (+0.2 to +18.6), but training
at +5.1 (−3.3 to +12.4). Timeouts were less common on low days (5.0% vs
9.8% later). Faster movement can raise hit rates without a directional edge.
Training low days had **both** more favorable and more adverse movement
(23.3/36.9 pts vs 18.7/24.6). The low-minus-other 60s return net of the
clock control changed from −3.96 in training to +0.67 later (−1.61 to
+2.90). This fails the GEX criterion. The run comparison is secondary and
its intervals are not adjusted for multiple comparisons.

**Next independent test:** freeze the +20/−10 race as the primary endpoint
on fresh sessions. Compare confirmed breaks with other breaks matched on
time, approach speed and pre-break volatility. Compare low vs other GEX
within those strata and report stop-first and timeout rates as well as
target-first. For an acceptance entry, decide at +2s using whether price
held above the high and bids replenished there; rebase *both* arms after
that decision. Only test fills, latency and costs if the fresh comparison
survives. Do not promote a subgroup from these results.

## Reproduce

Run `python -m research.exp_0122_breakouts` from the repository root with
local Bookmap parquet and the pinned EXP-0119 manifest and labels. No data
download is needed. `--extract-only` rebuilds events; `--report-only`
reuses them. `results/EXP-0122/` contains `census.json`, `events.parquet`,
`ranked_later.parquet` (scores and membership), and `summary.json` (by bar
length and period). `ret60` is day-weighted in summaries, `event_ret60`
event-weighted. One March 3 reference print arrived 26s after the break;
excluding that training event in a post-hoc refit left the primary lift
unchanged. No sessions after 13 November 2026 were used.
