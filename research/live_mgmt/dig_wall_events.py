"""EXP-0102 dig: in-trade wall events on aligned live trades (IS by default).

For each trade, from the entry book snapshot:
  * support cluster = densest 5pt window 1-30pt behind entry (NQ and ES)
  * path cluster    = densest 5pt window 1-30pt ahead of entry (NQ)

Then, monitoring depth + tape while the baseline 12.5/30 trade is open:
  * collapse = cluster size falls below 50% of its entry size
  * break    = tape trades beyond the cluster far edge

Policies tested (paired vs baseline 12.5/30, 1-tick slip + 0.25 RT):
  extend_on_path_take   path cluster taken while open and inside TP -> TP 17.5
  exit_on_sup_collapse  NQ support collapse -> exit at market
  exit_on_sup_break     NQ support far-edge break -> exit (stop at far edge)
  exit_on_es_collapse   ES support collapse -> exit NQ at market
  exit_on_es_break      ES support far-edge break -> exit NQ at market

Usage: python -m research.live_mgmt.dig_wall_events --split IS
Writes data/features/live_mgmt/wall_events_<split>.parquet (one row / trade).
FORWARD is refused.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from research.config import load_config
from research.features.live_trade_context import _px_to_pts, _sort_trades
from research.irt_lvn.run_hold_break_of import load_depth_window_with_book
from research.live_mgmt.io_parquet import read_trades
from research.live_mgmt.paths import FEATURE_DIR as features_dir
from research.live_mgmt.policy_sim import replay_path
from research.live_mgmt.run_policies import _load_nq_tape

SEC = 1_000_000_000
WIN_TICKS = 20          # 5pt cluster
LO_T, HI_T = 4, 120     # 1pt .. 30pt in ticks
COLLAPSE_FRAC = 0.5


def best_cluster(book: dict, ref_tick: int, side: int, behind: bool):
    """Densest WIN_TICKS window; returns dict(near, far, lo_px, hi_px, total)."""
    arr = np.zeros(HI_T + 1)
    for p, s in book.items():
        d = side * (ref_tick - p) if behind else side * (p - ref_tick)
        if LO_T <= d <= HI_T and s > 0:
            arr[d] = s
    wins = np.array([arr[i:i + WIN_TICKS].sum() for i in range(LO_T, HI_T - WIN_TICKS + 2)])
    j = int(np.argmax(wins)) + LO_T
    near, far = j, j + WIN_TICKS - 1
    if behind:
        pxs = [ref_tick - side * d for d in (near, far)]
    else:
        pxs = [ref_tick + side * d for d in (near, far)]
    return {"near": near * 0.25, "far": far * 0.25,
            "lo": min(pxs), "hi": max(pxs), "total": float(wins[j - LO_T])}


def band_collapse_ns(depth, init_bids, init_asks, ens, band, want_bid, frac=COLLAPSE_FRAC):
    """First ts > ens where band size < frac * entry size; also entry size used."""
    if depth.num_rows == 0 or band["total"] <= 0:
        return None
    ts = depth.column("ts_ns").to_numpy().astype(np.int64)
    isb = depth.column("is_bid").to_numpy().astype(bool)
    px = depth.column("price_ticks").to_numpy().astype(np.int64)
    sz = depth.column("size").to_numpy().astype(np.int64)
    order = np.argsort(ts, kind="stable")
    ts, isb, px, sz = ts[order], isb[order], px[order], sz[order]
    bids, asks = dict(init_bids), dict(init_asks)
    in_band = (isb == want_bid) & (px >= band["lo"]) & (px <= band["hi"])
    cur = {}
    book0 = bids if want_bid else asks
    total = 0
    for p in range(band["lo"], band["hi"] + 1):
        v = int(book0.get(p, 0))
        if v > 0:
            cur[p] = v
            total += v
    if total <= 0:
        return None
    thresh = frac * total
    n = len(ts)
    for i in range(n):
        book = bids if isb[i] else asks
        p, s = int(px[i]), int(sz[i])
        if s <= 0:
            book.pop(p, None)
        else:
            book[p] = s
        if ts[i] <= ens:
            if in_band[i]:
                old = cur.get(p, 0)
                total += s - old if s > 0 else -old
                if s > 0:
                    cur[p] = s
                else:
                    cur.pop(p, None)
            continue
        if in_band[i]:
            old = cur.get(p, 0)
            total += s - old if s > 0 else -old
            if s > 0:
                cur[p] = s
            else:
                cur.pop(p, None)
            if total < thresh:
                return int(ts[i])
    return None


def first_break_ns(ts, px_pts, side, far_px_pts, behind):
    """First tape index where price trades beyond the far edge."""
    if behind:
        bad = np.where(side * (px_pts - far_px_pts) <= 0 if side > 0 else side * (px_pts - far_px_pts) <= 0)[0]
        # signed: for long support, break when px <= far; for short support (above), px >= far
        bad = np.where(px_pts <= far_px_pts)[0] if side > 0 else np.where(px_pts >= far_px_pts)[0]
    else:
        bad = np.where(px_pts >= far_px_pts)[0] if side > 0 else np.where(px_pts <= far_px_pts)[0]
    if behind:
        bad = np.where(px_pts <= far_px_pts)[0] if side > 0 else np.where(px_pts >= far_px_pts)[0]
    return int(ts[bad[0]]) if len(bad) else None, (int(bad[0]) if len(bad) else None)


def tape_price_at(ts, px, ns):
    i = int(np.searchsorted(ts, ns, side="right")) - 1
    return float(px[max(i, 0)]), max(i, 0)


def run(split: str) -> pd.DataFrame:
    pdir = Path(load_config()["parquet_dir"])
    trades = pd.read_parquet(features_dir / "trades.parquet")
    align = pd.read_parquet(features_dir / "alignment.parquet")
    m = trades.merge(align[align["aligned"]][["trade_seq", "session_id", "match_ts_ns"]], on="trade_seq")
    m = m[m["split"] == split].reset_index(drop=True)

    tape_cache, es_tape_cache = {}, {}

    def nq_tape(sid):
        if sid not in tape_cache:
            ts, px, _, _ = _load_nq_tape(sid)
            tape_cache[sid] = (ts, _px_to_pts(px))
        return tape_cache[sid]

    def es_tape(sid):
        if sid not in es_tape_cache:
            tbl = read_trades(sid, role="ES")
            if tbl.num_rows == 0:
                es_tape_cache[sid] = (np.array([], dtype=np.int64), np.array([]))
            else:
                ts, px, _, _ = _sort_trades(tbl)
                # ES tape price column is already in ticks (~29,766 = 7,441.5pt);
                # _px_to_ticks would divide by 0.25 a second time.
                es_tape_cache[sid] = (ts, px.astype(np.float64) * 0.25)
        return es_tape_cache[sid]

    rows = []
    for _, r in m.iterrows():
        sid, ens, side, entry = r["session_id"], int(r["match_ts_ns"]), int(r["side"]), float(r["entry_px"])
        et = int(round(entry / 0.25))
        ts, px = nq_tape(sid)
        base = replay_path(ts, px, ens, entry, side, tp_pts=12.5, sl_pts=30.0,
                           time_cap_sec=300.0, slip_ticks=1.0)
        i0 = int(np.searchsorted(ts, ens))
        exit_ns = ens + int(base.time_to_exit_sec * SEC) if np.isfinite(base.time_to_exit_sec) else ens + 300 * SEC
        # exact exit index scan (for event-before-exit checks we use time cap window)
        row = {"trade_seq": r["trade_seq"], "base_net": base.pnl_pts_net,
               "base_reason": base.exit_reason, "win": base.exit_reason == "tp"}

        for role, ref_px_pts, get_tape in (("NQ", entry, None),):
            win, ib, ia = load_depth_window_with_book(pdir, sid, role, (ens - 120 * SEC, ens + 300 * SEC))
            # entry snapshot
            from research.features.book_corridor import _replay_with_init
            snap = _replay_with_init(win, [ens], ib, ia)[ens]
            bids, asks = snap
            behind_book = bids if side > 0 else asks
            ahead_book = asks if side > 0 else bids
            sup = best_cluster(behind_book, et, side, behind=True)
            path = best_cluster(ahead_book, et, side, behind=False)
            row.update({"sup_near": sup["near"], "sup_far": sup["far"], "sup_total": sup["total"],
                        "path_near": path["near"], "path_far": path["far"], "path_total": path["total"]})
            sup_col = band_collapse_ns(win, ib, ia, ens, sup, want_bid=(side > 0))
            path_col = band_collapse_ns(win, ib, ia, ens, path, want_bid=(side < 0))
            row["sup_collapse_ns"] = sup_col if sup_col is not None else -1
            row["path_collapse_ns"] = path_col if path_col is not None else -1
            # breaks from tape (search from i0)
            sub_ts, sub_px = ts[i0:], px[i0:]
            bns, _ = first_break_ns(sub_ts, sub_px, side, sup["far"] if side > 0 else sup["far"], behind=True)
            # far edge in points: for long support far = entry - far_pts; short: entry + far_pts
            sup_far_px = entry - side * sup["far"]
            bns, _ = first_break_ns(sub_ts, sub_px, side, sup_far_px, behind=True)
            row["sup_break_ns"] = bns if bns is not None else -1
            path_far_px = entry + side * path["far"]
            pns, _ = first_break_ns(sub_ts, sub_px, side, path_far_px, behind=False)
            row["path_break_ns"] = pns if pns is not None else -1

        # ---- ES support ----
        ets, epx = es_tape(sid)
        row["es_ok"] = len(ets) > 0
        if len(ets):
            j = int(np.searchsorted(ets, ens, side="right")) - 1
            if j >= 0:
                es_entry = float(epx[j])
                es_et = int(round(es_entry / 0.25))
                win, ib, ia = load_depth_window_with_book(pdir, sid, "ES", (ens - 120 * SEC, ens + 300 * SEC))
                from research.features.book_corridor import _replay_with_init
                snap = _replay_with_init(win, [ens], ib, ia)[ens]
                ebids, easks = snap
                es_behind = ebids if side > 0 else easks
                es_sup = best_cluster(es_behind, es_et, side, behind=True)
                row.update({"es_sup_near": es_sup["near"], "es_sup_far": es_sup["far"], "es_sup_total": es_sup["total"]})
                es_col = band_collapse_ns(win, ib, ia, ens, es_sup, want_bid=(side > 0))
                row["es_sup_collapse_ns"] = es_col if es_col is not None else -1
                es_far_px = es_entry - side * es_sup["far"]
                sub_ts, sub_px = ets[j:], epx[j:]
                bns, _ = first_break_ns(sub_ts, sub_px, side, es_far_px, behind=True)
                row["es_sup_break_ns"] = bns if bns is not None else -1

        # ---- policies ----
        def open_at(ns):
            return ns is not None and ns > 0 and (ts[i0] <= ns) and _before_exit(ns)

        def _before_exit(ns):
            # trade still open: ns earlier than baseline exit time (approx via exit time)
            return (ns - ens) <= base.time_to_exit_sec * SEC + 1

        def exit_at(ns):
            p_at, _ = tape_price_at(ts, px, ns)
            return side * (p_at - entry) - 0.5  # 1-tick slip + 0.25 RT approx on pts scale

        # extend on path taken (wall inside TP only can be observed before TP)
        row["path_taken_ns"] = -1
        cands = [x for x in [row.get("path_collapse_ns", -1), row.get("path_break_ns", -1)] if x and x > 0]
        if cands:
            row["path_taken_ns"] = int(min(cands))
        if row["path_near"] < 12.5 and open_at(row["path_taken_ns"]):
            alt = replay_path(ts, px, ens, entry, side, tp_pts=17.5, sl_pts=30.0,
                              time_cap_sec=300.0, slip_ticks=1.0)
            row["extend_net"] = alt.pnl_pts_net
        else:
            row["extend_net"] = base.pnl_pts_net
        # exits
        row["exit_sup_collapse_net"] = exit_at(row["sup_collapse_ns"]) if open_at(row.get("sup_collapse_ns", -1)) else base.pnl_pts_net
        row["exit_es_collapse_net"] = exit_at(row["es_sup_collapse_ns"]) if open_at(row.get("es_sup_collapse_ns", -1)) else base.pnl_pts_net
        row["exit_es_break_net"] = exit_at(row["es_sup_break_ns"]) if open_at(row.get("es_sup_break_ns", -1)) else base.pnl_pts_net
        alt = replay_path(ts, px, ens, entry, side, tp_pts=12.5, sl_pts=float(row["sup_far"]),
                          time_cap_sec=300.0, slip_ticks=1.0)
        row["exit_sup_break_net"] = alt.pnl_pts_net
        rows.append(row)
        print(f"{r['trade_seq']} done base={base.pnl_pts_net:+.2f} {base.exit_reason}", flush=True)

    d = pd.DataFrame(rows)
    out = features_dir / f"wall_events_{split.lower()}.parquet"
    d.to_parquet(out)
    print(f"wrote {out} rows={len(d)}")
    return d


def summarise(d: pd.DataFrame):
    print("\n=== paired vs baseline (pts/trade over all trades) ===")
    for col in ["extend_net", "exit_sup_collapse_net", "exit_sup_break_net", "exit_es_collapse_net", "exit_es_break_net"]:
        diff = d[col] - d["base_net"]
        ch = diff[diff.abs() > 1e-9]
        se = diff.std(ddof=1) / np.sqrt(len(diff)) if len(diff) > 1 else np.nan
        print(f"{col:26s} mean {diff.mean():+.2f} se {se:.2f} | changed {len(ch)} better {(ch > 0).sum()} worse {(ch < 0).sum()} sum {ch.sum():+.1f}")
    print("\n=== event frequencies (while baseline trade open, approx) ===")
    print(d[["sup_near", "sup_far", "path_near", "path_far", "sup_total", "path_total"]].describe().T[["min", "50%", "max"]].round(2).to_string())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="IS")
    a = ap.parse_args()
    if a.split.upper() == "FORWARD":
        raise SystemExit("FORWARD is locked")
    df = run(a.split.upper())
    summarise(df)
