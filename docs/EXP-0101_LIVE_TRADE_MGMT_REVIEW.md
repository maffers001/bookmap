# EXP-0101 / H92 — Live PA-05 dynamic trade management review

> Date: 2026-11-14 (post-run audit). Account: `PA-APEX-184786-05` only.
> Artefacts: `research/experiments/EXP-0101.yaml`, `research/live_mgmt/`,
> `results/EXP-0101/`, `data/features/live_mgmt/`.
> This note supersedes the provisional Stage 0 / OOS read in
> `results/EXP-0101/summary.md` for interpretation; it does not reopen
> FORWARD (November) outcomes.

## 1. Short answer

Nothing in EXP-0101 proved that orderflow-based management beats a fixed
**12.5 / 30** bracket on these live entries. That null is **not** a fair
rejection of the idea. The experiment compared broken or mismatched rules
against a hypothetical bracket, on a thin and partially duplicated sample,
after overriding its own Stage 0 park bar.

Separately: live fills through mid-October mostly do **not** look like
12.5 / 30. The operator confirmation for this review is that early trades
were closed manually, and only recently (last week) has the fixed bracket
been followed systematically after other research favoured it. Until the
corpus is mostly bracket-managed, any “lift vs baseline” number mixes two
exit regimes.

**Verdict:** park H92; do not ship a Bookmap shadow spec; rebuild data
hygiene and a corrected wall-stop test before spending another holdout.

---

## 2. What was built

| Piece | Location |
|---|---|
| Hypothesis + queue | `docs/HYPOTHESES.md` H92; queued H93–H97 |
| Experiment contract | `research/experiments/EXP-0101.yaml` |
| Trade import + split | `research/live_mgmt/import_trades.py` |
| Session / alignment audit | `research/live_mgmt/session_map.py`, `audit_alignment.py` |
| Features | `research/features/live_trade_context.py` (+ corridor reuse) |
| Policy simulator | `research/live_mgmt/policy_sim.py`, `run_policies.py` |
| Runner / notebook | `research/live_mgmt/run_exp_0101.py`, `Live_Trade_Management.ipynb` |
| Results | `results/EXP-0101/` |

### Design (as registered)

- **Baseline:** fixed TP 12.5 / SL 30 on the Bookmap NQ tick path; 300s time
  cap; 1-tick adverse slip on exits + 0.25pt RT commission.
- **Split (chronological):** IS = entry ≤ 2026-10-13; OOS = 2026-10-15…10-30;
  FORWARD = entry ≥ 2026-11-01 (lockbox; outcomes sealed).
- **Policies:** P1 TP-to-wall; P2 structural stop; P3 momentum runner;
  P4 early-failure scratch; P5 clean-move scale-up; P6 giveback trail.
- **Kill bars:** min aligned Oct corpus 80/102; min OOS aligned 30; OOS
  lift ≥ +1.0pt; max single-day share ≤ 0.4; both OOS halves same sign.

### Stage 0 / run outcome (as logged)

| Split | Trades in list | Aligned to parquet | Notes |
|---|---:|---:|---|
| IS | 64 | 53 | Missing early sessions |
| OOS | 43 | 24 | Late Oct mostly missing; duplicates inflate 43 |
| FORWARD | 26 | 0 | November not converted; lockbox unopened |
| **Total** | **133** | **77** | Stage 0 **PARK** (77&lt;80; OOS 24&lt;30) |

Features were extracted on the 77 aligned trades with depth windows;
**MBO was skipped** (`--skip-mbo`) for runtime. IS freeze: **P4**
(decision_sec=15, min_progress=2), lift **+0.71pt**. OOS once: lift
**−2.34pt**, sign flip → promotion **fail**. Shadow spec not written.

---

## 3. Findings from the registered run

### 3.1 IS leaderboard (1-tick slip, n=53)

