# Hypotheses

## H1 — Failure to progress (effort/result)

When trend-side aggressive volume rises while price progress in that direction collapses, short-horizon reversal (or mean-reversion) in NQ is more likely than baseline.

**Test:** EXP-0002

## H2 — Absorption / replenishment

High executed volume into a large resting level with low penetration and/or replenishment predicts price moving away from that level.

**Test:** EXP-0005 / EXP-0006

## H3 — Attract / repel / dwell

Unusually large near-price liquidity that attracts then absorbs (or dwells without trading then supports) has distinct forward return distributions from liquidity that withdraws.

**Test:** EXP-0004 / EXP-0007

## H4 — ES/NQ confirmation / momentum

NQ reversal/momentum precursors perform better when ES shows the same flow state nearby in time, vs NQ-only. Discretionary momentum: large orders taken on both ES and NQ with fast tape.

**Test:** EXP-0008 (tape burst + ES sync). First result on 5 days: confirmed hit+10 ≈82% vs null ≈49% / NQ-only ≈67%. Needs more days + depth-confirmed large takes.

## H5 — Composite reversal

Exhaustion + absorb + ES agree jointly improves NQ short-horizon outcomes vs any single component.

**Test:** EXP-0010

## H6 — CD with-the-flow gate

Restricting events to CD MA direction (22-tick range CD with 100 SMA / Bollinger) improves expectancy. Discretionary use: trend as filter, time entries on CD pullback to MA.

**Test:** EXP-0009 (post-filter on existing events). First result: with-flow hurts H2 absorb-fade; against-trend looks better. Pullback∩OF rare — next design should emit CD pullbacks as primary events.

**Follow-up EXP-0014:** Pre-fix primary weak on hit; ×mom path strong but hit loses to 0008 → demoted to gate. Points re-run (causal): n=49 hit10 **0.55** / @60s **+7.8**. MAT *gate* new cohort fails (−182) — do not ship as filter.

**EXP-0014_PNL (2026-10-23):** standalone CD×mom under vol k=1, no gate, Sep+Oct train. **Bar FAIL** — n=89 net **−110.6** (Sep −104 / Oct −6); avg −1.24 < momentum-only −0.64; ≪ null p90 +225; May not read. **Status: reject / park.** Event-study path did not survive as a P&L book.

## H7 — Dual-market LVN rejection

When NQ and ES both reach a same-side LVN zone within a short sync window, short-horizon NQ reversal away from that zone beats (a) random RTH timestamps and (b) NQ-only LVN touches.

**Test:** EXP-0011. **Result (5 days):** falsified on weak LVN def — dual hit+10 ≈39% ≈ NQ-only ≈40% ≈ null ≈38%. No Bookmap ship. See **H7b** for tightened retest.

## H7b — Dual LVN with HVN sandwich + min volume

Same dual-touch fade as H7, but LVNs must: (1) sit in a lookback profile with
**min traded volume**, (2) have an **HVN above and below** (sandwich; valley
low vs both peaks), (3) **not** sit within ``edge_margin_ticks`` of the
profile high/low (avoids high-of-day / edge artifacts). One dig on lookback
(20/30/45 min) and ``lvn_frac_of_peak`` (0.25/0.35/0.40).

**Test:** EXP-0023. **Result:** Dual almost empty under sandwich gates; NQ-only hit+10 ~31–44% ≈ null across lookback/frac dig. Tightening the LVN definition does not rescue H7 on these days. No ship.

## H8 — Liquidity flip at LVN

Given an H7 touch, outcomes improve when: (1) large resting size just beyond the LVN has low execute-into, and (2) soon after, large resting size on the reverse side of price begins trading (support → fuel).

**Test:** EXP-0012. **Result:** gated set empty (flip=0); beyond-only n=3 one-session cluster — not validated.

## H9 — Correlated dwell / repel

Large near-BBO size that dwells without trading on both ES and NQ predicts a move away; withdraw-without-trade predicts continuation.

## H10 — CD Bollinger-width regime

Wide CD Bollinger bands (high rolling width percentile) mark a **momentum** regime; narrow bands mark a **reversal** regime. Momentum precursors (EXP-0008) should lift in wide regimes; LVN / large-resting challenge-without-trade fades should lift in narrow regimes.

**Test:** EXP-0015 / EXP-0016. **Result:** H10 as momentum filter falsified (wide≈narrow≈all ~85% on lag&lt;250). Narrow∩dual-challenge empty; dual LVN×narrow n=8 too small.

## H11 — Dual-market challenge-without-trade

Large resting size near BBO on **both** ES and NQ is challenged (price approaches) but barely trades (`executed_into / size` low). Fade away from the level. Optionally co-located with an LVN. Stronger in narrow CD-BB regimes (H10).

**Test:** EXP-0016. **Result:** dual fade hit+10 21% (n=14) — fails; continuation flip also fails. No ship.

## H12 — Same-aggressor sweep momentum

A single `aggressor_order_id` that prints ≥min_prints with ≥min_vol and price span ≥min_span_ticks is a “without hesitation” sweep. When NQ and ES both produce a same-side sweep within a short sync window (prefer |ES lag| &lt; 250ms), short-horizon NQ continuation beats random null, NQ-only sweeps, and EXP-0008 100ms bar bursts.

**Test:** EXP-0017. **Result (pre-fix):** dual hit+10 52% vs null 43% vs look-ahead 0008 85% — killed for ≪0008 while beating null.

**EXP-0017_REOPEN (2026-10-23):** points event study, qualify+confirm stamps, Sep+Oct. dual_q n=3672 hit10 0.45 / @60s +0.63. Stage-1 bar **FAIL** (Sep pass; Oct hit10 lift vs null_large +0.048 < required +0.05). Forced May: Stage-1 PASS (hit10 0.49) but Stage-2 vol k=1 **−1344** (n=866). **Status: reject / park.**

## H13 — Correlated near-BBO MBO vacuum

In a short window, MBO cancel count ≫ send count within tick_radius of BBO on the same side (ask for longs / bid for shorts), on both ES and NQ, while same-side aggression is active, predicts continuation into that vacuum.

**Test:** EXP-0018. **Result:** dual hit+10 40% ≈ null 41% (n=5245). Falsified. No ship.

## H14 — Leave value (VPOC / HVN departure)

Port from trade-processor 22-tick research (**S20 VPOC departure**, **S4 HVN break-hold**): price was at developing fair value (POC/HVN), then holds away with clearance and a large CD impulse in the departure direction — initiative leaving value, not a fade back to the magnet. Optional CD-MA regime + price confirm. Continuation on NQ; optionally tighten with ES+NQ tape sync.

**Test:** EXP-0019. **Result:** S20 hit+10 40% / S4 36% ≤ null ≈46% ≪ EXP-0008 85% on 5-day scalp horizons. Trade-processor edge does not transfer to this MFE/hit+10 yardstick. No ship.

## H15 — Near-book depth imbalance

Within X ticks of mid, compare resting ask size (above) vs bid size (below):
`imbalance = (ask_near − bid_near) / (ask_near + bid_near)`. Extreme imbalance
(|imb| ≥ thr) predicts short-horizon NQ moves. **Pressure:** ask-heavy → short /
bid-heavy → long. **Magnet (alt):** fade into the heavy side. Dual ES+NQ same-side
confirm should lift vs NQ-only and vs null.

**Test:** EXP-0020. **Result:** NQ-only **pressure** hit+10 ≈0.43 ≈ null — falsified. Points dual_magnet n=20 hit10 **0.70** / @10s **+6.2** — tiny, never MAT P&L'd; one-shot dig only (low priority).

## H16 — Dual micro-regime (attract→take + opposite hold)

Discretionary composite from project notes: micro bullish when **large offers
attract and get traded into** (aggression through ASK) **and** **large bids
dwell/hold with little trade** — same read on ES and NQ within a short sync.
Bearish is the mirror (BID taken through + ASK hold). Distinct from H2 fade
absorption and from H11 challenge-alone.

**Test:** EXP-0021. **Result:** Dual composite empty (n=0) even after one soft-gate dig. Dual take-only ≈ null; dual hold-only weak. Empty/falsified on these days. No ship.

## H17 — Dual ES+NQ CD trend / BB correlation filter

Build 22-tick CD (+100 SMA, BB) on **both** ES and NQ. Correlated CD action
should mark cleaner continuation: (1) **dual trend** — both MA trends align
with trade side; (2) **dual wide BB** — both width percentiles in wide regime;
(3) **dual same regime**. Apply as filters on EXP-0008 lag&lt;250 momentum.
Material lift vs unfiltered 0008 required to ship; NQ-only CD already weak
(EXP-0015 / EXP-0009).

**Test:** EXP-0022. **Result:** On matched 22/100 CD, ES is flat at momentum events so dual filters are empty/unusable; NQ-only trend ≈ unfiltered 85%. With denser ES CD (one dig), dual wide/trend give small hit bumps but path ≤ unfiltered. Falsified as a ship filter. No ship.

## H18 — ES leads NQ (timing filter on momentum)

Among EXP-0008 lag&lt;250 bursts, those where the ES burst timestamp is **before**
the NQ burst (ES leads) continue better than NQ-first or simultaneous.

**Test:** EXP-0024. **Result:** ES-leads hit+10 81% / @10s +7.1 &lt; unfiltered lag&lt;250 85% / +9.8. Falsified. No ship.

## H19 — Swing-break momentum

EXP-0008 lag&lt;250 burst that **breaks** a causal swing high/low in the trade
direction continues better than the same bursts that do not break a swing.

**Test:** EXP-0025. **Result:** 3m break n=69 hit+10 88% / @10s +11.2 vs all 85% / +9.8; 5m dig stronger (92% / +12.9). Promising overlay on these days — **no ship** without holdout.

**Reopen (significant pullaway, both sides):** EXP-0039 — same idea with **20pt pullaway** pivots (not 20s time), longs vs HIGH / shorts vs LOW, stratify frozen MAT (vol k=1) by through/at/none; May OOS. **Result (trend+VWAP):** `through_5` @60s train avg −1.51 vs `none` +1.36 (n=53/570); May agrees through is worse. **Result (no gates, EXP-0039_NOGATE):** train through_5 +0.43 vs none −0.32 (n=58) but May −6.3 vs −1.1 — flip. **Reject / park** — do not gate MAT to swing breaks.

## H20 — Failed swing break (stop-run fade)

Price pierces beyond a causal swing by ≥N ticks then reclaims inside within
2s — fade the failed break. Dual ES+NQ same-side confirm. Distinct from LVN
touch (H7) and sweep continuation (H12).

**Test:** EXP-0026. **Result:** Dual n=7 &lt;15 — empty stop. NQ-only ≈ null. No ship.

## H21 — Flush into resting liquidity + hold (sweep reverse)

Fast flush tags a large resting wall that **holds** (limited further
penetration); price reclaims through the wall → bounce continuation
(BID hold→long / ASK hold→short). Optional LVN crossed on the flush path.
Distinct from H2 fade-the-level, H7 LVN-touch fade, and H20 failed-swing reclaim.

**Test:** EXP-0027. **Result:** Chart-size flushes empty in UK RTH window; soft gates n=29 hit+10 ≈ null; dual=0. Empty/falsified on these days. No ship. (Example screenshot was ~18:25 UK — outside primary analysis window.)

## H22 — ES impulse, NQ quiet (catch-up)

Correlation as lead-lag, not as two bursts that already happened. ES moves ≥N ticks in a short window while NQ is still quiet (|move| ≤ M). Trade NQ in the ES direction. Stratum: recent 60s sign-agreement of 1s returns is high (markets are correlated) vs not.

**Test:** EXP-0028. **Result:** Default n=12 hit+10 42% ≈ null; dig windows stay small or ≈ null on hit+10. Fat mean path is n-noise. Not a second strategy.

## H23 — Same-window co-move

The event *is* correlated price action: both ES and NQ returns over the same window are same-sign and each at least min ticks. Continuation. Distinct from EXP-0008 tape-imbalance bursts.

**Test:** EXP-0029. **Result:** n=206 hit+10 50% ≈ null 46%; median @10s −1; MAE ~18 vs EXP-0008 MAE ~9 / hit 85%. Correlated *price* moves are not the tape-burst edge. Falsified.

## H24 — Average rotation length gate

Markets rotate a characteristic distance (swing low↔high). Measure causal **average completed rotation length** from confirmed swings; **current leg extension** from the open-leg origin (last LOW for up / last HIGH for down; breakouts still measure from origin).

