"""NQ open clusters near round hundreds (…00) → first-touch reversal fade.

Replaces the LVN confluence with a **round-number** confluence: a large resting
NQ cluster (open snapshot, band12 export) whose price band sits within
``--round-near`` pts of a multiple of ``--round-step`` (default 100).

Two groups are always reported side by side:
  * NEAR  — clusters at a round number (the hypothesis)
  * FAR   — same size filter, NOT at a round number (control)
so any edge can be attributed to the round-number confluence rather than to
"large cluster at open" in general.

Anchor (``--anchor``): ``cluster`` centre | ``round`` number | ``outer`` (far wall
of cluster/round pair). Entry = anchor ∓ ``--offset`` (outside), fill requires the
resting side to be traded (same rule as the LVN bracket study).

    .venv\\Scripts\\python.exe -m research.irt_lvn.study_nq_round_cluster_fade
    .venv\\Scripts\\python.exe -m research.irt_lvn.study_nq_round_cluster_fade --sls 15 --tps 30,45 --offsets 4
"""
from __future__ import annotations

import argparse
import csv
import glob
from pathlib import Path
from typing import Any

import numpy as np

from research.config import ROOT, load_config
from research.correlated.harness import _prefer_single_feed
from research.irt_lvn.events import PTS_PER_TICK
from research.irt_lvn.load_irt import session_id_to_ymd
from research.irt_lvn.study_es_lvn_bracket_8_24 import (
    TRADE_FIELDS,
    _dedupe_same_entry,
    _fade,
    _flat_only,
    _hhmm_ns,
    _md_table,
    _open_mid,
    _parse_floats,
    _session_gate_hhmm,
)
from research.irt_lvn.study_es_lvn_vol_brackets import _pack
from research.run_experiment import _load_trades

MONTH_ORDER = ["apr", "may", "jun", "jul", "aug", "sep", "oct"]


def _load_clusters(pattern: str, min_size: float) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for f in sorted(glob.glob(pattern)):
        mo = Path(f).stem.split("_")[-1][:3]
        for r in csv.DictReader(open(f, encoding="utf-8")):
            if r["market"] != "NQ":
                continue
            size = float(r["size"])
            if size < min_size:
                continue
            out.append({
                "month": mo.upper(),
                "date": r["date"],
                "session_id": r["session_id"],
                "side": r["side"],
                "centre": float(r["centre_price"]),
                "lo": float(r["price_lo"]),
                "hi": float(r["price_hi"]),
                "size": size,
            })
    return out


def _round_info(lv: dict, step: float) -> tuple[float, float]:
    """(nearest round number to the cluster centre, distance band→round in pts)."""
    rn = round(lv["centre"] / step) * step
    if lv["lo"] <= rn <= lv["hi"]:
        return rn, 0.0
    return rn, min(abs(rn - lv["lo"]), abs(rn - lv["hi"]))


def _anchor(lv: dict, rn: float, mode: str) -> float:
    c = lv["centre"]
    if mode == "cluster":
        return c
    if mode == "round":
        return rn
    # outer: BID → lower of the pair, ASK → higher
    return min(c, rn) if lv["side"] == "BID" else max(c, rn)


