"""
Run baseline + P1–P6 on aligned trades; write policy_results.parquet.

Usage:
  python -m research.live_mgmt.run_policies
"""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from research.features.live_trade_context import _px_to_pts, _sort_trades
from research.live_mgmt.paths import (
    alignment_parquet,
    checkpoints_parquet,
    ensure_dirs,
    features_parquet,
    policy_results_parquet,
    trades_parquet,
)
from research.live_mgmt.policy_sim import (
    SimConfig,
    baseline_race,
    label_excursions,
    policy_p1_tp_to_wall,
    policy_p2_structural_stop,
    policy_p3_momentum_runner,
    policy_p4_early_failure,
    policy_p5_scale_up,
    policy_p6_giveback_trail,
)
from research.live_mgmt.session_map import session_paths


def _load_nq_tape(sid: str):
    from research.live_mgmt.io_parquet import read_trades

    tbl = read_trades(sid, role="NQ")
    if tbl.num_rows == 0:
        return None
    return _sort_trades(tbl)


def _cp_lookup(cp_df: pd.DataFrame, trade_seq: int, name: str) -> dict:
    if cp_df is None or cp_df.empty:
        return {}
    sub = cp_df[(cp_df["trade_seq"] == trade_seq) & (cp_df["checkpoint"] == name)]
    if sub.empty:
        return {}
    return sub.iloc[0].to_dict()