| Policy | Avg net | Lift vs baseline |
|---|---:|---:|
| baseline 12.5/30 | +4.28 | — |
| P4 early-failure | +4.99 | **+0.71** |
| P5 scale-up | +4.28 | 0.00 (never fired) |
| P3 momentum runner | +3.17 | −1.11 |
| P6 giveback trail | +3.13 | −1.15 |
| P1 TP-to-wall | +2.92 | −1.37 |
| P2 structural stop | +1.99 | −2.29 |

P4 neighbours (decision_sec 10/12/15/18/20): +0.33 / +0.54 / +0.71 / +0.34 /
−0.07. The +0.71 IS edge sits inside noise (paired SE ≈ 1.1).

### 3.2 OOS (P4 once)

n=24 on 5 days; lift −2.34; both chronological halves negative. With
duplicates removed (see §4.1) the effective unique OOS count is ~20.

### 3.3 Corridor features as extracted

On every IS trade, `bc_sup_share` was 0.30–0.46 — **never** ≥ the 0.50
`share_min` gate — so `bc_support_only`, `bc_corridor`, and
`sup_persist_10s` were 0 for all 53. The densest 5pt band still had a
defined mid-distance (`bc_sup_dist_pts` median 14pt), and path distance
was often inside the 12.5 target (median 8.75pt). That is a relative
band-share measure, not “a large resting order”.

---

## 4. Post-run audit — was the experiment conducted properly?

**No.** Issues below are ordered by impact on the claim “orderbook
management does not help”.

### 4.1 Trade-list / clock hygiene

- **Duplicate October trades.** Merging November fills re-introduced five
  22–23 Oct trades that already existed after the DST patch. Pairs:
  seq 83/87, 84/88, 85/89, 86/90 (22 Oct) and 91/92 (23 Oct). Three large
  losers are double-counted in OOS.
- **DST −1h patch looks wrong vs Bookmap.** Patched rows matched only via
  a `naive_as_utc` fallback; unpatched originals matched as London local
  time to the same prints. The logged “DST 5/5 OK” was not a valid check.
- **`naive_as_utc` fallback** should not have been a silent acceptance path
  for alignment.

### 4.2 Baseline mismatch with live behaviour

On 64 IS live trades: only **9** closed at ≈ +12.5; **0** at −30; worst
loss −18.75; median hold **16s**. On the 53 aligned IS trades, live mean
points ≈ +2.8 vs sim bracket gross ≈ +4.5. Of 18 live losers, **10** would
have hit +12.5 under the sim bracket.

Operator note (2026-11-14): early sample was often managed manually; the
last week has been an attempt to follow 12.5/30 systematically after
separate research favoured that bracket. The EXP-0101 “baseline” is
therefore the **intended systematic rule**, not a reconstruction of how
most of the sample was actually exited. That is fine as a research
comparator **if stated**, but it means:

1. Live P&amp;L cannot validate the simulator without a managed-vs-manual
   label.
2. Any claim that “dynamic OF management beats what I do” needs a
   different baseline (actual exits) once enough systematic weeks exist.

### 4.3 Policy implementations did not test the intended ideas

| Policy | Intent | What actually ran |
|---|---|---|
| **P2 structural stop** | Stop beyond a large support order | Stop at densest-band **mid** + 0.75pt (inside the band on 48/53 trades); no size threshold; applied to every trade |
| **P1 TP-to-wall** | Extend or place TP at a large path wall | Mostly **shortened** TP (mean `tp_used` 8.6); 20pt search zone rarely allows extension past 12.5; used t+2s consumption flag at entry (look-ahead) |
| **P5 scale-up** | Add size on clean early move | Gate used `bc_support_only` which was always 0 → **0 triggers** |
| **P6 trail** | Trail under structure after MFE arm | Arithmetic collapses to a **breakeven** stop (`sl_used` median 0) |
| **P4 scratch** | Kill trades going nowhere | Used **pre-entry** 10s aligned delta as “against” flow, not since-entry |
| **P3 runner** | Extend TP on momentum | Arbitrary delta≥50; 6 changes, all worse |

MBO wall composition was never available in the run that produced the
leaderboard.

### 4.4 Process / power failures