def run(
    *, out_dir: Path, pattern: str, step: float, round_near: float, min_size: float,
    anchor: str, offsets: list[float], sls: list[float], tps: list[float],
    entry_until: str, eos: str, min_open_dist: float, flat_only: bool,
) -> None:
    cfg = load_config()
    pq_dir = Path(cfg["parquet_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)
    commission, exit_slip = 0.25, PTS_PER_TICK

    clusters = _load_clusters(pattern, min_size)
    for lv in clusters:
        lv["rn"], lv["rdist"] = _round_info(lv, step)
        lv["near"] = lv["rdist"] <= round_near
    n_near = sum(1 for lv in clusters if lv["near"])
    print(f"{len(clusters)} NQ clusters (size≥{min_size:g}); near-{step:g}s ≤{round_near:g}: "
          f"{n_near}, far: {len(clusters) - n_near}", flush=True)

    # Load each session tape once.
    tapes: dict[str, tuple] = {}
    for sid in sorted({lv["session_id"] for lv in clusters}):
        y, m, d = session_id_to_ymd(sid)
        snap_h, entry_h, eos_h = _session_gate_hhmm(y, m, d, entry_until, eos)
        snap_ns = _hhmm_ns(y, m, d, snap_h)
        entry_ns = _hhmm_ns(y, m, d, entry_h)
        eos_ns = _hhmm_ns(y, m, d, eos_h)
        tr = _prefer_single_feed(_load_trades(pq_dir, sid, "NQ"), pq_dir, sid, "NQ")
        ts = tr.column("ts_ns").to_numpy().astype(np.int64)
        px = tr.column("price").to_numpy().astype(np.float64) * PTS_PER_TICK
        buy = tr.column("is_buy_aggressor").to_numpy().astype(bool)
        o = np.argsort(ts, kind="stable")
        ts, px, buy = ts[o], px[o], buy[o]
        om = _open_mid(ts, px, snap_ns)
        msk = (ts >= snap_ns) & (ts < eos_ns)
        tapes[sid] = (ts[msk], px[msk], buy[msk], snap_ns, entry_ns, om)
    print(f"loaded {len(tapes)} NQ session tapes", flush=True)

    grid: list[dict[str, Any]] = []
    all_trades: list[dict[str, Any]] = []
    for off in offsets:
        for group in ("NEAR", "FAR"):
            lvls = [lv for lv in clusters if lv["near"] == (group == "NEAR")]
            for sl in sls:
                for tp in tps:
                    trades: list[dict[str, Any]] = []
                    for lv in lvls:
                        ts, px, buy, snap_ns, entry_ns, om = tapes[lv["session_id"]]
                        if om is None:
                            continue
                        lvl_px = _anchor(lv, lv["rn"], anchor)
                        if abs(lvl_px - om) < min_open_dist:
                            continue
                        entry = lvl_px - off if lv["side"] == "BID" else lvl_px + off
                        trd = _fade(
                            ts, px, side=lv["side"], entry=entry, tp=tp, sl=sl,
                            snap_ns=snap_ns, entry_until_ns=entry_ns,
                            exit_slip=exit_slip, commission=commission,
                            is_buy_aggressor=buy,
                        )
                        if trd is None:
                            continue
                        trades.append({
                            **trd, "date": lv["date"], "session_id": lv["session_id"],
                            "market": "NQ", "side": lv["side"], "centre": lv["centre"],
                            "size": lv["size"], "lvn_px": lv["rn"], "level_px": lvl_px,
                            "level_src": group, "level_mode": anchor, "open_mid": om,
                            "dist_open": abs(lvl_px - om), "entry": entry,
                            "bracket": f"{group}_off{off:g}_sl{sl:g}_tp{tp:g}",
                            "month": lv["month"],
                        })
                    trades = _dedupe_same_entry(trades)
                    if flat_only:
                        trades = _flat_only(trades)
                    p = _pack(trades)
                    by_mo: dict[str, float] = {}
                    for t in trades:
                        by_mo[t["month"]] = by_mo.get(t["month"], 0.0) + t["pnl_net"]
                    ex = {"tp": 0, "sl": 0, "endofsession": 0}
                    for t in trades:
                        ex[t["exit"]] = ex.get(t["exit"], 0) + 1
                    grid.append({
                        "group": group, "offset": off, "sl": sl, "tp": tp,
                        "rr": round(tp / sl, 2) if sl > 0 else None,
                        "n": p["n"], "wr": p["wr"], "net": p["net"], "avg": p["avg"],
                        "maxDD": p["maxDD"], "mo_pos": sum(1 for v in by_mo.values() if v > 0),
                        "mo_n": len(by_mo), "n_tp": ex["tp"], "n_sl": ex["sl"],
                        "n_eos": ex["endofsession"],
                    })
                    all_trades.extend(trades)
            print(f"  off={off:g} {group} done", flush=True)

    def _row(g: dict) -> list[str]:
        if g["n"] == 0:
            return [g["group"], f"{g['offset']:g}", f"{g['sl']:g}", f"{g['tp']:g}",
                    "0", "—", "—", "—", "—", "—", "—"]
        return [
            g["group"], f"{g['offset']:g}", f"{g['sl']:g}", f"{g['tp']:g}",
            str(g["n"]), f"{g['wr']:.0%}", f"{g['net']:+.0f}", f"{g['avg']:+.2f}",
            f"{g['mo_pos']}/{g['mo_n']}", f"{g['maxDD']:.0f}",
            f"{g['n_tp']}/{g['n_sl']}/{g['n_eos']}",
        ]

    hdr = ["grp", "off", "SL", "TP", "n", "WR", "net", "avg", "+mo", "maxDD", "tp/sl/eos"]
    lines = [
        "# NQ clusters near round hundreds — reversal fade",
        "",
        f"Clusters: NQ open snapshot (band12), size≥{min_size:g}, step {step:g}, "
        f"NEAR = band within {round_near:g} pts of a multiple of {step:g}. "
        f"Anchor `{anchor}`, first-touch fade, fills ≤{entry_until} UK, hold to {eos} UK, "
        f"min |level−open| {min_open_dist:g}, "
        f"{'flat-only' if flat_only else 'overlaps allowed'}, commission {commission}.",
        f"Clusters: {len(clusters)} · NEAR {n_near} · FAR {len(clusters) - n_near}.",
        "",
        "## Grid (sorted by group, then net)",
        "",
    ]
    for group in ("NEAR", "FAR"):
        rows = sorted((g for g in grid if g["group"] == group), key=lambda g: -g["net"])
        lines += [f"### {group}", "", *_md_table(hdr, [_row(g) for g in rows],
                                                 right=set(range(1, 10))), ""]

    # NEAR vs FAR paired per cell
    lines += ["## NEAR − FAR (avg pts/trade, same cell)", ""]
    pair_rows = []
    for off in offsets:
        for sl in sls:
            for tp in tps:
                a = next(g for g in grid if (g["group"], g["offset"], g["sl"], g["tp"]) == ("NEAR", off, sl, tp))
                b = next(g for g in grid if (g["group"], g["offset"], g["sl"], g["tp"]) == ("FAR", off, sl, tp))
                if a["n"] and b["n"]:
                    pair_rows.append([f"{off:g}", f"{sl:g}", f"{tp:g}", f"{a['avg']:+.2f}",
                                      f"{b['avg']:+.2f}", f"{a['avg'] - b['avg']:+.2f}"])
    lines += _md_table(["off", "SL", "TP", "NEAR avg", "FAR avg", "Δ"], pair_rows,
                       right={0, 1, 2, 3, 4, 5})
    lines.append("")

    (out_dir / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with (out_dir / "grid.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(grid[0].keys()))
        w.writeheader()
        w.writerows(grid)
    with (out_dir / "trades_ALL.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=TRADE_FIELDS, extrasaction="ignore")
        w.writeheader()
        for t in sorted(all_trades, key=lambda r: (r["bracket"], r["date"], r["t_entry_s"])):
            w.writerow(t)
    print("\n".join(lines))
    print(f"Wrote {out_dir / 'summary.md'}", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(ROOT / "results" / "NQ_ROUND100_FADE"))
    ap.add_argument("--glob", default=str(ROOT / "results" / "open_clusters_nq_band12_*2026.csv"))
    ap.add_argument("--round-step", type=float, default=100.0)
    ap.add_argument("--round-near", type=float, default=5.0, help="max pts from band to round number")
    ap.add_argument("--min-size", type=float, default=40.0)
    ap.add_argument("--anchor", choices=("cluster", "round", "outer"), default="cluster")
    ap.add_argument("--offsets", default="4")
    ap.add_argument("--sls", default="10,15,20,25,30")
    ap.add_argument("--tps", default="20,30,45,60,90")
    ap.add_argument("--entry-until", default="17:00")
    ap.add_argument("--eos", default="21:00")
    ap.add_argument("--min-open-dist", type=float, default=10.0)
    ap.add_argument("--allow-overlap", action="store_true")
    a = ap.parse_args()
    run(
        out_dir=Path(a.out), pattern=a.glob, step=a.round_step, round_near=a.round_near,
        min_size=a.min_size, anchor=a.anchor, offsets=_parse_floats(a.offsets),
        sls=_parse_floats(a.sls), tps=_parse_floats(a.tps), entry_until=a.entry_until,
        eos=a.eos, min_open_dist=a.min_open_dist, flat_only=not a.allow_overlap,
    )


if __name__ == "__main__":
    main()
