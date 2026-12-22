"""Calendar equity for frozen LST MOMENTUM_V1 / LONG-only / PC_V1.

Runs every clean session that has depth parquet (same CME-anchored RTH as
loaders via session_clock). Frozen brackets from RULE_SPEC_V1 /
virgin retest:

  Mom:  confirm, level SL, TP16, time-stop 60s
  PC:   confirm+5s fade, level SL, TP10, time-stop 60s

  .venv\\Scripts\\python.exe -m research.momentum_slice.run_lst_all_months_equity

Writes results/LST_ALL_MONTHS_EQUITY/{summary.md, daily.csv, report.json,
equity_*.svg, lst_features.csv, lst_candidates.csv}.
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pyarrow as pa

from research.backtest.mat_sim import MatSimConfig, TradeResult, simulate_session
from research.config import load_config
from research.correlated import cfade_family as F
from research.correlated import harness as H
from research.correlated.study_combined_book import _plot_equity
from research.mat_context.plot_0075_equity import _overlay, _path
from research.momentum_slice.backtest_v1 import level_sl
from research.momentum_slice.holdout import build_features, fade_label, write_csv
from research.momentum_slice.rules import enrich, is_momentum_v1, is_pc_v1
from research.momentum_slice.scan import scan_session
from research.run_cfade_all_months import _sid_chrono_key

OUT = Path("results/LST_ALL_MONTHS_EQUITY")
COMM = F.COMMISSION

MOM_VARIANT = dict(
    entry="confirm", fade=False, tp=16.0, sl_mode="level",
    fixed_sl=10.0, time_stop=60.0, trail=0.0,
)
PC_VARIANT = dict(
    entry="confirm_plus_5s", fade=True, tp=10.0, sl_mode="level",
    fixed_sl=10.0, time_stop=60.0, trail=0.0,
)

MONTH_NAMES = {
    "03": "Mar", "04": "Apr", "05": "May", "06": "Jun",
    "07": "Jul", "08": "Aug", "09": "Sep", "10": "Oct", "11": "Nov",
}


def _month(sid: str) -> str:
    return sid[2:4]


def _has_depth(pq: Path, sid: str) -> bool:
    p = pq / f"session_id={sid}" / "depth.parquet"
    return p.exists() and p.stat().st_size > 0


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


def _stats_trades(trades: list[TradeResult], sessions: list[str]) -> dict:
    day: dict[str, float] = defaultdict(float)
    for t in trades:
        day[t.session_id] += t.pnl - COMM
    path = _path(dict(day), sessions)
    # attach month for monthly tables
    for r, sid in zip(path, sessions):
        r["month"] = _month(sid)
    n = len(trades)
    wins = sum(1 for t in trades if (t.pnl - COMM) > 0)
    nets = [r["day_net"] for r in path]
    eq = [r["equity"] for r in path]
    pe = eq[-1] if eq else 0.0
    peak = dd = 0.0
    for e in eq:
        peak = max(peak, e)
        dd = max(dd, peak - e)
    by_m: dict[str, float] = defaultdict(float)
    for r in path:
        by_m[r["month"]] += r["day_net"]
    return {
        "n": n,
        "wr": round(wins / n, 3) if n else None,
        "net": round(pe, 2),
        "avg": round(pe / n, 2) if n else None,
        "max_dd": round(dd, 2),
        "days_pos": sum(1 for x in nets if x > 0),
        "days": len(sessions),
        "path": path,
        "by_month": {k: round(v, 2) for k, v in sorted(by_m.items())},
        "long_n": sum(1 for t in trades if t.side > 0),
        "short_n": sum(1 for t in trades if t.side < 0),
        "long_net": round(sum((t.pnl - COMM) for t in trades if t.side > 0), 2),
        "short_net": round(sum((t.pnl - COMM) for t in trades if t.side < 0), 2),
        "day": {s: day.get(s, 0.0) for s in sessions},
    }


def main() -> None:
    cfg = load_config()
    pq = Path(cfg["parquet_dir"])
    OUT.mkdir(parents=True, exist_ok=True)

    all_clean = sorted(F.clean_sessions(pq), key=_sid_chrono_key)
    sessions = [s for s in all_clean if _has_depth(pq, s)]
    skipped = [s for s in all_clean if s not in set(sessions)]
    print(
        f"Clean={len(all_clean)} with_depth={len(sessions)} "
        f"skipped_no_depth={len(skipped)}",
        flush=True,
    )
    if skipped:
        print(f"  no depth: {skipped}", flush=True)

    all_cand: list[dict] = []
    all_feat: list[dict] = []
    errors: list[str] = []

    for i, sid in enumerate(sessions, 1):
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
            msg = f"{sid}: {type(e).__name__}: {e}"
            errors.append(msg)
            print(f"  ERROR {msg}", flush=True)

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

    mom_trades = _run_lst(mom_rows, **MOM_VARIANT)
    mom_long_trades = _run_lst(mom_long, **MOM_VARIANT)
    pc_trades = _run_lst(pc_rows, **PC_VARIANT)

    books = {
        "momentum_v1": (
            _stats_trades(mom_trades, sessions),
            "LST MOMENTUM_V1 (confirm, levelSL, TP16, t60)",
        ),
        "momentum_v1_long": (
            _stats_trades(mom_long_trades, sessions),
            "LST MOMENTUM_V1 LONG-only",
        ),
        "pc_v1": (
            _stats_trades(pc_trades, sessions),
            "LST PC_V1 (fade+5s, levelSL, TP10, t60)",
        ),
    }

    for key, (st, title) in books.items():
        _plot_equity(st["path"], OUT / f"equity_{key}.svg", title)
        print(
            f"{key}: n={st['n']} wr={st['wr']} net={st['net']:+.1f} "
            f"maxDD={st['max_dd']:.1f} days+={st['days_pos']}/{st['days']}",
            flush=True,
        )

    _overlay(
        {k: books[k][0]["path"] for k in books},
        OUT / "equity_overlay.svg",
        "LST all months — Mom / LONG / PC",
    )

    with (OUT / "daily.csv").open("w", newline="", encoding="utf-8") as f:
        fields = ["session", "month"] + [f"{k}_net" for k in books] + [
            f"{k}_eq" for k in books
        ]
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
        "# LST all-months equity — MOMENTUM_V1 / LONG / PC_V1",
        "",
        f"Sessions with depth: **{len(sessions)}** (clean excl. no-depth "
        f"**{len(skipped)}**).",
        "Frozen RULE_SPEC_V1 brackets; Bookmap-parity fills + 0.25 pt/RT.",
        "RTH via CME-anchored `session_clock` (loaders).",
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
        "## By month (net pts)",
        "",
        "| month | days | " + " | ".join(books.keys()) + " |",
        "|---|---:|" + "|".join(["---:"] * len(books)) + "|",
    ]
    for m in months:
        days_m = sum(1 for s in sessions if _month(s) == m)
        cells = []
        for k, (st, _) in books.items():
            cells.append(f"{st['by_month'].get(m, 0):+.1f}")
        md.append(
            f"| {MONTH_NAMES.get(m, m)} | {days_m} | " + " | ".join(cells) + " |"
        )

    md += [
        "",
        "## Charts",
        "",
        "![overlay](equity_overlay.svg)",
        "",
    ]
    for k, (_, title) in books.items():
        md += [f"### {title}", "", f"![{k}](equity_{k}.svg)", ""]

    if errors:
        md += ["## Session errors", ""] + [f"- `{e}`" for e in errors] + [""]
    if skipped:
        md += [
            "## Skipped (no depth)",
            "",
            f"`{skipped}`",
            "",
        ]

    (OUT / "summary.md").write_text("\n".join(md), encoding="utf-8")
    report = {
        "n_sessions": len(sessions),
        "sessions": sessions,
        "skipped_no_depth": skipped,
        "errors": errors,
        "strategies": {
            k: {kk: vv for kk, vv in st.items() if kk not in ("path", "day")}
            for k, (st, _) in books.items()
        },
    }
    (OUT / "report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"wrote {OUT / 'summary.md'}", flush=True)


if __name__ == "__main__":
    main()
