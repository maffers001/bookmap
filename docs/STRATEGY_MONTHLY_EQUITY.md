# Strategy results — all periods (month-by-month)

> Living rollup of Tier 1/2 research books across converted clean
> sessions. Numbers are copied from the artefacts below — regenerate
> with `python -m research.write_strategy_monthly_doc` after a new
> all-period equity run.

**Coverage**

| Book | Sample | Artefact | RTH note |
|---|---|---|---|
| CFADE, MAT, allocator (c), cont0061, skip_range175 | 113d Mar–Oct | `results/BEST_STRATEGY_EQUITY/` | Pre–DST-safe gates (fixed UK 14:30) |
| MAT075 (`rot_fresh ∩ vwap_near`) | 131d Mar–Oct | `results/RETEST_CFADE_MAT075/` + `MAT_CONTEXT_EQUITY/` | Same era |
| MAT `rot_fresh_0.90` | 131d Mar–Oct | `results/RETEST_ROT_FRESH_0068/` | Trades-only |
| ES LVN outer SL8/TP32 | Apr–Oct (65d traded) | `results/ES_LVN_OUTER_824_*` | Open snap historically 14:30 UK |
| LST Mom / LONG / PC | **148d** calendar (all clean w/ depth) | `results/LST_ALL_MONTHS_EQUITY/` | CME-anchored loaders |
| NQ hundred-level breakout (provisional) | Apr–Oct, 150 NQ sessions (46 trades) | `results/NQ_INTRADAY_ROUND100_BREAKOUT/` | CME-aligned `_session_times` |
| Virgin add-on (CFADE family + LST) | 17d 21 Oct–13 Nov | `results/RETEST_VIRGIN_OCT21_NOV13/` | **DST-safe** `session_clock` |

Primary analysis window = CME Chicago 08:30–11:00 → UK via
`research.session_clock` (14:30–17:00 aligned; **13:30–16:00** on US/UK
DST mismatch). Older Mar–Oct rollups may still be fixed-14:30 — treat
mismatch weeks with care until re-run. See `docs/RESEARCH_RULES.md`.

---

## Headline (Mar–Oct core)

| strategy | n | WR | net (pts) | maxDD | days+ | source |
|---|---:|---:|---:|---:|---:|---|
| CFADE | 459 | 0.473 | +1458.4 | 350.2 | 60/113 | BEST_STRATEGY_EQUITY |
| MAT base | 2937 | 0.519 | +1476.0 | 639.6 | 56/113 | BEST_STRATEGY_EQUITY |
| MAT skip_range175 | 1509 | 0.526 | +632.6 | 663.6 | 60/113 | BEST_STRATEGY_EQUITY |
| MAT (c) filter | 315 | 0.517 | +259.9 | 458.5 | 46/113 | BEST_STRATEGY_EQUITY |
| Allocator (c) | 774 | 0.491 | +1718.2 | 521.9 | 62/113 | BEST_STRATEGY_EQUITY |
| Confirm-burst cont0061 | 3055 | 0.458 | +2786.6 | 879.3 | 65/113 | BEST_STRATEGY_EQUITY |
| MAT075 | 152 | 0.553 | +410.1 | 178.2 | 40/131 | RETEST_CFADE_MAT075 |
| MAT rot_fresh_0.90 | 1231 | 0.523 | +635.2 | — | — | RETEST_ROT_FRESH_0068 (131d) |
| ES LVN outer | 109 | 0.321 | +353.6 | 69.0 | 28/65 | ES_LVN_OUTER_824_EQUITY |
| NQ hundred-level breakout (A, provisional) | 46 | 0.413 | +142.0 | 79.0 | — | NQ_INTRADAY_ROUND100_BREAKOUT |
| LST MOMENTUM_V1 | 122 | 0.5 | +253.8 | 91.25 | 41/148 | LST_ALL_MONTHS_EQUITY (full depth calendar) |
| LST Mom LONG | 61 | 0.525 | +162.5 | 74.25 | 27/148 | LST_ALL_MONTHS_EQUITY (full depth calendar) |
| LST PC_V1 | 142 | 0.514 | +80.0 | 188.0 | 42/148 | LST_ALL_MONTHS_EQUITY (full depth calendar) |