- **Momentum:** skip if extension ≥ mult × avg (already past a typical rotation — don't chase). Prefer with-leg tape.
- **Reversal / fade:** enter only if extension ≥ mult × avg (stretched — fade more plausible).

**Test:** EXP-0030 (+ dig avg_n / mult / swing lookback). **Result:** Falsified as specified. Fresh momentum (keep) hit+10 **83%** / @10s **+6.6** &lt; all **85%** / **+9.8**; extended (skip) **90%** / **+13**. Absorb extended fade n=7 hit **29%** worse than all 40%. Mult dig: extended beats fresh at every threshold. No ship.

## H25 — Trapped aggressors at liquidity peak

**Above-average volume** at a local extreme that sits in a **moderate LVN band
(~50 prices)**, then a **≥20pt pullback within ~20–30s** with **no large volume**
and **no reclaim** of the peak → fade (short after high-peak).

Causal gates (H25b): (1) 250ms cluster vol ≥ mult × rolling avg; (2) 50-price
band around peak has lower volume than neighboring shoulder bands; (3) pullback
≥20pts in 5–30s; (4) post-peak clusters ≤ ~45% of peak cluster; (5) no reclaim.

Distinct from H2 (immediate absorb) and H21 (flush-hold bounce).

**Test:** EXP-0031 (+ dig). **Result (H25b):** Fires (n=26; shorts 11 hit+10 **27%** / @10s **−3.3** ≪ null 44% / 0008 85%). Dig: earlier 15pt pullback shorts n=29 hit **55%** still flat path. Identification ok; continuation edge absent on these days. No ship.

## H26 — Range-bar aggressor imbalance vs prior ranges

As price completes a fixed **tick-range** bar (try 5 / 10 / 22 / 50), measure
**buy aggressor vol, sell aggressor vol, total vol, and duration**. Compare each
to a rolling average of prior completed ranges (causal). Continuation with the
imbalance side when |imbalance| is large and the **opposite** side is
**below** its prior average. Optional gates: speed above/below average (duration
inverse), total volume above/below average, and require bar direction aligned
with imbalance.

**Test:** EXP-0032 (+ dig min_imbalance / avg_n / range × mode). **Result:** Falsified.
Primary r22 opp_low n=789 hit+10 **44%** / @10s **−1.8** ≈ null **46%** ≪ EXP-0008 **85%**.
All range×mode cells ~44–49% hit; path mean ≤0 (often negative). Dig mi/avg_n no lift
(best large-n ~47% still path −1). No ship.

## H27 — Simultaneous ES+NQ aggressor flow (same clock)

Correlated *behaviour* at the same wall-clock instant: both ES and NQ show
same-side aggressor imbalance in the **same** tape bar (100/250/500ms), zero lag
by construction. Optional: also require same-sign price progress in that bar.
Secondary: dual H26 range-imbalance closes within tight sync (≤250–500ms).

Distinct from EXP-0008 (±sync burst confirm, can be sequential) and H23
(price co-move without requiring aggressor imbalance).

**Test:** EXP-0033 (+ dig bar_ms / imbalance / vol / progress / dual-range).
**Result:** Base same-clock flow beats null but loses to 0008 (pre-fix ticks).
High-vol+price (nq≥40) was strongest in-sample and parked for lack of holdout —
**reopen** as 23d MAT overlay / alternate-entry P&L dig (not auto-dead for ≪0008).
Dual range stay closed. Lead remains 0008; |lag|&lt;50 already captures “same time.”
*(Pre-fix numbers: ticks + look-ahead comparator — see EXPERIMENT_LOG reset.)*

## H28 — Correlated absorption (both tapes hit a wall at once)

Heavy one-sided aggression that fails to move price = absorption (inverse of the
0008 progress gate). If ES **and** NQ both absorb on the same aggressor side
within 250 ms, the wall is market-wide, not one resting order → fade the
aggressor on NQ. ES and NQ are different tapes (ES 100 ms volume ~3–4× NQ,
trade count ~2×, ES |net| ≤ 1 tick on ~99% of bars), so thresholds are
**per-market causal rolling quantiles** (trailing 30 completed minutes) with
per-market flat rules (NQ ≤1 tick, ES unchanged) and absolute floors.

**Test:** EXP-0035 (`research/features/corr_absorb.py`). 9 rule variants
(q90/95/98, flat0, range cap, rel-vol, 250 ms bars, sync 500, imb ≥0.70);
comparators null, corrected 0008, and **NQ-only absorption from the same
rule**; strata depth-level contact (15 sessions), ES-first, side; fade P&L.
**Result (23d): reject.** Dual fade hit10 **0.32–0.36** ≈ NQ-only **0.30–0.35**
≪ 0008 0.45 and ≤ the large-n null (0.40); @60s +0.3…+1.0; MFE≈MAE≈9 pts
(these bars sit in quiet tape). ES confirmation adds nothing to NQ-only
absorption. Level-contact stratum ≈ no lift (old 0.36 vs 0.28, n=150/95).
P&L: train negative on vol k=1 for every variant; only `imb70` fixed 10/10
is positive on all cohorts (+237, n=166) — 1 of 36 cells, hit10 0.33, not a
signal. Closed; don't revisit as a 100 ms bar construction.

## H29 — Correlated exhaustion (NQ runs alone, ES has stopped)

An ES+NQ confirmed burst stays healthy while both markets keep pushing. The
first 100 ms bar after entry where NQ aggressor imbalance is still with the
trade (≥0.55, NQ still bursting: vol ≥25, n ≥6) but ES has stopped — ES
imbalance ≤0 on a bar with prints, or ES volume <30% of its confirming burst —
marks NQ running alone. Two readings: (a) exit the MAT trade at that bar close;
(b) fade the burst at that bar close. Causal: only bars starting at/after entry.

**Test:** EXP-0036 (`research/features/corr_exhaust.py`, `research/correlated/`).
Exit overlay on vol k=1 and 12.5/30 × causal/confirm; 8 rule variants; fade
event study in points vs null and corrected 0008; fade P&L via events override.
**Result (23d):** **Exit: reject** (unchanged). Fires on ~65% of trades and
gives back winners (−981 on matched fired trades vs bracket +1840).
**Fade:** P&L yardstick (EXP-0008 is continuation, not the bar). Ungated vol
k=1 m04: n=114 net **+479** (train −4 / hold +144 / new +339), days+ 16/23,
top3 share **0.42**, LOO never negative (`EXP-0036_DIG2`/`_DIG3`). Soft ES vol
OK; hard ≥10 kill the edge. DIG3: against-trend gates hurt; shorts dominate
(stratum only); additive to MAT (+1259 vs MAT +779).
**DIG4 freeze:** `against_m04` + `skip_er0.3` clears ship bar
(n=91 net **+355**, train +6 / hold +123 / new +226, days+ 16, top3 0.45,
LOO_neg=0); neighbour `skip_er0.25` also clears (+311). `skip_er0.35` fails
train. 2-tick slip still +332 but train −1 — live fills matter.
**Status:** exit closed; fade **FROZEN for TEST_AUTOTRADE** — see
`results/EXP-0036_DIG4/TEST_AUTOTRADE_SPEC.md`. No further param search on
these 23d. Not in MAT JAR yet (separate fade module).

## H31 — MAT bounce at significant S/R

Frozen MAT performs better when it fires as a **push away from support/resistance**
after a recent hold-side touch of a 20pt-pullaway swing: long off swing LOW,
short off swing HIGH. Distinct from H19 breakout-through (EXP-0039) and H20
failed-break fade (pierce then reclaim).

**Test:** EXP-0040 (+ `_NOGATE` without trend/VWAP). **Result:** Still thin —
gated bounce_5 n=2; ungated n=5 train avg +5.5 but May n=5 avg −20 (flip).
Dig lookback/pullaway did not reach n≥30. Design B touch→MAT within sync_ms
stays empty. **Reject / park.** S/R×MAT needs a longer post-touch confirm window
(or dual ES+NQ S/R arm), not trend/VWAP.

## H32 — Stop-run fingerprint (inferred)

CME never tags stop orders. Infer a stop run when price pierces a causal
reference level (20pt pullaway swing HIGH/LOW, locked session H/L after
pullaway, overnight H/L) by ≥`pierce_ticks`, then a short same-side aggression
window shows enough of: side vol, imbalance, multi-level same-aggressor
sweeps, distinct aggressor count. Optional MBO far-side pull and ES same-side
burst raise confidence (score). Post-hoc stall (reclaim inside level) vs
continue is a stratum only — never part of the signal. Distinct from H20
(pierce+reclaim fade, pre-fix) and H19 (MAT×swing break).

**Test:** EXP-0041. **Result (49d UK 14:30–17:00):** n=44 events; continuation
hit10 **0.41** ≈ null **0.39** ≪ corrected 0008 **0.45**. Fade flip worse.
`outcome_continue` stratum hit10 0.58 / @60s +6.0 (n=24) — identification of
true follow-through is OK but not a ship filter. Gated MAT P&L continuation
n=33 net +62 (train +21 / May +41) but event-study bar fails and train
`loo_neg=4`. **Freeze thresholds for visual Stop-Run Bookmap module; no
auto-trade.** Defaults: pierce=2, window=2000ms, min_vol=25, min_imb=0.60,
min_sweeps=1, min_aggr=3, min_score=2.

## H33 — IRT dual-level correlated S/R

When NQ and ES both approach any Investor/RT established level (LVN2/3,
`HW_MT_DOP_NY` daily open, developing POC / 2nd `dVPOC`) within a short sync
window, short-horizon **hold / reject** on NQ beats null and NQ-only. Level
kinds need not match (e.g. NQ DOP × ES LVN). Distinct from H7 (Bookmap causal
session LVNs). Phase 1: diagnostic pierce hold/fail + reclaim-fade P&L; CD MA
and orderflow deferred.

**Test:** EXP-0042. ~~First result (Oct shallow&lt;8 vol_k1 +612, Sep +128)~~ was
**look-ahead biased**: the shallow filter used the full-horizon pierce and the
reclaim stamp was only kept for eventual holds. **Causal re-run:** Oct
reclaim n=110 net **+9**, shallow n=90 **−100**; Sep reclaim +2, shallow
**−59**; shallow dig all-negative OOS. **Status: reject / park** as a
standalone fade. Dual alignment may survive only as a context feature.
CD/orderflow deferred. May untouched.

## H34 — IRT level hold vs break orderflow

At NQ IRT key levels (LVN2/3, DOP, 2nd dVPOC), after a ≥30 pt approach
impulse in UK 14:30–17:00, **orderflow in the ±2s around first touch** differs
between path holds (≥30 pt reject, pierce &lt;15) and breaks (≥15 pierce + ≥30
extension). Pre-registered scores: Take, Stack, Tape, Attract/Repel — oriented
beyond vs hold-side so resistance and support share one scale. Descriptive
only; not a P&amp;L book.

**Test:** EXP-0043. ~~First pass (±2 s window): Take δ 0.30 / Tape δ 0.20 in
Oct; Sep flip.~~ That window included the first 2 s of the reaction.
**Post-review re-run (pre-touch `[-2s,0)` only, robust RTH baselines,
BBO-relative stack baseline, session-relative large size, DOP open exclusion,
real clustering, session-bootstrap CIs):** Oct 13d, HOLD 64 / BREAK 50 / AMB 78.
`TakeScore_pre` **δ 0.17** (CI90 ∋ 0), `TapeScore_pre` **δ 0.01**, `StackScore`
**δ −0.01**, AttractRepel ≡ 0. The `_at` mechanism scores still separate
(Take_at δ 0.38, CI90 [0.24, 0.54]) — orderflow *confirms* the break within 2 s
but does not *predict* it. Sep: BREAK n=5 (baseline_ok 2) — uninformative.
**Completed scoring + follow-ups (14d Oct, 15d Sep incl. basis-shifted NQU6
days; MBO cancels resolved; `MboScore_pre`; ±40 pt placebo):** every pre-touch
score δ ≤ 0.16 with CI90 ∋ 0 and **placebo levels give the same values** —
pre-touch H34 is null and not level-specific. `Take_at` is also ≈ placebo
(generic 2-s momentum). `StackConsume` is the one level-specific signal (real δ
0.40 / 0.47 vs placebo 0.20 / −0.08). Confirmation test at +2 s: **fade when
the beyond stack is intact (`StackConsume ≤ −0.25`)** is positive in both
months on every bracket (tp30/sl15 +422 Oct n=122 / +158 Sep n=60; maxDD
≈ 90). Plain reclaim fade is flat/negative.
**Frozen dig EXP-0043_STACK_FADE (May OOS, 17d depth):** fade when
`StackConsume ≤ −0.25` at +2 s, TP30/SL15 — May n=191 net **+131** (8/17,
maxDD 261) with Oct/Sep context +422/+158. AMBIGUOUS dilutes every month
(May AMB −527); HOLD carries the edge. May StackConsume δ ≈ placebo (weaker
level-specificity than Oct/Sep). **Status: pre-touch null; StackConsume-intact
fade soft-confirms May — dig / forward-paper, not ship.** See
`results/EXP-0043_STACK_FADE/`, `results/EXP-0043/`, `…_202609/`, `…_202605/`.
**Follow-up dig EXP-0043_CONFIRM_DIG (b: approach-leg book, a: confirmation
sweep + second filter; Oct+Sep train, May frozen):** (b) `StackTrend_pre`
(stack build/pull over −10/−30/−60 s + MBO pull-rate z) δ −0.01 / 0.04 / −0.15
≈ placebo → null; only `StackScore`/`near_sum_z` (bigger beyond wall → more
breaks) keep one sign in all three months and beat placebo each month, but at
δ 0.15–0.27 — a candidate, not a signal. (a) The intact-stack fade is positive
in **12/12** confirmation-time × month cells (1/2/3/5 s) with no k winning
every month; the best train second filter (`after 15 min`) adds Δavg +0.29 pt
on May, < 1 SE → not adopted. Baseline-grid fix in the same pass moved the
frozen numbers slightly: Oct +406 / Sep +142 / **May +160** (n 192, 8/17,
maxDD 277). **Status unchanged: soft confirm; nothing found that cuts the
AMB/BREAK false fades.**

## H35 — Dwell + intact break-side wall (optional dual take)

After an IRT key-level first touch (same universe as H34), a **vol-scaled**
pierce (or touch-only) followed by **≥15 s** of price staying near the level
with the **break-side resting stack still largely intact** predicts a fade.
Deeper pierces (often 10–15 pt on LVNs) are allowed within a vol cap. Optional
entry: first **hold-side large take** on NQ or ES after eligibility. Dig:
post-pierce **protective stacking** (new hold-side MBO adds inside the pierce
extreme that do not fill). Primary claim: *longer* unbroken dwell → higher
hold rate / better fade P&L.

**Test:** EXP-0044. Runner: `python -m research.irt_lvn.run_dwell_hold`
then `--dig`. Train Oct+Sep; May OOS.
**Result:** Duration claim **fails on train** (hold_rate flat ~0.30 across
15/20/30/45 s survival; avg not monotone). Arm A May net +241 (beats placebo
−64) but Oct Arm A ≪ placebo (+2.5 vs +252) — not level-specific on train.
Arm B thin (n≤4/month) and not adopted; protect-stack not selected (train avg
worse than Arm A). **Status: reject / park** the longer-dwell theory as stated.
The short +2 s StackConsume fade (H34) remains the better dig. See
`results/EXP-0044_DWELL/`.

## H36 — Open-book standout resting orders as levels

At the NQ RTH open, the largest compact longest-lived resting clusters in the
visible book (snapshot at 14:35 UK, age-weighted from MBO) act as S/R: **first
touch** from the far side holds (fade); if the cluster is **broken** (consumed
through a vol-scaled pierce), the **retest** continues in the break direction.
Age-weighting separates real intent from fresh/spoofed size. Asymmetric vol 2:1
R:R; optional +2 s OF gates (`StackConsume ≤ −0.25` on touch; `TakeScore_at` on
retest). Distinct from IRT levels (H33–H35) — levels come from the **live book**.

**Test:** EXP-0045. Runner: `python -m research.irt_lvn.run_open_book_levels`.
Develop on Oct; Sep and May read once. NQ book only.
**Result:** Thin under frozen cuts (p99→p98; ~11–13 first touches/month).
Oct T0 net −88 ≤ placebo; old stratum nearly empty (n≤1); Sep T0 flips to
+88; May T0 −82. Age claims fail on train. Retest arms thin/negative.
**Status: reject / park.** See `results/EXP-0045_OPEN/`.
2026-10-23 rebook (depth-seed fix): Oct T0 +32 ≤ placebo +110, n=12 — reject unchanged (`results/EXP-0045_REBOOK/`).

## H37 — ES open-book standout resting orders as levels

Same construction as H36 on **ES**: snapshot ES book at 14:35 UK; age-weighted
standout resting clusters (compact ~1.5 pt bands matching discretionary open
liquidity shades); trade **ES** first-touch fades and break-retests with
ES-scaled pad/break/reject and asymmetric brackets (primary vol 2:1,
SL∈[2,6]). Distinct from NQ H36 — ES point scale and denser ES book.

**Test:** EXP-0046. Runner:
`python -m research.irt_lvn.run_open_book_levels --config EXP-0046.yaml`.
Develop on Oct; Sep and May read once.
**Result:** Bright-price clustering (p99 snap prices → 1.5 pt bands) at
14:30. Oct T0 n=16 net **−27** (all ES brackets negative); Sep −27; May −31.
Old ≰ placebo on Oct; R0 negative every month. Pull fresh>old on Oct (spoof
direction OK) but not a trade. **Status: reject / park.** See
`results/EXP-0046_OPEN_ES/`.
2026-10-23 rebook (depth-seed fix): Oct T0 −31, all brackets ≤0, n=20 — reject unchanged (`results/EXP-0046_REBOOK_ES/`).

## H38 — MAT confirm at causal LVN fade (asym R:R)

After price approaches a causal NQ LVN (from below → short fade / from above →
long), a MAT causal same-side burst within ~60s that is still near the LVN is a
better fade entry than unconditional MAT, especially with asymmetric RR (1:2).

Distinct from H7 (dual LVN touch event-study, no MAT) and H19/H31 (swing S/R × MAT).

**Test:** EXP-0047. Runner: `python -m research.lvn_mat.run_exp_0047`.
**Result:** Reject. Primary none+rr_1_2 @60s train −495 / May −344 / Aug −163.
Trend+VWAP does not rescue. User geometry (from below → short) is the worse
side. **Status: reject / park.**

## H39 — MAT fail-fade (failed push / double)

After a gated MAT stamp (causal ES, trend+VWAP), if price fails to break the
MAT entry extreme (`mat_px`) within T seconds, fade opposite (arm A). Arm B
waits for a held retest within tol of `mat_px` after the fail (double
top/bottom). Distinct from CFADE (ES exhaustion) and MAT `reverseOnStop`.

**Test:** EXP-0048. Runner: `python -m research.run_mat_fail_fade`.
Primary cell: A, T=20, X=0, fixed 10/10. Train discover; May/Aug/Apr OOS
(April observation-contaminated — one-shot confirm only).
**Result:** Reject / park. Primary train avg −2.5; all A cells train ≤0;
best-train B flips on May. See `results/EXP-0048/`.

## H40 — Cumulative ES/NQ tape divergence (dose-response CFADE)

CFADE (H29) fires on one 100 ms ES bar against while NQ still pushes. Dose
extension: over a rolling window W ∈ {5, 10, 30} s, NQ signed aggressor
imbalance stays with a direction *and* NQ price progresses, while ES
imbalance is flat/against, sustained for a persistence run T. Fade NQ against
the NQ push. Scale-free per-market imbalance; activity gate = each market's
W-volume ≥ trailing-30-min median; empty ES windows never count as against.

**Primary (frozen a priori):** W=10 s, nq_imb ≥ 0.30, es_imb ≤ 0.0, D ≥ 0.30,
NQ progress ≥ 2 pts, persist = 5 s, cooldown 30 s. Neighbours W∈{5,30} /
persist∈{0,10} are robustness only.

**Nulls (mandatory):** NQ-only twin (no ES condition); no-progress twin
(same |D|, NQ progress below threshold); random time-matched null; shifted-ES
(+60 s) placebo; frozen CFADE against_m04 as P&L yardstick.

**Test:** EXP-0049 (`research/features/corr_divergence.py`,
`research/correlated/exp_0049_divergence.py`). Discovery = 23d CFADE freeze
sample; May read once only if Stages A–C pass. Kill bars in YAML.
**Result:** Reject / park at Stage A. Primary n=10 ≪ 200; |D| and persistence
dose-response not monotone (lo |D| @60s +7.5 > mid −0.2). Neighbour
`persist0` n=508 but cannot be promoted over a failed primary (pre-registered).
Causality (truncation) passed. Stages B–D not run. See `results/EXP-0049/`.

## H41 — Correlation-regime gate on frozen CFADE (MAT secondary)

CFADE and MAT both assume ES/NQ are coupled. Causal rolling Pearson ρ of ES
vs NQ 1 s returns (dense 1 s grid, trailing 300 s, ≥120 paired seconds)
defines a coupling state at each trigger. Skip CFADE when ρ < 0.30.
EXP-0049's shifted-ES diagnostic (placebo fires 10× more than real ES when
decoupled) motivates coupling strength as a state variable. The gate must
improve on the ER60-gated CFADE book *incrementally* and beat a random-skip
placebo (same number of trades dropped, 1,000 draws, p90).