def run(slip_ticks: float = 1.0) -> dict:
    ensure_dirs()
    trades = pq.read_table(trades_parquet()).to_pandas()
    align = pq.read_table(alignment_parquet()).to_pandas()
    feats = (
        pq.read_table(features_parquet()).to_pandas()
        if features_parquet().exists()
        else pd.DataFrame()
    )
    cps = (
        pq.read_table(checkpoints_parquet()).to_pandas()
        if checkpoints_parquet().exists()
        else pd.DataFrame()
    )
    aligned = align[align["aligned"]].copy()
    merged = trades.merge(
        aligned[["trade_seq", "session_id", "match_ts_ns", "entry_ns"]],
        on="trade_seq",
        how="inner",
    )
    if not feats.empty:
        merged = merged.merge(
            feats,
            on="trade_seq",
            how="left",
            suffixes=("", "_feat"),
        )

    cfg = SimConfig(slip_ticks=slip_ticks)
    cfg0 = SimConfig(slip_ticks=0.0)
    rows = []
    tape_cache: dict = {}

    for _, tr in merged.iterrows():
        # Skip FORWARD outcome summaries? Plan says simulate all but lockbox
        # outcomes of FORWARD are not opened until freeze. We still compute
        # for completeness and tag split; notebook must not read FORWARD until freeze.
        sid = tr["session_id"]
        if sid not in tape_cache:
            tape_cache[sid] = _load_nq_tape(sid)
        tape = tape_cache[sid]
        if tape is None:
            continue
        ts, px_raw, _, _ = tape
        px_pts = _px_to_pts(px_raw)
        entry_ns = int(tr["match_ts_ns"] if pd.notna(tr.get("match_ts_ns")) else tr["entry_ns"])
        entry_px = float(tr["entry_px"])
        side = int(tr["side"])
        labels = label_excursions(ts, px_pts, entry_ns, entry_px, side)

        path_dist = float(tr["bc_path_dist_pts"]) if "bc_path_dist_pts" in tr and pd.notna(tr.get("bc_path_dist_pts")) else float("nan")
        sup_dist = float(tr["bc_sup_dist_pts"]) if "bc_sup_dist_pts" in tr and pd.notna(tr.get("bc_sup_dist_pts")) else float("nan")
        cp2 = _cp_lookup(cps, int(tr["trade_seq"]), "t+2s")
        cp8 = _cp_lookup(cps, int(tr["trade_seq"]), "touch_+8")
        if not cp8:
            cp8 = _cp_lookup(cps, int(tr["trade_seq"]), "t+10s")
        remain = float(cp2.get("sup_remain_ratio", float("nan")))
        path_remain = float(cp2.get("path_remain_ratio", float("nan")))
        path_consumed = np.isfinite(path_remain) and path_remain < 0.7
        aligned_d = float(cp8.get("aligned_delta_10s", float("nan")))
        es_d = float(cp8.get("es_aligned_delta_10s", float("nan")))
        es_confirm = np.isfinite(es_d) and es_d > 0
        path_clear = not (
            np.isfinite(path_dist) and path_dist < 12.5 and not path_consumed
        )
        opposing = (
            np.isfinite(path_remain)
            and path_remain > 0.9
            and np.isfinite(aligned_d)
            and aligned_d < 0
        )
        cp5 = _cp_lookup(cps, int(tr["trade_seq"]), "t+5s")
        mae5 = float(cp5.get("mae_so_far", float("nan")))
        support_intact = bool(tr.get("bc_support_only", 0) == 1) if "bc_support_only" in tr else False
        against_delta = float(tr.get("aligned_delta_10s", float("nan"))) if "aligned_delta_10s" in tr else float("nan")

        policies = {
            "baseline": baseline_race(ts, px_pts, entry_ns, entry_px, side, cfg),
            "baseline_0slip": baseline_race(ts, px_pts, entry_ns, entry_px, side, cfg0),
            "P1": policy_p1_tp_to_wall(
                ts, px_pts, entry_ns, entry_px, side,
                path_dist_pts=path_dist, path_consumed=path_consumed, cfg=cfg,
            ),
            "P2": policy_p2_structural_stop(
                ts, px_pts, entry_ns, entry_px, side,
                sup_dist_pts=sup_dist, remain_ratio_at_2s=remain, cfg=cfg,
            ),
            "P3": policy_p3_momentum_runner(
                ts, px_pts, entry_ns, entry_px, side,
                aligned_delta_at_8=aligned_d, path_clear=path_clear,
                es_confirm=es_confirm, opposing_absorb=opposing, cfg=cfg,
            ),
            "P4": policy_p4_early_failure(
                ts, px_pts, entry_ns, entry_px, side,
                against_delta=against_delta, cfg=cfg,
            ),
            "P5": policy_p5_scale_up(
                ts, px_pts, entry_ns, entry_px, side,
                mae_5s=mae5, aligned_delta=float(tr.get("aligned_delta_10s", float("nan"))) if "aligned_delta_10s" in tr else float("nan"),
                support_intact=support_intact, cfg=cfg,
            ),
            "P6": policy_p6_giveback_trail(
                ts, px_pts, entry_ns, entry_px, side, cfg=cfg,
            ),
        }
        for name, res in policies.items():
            rows.append(
                {
                    "trade_seq": int(tr["trade_seq"]),
                    "split": tr["split"],
                    "side": side,
                    "entry_date": tr["entry_date"],
                    "session_id": sid,
                    "policy": name,
                    "exit_reason": res.exit_reason,
                    "pnl_pts_gross": res.pnl_pts_gross,
                    "pnl_pts_net": res.pnl_pts_net,
                    "mfe": res.mfe,
                    "mae": res.mae,
                    "time_to_exit_sec": res.time_to_exit_sec,
                    "hit_tp": res.hit_tp,
                    "hit_sl": res.hit_sl,
                    "tp_used": res.tp_used,
                    "sl_used": res.sl_used,
                    "scaled": bool(res.extras.get("scaled")) if res.extras else False,
                    **labels,
                }
            )

    out = pd.DataFrame(rows)
    pq.write_table(
        pa.Table.from_pandas(out, preserve_index=False),
        policy_results_parquet(),
        compression="zstd",
    )
    summary = {
        "n_rows": len(out),
        "n_trades": int(out["trade_seq"].nunique()) if len(out) else 0,
        "path": str(policy_results_parquet()),
    }
    print(json.dumps(summary, indent=2))
    return summary


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--slip-ticks", type=float, default=1.0)
    args = p.parse_args(argv)
    run(slip_ticks=args.slip_ticks)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
