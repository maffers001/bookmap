# EXP-0105 Java parity + side-split (Phase 3 — gated)

**Status: BLOCKED until EXP-0105 virgin Stage 1/2 PASS.**

Do not start Java work from discovery Stage 0 counts or from EXP-0103/0104
descriptive strata. Discovery Stage 0 (2026-11-19): mat_raw/mat_frozen/cont0061
A=2 each on 131 seen sessions — not a pass signal.

## A. Side-split report (first deliverable when unblocked)
1. On the virgin-passing host(s), report shorts vs longs separately
   (user core case = shorts-in-downtrend; EXP-0103 longs were weaker in
   every stratum).
2. Require the short-side alone to clear Stage 1 lifts; longs are
   descriptive only unless they also clear.
3. Write `results/EXP-0105/side_split.md` + update H103 result line.

## B. Java parity plan (only after side-split still supports ship interest)
1. Confirm frozen host(s) from `results/EXP-0105/report.json` (`stages.2` pass list).
2. Spec the keep-gate in Bookmap-free core Java mirroring
   `research/features/whole_hundred.py` (arithmetic level, pierce dir,
   breach in [10,20], reclaim, dual SMA50∧SMA100 on 1-min closes, band,
   age-at-trigger 5–30s).
3. Offline parity CSV per session (pattern of
   `python -m research.export_cfade_ref` / MAT ref exporters).
4. Panel default OFF; no live autotrade until parity exact on ≥5 virgin
   sessions and a separate sizing review.

## Out of scope until then
- Stacking onto allocator (c) / MAT075
- CFADE host (excluded a priori)
- Retuning breach band on virgin sample
- Any Java scaffolding before virgin PASS