**Primary:** frozen CFADE (`against_m04` + ER60 ≤ 0.30, vol RR SL1/TP2),
skip ρ < 0.30; strata <0.3 / 0.3–0.6 / >0.6. MAT stratified secondarily;
no MAT ship decision from this experiment alone.

**Test:** EXP-0050 (`research/features/cross_regime.py`,
`research/correlated/exp_0050_corr_gate.py`). Discovery = DIG4 23d; May
read once after a discovery pass.
**Result:** Reject / park at Stage 1. Causality PASS. Fade candidates n=132
with **rho&lt;0.3 = 0** (warmup 11 / mid 18 / hi 103) — skip stratum empty
(n_skipped comparator trades = 0 ≪ 20). Gated vs ER60 comparator: avg
+8.70 vs +7.63 (Δ +1.07 from dropping warmup, not low-ρ), but fails
placebo p90 (+8.87). May not read; no Java. See `results/EXP-0050/`.

## H42 — Volume-ratio shock gate on frozen CFADE (MAT secondary)

An NQ aggressor-volume spike is market-wide and continues when ES volume
spikes with it (NQ/ES volume ratio normal), but NQ-specific and reverts when
the ratio itself is shocked. Causal trailing 10 s aggressor volume per
market (dense 1 s grid); log-ratio z-scored robustly (median/IQR) against
the trailing 30 completed minutes of the same session — a session-causal
trailing z replacing the literal cross-day minute-of-day z of
CORRELATED_IDEAS §2.7 a priori (live-feasible, no cross-session leakage;
same deviation precedent as EXP-0049). Shock = z ≥ 1.0. Motivating stratum:
CFADE's low burst-ES-vol tercile (+427 vs high −78, EXP-0036_DIG3).

**Primary:** frozen CFADE (`against_m04` + ER60 ≤ 0.30, vol RR SL1/TP2),
keep candidates with z ≥ 1.0 only; must improve on the ER60 book
incrementally and beat a random-keep placebo (1,000 draws, p90). Strata
low (z<0) / mid (0–1) / shock (≥1) / warmup. MAT stratified secondarily
(mirror claim descriptive); no MAT ship decision from this experiment.

**Test:** EXP-0051 (`research/features/vol_ratio.py`,
`research/correlated/exp_0051_vol_ratio.py`). Discovery = DIG4 23d; May
read once after a Stage 1 pass.
**Result:** Reject / park at Stage 0 (power). Causality PASS (truncation +
raw-trade hand-check). Fade candidates n=132: warmup 17 / low (z<0) 82 /
mid (0–1) 19 / **shock (z≥1) 14 < 20** — the keep-shock gate stratum cannot
reach the frozen minimum, so no P&L was run and May was not read. Candidate
ratio median 0.37, p90 0.76. No retune of the shock cut on this sample.
See `results/EXP-0051/`.

## H43 — Aggressor count vs size (few-large-both on MAT; many-small-NQ on CFADE)

Per market, trailing 5 s: distinct `aggressor_order_id` count and mean
volume per aggressor, stated few/many × small/large against trailing-30 m
session-causal medians. "Few-large in both" is institutional and continues;
"many-small NQ, nothing in ES" is chop and fades (CORRELATED_IDEAS §2.3,
founding idea, never built). Only two combined cells are carried (frozen):
few-large-both (FLB) as the **primary MAT keep-gate**, and many-small-NQ +
ES-quiet (MSQ) as a **descriptive CFADE stratum only** — the other 14
cells are counts only, and no cell may be swapped after seeing P&L.

**Primary:** frozen MAT (vol k=1, trend+VWAP, causal), keep signals in
FLB; must improve on the frozen MAT book incrementally and beat a
random-keep placebo (1,000 draws, p90).

**Test:** EXP-0052 (`research/features/aggr_flow.py`,
`research/correlated/exp_0052_aggr_flow.py`). Discovery = DIG4 23d; May
(MAT books) read once after a Stage 1 pass.
**Result:** Reject / park at Stage 1. Causality PASS; Stage 0 power PASS
(FLB = 160 of 1,956 MAT signals). MAT gated (keep FLB) n=64 avg **+0.59**
vs frozen MAT comparator n=502 avg **+1.55** (comparator reproduced
exactly: net +779); net retained 5 %, placebo p90 +4.92 — avg-lift,
retention and placebo checks FAIL (train/hold avg passed, new cohort was
−118). Secondary: MSQ cell **empty** at CFADE candidates (0/132; CFADE
fires in many-large tape, 73/132 in many_large__* cells) and FLB on CFADE
n=3 candidates / 1 trade. May not read; no Java. See `results/EXP-0052/`.