- Stage 0 park criteria failed; pipeline continued and **spent OOS**.
- Promised day-clustered bootstrap CIs, time-cap / slippage sensitivities,
  long/short and per-week stability tables were not produced.
- Baseline per-trade SD ≈ 15pt → SE of mean ≈ 2.1 on n=53. Detecting a
  +1pt management lift needs a much larger sample or paired design with
  lower variance.
- Coverage gap: 17 trade days lack parquet (incl. late Oct and all Nov).

---

## 5. Digs that still look interesting (IS only)

These are exploratory; they must **not** retune against the spent OOS or
open FORWARD.

### 5.1 Early MFE, not pre-entry delta

| Stratum (IS aligned) | n | Win rate (sim TP) | Avg baseline net |
|---|---:|---:|---:|
| MFE ≥ 4pt by t+5s | 21 | 0.95 | +9.98 |
| MFE &lt; 4pt by t+5s | 32 | 0.66 | +0.55 |
| Pre-entry 10s delta &gt; 0 | 44 | 0.77 | +4.64 |
| Pre-entry 10s delta ≤ 0 | 9 | 0.78 | +2.56 |

Pre-entry aggressor state did not separate outcomes. Early **in-trade**
progress did.

### 5.2 Large single resting level as an event, not a stop location

Largest level 1–30pt behind entry (IS): median size 18 vs median level ≈4;
persisted from −10s on 42/53. For ratio ≥ 3× median and persistent:

- 22/30 were baseline winners; only **2** traded through the level+1pt
  before TP.
- 6/8 non-winners traded through it.
- Placing the stop 1pt beyond that level: mean lift **−0.42** (SE ≈ 1.0)
  vs 30pt baseline — not helpful as a stop, because the level sits a
  median ~20pt away (little tightening on winners that already clear).

Worth re-testing as a **“level broken → exit / scratch”** rule, not as
“put stop behind wall”.

### 5.3 Tighter fixed stops lose on this path race

IS fixed TP 12.5, SL sweep vs SL 30:

| SL | Avg net | Diff vs 30 |
|---:|---:|---:|
| 10 | +1.81 | −2.47 |
| 15 | +1.80 | −2.48 |
| 20 | +1.94 | −2.34 |
| 25 | +2.75 | −1.54 |
| 30 | +4.28 | 0 |

Of 41 sim winners, 12 first drew down ≥10pt and 8 ≥15pt before TP. Blind
stop-tightening fights the path shape of this entry sample.

### 5.4 Bracket vs historical live exits (descriptive)

On aligned IS, sim bracket gross − live points ≈ **+2.0** mean (SE ≈ 1.95).
Not conclusive, but consistent with the operator story: many early exits
left money on the table relative to holding for 12.5 when the path would
have got there. Treat as motivation to keep collecting **systematic**
12.5/30 weeks, not as a finished edge claim.

---

## 6. What was missed

1. **Live-vs-sim reconciliation** before any policy work (exit reason,
   hold time, points distribution, managed vs manual label).
2. **Plain SL/TP sweeps** as a sanity baseline before orderflow rules.
3. A **true large-order definition**: single price level, size vs recent
   book distribution, persistence, optional MBO single-order / iceberg
   composition; stop placed **beyond the far edge**, not at band mid.
4. **Since-entry** flow / effort features for in-trade decisions (P3/P4
   used the wrong clock).
5. **MBO-on** feature pass (skipped for speed).
6. **Deduped trade list** and removal of the silent UTC alignment fallback.
7. **Coverage**: convert missing late-Oct and November sessions before
   another Stage 0.
8. **Statistics as promised**: day-clustered CIs, slip/time-cap
   sensitivities, side and week stability.
9. **Respect for Stage 0 park** — do not spend holdout when coverage fails.
10. Explicit documentation that the 12.5/30 baseline is the **target
    systematic rule**, while much of the historical sample was manual.

---

## 7. Follow-up queue

Do not retune against the spent OOS. Prefer IS digs + a **new** untouched
test set after conversion (FORWARD after lockbox rules, or a later week).

### Must-do before any re-run of H92