---

## By month (net pts) — Mar–Oct

| strategy | Mar | Apr | May | Jun | Jul | Aug | Sep | Oct | **Total** |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| CFADE | -27 | -60 | +400 | +568 | -21 | +84 | +129 | +385 | **+1458** |
| MAT base | +146 | -165 | +130 | +1045 | -260 | -216 | +54 | +743 | **+1476** |
| MAT skip_range175 | +164 | -90 | +54 | +166 | -347 | -118 | +202 | +602 | **+633** |
| MAT (c) filter | +67 | -172 | +200 | +402 | -269 | -185 | +80 | +136 | **+260** |
| Allocator (c) | +41 | -231 | +600 | +970 | -289 | -101 | +209 | +521 | **+1718** |
| Confirm-burst cont0061 | +26 | +199 | +265 | +1183 | +305 | +453 | -366 | +721 | **+2787** |
| MAT075 | -5.2 | -73 | +130 | +28 | +118 | -1.5 | +79 | +134 | **+410** |
| MAT rot_fresh_0.90 | -381 | +69 | +357 | +748 | -8.9 | -304 | +39 | +116 | **+635** |
| ES LVN outer | — | +74 | +52 | -1.9 | +60 | +61 | +50 | +59 | **+354** |
| LST MOMENTUM_V1 | +30 | +12 | +20 | +86 | +8.0 | +101 | +63 | -50 | **+271** |
| LST Mom LONG | +14 | +56 | +26 | +33 | +3.5 | +38 | +47 | -21 | **+196** |
| LST PC_V1 | -22 | -62 | +13 | -38 | -36 | +18 | +28 | +76 | **-23** |

---

## Equity curves (Mar–Oct core)

### Overlay — CFADE family

![BEST overlay](../results/BEST_STRATEGY_EQUITY/equity_overlay.svg)

### Per book

**CFADE**

![cfade](../results/BEST_STRATEGY_EQUITY/equity_cfade.svg)

**MAT base**

![mat](../results/BEST_STRATEGY_EQUITY/equity_mat.svg)

**MAT skip_range175**

![r175](../results/BEST_STRATEGY_EQUITY/equity_mat_skip_range175.svg)

**MAT (c) filter**

![mat_c](../results/BEST_STRATEGY_EQUITY/equity_mat_c.svg)

**Allocator (c)**

![alloc](../results/BEST_STRATEGY_EQUITY/equity_allocator_c.svg)

**cont0061**

![0061](../results/BEST_STRATEGY_EQUITY/equity_cont0061.svg)

**MAT075**

![mat075](../results/RETEST_CFADE_MAT075/equity_mat075.svg)

**CFADE + MAT075 independent sum**

![sum](../results/RETEST_CFADE_MAT075/equity_independent_sum.svg)

**MAT rot_fresh_0.90**

![rot](../results/RETEST_ROT_FRESH_0068/equity_rot_fresh.svg)

**ES LVN outer (daily / trade path)**

![esd](../results/ES_LVN_OUTER_824_EQUITY/equity_daily.svg)

![est](../results/ES_LVN_OUTER_824_EQUITY/equity_trades.svg)

**LST overlay (Mom / LONG / PC)**

![lst_overlay](../results/LST_ALL_MONTHS_EQUITY/equity_overlay.svg)

![lst_mom](../results/LST_ALL_MONTHS_EQUITY/equity_momentum_v1.svg)

![lst_long](../results/LST_ALL_MONTHS_EQUITY/equity_momentum_v1_long.svg)

![lst_pc](../results/LST_ALL_MONTHS_EQUITY/equity_pc_v1.svg)

Folder write-ups: each path’s sibling `summary.md`.

---

