"""Forward retest on sessions 16 Nov – 15 Dec 2026 (excl. ES LVN).

Same frozen specs, fills and helpers as ``retest_virgin_oct21_nov13``; no retune.
Sessions truncated before the RTH window ends are listed in ``PARTIAL`` (fixed
from tape coverage, before any P&L was read) and kept out of the headline.

  .venv\\Scripts\\python.exe -m research.retest_nov_dec26
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from research.backtest.mat_sim import TradeResult, simulate_session
from research.config import load_config
from research.correlated import cfade_family as F
from research.correlated import harness as H
from research.correlated.exp_0057_allocator import _filter_mat_by_regime, _from_trades
from research.correlated.study_combined_book import _plot_equity
from research.features.corr_exhaust import ExhaustParams, build_exhaust_exit_fn
from research.mat_context.cache import build_cache
from research.mat_context.plot_0075_equity import _overlay
from research.mat_context.run_queue import _resim_masked
from research.momentum_slice.holdout import build_features, fade_label, write_csv
from research.momentum_slice.rules import enrich, is_momentum_v1, is_pc_v1
from research.momentum_slice.scan import scan_session
from research.retest_virgin_oct21_nov13 import (
    COMM, MOM_VARIANT, PC_VARIANT, _run_lst, _stats_from_day, _stats_trades,
)
from research.run_cfade_all_months import _sid_chrono_key

OUT = Path("results/RETEST_NOV_DEC26")
PREV = Path("results/RETEST_VIRGIN_OCT21_NOV13/daily.csv")
FIRST, LAST = "161126", "151226"
PARTIAL = {"091226"}  # tape stops 14:55 UK


def main() -> None:
    cfg = load_config()
    pq = Path(cfg["parquet_dir"])
    OUT.mkdir(parents=True, exist_ok=True)

    clean = sorted(F.clean_sessions(pq), key=_sid_chrono_key)
    lo, hi = _sid_chrono_key(FIRST), _sid_chrono_key(LAST)
    run = [s for s in clean if lo <= _sid_chrono_key(s) <= hi]
    sessions = [s for s in run if s not in PARTIAL]
    print(f"new sessions={len(run)} headline={len(sessions)} {sessions}", flush=True)

    books_raw: dict[str, list[TradeResult]] = {
        k: [] for k in ("cfade", "cfade_slip1", "cfade_slip2", "mat_base", "cont0061")
    }
    br_cfade, gate_cfade, sim_cfade = F.frozen_bracket(), F.frozen_gate(), F.frozen_sim_cfg()
    p_ex = ExhaustParams(
        es_imb_max=-0.4, es_min_vol=0, use_imb=True, use_vol=False,
        nq_min_imbalance=0.55, nq_min_vol=25, nq_min_trades=6, max_wait_sec=5.0,
    )
    print("\n=== CFADE / MAT / cont0061 ===", flush=True)
    for sid in run:
        pair = H.load_pair(pq, sid)
        sc = F.simulate_cfade(pair)
        books_raw["cfade"] += sc.trades
        for slip in (1, 2):
            books_raw[f"cfade_slip{slip}"] += F.simulate_cfade(pair, slip_ticks=float(slip)).trades
        sm = F.simulate_mat(pair, gate=F.mat_frozen_gate(), bracket_fn=F.mat_vol_bracket())
        books_raw["mat_base"] += sm.trades
        nq_b, es_b = pair.bars(100)
        confirm = H.confirm_bursts(pair)
        if confirm.num_rows:
            books_raw["cont0061"] += simulate_session(
                sid, pair.nq, pair.es, sim_cfade, gate=gate_cfade, bracket_fn=br_cfade,
                vwap_from_ns=pair.vwap_from_ns, events=confirm,
                exit_fn=build_exhaust_exit_fn(nq_b, es_b, p_ex),
            ).trades
        print(f"  {sid}: cfade={sc.n} {sc.net:+.1f} mat={sm.n} {sm.net:+.1f}", flush=True)

    books_raw["mat_c"] = _filter_mat_by_regime(books_raw["mat_base"], min_er=0.30, max_range=175.0)

    print("\n=== MAT gated arms ===", flush=True)
    # 15 earlier sessions supply the prior-ATR (10) and prior-rotation inputs.
    warm = clean[clean.index(run[0]) - 15 : clean.index(run[0])]
    cache = build_cache(sessions=warm + run, verbose=False)
    for key, arm in (
        ("mat075", "rot_fresh_and_vwap_near"), ("rot_fresh", "rot_fresh_0.90"),
        ("vwap_near", "vwap_near_0.5"), ("atr_expanded", "atr_expanded"),
    ):
        sims = _resim_masked(cache, arm)
        books_raw[key] = [t for sid, s in sims.items() if sid in run for t in s.trades]
    del cache

    print("\n=== LST ===", flush=True)
    cands_all, feats_all, errors = [], [], []
    for sid in run:
        try:
            cands = scan_session(cfg, sid)
            feats = build_features(cfg, sid, cands)[0] if cands else []
            cands_all += cands
            feats_all += feats
        except Exception as e:  # report, never silently drop a session
            errors.append(f"{sid}: {type(e).__name__}: {e}")
            print(f"  ERROR {errors[-1]}", flush=True)
    if feats_all:
        fade_label(cfg, feats_all)
    write_csv(OUT / "lst_candidates.csv", cands_all)
    write_csv(OUT / "lst_features.csv", feats_all)
    rows = [enrich(r) for r in feats_all]
    mom = [r for r in rows if is_momentum_v1(r)]
    books_raw["momentum_v1"] = _run_lst(mom, **MOM_VARIANT)
    books_raw["momentum_v1_long"] = _run_lst(
        [r for r in mom if int(float(r.get("side_int", 0))) > 0], **MOM_VARIANT
    )
    books_raw["pc_v1"] = _run_lst([r for r in rows if is_pc_v1(r)], **PC_VARIANT)

    stats, partial = {}, {}
    keep = set(sessions)
    for key, trades in books_raw.items():
        stats[key] = _stats_trades([t for t in trades if t.session_id in keep], sessions)
        partial[key] = round(sum(t.pnl - COMM for t in trades if t.session_id in PARTIAL), 2)

    # Allocator (c) = CFADE + MAT(ER>0.3, range<=175), independent sum.
    parts = [[t for t in books_raw[k] if t.session_id in keep] for k in ("cfade", "mat_c")]
    d0, d1 = _from_trades(parts[0]), _from_trades(parts[1])
    n = len(parts[0]) + len(parts[1])
    wins = sum(1 for p in parts for t in p if t.pnl - COMM > 0)
    stats["allocator_c"] = _stats_from_day(
        {s: d0.get(s, 0.0) + d1.get(s, 0.0) for s in sessions}, sessions,
        n=n, wr=round(wins / n, 3) if n else None,
    )
    partial["allocator_c"] = round(partial["cfade"] + partial["mat_c"], 2)

    for key, st in stats.items():
        _plot_equity(st["path"], OUT / f"equity_{key}.svg", f"{key} — 16 Nov–15 Dec 2026")
        print(f"{key}: n={st['n']} wr={st['wr']} net={st['net']:+.1f} "
              f"maxDD={st['max_dd']:.1f} days+={st['days_pos']}/{st['days']}", flush=True)
    _overlay(
        {k: stats[k]["path"] for k in ("cfade", "allocator_c", "momentum_v1", "pc_v1", "mat075")},
        OUT / "equity_overlay.svg", "16 Nov – 15 Dec 2026",
    )

    with (OUT / "daily.csv").open("w", newline="", encoding="utf-8") as f:
        fields = ["session", "month"] + [f"{k}_{x}" for k in stats for x in ("net", "eq")]
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for i, sid in enumerate(sessions):
            row = {"session": sid, "month": sid[2:4]}
            for k, st in stats.items():
                row[f"{k}_net"] = st["path"][i]["day_net"]
                row[f"{k}_eq"] = st["path"][i]["equity"]
            w.writerow(row)

    prev_rows = list(csv.DictReader(PREV.open(encoding="utf-8")))
    md = [
        "# Forward retest — 16 Nov → 15 Dec 2026",
        "",
        f"**{len(sessions)}** full sessions. Partial and excluded from the headline: "
        f"`{sorted(PARTIAL)}` (tape stops 14:55 UK). 23 Nov not converted. "
        "ES Z6→H7 roll between 11 and 14 Dec.",
        "Frozen specs; Bookmap-parity fills + 0.25 pt/RT. ES LVN not run (needs new IRT export).",
        "",
        "| book | n | WR | net | maxDD | days+ | net ex best day | Nov | Dec | long | short | 09 Dec (partial) | since 21 Oct |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for k, st in stats.items():
        best = max(r["day_net"] for r in st["path"])
        col = f"{k}_net"
        since = (
            f"{st['net'] + sum(float(r[col]) for r in prev_rows):+.1f}"
            if col in prev_rows[0] else "—"
        )
        ln = "—" if st["long_net"] is None else f"{st['long_net']:+.1f}"
        sn = "—" if st["short_net"] is None else f"{st['short_net']:+.1f}"
        md.append(
            f"| {k} | {st['n']} | {st['wr']} | {st['net']:+.1f} | {st['max_dd']:.1f} | "
            f"{st['days_pos']}/{st['days']} | {st['net'] - best:+.1f} | "
            f"{st['by_month'].get('11', {}).get('net', 0):+.1f} | "
            f"{st['by_month'].get('12', {}).get('net', 0):+.1f} | {ln} | {sn} | "
            f"{partial[k]:+.1f} | {since} |"
        )
    md += ["", "`since 21 Oct` adds the previous 17-session retest (21 Oct – 13 Nov).", "",
           "## Charts", "", "![overlay](equity_overlay.svg)", ""]
    for k in stats:
        md += [f"![{k}](equity_{k}.svg)", ""]
    if errors:
        md += ["## LST session errors", ""] + [f"- `{e}`" for e in errors]
    (OUT / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (OUT / "report.json").write_text(json.dumps({
        "sessions": sessions, "partial": partial, "errors": errors,
        "books": {k: {a: b for a, b in s.items() if a not in ("path", "day")}
                  for k, s in stats.items()},
    }, indent=2), encoding="utf-8")
    print(f"wrote {OUT / 'summary.md'}", flush=True)


if __name__ == "__main__":
    main()