1. Rebuild `live_trades.xlsx` / `trades.parquet`: drop duplicate Oct rows;
   reverse or re-validate the DST patch against Bookmap prints; tag each
   trade `exit_mode ∈ {manual, bracket_12_5_30, other}`.
2. Convert missing trade-day `.bmf` → parquet (late Oct + November).
3. Re-run Stage 0 only; **stop if park**. Remove `naive_as_utc` as an
   auto-accept path (report mismatches instead).
4. Fix P2/P1/P5/P6 bugs (or delete and re-register corrected families).
5. Re-extract features **with MBO** on the cleaned aligned set.

### Highest-value next tests (register as new EXP / H if they leave IS)

| Priority | Idea | Why |
|---|---|---|
| A | **Level-break exit:** if the standout support level is traded through, scratch / flatten; else keep 12.5/30 | §5.2 signal without forcing a tighter stop |
| B | **Early-progress gate:** if MFE &lt; X by t+Ys, scratch; else hold bracket | §5.1; replaces broken P4 delta |
| C | **Corrected wall-stop:** stop beyond far edge of a *standout* level only when distance is inside a useful band (e.g. 8–18pt), else keep 30 | Direct fix of the user’s original R:R idea |
| D | Collect ≥2–3 more weeks of **strict** 12.5/30 live management, then compare live vs path-sim on that subset only | Makes the baseline empirically real |
| E | Queued H93–H97 remain on hold until A–C are clean; H95 sizing claims stay constrained to taken trades | Avoid hypothesis sprawl on broken plumbing |

### Explicit non-goals for now

- Do not open FORWARD outcomes until a corrected policy is frozen under a
  new experiment id (or Stage 0 passes and the prior OOS is treated as
  burned / descriptive only).
- Do not write a Bookmap shadow-mode spec from P4.
- Do not conclude that “stops behind large orders never help” from P2 as
  shipped.

---

## 8. References

- Plan / contract: `research/experiments/EXP-0101.yaml`
- Run log: `docs/EXPERIMENT_LOG.md` (EXP-0101 notes)
- Hypothesis: `docs/HYPOTHESES.md` H92–H97
- Machine summary: `results/EXP-0101/summary.md`, `oos_eval.json`,
  `stage0_alignment.md`, `SHADOW_SPEC_STATUS.md`
- Feature / policy tables: `data/features/live_mgmt/*.parquet`
- Upstream fills: `C:\Work\Mat\trade-processor` (`live_trades.xlsx`,
  Fill History CSVs; DST note `docs/dst-fill-time-offset-2026-10-22.md`)

---

## 9. Follow-up digs (2026-11-14 evening, IS unless stated)

Registered as frozen candidates in `research/experiments/EXP-0102.yaml`
(H98–H100). Validation only on November-after-conversion and systematic
12.5/30 trades from 2026-11-14; the Oct OOS below is **burned/descriptive**.

### 9.1 Early progress: scale up vs extend (IS, trigger = +4pt in 5s, n=21)

| Action on triggered trades | Result |
|---|---|
| Extend TP 12.5 → 17.5 | **−4.29/trade** (16 reached 17.5; 5 reversed to −30) |
| Extend TP + stop to breakeven | −3.81/trade |
| Stop to breakeven only | −3.33/trade (winners revisit entry) |
| Half-runner (half at 12.5, half to 17.5–25, BE stop) | −0.24…−0.54/trade |
| **Add 1 lot at trigger, TP at original 12.5 level** | see stop sweep below |

Add-lot stop sweep (added TP always the original target level):

| Added SL | +4 in 5s (n=21) | +4 in 10s (n=28) |
|---|---:|---:|
| At original entry (4pt risk) | +2.64, win 0.57, worst −4.5 | +3.09, win 0.61, worst −4.5 |
| 12pt below trigger | +3.12, win 0.76, worst −12.5 | **+3.61, win 0.79, worst −12.5** |
| At original SL (34.5pt risk) | +5.95, win 0.95, worst −34.5 | +4.93, win 0.93, worst −34.5 |