## Virgin window — 21 Oct → 13 Nov 2026 (DST-safe)

17 sessions; CME-anchored RTH. **Do not splice** these nets onto the
Mar–Oct totals above (late-Oct overlap + different clock). Use as a
forward read / Nov extension.

| strategy | Oct | Nov | **Total** |
|---|---:|---:|---:|
| CFADE | +102 | -37 | **+65** |
| MAT base | -263 | +552 | **+289** |
| MAT075 | +24 | -148 | **-124** |
| MAT rot_fresh | +52 | -310 | **-258** |
| cont0061 | +600 | -1041 | **-441** |
| Allocator (c) | +268 | +75 | **+343** |
| LST MOMENTUM_V1 | -46 | -17 | **-63** |
| LST Mom LONG | -34 | -34 | **-68** |
| LST PC_V1 | +76 | +103 | **+179** |

### Virgin equity curves

![virgin overlay](../results/RETEST_VIRGIN_OCT21_NOV13/equity_overlay.svg)

![v_cfade](../results/RETEST_VIRGIN_OCT21_NOV13/equity_cfade.svg)

![v_mat](../results/RETEST_VIRGIN_OCT21_NOV13/equity_mat_base.svg)

![v_m075](../results/RETEST_VIRGIN_OCT21_NOV13/equity_mat075.svg)

![v_rot](../results/RETEST_VIRGIN_OCT21_NOV13/equity_rot_fresh.svg)

![v_61](../results/RETEST_VIRGIN_OCT21_NOV13/equity_cont0061.svg)

![v_a](../results/RETEST_VIRGIN_OCT21_NOV13/equity_allocator_c.svg)

![v_mom](../results/RETEST_VIRGIN_OCT21_NOV13/equity_momentum_v1.svg)

![v_ml](../results/RETEST_VIRGIN_OCT21_NOV13/equity_momentum_v1_long.svg)

![v_pc](../results/RETEST_VIRGIN_OCT21_NOV13/equity_pc_v1.svg)

Full write-up: `results/RETEST_VIRGIN_OCT21_NOV13/summary.md`.

---

## LST Momentum / Pitch & Catch

Calendar equity (this page’s headline / Mar–Oct grid): `results/LST_ALL_MONTHS_EQUITY/`.

Original freeze / event-study artefacts (train+holdout, not full calendar):

| Slice | Pointer |
|---|---|
| Status / rule | `results/MOMENTUM_SLICE/STATUS.md`, `RULE_SPEC_V1.md` |
| Mom equity train/holdout | `results/MOMENTUM_SLICE/backtest_v1/equity_mom_t60.md` |
| PC equity | `results/MOMENTUM_SLICE/backtest_v1/equity_pc_tp10_t60.md` |
| Entry-sweep / LONG variants | `results/MOMENTUM_SLICE/entry_sweep/SUMMARY.md` |

---

## NQ hundred-level breakout (provisional, Tier 2)

Primary cell: cluster anchor, stop offset 4, min-age 5 min, SL15/TP30; arm A = fresh large order within 10 pts of a hundred, B = >25 pts (control). Cells are `n / win rate / net pts`. Nets are after 0.25 commission + 0.25 slip. Source: `results/NQ_INTRADAY_ROUND100_BREAKOUT/` (EXP-0110). Evidence is weak (CI includes 0); see `verdict.md`.

| book (n / WR / net pts) | Apr | May | Jun | Jul | Aug | Sep | Oct | **Total** |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| NQ breakout A | 2 / 50% / +14 | 5 / 20% / -32 | 12 / 42% / +39 | 5 / 40% / +12 | 7 / 43% / +26 | 6 / 33% / -3 | 9 / 56% / +86 | **46 / 41% / +142** |
| NQ breakout B (control) | 7 / 29% / -18 | 7 / 14% / -64 | 9 / 33% / -4 | 5 / 20% / -32 | 8 / 38% / +11 | 3 / 0% / -46 | 7 / 43% / +26 | **46 / 28% / -128** |

