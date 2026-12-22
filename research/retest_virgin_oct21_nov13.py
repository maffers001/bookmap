"""Virgin-window retest: 21 Oct – 13 Nov 2026 (excl. ES LVN).

Frozen Tier-1/2 Bookmap strategies only — no retune:
  CFADE, MAT base, MAT075, rot_fresh_0.90, cont0061, allocator (c),
  LST MOMENTUM_V1, LST PC_V1.

StackConsume-intact fade is IRT/level-OF (not Bookmap tape) — skipped here.

  .venv\\Scripts\\python.exe -m research.retest_virgin_oct21_nov13
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pyarrow as pa

from research.backtest.mat_sim import (
    MatSimConfig,
    TradeResult,
    combine_gates,
    make_daytype_skip,
    merge_summaries,
    simulate_session,
)
from research.config import load_config
from research.correlated import cfade_family as F
from research.correlated import harness as H
from research.correlated.exp_0057_allocator import _filter_mat_by_regime, _from_trades
from research.correlated.study_combined_book import _plot_equity
from research.features.corr_exhaust import ExhaustParams, build_exhaust_exit_fn
from research.mat_context.cache import build_cache
from research.mat_context.plot_0075_equity import _overlay, _path
from research.mat_context.run_queue import _resim_masked
from research.momentum_slice.backtest_v1 import level_sl
from research.momentum_slice.holdout import build_features, fade_label, write_csv
from research.momentum_slice.rules import enrich, is_momentum_v1, is_pc_v1
from research.momentum_slice.scan import scan_session
from research.run_cfade_all_months import _sid_chrono_key

OUT = Path("results/RETEST_VIRGIN_OCT21_NOV13")
COMM = F.COMMISSION

# Calendar window with raw+parquet present (weekends/holidays absent).
VIRGIN = [
    "211026", "231026", "261026", "271026", "281026", "291026", "301026",
    "021126", "031126", "041126", "051126", "061126",
    "091126", "101126", "111126", "121126", "131126",
]

MOM_VARIANT = dict(
    entry="confirm", fade=False, tp=16.0, sl_mode="level",
    fixed_sl=10.0, time_stop=60.0, trail=0.0,
)
PC_VARIANT = dict(
    entry="confirm_plus_5s", fade=True, tp=10.0, sl_mode="level",
    fixed_sl=10.0, time_stop=60.0, trail=0.0,
)


def _month(sid: str) -> str:
    return sid[2:4]


def _stats_trades(trades: list[TradeResult], sessions: list[str]) -> dict:
    day: dict[str, float] = defaultdict(float)
    for t in trades:
        day[t.session_id] += t.pnl - COMM
    path = _path(dict(day), sessions)
    n = len(trades)
    wins = sum(1 for t in trades if (t.pnl - COMM) > 0)
    pe = path[-1]["equity"] if path else 0.0
    peak = dd = 0.0
    for r in path:
        peak = max(peak, r["equity"])
        dd = max(dd, peak - r["equity"])
    by_m: dict[str, dict] = {}
    for sid in sessions:
        m = _month(sid)
        slot = by_m.setdefault(
            m, {"net": 0.0, "n_days": 0, "days_pos": 0, "n": 0, "wins": 0}
        )
        dn = day.get(sid, 0.0)
        slot["net"] += dn
        slot["n_days"] += 1
        if dn > 0:
            slot["days_pos"] += 1
    for t in trades:
        m = _month(t.session_id)
        if m not in by_m:
            continue
        by_m[m]["n"] += 1
        if (t.pnl - COMM) > 0:
            by_m[m]["wins"] += 1
    return {
        "n": n,
        "wr": round(wins / n, 3) if n else None,
        "net": round(pe, 2),
        "avg": round(pe / n, 2) if n else None,
        "max_dd": round(dd, 2),
        "days_pos": sum(1 for s in sessions if day.get(s, 0.0) > 0),
        "days": len(sessions),
        "path": path,
        "day": dict(day),
        "by_month": {
            m: {
                "net": round(v["net"], 2),
                "n_days": v["n_days"],
                "days_pos": v["days_pos"],
                "n": v["n"],
                "wr": round(v["wins"] / v["n"], 3) if v["n"] else None,
            }
            for m, v in sorted(by_m.items())
        },
        "long_n": sum(1 for t in trades if t.side > 0),
        "short_n": sum(1 for t in trades if t.side < 0),
        "long_net": round(sum((t.pnl - COMM) for t in trades if t.side > 0), 2),
        "short_net": round(sum((t.pnl - COMM) for t in trades if t.side < 0), 2),
    }


def _stats_from_day(day: dict[str, float], sessions: list[str], *, n: int = 0, wr=None) -> dict:
    path = _path({s: day.get(s, 0.0) for s in sessions}, sessions)
    pe = path[-1]["equity"] if path else 0.0
    peak = dd = 0.0
    for r in path:
        peak = max(peak, r["equity"])
        dd = max(dd, peak - r["equity"])
    by_m: dict[str, dict] = {}
    for sid in sessions:
        m = _month(sid)
        slot = by_m.setdefault(m, {"net": 0.0, "n_days": 0, "days_pos": 0})
        dn = day.get(sid, 0.0)
        slot["net"] += dn
        slot["n_days"] += 1
        if dn > 0:
            slot["days_pos"] += 1
    return {
        "n": n,
        "wr": wr,
        "net": round(pe, 2),
        "avg": round(pe / n, 2) if n else None,
        "max_dd": round(dd, 2),
        "days_pos": sum(1 for s in sessions if day.get(s, 0.0) > 0),
        "days": len(sessions),
        "path": path,
        "day": {s: day.get(s, 0.0) for s in sessions},
        "by_month": {
            m: {
                "net": round(v["net"], 2),
                "n_days": v["n_days"],
                "days_pos": v["days_pos"],
                "n": None,
                "wr": None,
            }
            for m, v in sorted(by_m.items())
        },
        "long_n": None,
        "short_n": None,
        "long_net": None,
        "short_net": None,
    }


def _run_lst(rows: list[dict], **kw) -> list[TradeResult]:
    cfg = load_config()
    pq_dir = Path(cfg["parquet_dir"])
    by: dict[str, list] = defaultdict(list)
    for r in rows:
        by[r["session"]].append(r)
    sim_cfg = MatSimConfig(
        tp_pts=kw["tp"], sl_pts=kw["fixed_sl"], commission_pts_rt=COMM,
        signal_cooldown_sec=30, time_stop_sec=kw["time_stop"], trail_pts=kw["trail"],
    )
    trades: list[TradeResult] = []
    for sid, evs in sorted(by.items()):
        pair = H.load_pair(pq_dir, sid)
        if pair is None:
            continue
        ts, side, sls, tps = [], [], [], []
        for r in evs:
            t = int(float(r["confirm_ns"]))
            if kw["entry"] != "confirm":
                t += 5_000_000_000
            s = int(float(r["side_int"]))
            if kw["fade"]:
                s = -s
            ts.append(t)
            side.append(s)
            sls.append(level_sl(r, kw["fixed_sl"]) if kw["sl_mode"] == "level" else kw["fixed_sl"])
            tps.append(kw["tp"])
        if not ts:
            continue
        tbl = pa.table({
            "event_ts_ns": np.array(ts, dtype=np.int64),
            "side": np.array(side, dtype=np.int8),
            "sl_pts": np.array(sls, dtype=np.float64),
            "tp_pts": np.array(tps, dtype=np.float64),
        })
        s = simulate_session(
            sid, pair.nq, pair.es, sim_cfg, events=tbl, vwap_from_ns=pair.bounds[0]
        )
        trades.extend(s.trades)
    return trades


def main() -> None:
    cfg = load_config()
    pq = Path(cfg["parquet_dir"])
    OUT.mkdir(parents=True, exist_ok=True)

    sessions = [s for s in VIRGIN if s in set(F.clean_sessions(pq))]
    missing = [s for s in VIRGIN if s not in set(sessions)]
    print(f"Virgin sessions: {len(sessions)} {sessions}", flush=True)
    if missing:
        print(f"Missing from clean parquet: {missing}", flush=True)
    sess_set = set(sessions)

    # Depth check for LST
    no_dep = [
        s for s in sessions
        if not (pq / f"session_id={s}" / "depth.parquet").exists()
        or (pq / f"session_id={s}" / "depth.parquet").stat().st_size == 0
    ]
    print(f"Missing depth: {no_dep or 'none'}", flush=True)

    # --- Tape strategies: CFADE, MAT base, cont0061 ---
    print("\n=== CFADE / MAT base / cont0061 ===", flush=True)
    cfade_trades: list[TradeResult] = []
    mat_trades: list[TradeResult] = []
    cont_trades: list[TradeResult] = []
    gate_mat = F.mat_frozen_gate()
    br_mat = F.mat_vol_bracket()
    gate_cfade = F.frozen_gate()
    br_cfade = F.frozen_bracket()
    sim_cfade = F.frozen_sim_cfg()
    p_ex = ExhaustParams(
        es_imb_max=-0.4, es_min_vol=0, use_imb=True, use_vol=False,
        nq_min_imbalance=0.55, nq_min_vol=25, nq_min_trades=6, max_wait_sec=5.0,
    )

    for sid in sessions:
        pair = H.load_pair(pq, sid)
        if pair is None:
            print(f"  {sid}: no pair", flush=True)
            continue
        sc = F.simulate_cfade(pair)
        sm = F.simulate_mat(pair, gate=gate_mat, bracket_fn=br_mat)
        cfade_trades.extend(sc.trades)
        mat_trades.extend(sm.trades)

        nq_b, es_b = pair.bars(100)
        confirm = H.confirm_bursts(pair)
        n_cont = 0
        if confirm.num_rows:
            s61 = simulate_session(
                sid, pair.nq, pair.es, sim_cfade,
                gate=gate_cfade, bracket_fn=br_cfade,
                vwap_from_ns=pair.vwap_from_ns, events=confirm,
                exit_fn=build_exhaust_exit_fn(nq_b, es_b, p_ex),
            )
            cont_trades.extend(s61.trades)
            n_cont = s61.n
        print(
            f"  {sid}: cfade={sc.n} mat={sm.n} cont={n_cont} "
            f"nets {sc.net:+.1f}/{sm.net:+.1f}",
            flush=True,
        )

    # Allocator (c): CFADE + MAT(ER>0.3 & range<=175)
    mat_c = _filter_mat_by_regime(mat_trades, min_er=0.30, max_range=175.0)
    day_cfade = _from_trades(cfade_trades)
    day_mat_c = _from_trades(mat_c)
    day_alloc = {s: day_cfade.get(s, 0.0) + day_mat_c.get(s, 0.0) for s in sessions}
    alloc_n = len(cfade_trades) + len(mat_c)
    alloc_wins = sum(1 for t in cfade_trades if t.pnl - COMM > 0) + sum(
        1 for t in mat_c if t.pnl - COMM > 0
    )

    # --- MAT gated arms (need feature cache) ---
    print("\n=== MAT cache + gated arms ===", flush=True)
    cache = build_cache(verbose=False)
    mat075_sims = _resim_masked(cache, "rot_fresh_and_vwap_near")
    rot_sims = _resim_masked(cache, "rot_fresh_0.90")
    mat075_trades = [t for sid, s in mat075_sims.items() if sid in sess_set for t in s.trades]
    rot_trades = [t for sid, s in rot_sims.items() if sid in sess_set for t in s.trades]
    print(f"  mat075 n={len(mat075_trades)} rot_fresh n={len(rot_trades)}", flush=True)

    # --- LST ---
    print("\n=== LST Mom / PC (depth) ===", flush=True)
    all_cand, all_feat = [], []
    for i, sid in enumerate(sessions, 1):
        if sid in no_dep:
            print(f"[{i}/{len(sessions)}] {sid}: skip no depth", flush=True)
            continue
        print(f"[{i}/{len(sessions)}] {sid}", flush=True)
        try:
            cands = scan_session(cfg, sid)
            feats, _ = build_features(cfg, sid, cands) if cands else ([], [])
            all_cand += cands
            all_feat += feats
            print(
                f"  cand={len(cands)} feat={len(feats)} "
                f"mom={sum(int(r.get('momentum_v1') or 0) for r in feats)} "
                f"pc={sum(int(r.get('pc_v1') or 0) for r in feats)}",
                flush=True,
            )
        except Exception as e:
            print(f"  ERROR {type(e).__name__}: {e}", flush=True)
    if all_feat:
        fade_label(cfg, all_feat)
    write_csv(OUT / "lst_candidates.csv", all_cand)
    write_csv(OUT / "lst_features.csv", all_feat)
    feat_rows = [enrich(r) for r in all_feat]
    mom_rows = [r for r in feat_rows if is_momentum_v1(r)]
    pc_rows = [r for r in feat_rows if is_pc_v1(r)]
    mom_long = [r for r in mom_rows if int(float(r.get("side_int", 0))) > 0]
    print(
        f"LST fires mom={len(mom_rows)} (long={len(mom_long)}) pc={len(pc_rows)}",
        flush=True,
    )
    mom_trades_lst = _run_lst(mom_rows, **MOM_VARIANT)
    mom_long_trades = _run_lst(mom_long, **MOM_VARIANT)
    pc_trades_lst = _run_lst(pc_rows, **PC_VARIANT)

    books: dict[str, tuple[dict, str]] = {
        "cfade": (_stats_trades(cfade_trades, sessions), "CFADE frozen"),
        "mat_base": (_stats_trades(mat_trades, sessions), "MAT base vol k=1"),
        "mat075": (_stats_trades(mat075_trades, sessions), "MAT075 rot_fresh∩vwap_near"),
        "rot_fresh": (_stats_trades(rot_trades, sessions), "MAT rot_fresh_0.90"),
        "cont0061": (_stats_trades(cont_trades, sessions), "EXP-0061 confirm continuation"),
        "allocator_c": (
            _stats_from_day(
                day_alloc, sessions, n=alloc_n,
                wr=round(alloc_wins / alloc_n, 3) if alloc_n else None,
            ),
            "Allocator (c) CFADE + MAT(ER>0.3,range≤175)",
        ),
        "momentum_v1": (_stats_trades(mom_trades_lst, sessions), "LST MOMENTUM_V1"),
        "momentum_v1_long": (_stats_trades(mom_long_trades, sessions), "LST MOMENTUM_V1 LONG-only"),
        "pc_v1": (_stats_trades(pc_trades_lst, sessions), "LST PC_V1"),
    }

    for key, (st, title) in books.items():
        _plot_equity(st["path"], OUT / f"equity_{key}.svg", f"{title} — virgin Oct21–Nov13")
        print(
            f"{key}: n={st['n']} wr={st['wr']} net={st['net']:+.1f} "
            f"maxDD={st['max_dd']:.1f} days+={st['days_pos']}/{st['days']}",
            flush=True,
        )

    _overlay(
        {k: books[k][0]["path"] for k in (
            "cfade", "mat075", "allocator_c", "momentum_v1", "cont0061"
        )},
        OUT / "equity_overlay.svg",
        "Virgin Oct21–Nov13 — primary books",
    )

    with (OUT / "daily.csv").open("w", newline="", encoding="utf-8") as f:
        fields = ["session", "month"] + [f"{k}_net" for k in books] + [f"{k}_eq" for k in books]
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for i, sid in enumerate(sessions):
            row = {"session": sid, "month": _month(sid)}
            for k, (st, _) in books.items():
                row[f"{k}_net"] = st["path"][i]["day_net"]
                row[f"{k}_eq"] = st["path"][i]["equity"]
            w.writerow(row)

    months = sorted({_month(s) for s in sessions})
    md = [
        "# Virgin retest — 21 Oct → 13 Nov 2026",
        "",
        f"Sessions: **{len(sessions)}** `{sessions}`.",
        "ES LVN skipped (done elsewhere). StackConsume fade skipped (IRT/level-OF, not this tape batch).",
        "",
        "Frozen specs only; Bookmap-parity fills + 0.25 pt/RT.",
        "",
        "## Headline",
        "",
        "| book | n | WR | net | avg | maxDD | days+ | long n/net | short n/net |",
        "|---|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for k, (st, _) in books.items():
        md.append(
            f"| {k} | {st['n']} | {st['wr']} | {st['net']:+.1f} | {st['avg']} | "
            f"{st['max_dd']:.1f} | {st['days_pos']}/{st['days']} | "
            f"{st['long_n']}/{st['long_net']} | {st['short_n']}/{st['short_net']} |"
        )

    md += [
        "",
        "## By month",
        "",
        "| month | days | " + " | ".join(books.keys()) + " |",
        "|---|---:|" + "|".join(["---:" ] * len(books)) + "|",
    ]
    for m in months:
        label = "Oct" if m == "10" else ("Nov" if m == "11" else m)
        cells = []
        for k, (st, _) in books.items():
            bm = st["by_month"].get(m, {})
            cells.append(f"{bm.get('net', 0):+.1f}")
        md.append(
            f"| {label} | {books['cfade'][0]['by_month'].get(m, {}).get('n_days', 0)} | "
            + " | ".join(cells) + " |"
        )

    md += [
        "",
        "### LST detail",
        f"- candidates={len(all_cand)} features={len(all_feat)}",
        f"- MOMENTUM_V1 fires={len(mom_rows)} (long={len(mom_long)}); PC_V1 fires={len(pc_rows)}",
        "",
        "## Charts",
        "",
        "![overlay](equity_overlay.svg)",
        "",
    ]
    for k in books:
        md += [f"![{k}](equity_{k}.svg)", ""]

    (OUT / "summary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    payload = {
        "sessions": sessions,
        "missing": missing,
        "no_depth": no_dep,
        "lst_candidates": len(all_cand),
        "lst_features": len(all_feat),
        "mom_fires": len(mom_rows),
        "pc_fires": len(pc_rows),
        "books": {
            k: {kk: vv for kk, vv in st.items() if kk not in ("path", "day")}
            for k, (st, _) in books.items()
        },
    }
    (OUT / "report.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"wrote {OUT / 'summary.md'}", flush=True)


if __name__ == "__main__":
    main()
