"""
Extract causal orderflow features for aligned live trades (EXP-0101).

Uses windowed depth/MBO streaming (same approach as irt_lvn.load_depth_window_with_book)
so full-session depth files are never loaded into RAM.

Usage:
  python -m research.live_mgmt.extract_features
  python -m research.live_mgmt.extract_features --max-trades 10
  python -m research.live_mgmt.extract_features --skip-mbo
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from research.config import load_config
from research.features.book_corridor import _replay_with_init
from research.features.live_trade_context import (
    PRE_OFFSETS_SEC,
    POST_OFFSETS_SEC,
    TOUCH_LEVELS_PTS,
    LiveTradeContextConfig,
    context_at_stamp,
    first_touch_ns,
    _px_to_pts,
    _sort_trades,
)
from research.irt_lvn.run_hold_break_of import load_depth_window_with_book, load_mbo_window
from research.live_mgmt.io_parquet import read_trades
from research.live_mgmt.paths import (
    alignment_parquet,
    checkpoints_parquet,
    ensure_dirs,
    features_parquet,
    trades_parquet,
)

SEC = 1_000_000_000
PRE_PAD_SEC = 120.0  # depth seed before earliest pre-offset
POST_PAD_SEC = 180.0


def _stamps_for_trade(entry_ns: int, ts, px_pts, entry_px, side) -> list[int]:
    stamps = [entry_ns + int(o * SEC) for o in PRE_OFFSETS_SEC]
    stamps += [entry_ns + int(o * SEC) for o in POST_OFFSETS_SEC]
    for lvl in TOUCH_LEVELS_PTS:
        tns = first_touch_ns(ts, px_pts, entry_ns, entry_px, side, lvl)
        if tns is not None:
            stamps.append(tns)
    return stamps


def extract_one(
    *,
    sid: str,
    entry_ns: int,
    entry_px: float,
    side: int,
    trades_nq: pa.Table,
    trades_es: pa.Table | None,
    parquet_dir: Path,
    skip_mbo: bool = False,
) -> tuple[dict, list[dict]]:
    ts, px_raw, _, _ = _sort_trades(trades_nq)
    px_pts = _px_to_pts(px_raw)
    stamps = _stamps_for_trade(entry_ns, ts, px_pts, entry_px, side)
    lo = min(stamps) - int(PRE_PAD_SEC * SEC)
    hi = max(stamps) + int(5 * SEC)

    depth_win, init_bids, init_asks = load_depth_window_with_book(
        parquet_dir, sid, "NQ", (lo, hi)
    )
    snaps = _replay_with_init(depth_win, stamps, init_bids, init_asks)

    mbo = None
    if not skip_mbo:
        mbo = load_mbo_window(parquet_dir, sid, "NQ", (lo, hi))

    cfg = LiveTradeContextConfig()
    entry_feat = context_at_stamp(
        depth=depth_win,
        trades=trades_nq,
        mbo=mbo,
        entry_ns=entry_ns,
        entry_px_pts=entry_px,
        side=side,
        stamp_ns=entry_ns,
        snaps=snaps,
        cfg=cfg,
        es_trades=trades_es,
    )
    pre = context_at_stamp(
        depth=depth_win,
        trades=trades_nq,
        mbo=mbo,
        entry_ns=entry_ns,
        entry_px_pts=entry_px,
        side=side,
        stamp_ns=entry_ns - 10 * SEC,
        snaps=snaps,
        cfg=cfg,
        es_trades=trades_es,
    )
    entry_feat["sup_persist_10s"] = (
        1.0
        if (
            np.isfinite(entry_feat.get("bc_sup_share", np.nan))
            and np.isfinite(pre.get("bc_sup_share", np.nan))
            and entry_feat.get("bc_sup_share", 0) >= 0.5
            and pre.get("bc_sup_share", 0) >= 0.5
        )
        else 0.0
    )

    checkpoints: list[dict] = []
    for off in PRE_OFFSETS_SEC + POST_OFFSETS_SEC:
        st = entry_ns + int(off * SEC)
        feat = context_at_stamp(
            depth=depth_win,
            trades=trades_nq,
            mbo=mbo,
            entry_ns=entry_ns,
            entry_px_pts=entry_px,
            side=side,
            stamp_ns=st,
            snaps=snaps,
            cfg=cfg,
            es_trades=trades_es,
        )
        feat["checkpoint"] = f"t{int(off):+d}s"
        e_sz = entry_feat.get("bc_sup_size", np.nan)
        c_sz = feat.get("bc_sup_size", np.nan)
        feat["sup_remain_ratio"] = (
            float(c_sz / e_sz)
            if np.isfinite(e_sz) and e_sz > 0 and np.isfinite(c_sz)
            else float("nan")
        )
        e_psz = entry_feat.get("bc_path_size", np.nan)
        c_psz = feat.get("bc_path_size", np.nan)
        feat["path_remain_ratio"] = (
            float(c_psz / e_psz)
            if np.isfinite(e_psz) and e_psz > 0 and np.isfinite(c_psz)
            else float("nan")
        )
        checkpoints.append(feat)

    for lvl in TOUCH_LEVELS_PTS:
        tns = first_touch_ns(ts, px_pts, entry_ns, entry_px, side, lvl)
        if tns is None:
            continue
        feat = context_at_stamp(
            depth=depth_win,
            trades=trades_nq,
            mbo=mbo,
            entry_ns=entry_ns,
            entry_px_pts=entry_px,
            side=side,
            stamp_ns=tns,
            snaps=snaps,
            cfg=cfg,
            es_trades=trades_es,
        )
        feat["checkpoint"] = f"touch_{lvl:+.0f}"
        checkpoints.append(feat)

    return entry_feat, checkpoints


def run(max_trades: int | None = None, skip_mbo: bool = False) -> dict:
    ensure_dirs()
    cfg = load_config()
    parquet_dir = Path(cfg["parquet_dir"])
    trades = pq.read_table(trades_parquet()).to_pandas()
    align = pq.read_table(alignment_parquet()).to_pandas()
    aligned = align[align["aligned"]].copy()
    merged = trades.merge(
        aligned[
            [
                "trade_seq",
                "session_id",
                "match_ts_ns",
                "entry_ns",
                "tz_mode",
                "has_depth",
                "has_mbo",
            ]
        ],
        on="trade_seq",
        how="inner",
    )
    if max_trades is not None:
        merged = merged.head(max_trades)

    feat_rows = []
    cp_rows = []
    tape_cache: dict[str, tuple] = {}
    n = len(merged)
    for i, (_, tr) in enumerate(merged.iterrows(), 1):
        sid = tr["session_id"]
        print(f"[{i}/{n}] trade_seq={tr['trade_seq']} session={sid}", flush=True)
        if sid not in tape_cache:
            tape_cache[sid] = (read_trades(sid, "NQ"), read_trades(sid, "ES"))
        nq, es = tape_cache[sid]
        if nq is None or nq.num_rows == 0:
            feat_rows.append(
                {
                    "trade_seq": int(tr["trade_seq"]),
                    "split": tr["split"],
                    "error": "empty_nq_tape",
                }
            )
            continue
        entry_ns = int(
            tr["match_ts_ns"] if pd.notna(tr["match_ts_ns"]) else tr["entry_ns"]
        )
        side = int(tr["side"])
        entry_px = float(tr["entry_px"])
        try:
            entry_feat, cps = extract_one(
                sid=sid,
                entry_ns=entry_ns,
                entry_px=entry_px,
                side=side,
                trades_nq=nq,
                trades_es=es,
                parquet_dir=parquet_dir,
                skip_mbo=skip_mbo or not bool(tr.get("has_mbo", True)),
            )
        except Exception as e:
            print(f"  ERROR {type(e).__name__}: {e}", flush=True)
            feat_rows.append(
                {
                    "trade_seq": int(tr["trade_seq"]),
                    "split": tr["split"],
                    "error": f"{type(e).__name__}:{e}",
                }
            )
            continue
        row = {
            "trade_seq": int(tr["trade_seq"]),
            "source_trade_id": tr.get("source_trade_id"),
            "split": tr["split"],
            "side": side,
            "entry_px": entry_px,
            "entry_ns": entry_ns,
            "session_id": sid,
            "symbol": tr["symbol"],
            "entry_date": tr["entry_date"],
        }
        row.update(entry_feat)
        feat_rows.append(row)
        for cp in cps:
            cp_row = {
                "trade_seq": int(tr["trade_seq"]),
                "split": tr["split"],
                "side": side,
                "session_id": sid,
            }
            cp_row.update(cp)
            cp_rows.append(cp_row)

    feat_df = pd.DataFrame(feat_rows)
    cp_df = pd.DataFrame(cp_rows)
    if not feat_df.empty:
        pq.write_table(
            pa.Table.from_pandas(feat_df, preserve_index=False),
            features_parquet(),
            compression="zstd",
        )
    if not cp_df.empty:
        pq.write_table(
            pa.Table.from_pandas(cp_df, preserve_index=False),
            checkpoints_parquet(),
            compression="zstd",
        )
    summary = {
        "n_features": len(feat_df),
        "n_checkpoints": len(cp_df),
        "n_errors": int(feat_df["error"].notna().sum())
        if "error" in feat_df.columns
        else 0,
        "features_path": str(features_parquet()),
        "checkpoints_path": str(checkpoints_parquet()),
        "by_split": feat_df["split"].value_counts().to_dict() if len(feat_df) else {},
    }
    print(json.dumps(summary, indent=2, default=str))
    return summary


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--max-trades", type=int, default=None)
    p.add_argument("--skip-mbo", action="store_true")
    args = p.parse_args(argv)
    run(max_trades=args.max_trades, skip_mbo=args.skip_mbo)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