Nov 2–13 direction check (10 sessions; census gate failed, **not a valid holdout**): A 7 / 57% / +72, B 10 / 30% / -20 (n / WR / net).

---

## Forward retest — 16 Nov → 15 Dec 2026

19 full sessions (09 Dec partial excluded; 23 Nov not converted). Frozen specs. Nov here means 16–30 Nov only.

| strategy | n | WR | Nov | Dec | **Total** | maxDD |
|---|---:|---:|---:|---:|---:|---:|
| cfade | 83 | 0.482 | -110.4 | +126.5 | **+16.1** | 189.9 |
| cfade_slip1 | 83 | 0.47 | -190.4 | +126.5 | **-63.9** | 269.9 |
| cfade_slip2 | 82 | 0.451 | -216.6 | +56.2 | **-160.4** | 229.6 |
| mat_base | 720 | 0.51 | +755.4 | -614.1 | **+141.2** | 1060.6 |
| cont0061 | 814 | 0.479 | -815.0 | -365.6 | **-1180.6** | 1293.9 |
| mat_c | 59 | 0.525 | +81.2 | -6.0 | **+75.2** | 184.5 |
| mat075 | 25 | 0.36 | -90.9 | -122.0 | **-212.9** | 242.6 |
| rot_fresh | 264 | 0.485 | -398.2 | -45.6 | **-443.9** | 810.0 |
| vwap_near | 82 | 0.5 | +136.2 | -168.0 | **-31.8** | 314.6 |
| atr_expanded | 118 | 0.534 | +312.5 | -63.1 | **+249.4** | 70.5 |
| momentum_v1 | 8 | 0.5 | +17.2 | +15.8 | **+33.0** | 20.5 |
| momentum_v1_long | 1 | 1.0 | +0.0 | +15.8 | **+15.8** | 0.0 |
| pc_v1 | 13 | 0.385 | -67.0 | +18.2 | **-48.8** | 67.0 |
| allocator_c | 142 | 0.5 | -29.1 | +120.5 | **+91.4** | 210.2 |

![new overlay](../results/RETEST_NOV_DEC26/equity_overlay.svg)

![cfade](../results/RETEST_NOV_DEC26/equity_cfade.svg)

![cfade_slip1](../results/RETEST_NOV_DEC26/equity_cfade_slip1.svg)

![cfade_slip2](../results/RETEST_NOV_DEC26/equity_cfade_slip2.svg)

![mat_base](../results/RETEST_NOV_DEC26/equity_mat_base.svg)

![cont0061](../results/RETEST_NOV_DEC26/equity_cont0061.svg)

![mat_c](../results/RETEST_NOV_DEC26/equity_mat_c.svg)

![mat075](../results/RETEST_NOV_DEC26/equity_mat075.svg)

![rot_fresh](../results/RETEST_NOV_DEC26/equity_rot_fresh.svg)

![vwap_near](../results/RETEST_NOV_DEC26/equity_vwap_near.svg)

![atr_expanded](../results/RETEST_NOV_DEC26/equity_atr_expanded.svg)

![momentum_v1](../results/RETEST_NOV_DEC26/equity_momentum_v1.svg)

![momentum_v1_long](../results/RETEST_NOV_DEC26/equity_momentum_v1_long.svg)

![pc_v1](../results/RETEST_NOV_DEC26/equity_pc_v1.svg)

![allocator_c](../results/RETEST_NOV_DEC26/equity_allocator_c.svg)

---

## Related

- Watchlist + retest log: `docs/PROFITABLE_STRATEGIES.md`
- DST / RTH: `docs/RESEARCH_RULES.md` § US/UK DST mismatch
- Regen CFADE-family Mar–Oct curves: `python -m research.correlated.plot_best_equity`
- Regen LST calendar equity: `python -m research.momentum_slice.run_lst_all_months_equity`
- Regen this doc: `python -m research.write_strategy_monthly_doc`