## H44 — Cross-market large-print clustering (both-market burst gate on MAT)

Bursts of large prints in **both** ES and NQ mark institutional
participation and should improve the frozen MAT continuation book;
one-market bursts are single-market events. Large print = size ≥ the
market's own **causal** p99 of print sizes over the trailing 30 completed
minutes (whole-session p99 rejected a priori: it uses future prints and
cannot ship live). Burst = ≥ 2 large prints in the trailing 5 s of
completed seconds. Strata: both / nq_only / es_only / none / warmup
(CORRELATED_IDEAS §4.3; extends EXP-0044 Arm B off IRT levels onto
proven triggers).

**Primary:** frozen MAT (vol k=1, trend+VWAP, causal), keep signals in
the both-burst stratum; must improve on the frozen MAT book incrementally
and beat a random-keep placebo (1,000 draws, p90). CFADE strata are
descriptive only; no CFADE ship decision from this experiment.

**Test:** EXP-0053 (`research/features/large_prints.py`,
`research/correlated/exp_0053_large_prints.py`). Discovery = DIG4 23d;
May (MAT books) read once after a Stage 1 pass.
**Result:** Reject / park at Stage 1. Causality PASS (truncation +
direct-count hand-check); power PASS (both-burst = 741/1,956 MAT
signals — Arm B's rarity does **not** recur on trigger sets; median
causal thresholds NQ ≥ 3, ES ≥ 5). MAT gated (keep both) n=241 avg
**+1.13** vs comparator n=502 avg **+1.55** (net +779 reproduced);
checks FAIL on avg lift, net retained (35 %), hold avg (gated hold
−87/52), maxDD (368 > 290) and placebo p90 (+2.95). Joined strata say
why: on MAT trades, `both` avg 1.58 ≈ book avg while `nq_only` (n=46)
was 4.11 — both-market bursting is not the special cell, and `nq_only`
may not be promoted post-hoc. On CFADE trades, `both` avg 6.93 <
comparator 7.63; tiny `nq_only` (n=5) / `none` (n=3) cells are noise
and are not a dig. May not read; no Java. See `results/EXP-0053/`.

## H45 — BBO/top-3 imbalance agreement state at frozen triggers (stratum only)

Two-market book-imbalance agreement at a frozen MAT/CFADE trigger,
never read (single-market imbalance as a predictor was falsified in
H15/EXP-0020; its `dual_magnet` cell is legacy-queue, not this test).
Per market: top-3 imbalance from a depth-replayed book, averaged over
the trailing 5 completed seconds; lean bid/ask at |imb| ≥ 0.20.
Primary read is side-relative: `agree_with` (both books lean toward the
trade side) vs rest, per book. A state **matters** only with n ≥ 20
trades, avg ≥ rest + 1.0 pt, and the same direction in train **and**
hold. Stratum only — even a matters verdict ships nothing; it only
entitles the state to feed the Tier B execution-timer preregistration.

**Test:** EXP-0054 (`research/features/book_agreement.py`,
`research/correlated/exp_0054_book_agreement.py`). Discovery = DIG4
23d (depth subset; uncovered triggers reported, not dropped).
**Result:** Reject / park at the frozen matters bar. Causality PASS
(truncation invariance: 238 event imbalances over 2 sessions, 0 diffs;
chunked vs brute-force book replay exact on NQ +0.250000 and ES
−0.178571). All 23 sessions had usable depth and all 2,088 triggers
were defined, but the agreement state was essentially absent: MAT
triggers `mixed` 1,949/1,956 (agree_ask 5, disagree 2, agree_bid 0);
CFADE triggers `mixed` 132/132. On the exactly reproduced frozen books
(MAT n=502, net +779.25, avg +1.552; CFADE n=87, net +663.38, avg
+7.625), `agree_with` had **0 trades on either book**, so all four
matters checks fail (n, avg lift, train direction, hold direction).
MAT `agree_against` n=2 avg −18.5 is a two-trade cell, not a finding.
No May read, no retune of window/depth/lean cut, no Java. The Tier B
execution timer is **not** entitled to use this state; if preregistered
at all, it proceeds microprice-only under its own kill bar. This closes
Tier A (A1–A4 all reject/park). See `results/EXP-0054/`.

## H46 — Opening Range Breakout validated by orderflow (ES + NQ)

The first 15 minutes of RTH (UK 14:30–14:45) define an opening range per
market. A breakout in the direction of the OR candle (bullish OR → break of
ORH only; bearish OR → break of ORL only; doji → no trade) continues more
reliably when causal orderflow at the break validates it: the traded market's
trailing-5 s aggressor imbalance is in the break direction (≥ 0.30) and the
other market's trailing-5 s imbalance is not opposing (≥ 0). Zarattini &
Aziz (2023) supply the direction-of-OR rule and \(R\) = OR width;
Zarattini–Barbon–Aziz (2024) supply the causal prior-14-session Relative
Volume session state (RelVol ≥ 1); Holmberg et al. (2013) / Crabel supply
the OR-width contraction state and the warning that ORB profits can be a
volatility-regime artifact.

**Primary (frozen a priori):** Arm B (immediate OF-validated breakouts)
beats Arm A (all primary breakouts) on forward outcomes and on both
preregistered books. Arms: A price-only, B immediate-validated, C
reaction-confirmed within 5 s (secondary; cannot be promoted over a
failed B). Nulls: time-matched random, shifted-ES (+60 s) placebo,
own-market-only twin, random-skip placebo for the P&L gate.

**Test:** EXP-0055 (`research/features/opening_range.py`,
`research/features/orb_flow.py`, `research/orb/exp_0055_orb.py`).
(Registered as H46/EXP-0055: H45/EXP-0054 was taken by the Tier A A4
book-agreement study the same day.)
Discovery = Apr–Aug 2026; Sep–Oct 2026 holdout read once after a
discovery pass. Stage 0 power floor: Arm B kept ≥ 20 and dropped ≥ 20
events on discovery, else park with counts as the result. No retune of
OR window, pierce, imbalance cuts, windows, or brackets on this sample.
**Result (EXP-0055, 2026-10-24): reject / park at Stage 2.** Stage 0
PASS (109 events, Arm B kept 36 / dropped 73 pooled; causality PASS).
Stage 1: Arm B improves forward paths vs Arm A (NQ @60s +2.68 vs
−0.06, n=19; ES @60s +0.65 vs −0.44, n=17) but the +60 s shifted-ES
placebo is as good or better (NQ @60s +9.69, n=12) — the cross-market
timing is not specific. Stage 2 FAIL on every book: Arm B avg lifts
strongly vs a deeply negative Arm A (Book 2 NQ +0.31 vs −4.12; ES
Book 1 +0.57 vs −3.43) yet per-market kept n = 19/17 < 20 and Arm B
avg never beats the random-skip placebo p90. Price-only ORB (Arm A)
loses heavily, worst on the paper-faithful far-OR stop (NQ Book 1 avg
−28.7). **Sep–Oct holdout not read; no retune.** RelVol ≥ 1 did not
separate Arm A outcomes (NQ @60s −1.03 vs +0.58 for < 1) — the equity
Stocks-in-Play effect does not transfer as a session gate here.

---

## H47 — MAT signals by 50-tick range-bar type

Frozen MAT (causal ES, trend+VWAP, UK 14:30–17:00, vol k=1) improves when
filtered by the **type** of the surrounding 50-tick NQ range bar: high volume
vs prior median, aligned aggressor delta, and/or entry beyond the bar value
area (long above VAH / short below VAL). Primary context = last **completed**
bar before the MAT stamp (causal). Secondary = partial current bar up to the
stamp (sensitivity only). Distinct from H26 (range-imbalance events) and
H38/H39 (LVN / fail-fade overlays).

**Test:** EXP-0056. Runner: `python -m research.run_mat_range_bars`.
Discovery Apr–Aug 2026; Sep–Oct locked one-shot holdout after freeze.
Partial-bar results alone cannot ship.
**Result (2026-10-25): reject / park at Stage 2.** Base avg −0.75 (n=1787).
No primary arm passes (vol/delta/va_break all worse than base; `vol_delta`
+0.76 fails 3/5 month rule). Holdout not read. See `results/EXP-0056/`.

---

## H48 — Combined MAT + CFADE regime allocator

Independent frozen MAT and CFADE books are additive on DIG3 but MAT is
regime-broken on the expanded OOS. An ER60 switch (CFADE when ER≤0.30;
MAT only when ER>0.30), optionally with `skip_range175` on MAT, should
beat always-on on maxDD and days+.

**Test:** EXP-0057. **Result (2026-10-26): ship allocator (c)** —
`er60_switch + MAT skip_range175`. Daily corr MAT↔CFADE ≈ +0.04; always-on
OOS −472 vs (c) OOS +290; (c) clears kill on 3/3 month-blocks. `after_mat_sl`
hand-off does **not** hold (n=91 net −158). See `results/EXP-0057/`.

## H49 — CFADE microprice / passive entry timer

Delay or passively join CFADE entries using NQ BBO microprice (≤500 ms) or
1 s passive join. Kill: retain ≥80% and lift ≥1 tick/trade on IS **and** OOS.

**Test:** EXP-0058. **Result: reject / park.** Depth on 98/113 sessions.
Microprice OOS lift +0.50 but IS lift 0; passive OOS +0.93 but IS −0.97.
No timer clears both samples. Re-test only on future months.

## H50 — Execute frozen CFADE on ES

Same CFADE events, trade ES with ES-scaled brackets. Kill: IS+OOS net+, and
2-tick degradation better than NQ.

**Test:** EXP-0059. **Result: reject / park.** ES 1-tick n=427 net −100
(OOS −186); more slip-robust than NQ but not profitable OOS.

## H51 — Role-swapped CFADE (ES-led)

ES-led confirm → NQ-against exhaustion → fade ES (or fade NQ).

**Test:** EXP-0060. **Result: reject / park.** Both arms OOS negative;
neither beats twin/placebo.

## H52 — Confirmed-burst continuation + ES-against hand-off exit

Enter *with* ES+NQ confirm burst; exit on first ES-against bar (CFADE's
entry) or vol bracket. Inverse of anatomy twin D.

**Test:** EXP-0061. **Result: PASS.** n=3055 net +815 (OOS +577 avg +0.23);
beats NQ-only twin, null, and fade-at-stamp. Thin per-trade edge; candidate
for Java shortlist alongside CFADE. See `results/EXP-0061/`.

## H53 — Synthetic-basis dislocation ± flow

**Test:** EXP-0062. **Result: reject / park.** All arms OOS negative.

## H54 — Normalised effort/result cross-market

**Test:** EXP-0063. **Result: reject / park.** Beats twin avg; loses to null;
OOS net negative.

## H55 — Flow-inflection synchrony

**Test:** EXP-0064. **Result: reject / park.** Beats twin+null on OOS avg;
OOS net still negative.

## H56 — CFADE second-bar persistence entry

**Test:** EXP-0065. **Result: reject / park.** retain 2% ≪ 70% (n=10).

## H57 — Tier D book co-pull / pressure counts

**Test:** EXP-0066. **Result: park.** Co-pull proxy n≫200 but too loose;
BBO disagree filter fails OOS lift bar. Iceberg detector deferred.

## H58 — MAT context descriptive strata

Attach session-scale rotation, ATR, faithful CD-σ, and VWAP distance-in-vol
features to frozen MAT trades. Publish pre-registered buckets (CD-σ, rot_ratio,
speed, ATR, VWAP-norm). No ship decision.

**Test:** EXP-0067. **Result (2026-10-26): descriptive only.** Base MAT
n=2941 net −240. Notable: `rot_0.5_0.9` OOS +247; `rot_gt_1.1` OOS −507
(micro-H24 inversion does **not** repeat at session scale — fresh looks
better); `vwap_pos_gt_2.0` OOS −970; CD-σ mid buckets mixed. See
`results/EXP-0067/`.

## H59 — Session-scale rotation + speed + ATR gates on MAT

Distinct from H24 micro swings (3-min / 20s). Frozen: lookback 15 min, confirm
60 s, min rotation 15 pts; avg = last 4 same-direction; prior-session fallback.
Arms: `rot_fresh_0.90`, `speed_not_stalled`, `atr_room`, `rot_and_atr`.

**Test:** EXP-0068. **Result (2026-10-26): PASS `rot_fresh_0.90` only.**
n=1031 net +501 (OOS +212 avg +0.25); beats base OOS avg and null. Speed /
ATR / rot_and_atr all FAIL OOS net. Sep–Oct already mined for MAT — needs
future months before ship. See `results/EXP-0068/`.

## H60 — Faithful CD pullback / cheap-CD on MAT