Post-TP continuation is real (median +8.75pt extra within 60s of the TP
hit) but every extension/runner mechanism tested gives it back via full
reversals or retests of the 12.5 level.

**Burned-OOS descriptive (20 unique trades, 15–22 Oct):** the
stop-at-entry add-on **failed** (−2.42/trade, win 0.17, n=12 for +4/10s):
price revisits entry after the +4 spike far more often than in IS.
Stop-at-original-SL: +0.92 (n=12, one −34.5 tail realised). The
12pt-below-trigger variant also loses there (extra −27.0; combined
+0.5 vs baseline +27.5) — computed after A1 was frozen; the freeze
stands (no retuning on burned data) but its prior is weak.

**Totals / equity (trigger +4 in 10s):**

| Sample | Baseline | +ADD SL@entry | +ADD SL12 (A1) | +ADD SL@orig |
|---|---:|---:|---:|---:|
| IS (53) total pts | +227.0 | +313.5 | +328.0 | +365.0 |
| IS max drawdown | −50.5 | −44.0 | −44.0 | −65.5 |
| Burned OOS (20) total | +27.5 | −1.5 | +0.5 | +37.5 |
| Burned OOS max DD | −49.0 | −53.5 | −74.5 | −84.0 |

Curves: `results/EXP-0102/equity_addon.png` (+ CSVs alongside).

### 9.2 “Wall ahead gets taken → extend” (IS, `dig_wall_events.py`)

Path cluster = densest 5pt window 1–30pt ahead at entry;
taken = cluster size <50% of entry size or tape beyond far edge, while
the baseline trade is open. Restricted to clusters inside the 12.5
target (30 trades; 16 taken while open): 13 reached 17.5 (+5), 3
reversed to −30.5. **Lift −1.18/trade (SE 1.43).** Even conditioning
on the wall being chewed through, extension loses in IS. Registered
as EXP-0102 secondary W1 with a negative prior.

### 9.3 Exit-as-trigger, incl. ES → NQ (IS)

| Rule | Lift vs baseline | Changed |
|---|---:|---:|
| Exit when NQ support cluster size <50% | −0.17 (SE 1.11) | 12 (7↑ / 5↓) |
| Exit at NQ support cluster far-edge break | −1.71 (SE 1.57) | 18 (9 / 9) |
| Exit NQ when **ES** support cluster size <50% | −0.63 (SE 0.84) | 7 (4 / 3) |
| Exit NQ when **ES** support far edge breaks | +0.13 (n=1 fired) | 1 |

Notes: clustered 5pt windows are rarely standout (densest/support
median ≈1.3× the median window). ES support clusters sit a median
~7 ES points from ES entry, yet only 1/53 breaks occurred while the
(short-lived) NQ trade was still open — cross-market break exits are
near-untestable at this trade duration. An ES price-scale bug in the
first pass (tick/point double conversion) was found and fixed before
these numbers. Events: `data/features/live_mgmt/wall_events_is.parquet`;
script: `research/live_mgmt/dig_wall_events.py`.

### 9.4 Correlated (ES+NQ) orderflow

ES aligned delta was extracted in EXP-0101 but used by no policy.
At entry, “both positive” is not better (10s: win 0.74 / +3.57 vs
NQ-only-positive 0.90 / +8.25, n=10; 60s both-positive worst cell).
In-trade at t+10s among trades still open: both positive win 0.82 /
+5.72 (n=17) vs neither 0.56 / −3.61 (n=9) — a weak hint only;
candidate gate for A1 on the fresh sample, not a finding.

### 9.5 Updated follow-up priority

1. **EXP-0102 A1 scale-up** on fresh/systematic trades (primary).
2. Convert November sessions; keep FORWARD locked until A1 is judged.
3. Cluster monitoring plumbing from `dig_wall_events.py` is reusable
   for W1/E1–E4 secondaries — no further IS slicing of these.
4. Hygiene (dedup Oct trades, DST re-validation, exit-mode tags)
   remains a must-do before any H92 re-run.