New construction (not H6 1.4σ state). SMA valid only after 100 bars. Arm A:
directional tight pullback (was away, now in zone). Arm B: dist_σ ≤ +0.2 + MA
trend aligned. Arm C count-first: tight PB timing then MAT/ES confirm ≤2 s.

**Test:** EXP-0069. **Result (2026-10-26): reject / park.** All arms OOS
negative (A −740, B −590, C −443); C n_events=256 ≥200 but kill fails. Live
`requireCdPullback` stays false. See `results/EXP-0069/`.

## H61 — VWAP distance in vol units on MAT

Magnitude was missing from EXP-0056 (sign only). Arms: `vwap_band_0.5_2.0`,
`vwap_not_extended` (|dist|/med_r30).

**Test:** EXP-0070. **Result (2026-10-26): reject / park.** Both OOS net −
(`not_extended` OOS −112 but still fails oos_net_pos). See `results/EXP-0070/`.

## H62 — Structural SL from prior 50-tick vol/delta node

Place SL behind nearest supporting volume or delta shelf in the prior completed
50-tick profile (within 30 pts). Clip [4, 40]. Risk not resized. Arms:
`vol_node`, `delta_node`, `vol_or_delta`.

**Test:** EXP-0071. **Result (2026-10-26): reject / park.** All arms OOS net −
(WR collapses ~23–26% — stops often too tight / noisy). See `results/EXP-0071/`.

## H63 — TP-extend when same-side burst still favourable near TP

Live bug: extend reused full entry gate (burst ≤1.5 s). Fix decouples to 8 s
lookback + ES sync; default remains OFF. Sim: proximity 2 pts, max 3 extends,
step = live bracket; SL unchanged.

**Test:** EXP-0072. **Result (2026-10-26): reject / park.** Both arms OOS
avg worse than base (−1.02 / −1.09). Java fix ships with default OFF. See
`results/EXP-0072/`.

## H64 — Opposite-side absorption exit after min-TP

After MAT entry, first opposite-side NQ absorption with MFE ≥ 0.5×TP forces
market exit. Twin: dual ES+NQ. Do not stack with TP-extend on first pass.
Distinct from H28 absorption-*entry*.

**Test:** EXP-0073. **Result (2026-10-26): PASS approx → demoted by EXP-0076.**
Approx arm n=3621 net +832 OOS +460. Path-aware 0.5R (H67) fails OOS net
(−33) → **park** absorb-exit as research PASS. See EXP-0076.

## H65 — Prior-close VIX keep-gates on MAT

Claim: MAT prefers elevated equity vol; filter with causal VIX. Source: FRED
VIXCLS; prior close strictly before session calendar day (UK window precedes
same-day VIX close). Absolute arms `vix_ge_15/18/20/25`; relative
`vix_hi_tercile` (prior ≥ p66.7 of trailing 60 VIX closes).

**Test:** EXP-0074. **Result (2026-10-26): reject / park.** All keep-gates
FAIL `oos_net_pos`. Best absolute arm `vix_ge_18` OOS −36 (beats base avg but
still net−). `vix_hi_tercile` OOS **−707** — opposite of the claim. Descriptive
only: mid tercile OOS +601 (not a pre-registered keep-gate; do not promote).
No live VIX panel. See `results/EXP-0074/`.

## H66 — Near-VWAP + ATR-expanded keep-gates on MAT

From EXP-0067 strata (opposite of failed `atr_room` / `vwap_band`): keep when
same-side \|dist\|/med_r30 ≤ 0.5, or when range_so_far / prior_ATR ≥ 1.0;
one combo with `rot_fresh_0.90`.

**Test:** EXP-0075. **Result (2026-10-26): PASS all three arms** (research
only). `vwap_near_0.5` n=307 OOS +194 avg +0.77; `atr_expanded` n=744 OOS
+210 avg +0.34; `rot_fresh_and_vwap_near` n=132 OOS +287 avg +2.76. No live
defaults; no stacking on current OOS; needs virgin months. See
`results/EXP-0075/`.

## H67 — Path-aware 0.5R absorb exit

Harden H64: opposite absorb may force exit only after path MFE ≥ 0.5×TP.

**Test:** EXP-0076. **Result (2026-10-26): reject path arm; demote H64.**
`nq_absorb_path_mfe` OOS −33 FAIL; approx twin still PASS (replicates 0073).
Absorb-exit edge does not survive true MFE gate → park. See
`results/EXP-0076/`.

## H68 — CFADE ↔ EXP-0061 flat hand-off book

Single NQ book: 0061 continuation exhaust → opposite CFADE within 500 ms
(no cooldown). Kill: beat independent CFADE+0061 sum on OOS avg.

**Test:** EXP-0077. **Result (2026-10-26): reject / park.** flat_handoff
OOS +513 avg +0.24 but independent sum OOS avg +0.38 — hand-off does not
add value beyond running both independently (95 hand-offs). Keep legs
separate. See `results/EXP-0077/`.

## H69 — Daily Open (DOP) break, trap-side amount dose-response

After UK 14:30 open, volume builds on one side of the Daily Open (trap /
false side). When price later breaks through the DOP to the other side,
traders trapped on the wrong side of the open fuel continuation. Enter at
the first break in the break direction (long and short mirrored). Core
claim: **absolute** trap-side volume and/or aggressor delta (causally
z-scored vs prior-14 same-market sessions) predict continuation — more
trapped size → higher hit rates / better forward returns. Share and shape
(V vs sideways) are secondary. Window UK 14:30–21:00; NQ + ES.

**Primary (frozen a priori):** Arm B (high trap-side amount:
`trap_vol_z ≥ 0` and `trap_share ≥ 0.55`) beats Arm A (all first breaks)
on forward outcomes and on both preregistered books. Arm C = B + break-time
5 s imbalance ≥ 0.20 (secondary; cannot promote over a failed B). Headline
Stage 1 analysis = dose-response terciles of `trap_vol` / `trap_delta`.

**Test:** EXP-0078 (`research/features/daily_open.py`,
`research/dop/exp_0078_dop.py`). Discovery Apr–Aug 2026; Sep–Oct 2026
holdout read once after a discovery pass. Stage 0 power: ≥30 Arm A events
per market and ≥10 of each side pooled, else park with counts. No retune
of grace, pierce, amount cuts, or brackets on this sample.
**Result (EXP-0078): reject / park — Stage 3 holdout fail (no retune).** See `results/EXP-0078/`.

## H70 — DOP break: beyond-zone stack traversal (NQ, depth)

Follow-up to parked H69 using **new information (depth)** — not a retune
of EXP-0078. For an NQ DOP break, the beyond zone is the resting asks
DOP+10..DOP+20 pts on a long break (mirrored bids on a short). User claim:
price moving **through** that stack with speed marks a good trade.

**Primary (frozen a priori):** (mechanism) fast traversal of the zone
(entered ≤15 min after break, crossed in ≤60 s) separates continued from
failed DOP breaks in forward outcomes from the DOP entry; (tradable)
confirmation entry at zone exit (DOP±20) on fast traversals beats DOP
entry (Arm A) on Book 2 vol RR. At-break zone resting/pull state is
secondary (EXP-0043 pre-touch nulls are the warning). Depth universe:
DOP breaks on sessions with depth.

**Test:** EXP-0079 (`research/features/dop_zone.py`,
`research/dop/exp_0079_zone.py`). Discovery Apr–Aug 2026 depth sessions.
Sep–Oct 2026 = **semi-OOS only** (EXP-0078 already read its tape
outcomes); clean holdout requires future months. No retune of zone,
caps, or brackets on this sample.
**Result (EXP-0079): reject / park — Stage 2 discovery P&L fail (no semi-OOS read, no retune).** See `results/EXP-0079/`.

## H71 — DOP entry + beyond-zone stall-scratch exit

Final DOP-thread test (design informed by EXP-0079 discovery; Apr–Aug
is training for this rule). Enter at the DOP break (NQ, depth universe);
if the DOP±10..20 zone is not entered within 15 min, or is entered but
not crossed within 60 s, scratch at that decision print; fast traversals
run the normal Book 2 vol-RR bracket. Hypothesis: cutting stall trades
early lifts the DOP-entry book (fast +19.6 vs slow −8.3 @300s in 0079)
without giving up the 20 pts that killed zone-exit entry.

**Test:** EXP-0080 (`research/dop/exp_0080_mgmt.py`, reuses 0079 zone
features). Discovery gate: MGMT avg ≥ BASE avg + 1.0, net and maxDD not
worse. Then **one** Sep–Oct read (semi-holdout: zone features never
computed there). Fail = DOP thread closed. Pass = virgin months only.
**Result (EXP-0080): reject / park — Stage 1 discovery fail (no Sep-Oct read, no retune); DOP thread closed.** See `results/EXP-0080/`.

## H72 — DOP break: pre-break final-approach chew

Causal re-timing of H70's traversal claim (new feature timing; Apr–Aug
is training). For an NQ DOP break, measure the **final approach**: last
print at/beyond DOP∓20 (trap side) before the break, then the chew
through resting orders in the 20 pts into the DOP. Gate at the break
entry (no points surrendered, unlike H70's zone exit): approach crossed
in ≤60 s = fast. Hypothesis: fast approach-chew DOP breaks continue
better than slow-approach breaks from the DOP entry itself.

**Test:** EXP-0081 (`research/features/dop_zone.py:compute_approach_features`,
`research/dop/exp_0081_approach.py`). Discovery Apr–Aug depth sessions;
Sep–Oct semi-holdout once after a pass (approach features never computed
there); clean validation requires future months. Fail = reject/park.
**Result (EXP-0081): reject / park — Stage 3 semi-holdout fail (no retune).** See `results/EXP-0081/`.

## H73 — DOP break: compact trap-side volume node + clean departure

New feature family (not a retune of H69–H72). Before an NQ DOP break,
find where the trap-side volume actually sat: the contiguous ≤5pt band
on the trap side (below the DOP on a long break, mirrored above) holding
the most pre-break volume. Hypothesis: if ≥50% of trap-side volume is
concentrated in that compact node, the aggressor delta inside the node
is trapped-side aggression, and price then leaves the node for the DOP
break with ≤1 pullback of ≥2pts (trapped traders get no exit), the
break continues better than an average first DOP break.

**Primary (frozen a priori):** Arm K (compact ∧ clean departure) beats
Arm A (all first breaks) on Book 2 at the DOP entry. Node delta is a
dose-response / split only — never a gate — so it cannot rescue a
failed K. Tape only (no depth), NQ only.

**Test:** EXP-0082 (`research/features/dop_compact.py`,
`research/dop/exp_0082_compact.py`). Discovery Apr–Aug 2026; after a
discovery pass, one read of Sep–Oct (semi) + March (semi-virgin for
these features). Fail = reject/park, no retune.
**Result (EXP-0082): reject / park — Stage 0 underpowered (counts are the result; no retune).** See `results/EXP-0082/`.

## H74 — DOP break: compact resting cluster on the trap side (depth)

Depth counterpart of H73 (user, 2026-10-30): the compact pre-break range
may be a **resting** cluster on the heatmap rather than traded volume.
In the 30 pts on the trap side adjacent to the DOP, take the path-side
resting book (asks below the DOP on a long setup — resting sellers price
must chew through; mirrored bids on a short). At snapshots 300/180/60 s
before the break, find the ≤5pt band holding the most resting size.
Hypothesis: if that band holds ≥50% of zone resting in the last minutes
before the break (a compact cluster that then gets run over / left
behind), the break continues better than an average first DOP break.

**Primary (frozen a priori):** Arm R (max pre-break cluster share
≥ 0.50) beats Arm A on Book 2 at the DOP entry. Cluster size,
persistence, support-side resting, cluster remaining at break, and
departure pullbacks are descriptive splits only.

**Test:** EXP-0083 (`research/features/dop_rest_cluster.py`,
`research/dop/exp_0083_rest_cluster.py`). Discovery Apr–Aug depth
sessions; Sep–Oct semi one read after a pass. Fail = reject/park.
**Result (EXP-0083): reject / park — Stage 2 discovery P&L fail (no semi read, no retune).** See `results/EXP-0083/`.

## H75 — DOP break: compact resting cluster on the SUPPORT side (depth)

After H74 inverted (path-side compact resting marks weak breaks), the
user claim (2026-10-30): a compact resting cluster on the **opposite**
side to the break path — support / trap-side resting (bids behind a
long break, asks behind a short) — is trapped inventory that fuels
continuation when price runs away. Same feature family as H74, opposite
book side as the gate (new claim, not a retune of the failed R cut).

**Primary (frozen a priori):** Arm S (max pre-break support-side
cluster share ≥ 0.50) beats Arm A on Book 2 at the DOP entry.
Path-side Arm R is contrast only.

**Test:** EXP-0084 (`research/features/dop_rest_cluster.py`,
`research/dop/exp_0084_rest_support.py`). Discovery Apr–Aug depth;
Sep–Oct semi once after a pass. Fail = reject/park.
**Result (EXP-0084): reject / park — Stage 3 semi-holdout fail (no retune).** See `results/EXP-0084/`.

## H76 — MAT after an inefficient rotation (rotation delta-efficiency)

A completed session-scale rotation (15 min lookback / 60 s confirm,
≥15 pts, as EXP-0068) whose **aligned aggressor delta per point**
\(E=A/L\) is ≥1.5× the causal median for prior same-direction rotations
marks unrewarded effort (user example: 30 pt down on delta −1000 vs a
typical −400, IR=2.5). A MAT burst **against** that rotation, within
30 min of its confirmation and before 50% is retraced, should outperform
MAT generally — MAT as the entry trigger for the undo, traded with its
burst. Distinct from H1/H54 (bar-level effort), H24/H59 (rotation length
only), H39 (fading MAT itself), H28/H64 (bar absorption).

**Test:** EXP-0085 (`research/experiments/EXP-0085.yaml`,
`docs/MAT_ROTATION_DELTA_EFFICIENCY_PLAN.md`). Two verdicts: Q1 ungated
MAT counter-inefficient vs counter-efficient twin (mechanism); Q2 same
restriction on frozen trend+VWAP MAT (tradable). Stage 0 power/causality,
Stage 1 event-study dose-response in IR, Stage 2 re-sim P&L vs twin /
null / random-keep p90. Q1-only pass ⇒ new counter-MAT preregistration
on virgin months; trend/VWAP may not be relaxed inside EXP-0085.
**Result (EXP-0085): reject / park — Stage 1 event-study fail (no Stage 2 P&L, no retune).** See `results/EXP-0085/`.

## H77 — MAT book corridor at stamp (support ∧ ¬wall)

A concentrated resting stack *behind* a MAT entry (bids in the 20 pts
below a long / asks above a short) with *no* concentrated wall ahead
(path-side share < 0.50) improves frozen MAT continuation. Geometry
anchors to the entry fill; best ≤5 pt band share ≥ 0.50 (zone=20 so
uniform share ≈0.25; zone=10 was vacuous). Informed by DOP EXP-0083
(path wall hurts) / EXP-0084 (support helps on discovery). Distinct
from H45 (BBO imbalance), H74/H75 (DOP zones), H62 (traded volume SL).

**Test:** EXP-0086 (`research/experiments/EXP-0086.yaml`). Primary
`corridor`; twins `wall_only` / `support_only`; Stage 0–2 on depth
sessions. Research pass only — virgin months before ship.
**Result (EXP-0086): reject / park — Stage 1 event-study fail (no Stage 2 P&L, no retune).** See `results/EXP-0086/`.

## H78 — MAT stack survival after stamp (scratch if support collapses)

If the support band identified at the MAT stamp loses ≥50% of its
resting size within 2 s, scratch the trade (market exit at stamp+2s;
TP/SL still win if earlier). Motivated by H34 StackConsume-at-+2s as
the only level-specific survivor. Delayed +2s entry is descriptive
only. Distinct from H64/H67 tape absorb-exit. Independent of H77
(runs even if corridor fails); reuses EXP-0086 cached bands.

**Test:** EXP-0087 (`research/experiments/EXP-0087.yaml`). Primary
scratch-exit vs base on the same entries.
**Result (EXP-0087): reject / park — Stage 2 P&L fail (no retune).** See `results/EXP-0087/`.

## H79 — MAT burst absorption at tracked level (C4 one-shot)

Permitted C4 successor to H28: multi-second, level-anchored. A MAT
event is *level-engaged* if a burst-side tracked level (ASK for long)
is contacted within [stamp, stamp+3s] with executed_into ≥ 10.
`breakthrough` = pierce ≥ 4 ticks ∧ consume_ratio ≥ 1.0; `absorbed` /
`no_level` are twins. Primary = keep breakthrough on frozen MAT.
Exactly one pre-registered attempt then close either way. Distinct
from H28 (100 ms dual absorb fade) and H64 (absorb as exit).

**Test:** EXP-0088 (`research/experiments/EXP-0088.yaml`).
**Result (EXP-0088): reject / park — Stage 1 event-study fail (C4 closed; no Stage 2 P&L, no retune).** See `results/EXP-0088/`.

**Programme close (H77–H79):** all three resting-book-on-MAT ideas
failed their kill bars on this sample. Thread closed with H43–H45 /
H76; see `results/MAT_BOOK_SYNTHESIS/summary.md`. No Java / live-gate
change; no stacking; no further C4 absorption retunes here.

## H80 — Defended-retest of dominant resting MBO order

After a causally-large dominant resting order is contacted, a retest of
its price holds when the level is re-defended (stack rebuilt / net adds
on approach) and fails when the order completed (stack gone). Fade
defended retests; completed is the twin; fragmented + ±40 pt placebo
are controls. ES-paired defence is a reported split only. Distinct from
H2/H36 (unconditional level fade) and H34 StackConsume (IRT levels).
See `docs/MBO_LIFECYCLE_PLAN.md`.

**Test:** EXP-0089 (`research/experiments/EXP-0089.yaml`).
**Result (EXP-0089): reject / park — Stage 0 underpowered (defended=0,
completed=1 on DIG4∩MBO; no retune).** See `results/EXP-0089/`. Lifecycle
counts also showed defended=12 ≪ 30 on 25 sessions — standalone Q1 parked;
keep `mbo_lifecycle` as feature-on-trigger only.

## H81 — Consumed-level acceptance (left_behind / breach fade)

A tracked resting level classified `consumed` by aggression, with price
leaving it behind (no pullback / no reclaim) at +5 s, continues; a
breach back through the level is a fade (P&C). Tape-only twin mandatory;
LST Momentum overlap reported. Shape informed by EXP-0088 C4 close
(breakthrough separated @60s but failed @300s lift). See
`docs/MBO_LIFECYCLE_PLAN.md`.

**Test:** EXP-0090 (`research/experiments/EXP-0090.yaml`).
**Result (EXP-0090): reject / park — Stage 0 underpowered (left_behind=6
≪ 30; breach_back=54 was the modal arm; no retune).** See
`results/EXP-0090/`. Consumed contacts exist but almost never leave the
level cleanly behind — family closed with H80.

## H82 — Paired ES/NQ MBO lifecycle as MAT feature

Count-first Phase 4 (`results/MBO_PAIRED_ICEBERG/`): MAT triggers with a
same-side ES lifecycle event within ±2 s of an NQ lifecycle event
(n=52, δ @60s paired−unpaired **+3.56**) clear the earn bar (n≥50,
|δ|≥0.2). Iceberg proxy did not (n=0). Claim: paired lifecycle *behaviour*
(not mere size presence) improves frozen MAT. Sync by side and time, not
mapped price. DIG4 count peek is semi-contaminated — P&L only on virgin
months. Distinct from H44 (large-print both-burst, rejected) and H45
(BBO agreement empty).

**Test:** EXP-0091 (`research/experiments/EXP-0091.yaml`).
**Result:** registered 2026-10-30 — runner deferred until virgin months;
do not dig P&L on the count-peek sample.

## H83 — Raw MAT keep-gate when NQ near as-of LVN

Ungated (raw) MAT stamps fire only when NQ's last print is within ±5 pts
of the nearest as-of IRT LVN2/LVN3 (causal). Distance-only location
filter — distinct from H38 (LVN approach → fade → MAT confirm, rejected).
Far twin = dist > 5. Frozen trend+VWAP under the same keep-gate is
descriptive only.

**Test:** EXP-0092 (`research/experiments/EXP-0092.yaml`).
**Result (EXP-0092): reject / park — Stage 1 event-study fail (no Stage 2 P&L, no retune).** See `results/EXP-0092/`.

## H84 — Raw MAT keep-gate when ES near as-of LVN

Same as H83 but ES last print within ±2 pts of as-of ES IRT LVN2/LVN3.
Independent of H83; no band sweep. Distinct from H38 and from
cross-instrument NQ-fade∩ES-near gates on LVN fade books.

**Test:** EXP-0093 (`research/experiments/EXP-0093.yaml`).
**Result (EXP-0093): reject / park — Stage 1 event-study fail (no Stage 2 P&L, no retune).** See `results/EXP-0093/`.

## H85 — Raw MAT keep-gate when NQ near HVN (toward vs away)

Ungated MAT stamps kept only when NQ is within ±5 pts of the nearest
as-of IRT HVN1/2/3. **Toward** = MAT side points at that HVN (long ∧
HVN above; short ∧ HVN below); **away** = opposite. Primary = toward;
twin = away. Distinct from H83 (LVN vicinity) and H14 (leave-value).

**Test:** EXP-0094 (`research/experiments/EXP-0094.yaml`).
**Result (EXP-0094): reject / park — Stage 1 event-study fail (no Stage 2 P&L, no retune).** See `results/EXP-0094/`. Corrected retest 2026-10-31: first run omitted the rollover basis shift on HVN1/2/3 (only LVN/close were shifted), so toward/away fired only post-Sep-roll (147 signals); after the fix toward = 849 and Stage 1 `lift_60` fails (+0.91 < +1.0). The first run's Stage 1 pass / Stage 2 fail is superseded.

## H86 — Raw MAT keep-gate when ES near HVN (toward vs away)

Same as H85 with ES ±2 pts of as-of ES HVN1/2/3. Independent of H85.

**Test:** EXP-0095 (`research/experiments/EXP-0095.yaml`).
**Result (EXP-0095): reject / park — Stage 1 event-study fail (no Stage 2 P&L, no retune).** See `results/EXP-0095/`. Corrected HVN basis-shift retest 2026-10-31 (toward = 1,779 vs 334 pre-fix) still fails Stage 1 (`lift_300` fails).

---

## H87 — Raw MAT HVN magnet + dVPOC clearance dig (NQ)

Ungated MAT kept when NQ within ±5 of nearest as-of HVN1/2/3, MAT toward
that HVN, and |px − as-of dVPOC| ≥ poc_min. Dig poc_min ∈ {10, 15, 20}.
Primary = toward_poc15; twin = toward_near (no POC filter). Neighbours
descriptive only. Distinct from rejected H85.

**Test:** EXP-0096 (
esearch/experiments/EXP-0096.yaml).
**Result (EXP-0096): reject / park — Stage 1 event-study fail (no Stage 2 P&L, no retune; neighbours not promoted).** See `results/EXP-0096/`.

## H88 — Raw MAT HVN magnet + dVPOC clearance dig (ES)

Same as H87 with ES ±2 and ES dVPOC. Independent of H87.

**Test:** EXP-0097 (
esearch/experiments/EXP-0097.yaml).
**Result (EXP-0097): reject / park — Stage 1 event-study fail (no Stage 2 P&L, no retune; neighbours not promoted).** See `results/EXP-0097/`.

---

## H89 — Raw MAT HVN approach-path dig (NQ)

Ungated MAT kept when NQ within ±5 of nearest as-of HVN1/2/3, MAT toward
that HVN, and |px−HVN| decreased over lookback by ≥1.0 pt (path into HVN).
Dig lookback ∈ {30s, 60s, 120s}. Primary = toward_ap60; twin = toward_near.
Neighbours descriptive only. Orthogonal to rejected H85/H87.

**Test:** EXP-0098 (
esearch/experiments/EXP-0098.yaml).
**Result (EXP-0098): reject / park — Stage 1 event-study fail (no Stage 2 P&L, no retune; neighbours not promoted).** See `results/EXP-0098/`.

## H90 — Raw MAT HVN approach-path dig (ES)

Same as H89 with ES ±2 and min approach 0.5 pt. Independent of H89.

**Test:** EXP-0099 (
esearch/experiments/EXP-0099.yaml).
**Result (EXP-0099): reject / park — Stage 1 event-study fail (no Stage 2 P&L, no retune; neighbours not promoted).** See `results/EXP-0099/`.

---

## H91 — Raw MAT keep when both ES+NQ above/below dVPOC+DOP

Long only if NQ and ES last prints are both ≥ as-of dVPOC and ≥ as-of DOP;
short only if both ≤ both levels. Dig host gates {none, vwap, trend=1,
vwap+trend}. Primary = align × none; twin = ungated base.

**Test:** EXP-0100 (
esearch/experiments/EXP-0100.yaml).
**Result (EXP-0100): reject / park — Stage 1 event-study fail (no promote; host dig descriptive only).** See `results/EXP-0100/`.

---

## H92 — Live PA-05 dynamic trade management from causal orderflow

Causal resting-liquidity and aggressor-flow state around a live discretionary
NQ trade's entry (and at causal in-trade checkpoints) predicts its MAE/MFE race
against a fixed **12.5pt TP / 30pt SL** baseline and can improve management via
pre-registered policies P1–P6 (TP-to-wall, structural stop, momentum runner,
early-failure/time stop, clean-move scale-up overlay, giveback trail).

Sample: PA-APEX-184786-05 fills only. Chronological split (never shuffled):
IS = trades #1–64 (31 Jul – 13 Oct 2026); OOS = #65–102 (15 – 30 Oct);
November trades locked as forward holdout until a policy is frozen.

**Test:** EXP-0101 (`research/experiments/EXP-0101.yaml`).
**Result (EXP-0101):** Stage 0 **PARK** (aligned 77/107 Oct corpus; OOS aligned
24&lt;30 — missing late-Oct/Nov parquet). Provisional freeze **P4** (early-failure
scratch @15s): IS lift +0.71pt vs baseline; OOS once **fail** (lift −2.34, sign
flip). Shadow-mode spec **not** written. **Post-run audit** finds the null is
not a fair test of wall-based management (baseline ≠ historical live exits;
P2/P1/P5/P6 implementation defects; duplicated Oct trades; DST patch suspect).
See `docs/EXP-0101_LIVE_TRADE_MGMT_REVIEW.md` and `results/EXP-0101/`.

---

## H93 — Volatility-scaled stop (queued; not run in EXP-0101)

Normalise per-trade MAE by 1-min realised vol. If MAE/vol is materially more
stable than raw MAE, test a vol-scaled stop with floor/cap instead of fixed
points. **Promotion trigger:** Phase 5 of EXP-0101 shows stop-policy residuals
still strongly vol-dependent. No OOS/November peek during EXP-0101.

---

## H94 — LVN corridor targets (queued; not run in EXP-0101)

Place TP just before the next HVN/wall vs inside an LVN fast-travel zone
(LVN/HVN distance features extracted in EXP-0101 Phase 3 for reuse).
**Promotion trigger:** P1 shows wall-distance effects but wide residual
dispersion by volume-profile context. No OOS/November peek during EXP-0101.

---

## H95 — Entry-quality sizing interaction (queued; not run in EXP-0101)

Overhead wall < 12.5pt at entry (or absent support) predicts poor races →
reduce size or widen/narrow plan rather than change exits. Sizing-only
interpretation: the sample contains only trades actually taken, so it cannot
support a "skip this trade" claim about un-taken setups.
**Promotion trigger:** pre-entry features predict race outcome in IS but no
exit policy converts that into OOS gains. No OOS/November peek during EXP-0101.

---

## H96 — Time-of-day segmentation of management effect (queued; not run in EXP-0101)

Several PA-05 trades sit outside UK 14:30–17:00. Test whether a frozen
management policy's effect is homogeneous by session segment instead of
pooling. **Promotion trigger:** OOS effect concentrated in one segment —
then re-register rather than silently restricting the policy.
No OOS/November peek during EXP-0101.

---

## H97 — Reverse-on-stop / post-exit continuation (queued; descriptive only)

What price does after the 30pt stop / after the discretionary exit, building
on trade-processor `reverse_on_stop_*` outputs. Purely descriptive in this
programme; any tradable version needs its own registration and fresh holdout.
No OOS/November peek during EXP-0101.

---

## H98 — Early-progress scale-up on live PA-05 entries

If a live NQ trade (PA-APEX-184786-05) touches +4pt within 10s of entry, that
early progress identifies a high-win-rate state; adding 1 contract at the
trigger (added lot: TP at the original 12.5 level, SL 12pt below trigger,
original lot unchanged at 12.5/30) adds expectancy without the reversal risk
of TP extension.

IS selection (EXP-0101 IS, n=28 triggered): added lot +3.61pt, win 0.79,
worst −12.5. TP extension on the same state loses (see H99 note / review §9.1).

**Test:** EXP-0102 (frozen 2026-11-14). Validation only on November-after-
conversion and systematic 12.5/30 trades from 2026-11-14. Oct OOS is burned.

---

## H99 — Path wall taken → extend target (live PA-05)

If the densest 5pt cluster ahead of entry (inside the 12.5 target) is taken
(size <50% or tape beyond far edge) while the trade is open, extend TP to 17.5.

**IS result (EXP-0102 dig): negative** — lift −1.18pt (SE 1.43); 13/16 reached
17.5 but 3 reversed to −30.5. Frozen as EXP-0102 secondary W1 with negative
prior; no promotion without a fresh-sample pass under a new experiment.

---

## H100 — Exit-as-trigger: support cluster collapse/break, incl. ES → NQ

Exiting a live NQ trade when its support cluster (densest 5pt behind entry)
collapses (<50% size) or breaks (tape beyond far edge) — or when the same
event happens in the ES book — beats holding to the fixed 12.5/30 bracket.

**IS result (EXP-0102 dig): null/negative** — NQ collapse −0.17 (SE 1.11),
NQ break −1.71 (SE 1.57), ES collapse −0.63 (SE 0.84), ES break fired once
while open. Frozen as EXP-0102 secondaries E1–E4 (descriptive on fresh
sample only). See `docs/EXP-0101_LIVE_TRADE_MGMT_REVIEW.md` §9.3.

---

## H101 — Whole-hundred trapped-reclaim filter on frozen hosts

NQ reversals cluster at whole hundreds (26900, 27000, …). In a **downtrend**,
price pushing **up** into a whole hundred `L`, piercing it by only a small
breach, then falling back **below** `L` traps breakout buyers wrong-side of
`L` — a host **short** firing there, as close to `L` as possible, should
outperform the same host unfiltered. Mirror for longs in an uptrend
(down-pierce of `L`, reclaim back above `L`, host long).

Levels are arithmetic (`L = 100·round(px/100)`), no IRT file. Distinct from
H83–H91 (IRT LVN/HVN vicinity). Novel claim: pierce-then-reclaim (trapped
side) + counter-to-approach trend alignment (primary = 1-min SMA50 + 5-bar
slope).

Hosts (frozen, no retune): raw MAT, frozen MAT (trend+VWAP), cont0061,
CFADE, LST Momentum V1, LST Pitch & Catch V1. Primary arm A
(trapped-reclaim); twins B touch-reject / C proximity-only / D still-beyond;
placebo on half-hundreds (`L+50`). Dose-response / trend-grid = IS
descriptive only — never promote inside this EXP.

**Test:** EXP-0103 (`research/experiments/EXP-0103.yaml`,
`research/features/whole_hundred.py`,
`research/whole_hundred/exp_0103_whole_hundred.py`).
**Result (EXP-0103): reject / park — Stage 1 event-study fail on all powered hosts (no Stage 2 P&L, no retune).** See `results/EXP-0103/`.

---


## H102 — Standalone whole-hundred claim→trap (big breach 10–20)

Follow-up to H101/EXP-0103. Standalone NQ episodes: approach ≥20 pts into arithmetic hundred L, claim breach in [10, 20] pts, reclaim to origin side. Primary trend = SMA50 ∧ SMA100. Discovery freeze for EXP-0105 host filter; no ship from this EXP.

**Test:** EXP-0104 (`research/experiments/EXP-0104.yaml`,
`research/features/whole_hundred_episodes.py`,
`research/whole_hundred/exp_0104_episodes.py`).
**Result (EXP-0104): park / underpowered discovery — a-priori freeze entry_mode=reclaim written for EXP-0105 virgin accumulation (n_primary=0<50; no retune).** Frozen entry_mode=`reclaim`. See `results/EXP-0104/`.

---

## H103 — Big-breach whole-hundred keep-gate on frozen hosts

Apply EXP-0104 frozen claim→trap (breach 10–20, dual-SMA, reclaim) as keep-gate on mat_raw / mat_frozen / cont0061. Twin = touch-reject. CFADE excluded a priori. Stage 0 on discovery; Stage 1/2 once on next virgin batch (≥30 signals or ≥20 sessions).

**Test:** EXP-0105 (`research/experiments/EXP-0105.yaml`,
`research/whole_hundred/exp_0105_big_breach.py`).
**Result (EXP-0105): registered / waiting — Stage 0 discovery counts logged; accumulate next virgin batch to gate then run --virgin-batch once.** See `results/EXP-0105/`.

---

## H104 — WH big-breach context-filter bake-off (replace dual-SMA)

Follow-up to H102/EXP-0104: dual-SMA zeroed primary keeps. Bake off ES+NQ dVPOC+DOP align (H91) vs VWAP-side / CD-MA / net30 / SMA50-only on breach-10–20 reclaim episodes. Freeze one context filter for EXP-0105 handoff; no ship from this EXP.

**Test:** EXP-0106 (`research/experiments/EXP-0106.yaml`,
`research/whole_hundred/exp_0106_context_filters.py`).
**Result (EXP-0106): park / soft-freeze context_filter=cd_ma (best @60s with n≥10; did not clear full lift bars) — descriptive handoff only; do not treat as empirical PASS.** Frozen context_filter=`cd_ma` (basis=`soft_best_60s_under_bars`). See `results/EXP-0106/`.

---
## H105 — ES∩LVN fresh large order: minimum time-in-place

Require the fresh large ES resting order to have rested ≥ N minutes before the first-touch fade is allowed (N = 0, 1, 2, 5, 10, 15).

**Test:** EXP-0107 (`--min-age-min` in `research/irt_lvn/study_es_intraday_lvn_large.py`, `results/ES_INTRADAY_MINAGE_*`).
**Result (EXP-0107): reject / park — all settings net negative on Oct (n=36 −51.8 … n=20 −22.8).**

---

## H106 — NQ open-snapshot clusters near round hundreds (fade)

Large NQ open-book clusters within 5–10 pts of a multiple of 100 reverse on first touch. Open snapshot only.

**Test:** EXP-0108 (`results/NQ_ROUND100_*`).
**Result (EXP-0108): park / superseded — bracket-dependent, no robust edge; replaced by H107.**

---

## H107 — NQ intraday fresh large orders ±10 of a hundred: reversal fade

Any fresh large NQ resting order (size ≥ max(session p99, 40)) appearing intraday within ±10 pts of a hundred is more likely to stop price than an equally large order >25 pts from a hundred. Primary cell frozen: cluster anchor, offset 4, min-age 5 min, SL15/TP30; kill if A is not positive Aug–Oct, does not beat B, or fails drop-best-month.

**Test:** EXP-0109 (`research/irt_lvn/study_nq_intraday_round_cluster.py`, `results/NQ_INTRADAY_ROUND100/`).
**Result (EXP-0109): reject — A −3.38 vs B +3.91; A beat B in 0/32 cells.**

---

## H108 — NQ intraday breakout through the H107 orders

Mirror of H107: price runs through large hundred-level orders more often than through non-round controls. Continuation stop `offset` beyond the level after first touch (aggressor fill, 120 s window), TP/SL mirrored. Same promote gates as H107 plus drop-best-month.

**Test:** EXP-0110 (`research/irt_lvn/study_nq_intraday_round_breakout.py`, `results/NQ_INTRADAY_ROUND100_BREAKOUT/`).
**Result (EXP-0110): provisional pass (weak) — needs holdout.** Primary cell A n=46 41% WR +142 pts (avg +3.09, CI −2.78…+9.93, t=0.93), Aug–Oct +4.95, drop-best-month +1.53; B −2.78. Offset-8 cells flat; robust to latency/slip stress; Nov n=7 +10.21 (gate failed). Watchlist Tier 2.

---

## H109 — ES momentum alignment as filter on H107/H108

Causal ES 5-min vol-normalised return aligned (≥ +0.5) or diverging (≤ −0.5) with the push direction separates winners from losers.

**Test:** EXP-0111 (`research/irt_lvn/es_momentum_filter.py`, `report_nq_round_breakout_es.py`).
**Result (EXP-0111): reject — thresholds degenerate (0 diverging trades), placebo at chance.**

---

## H110 — ES fresh large orders at whole 100s / 50s / 20s: fade and breakout

ES counterpart of H107/H108. Fresh large resting ES orders within 2.5 pts of whole 100s, 50s (non-100) or 20s (non-50/100) behave differently from non-round controls (≥ 3.5 pts from any multiple of 10): they stop price (fade) or are run through (breakout). Primary arm ROUND_ALL vs CTRL, frozen cell cluster/off1/age5/SL4-TP8, both books; per-class and dose-response descriptive. Full frozen spec in the EXP-0112 run note.

**Test:** EXP-0112 (`research/irt_lvn/study_es_intraday_round_levels.py`, `report_es_round_levels.py`, `results/ES_INTRADAY_ROUND_LEVELS/`).
**Result (EXP-0112): reject / close — ROUND_ALL ≈ CTRL in both books (A−C ≈ +0.1 pt, CI ±1.4), Aug–Oct negative, 4/5 frozen gates fail; zero-slip ≈ flat. Nov direction-only (gate failed). See `results/ES_INTRADAY_ROUND_LEVELS/verdict.md`.**

---

## H111 — NQ breakout primary cell: side and time-of-day

Descriptive split of the EXP-0110 primary-cell trades. Post-hoc; no gate.

**Test:** EXP-0113 (`research/irt_lvn/check_nq_breakout_sanity.py`, `results/NQ_BREAKOUT_FOLLOWUP/check4_sanity.md`).
**Result (EXP-0113): descriptive — the net is concentrated in trades entered 60+ min after the open (+258, n=24) with the first hour negative (−116, n=22); long and short both positive. Risk flag for H108, not a gate.**

---

## H112 — NQ breakout: consumed vs pulled resting order at the touch

A breakout through a large resting order works better when the order was consumed on the tape before the touch (absorption-then-break) than when it was pulled (vacuum). Classes frozen in EXP-0114.

**Test:** EXP-0114 (sidecar pass over `trades.parquet` / `depth.parquet`, `results/NQ_BREAKOUT_FOLLOWUP/`).
**Result (EXP-0114): reject — the pre-registered classes do not separate the touched orders (consumed empty; 57 of 59 mixed). Mixed class P(A≤B) 0.105, fails the 0.10 gate. No survivor.**

---

## H113 — NQ open-snapshot band12 clusters traded as breakouts

Breaking through large open-book clusters near hundreds (≤5 pts) is a continuation signal, the mirror of the NQ open-snapshot fade (H106).

**Test:** EXP-0115 (`research/irt_lvn/study_nq_round_breakout_open.py`, `results/NQ_BREAKOUT_FOLLOWUP/`).
**Result (EXP-0115): reject — NEAR breakout SL30/TP20 averages −0.01 (n=82) against FAR −0.50; SL15/TP30 NEAR −2.42 vs FAR −0.89. Breakout is not a mirror of the fade. No survivor.**

---

## H114 — NQ aggregated-band / sticky-age resting-order definition

Large resting liquidity defined as an aggregated band (summed size over contiguous ticks ≤2 pts) with a sticky age clock gives a cleaner breakout signal than the single-tick ≥40 rule of H107/H108.

**Test:** EXP-0116 (`detect_session` option `band_ticks` / `sticky_sec`, new events file, frozen breakout cell). Definition amended before run (aligned 2-pt bins; p99 threshold; sticky end on sustained dip), see EXP-0116 run note.
**Result (EXP-0116): reject — the band/sticky definition does not reproduce the edge: A −1.00 (n=180) vs B −1.86 (n=264), P(A≤B) 0.33, drop-best −2.25. 2/4 gates. No survivor.**

---

## H115 — Pitch-and-Catch dwell + consolidation breakdown

Chart-driven retest (example NQ 2026-04-30 ~16:30–16:35 UK): (1) high volume on the approach leg, (2) high volume at the peak/trough, (3) quick ≥20 pt dump within ≤60 s, (4) ≥60 s sideways on lower volume without reclaiming the extreme, then **continuation entry on break of the consolidation extreme**. Novel vs legacy Pitch-and-Catch (no dwell clock), LST PC_V1 (5–10 s stall fade), and H25/EXP-0031 (quiet dump ~8 s mean, no 60 s hold / breakdown).

Frozen gates in `research/experiments/EXP-0117.yaml`. Twins: B = dump-only continuation (no dwell); C = dwell + breakdown without consolid volume gate; null = time-matched random RTH. Stage 1 event study only; no Stage 2 P&L / Java until PASS.

**Test:** EXP-0117 (`research/pitch_catch/exp_0117_dwell_breakdown.py`, `research/features/pitch_catch_dwell.py`).
**Result (EXP-0117): reject / park — Stage 1 fail.** Primary A n=0 (consolid vol gate empty); B dump-only n=2429 @60s −0.70; C dwell-no-vol n=59 @60s +1.66 but @300s −0.79 (descriptive only, no retune). Sanity `300426`: annotated tip fails frozen profile HV; near-miss cancels on range&gt;15. See `results/EXP-0117/`.

---

## H116 — Pitch-and-Catch V2: cps quiet + ≥60s vs 30–59s hold

Follow-up to H115/EXP-0117. Peak HV = 250ms cluster ≥ mult × rolling avg. Approach HV = approach cps ≥ mult × equal-duration pre-approach cps. Quiet = consolid_cps ÷ dump_cps ≤ quiet_frac. Consolid clock starts after dump impulse completes (bounce ≥ confirm). Same breakdown entry; primary test whether **hold ≥60s** beats **hold 30–59s** (matched on UK hour × dump-pts tercile) on @60s mean path.

**Test:** EXP-0118 (`research/pitch_catch/exp_0118_hold_compare.py`, `research/features/pitch_catch_dwell_v2.py`).
**Result (EXP-0118): discovery PASS; virgin park / underpowered (fail).** Discovery: quiet n=169; ≥60s n=57 @60s +1.85 vs 30–59s n=112 −0.20; matched lift +2.16 / +1.59. Virgin 17d: n_long=7 / n_short=8 (below floors 10); matched @60s lift **−6.5** (direction flips). **No Stage 2 / no Java.** See `results/EXP-0118/` + `virgin_verdict.md`.

## H117 — Prior-close SPX GEX regime filter on frozen MAT

Claim: low dealer gamma (prior-close SPX GEX in the bottom third of its trailing 252 closes) marks a continuation regime in which frozen MAT has stronger 60-second follow-through and better net expectancy than on other days. Negative GEX alone is too rare for this sample, so the primary cut is a trailing tercile, not a sign flip. Secondary, not a substitute: falling GEX favours MAT; high GEX favours unchanged CFADE. Source is the public SqueezeMetrics DIX/GEX file, treated as an SPX GEX proxy rather than Build Alpha GEX/GEX500. Join is the latest GEX close strictly before the session date. Event study before P&L. Previously examined March–13 November 2026 sessions are discovery only.

**Test:** EXP-0119 (`research/features/gex.py`, `research/mat_context/exp_0119_gex.py`).
**Result (EXP-0119): reject / Stage 1 fail; discovery only.** 148/148 clean sessions through 131126 joined to prior-close SqueezeMetrics SPX GEX. Low-tercile days n=61: causal MAT @60s day-mean **+0.13** vs other days **−0.03** (CI −0.68 to +1.01) but **below** same-day side-matched random **+0.41**. Extra-lag check also failed the matched bar. Low GEX widened MFE/MAE (17.2/16.5 vs 14.3/13.8) without better continuation. Primary Stage 2 not run. Secondary falling-GEX MAT and high-GEX CFADE passed Stage 1 point estimates, then failed costed Stage 2 average-trade bars (falling MAT avg −0.90 vs base −0.31; high CFADE avg +1.18 vs base +1.75). No parquet after 131126, so no confirmation. No live change. See `results/EXP-0119/`.

## H118 — Frozen MAT profitability diagnosis

Diagnostic claim: the 148-session frozen MAT book loses 1,253 NQ points at one-tick slippage, and the loss can be located among raw-burst continuation, trend/VWAP selection, flat/cooldown selection, bracket exits, slippage and the 0.25-point round-trip commission. March stays in the sample. No new entry rule.

**Test:** EXP-0120 (`research/mat_context/exp_0120_mat_diagnosis.py`).
**Result (EXP-0120): pause exit tuning; discovery only.** Baseline reconciled: 4038 trades, gross −243.5, commission 1009.5, net **−1253**. Raw 60s paired lift vs same-window controls **−1.85** (CI −2.18 to −1.51); gate −3.65; executed −2.87. Raw day-mean signal +0.04 vs control +1.89. Zero-tick net +59; two-tick net −1996. March −1787.5; dropping March leaves +534.5, so the loss is month-dependent. No new rule and no live change. See `results/EXP-0120/`.

## H119 — Unchanged CFADE on high prior-close SPX GEX days

Claim: unchanged CFADE fade signals on days whose latest prior-close SPX GEX ranks in the top third of its trailing 252 valid closes have stronger 60-second signed NQ follow-through than CFADE signals on the remaining eligible days, and beat same-day, same-side, same five-minute-window controls on those high-GEX days. CFADE stays frozen (`against_m04` + ER60 ≤ 0.30, vol RR SL1R/TP2R clip 4–40). Source is the public SqueezeMetrics DIX/GEX file, treated as an SPX GEX proxy rather than Build Alpha GEX/GEX500. Join is the latest GEX close strictly before the session date. High tercile is inclusive rank ≥ 2/3. Extra one-session lag is a robustness check only. This is a day-type check on the locked 148-session discovery sample through 13 November 2026. EXP-0119 already scored high-GEX CFADE as a secondary with a flawed whole-session control and a failed Stage 2 average-trade bar; those Stage 2 numbers are already read and cannot promote a keep-gate on this sample. Event study before P&L. March and June stay in the sample. No MAT filter, GEX threshold search, or live change.

**Test:** EXP-0121 (`research/mat_context/exp_0121_cfade_gex.py`).
**Result (EXP-0121): day-type descriptive only; discovery only; needs fresh data.** Unchanged one-tick CFADE reconciled to 586 trades and **+1028.25**. High-tercile days n=43. Gated CFADE @60s day-mean **+2.36** vs other days **+0.41**, but the day-bootstrap CI for that difference is **−3.41 to +6.96**. High-GEX paired lift versus same-window controls **+4.68** (CI +0.47 to +8.60). Other-days CFADE also beat same-window controls (+3.49, CI +1.38 to +5.72). Extra-lag check stayed in the same direction. Costed high-GEX book n=156 net **+183.5** avg **+1.18** still lost to unfiltered avg **+1.75** and random-day mean avg **+1.84**. No keep-gate and no live change. See `results/EXP-0121/`.

---

## H120 — Does Bookmap improve the ranking of NQ rolling-high breaks?

Start with long breaks above the previous 100 completed 15-second bars, independent of order flow. Distinguish confirmed swing highs from immediate extensions. Test whether adding pre-break NQ/ES aggressor shares, relative NQ volume and displayed ask reductions improves 60-second continuation versus an equal-count price-only ranking. Secondary: low prior-close SPX GEX, run to +20 before −10 within five minutes, and 100 one-minute bars. See `research/experiments/EXP-0122.yaml` for the frozen definitions.

**Result (EXP-0122): no pass, discovery only.** Top third in the later period (229 events per model): price +0.14 pts, price + Bookmap +0.11, paired lift −0.03 (95% CI −1.20 to +1.20). Low-GEX days had more five-minute runs but no stable 60s timing advantage. See `docs/EXP-0122_BREAKOUTS.md`. No execution study or live changes.

---

## H121 — Confirmed NQ highs and +2s bid support

After a long break of the prior 100 completed 15-second highs, confirmed swings should reach +20 before −10 more often than other rolling highs. Separately, among confirmed breaks still above the high at +2s, a fresh best bid at or above the old high should beat breaks without that support, with both paths starting after +2s. See `research/experiments/EXP-0123.yaml`.

**Result (EXP-0123): no nomination, discovery only.** Later matched swing lift **+4.3 pp** (95% CI −5.1 to +13.9) on 54 paired days, below the 314-day power bar. Unsupported bids were rare (16 later events); the matched support comparison kept 2 days and is inconclusive. See `docs/EXP-0123_BREAK_ENTRY.md`.

## H122 — Low prior-close SPX GEX and five-minute NQ breakout runs

On sessions after 13 November 2026, immediate 100-bar NQ breaks on low prior-close SPX GEX days should reach +20 before −10 more often than the same breaks on other days, after standardizing time, approach speed and volatility. See `research/experiments/EXP-0124.yaml`.

**Result (EXP-0124): wait for data.** 0 fresh sessions; 231 days per regime required. Outcomes not read. See `docs/EXP-0124_GEX_RUNS.md`.

---

## Unregistered candidates (no H-number yet)

Post-EXP-0050 dig map: **`docs/CORRELATED_IDEAS_2026-10-23.md` §8**.
Tier A complete (EXP-0051–0054). CFADE-family queue EXP-0057–0066 ran
2026-10-26 — see `results/CFADE_FAMILY_SYNTHESIS/`. MAT context queue
EXP-0067–0076 / H58–H67 + H68 hand-off — see `results/MAT_CONTEXT_SYNTHESIS/`
and `results/EXP-0077/`. Still open: B2 StackConsume ES-context, C4
multi-second absorption (one shot), D2 iceberg feature (after tighter
count), legacy EXP-0033 / EXP-0020.

## H123 — Higher-timeframe NQ swing-high breaks

Buying the first break of a 5-minute or 15-minute swing high (two lower bars each side) beats random long entries matched on month, time of day and volatility, with the same 2 x ATR stop, 2:1 target and 60-minute exit.

**Test:** EXP-0125. **Result:** no pass. Development excess per trade +0.91 (5m) and +0.73 (15m), both intervals span zero; held-back +1.01 and +0.33. Smaller edges than about 11 points per trade cannot be ruled out. See `docs/EXP-0125_HTF_SWINGS.md`.
