"""Unit tests for live_trade_context causality / corridor wiring.

Run: python -m research.features.test_live_trade_context
"""
from __future__ import annotations

import numpy as np
import pyarrow as pa

from research.features.live_trade_context import (
    context_at_stamp,
    extract_trade_features,
    first_touch_ns,
    window_delta,
)

SEC = 1_000_000_000


def _trades(rows):
    return pa.table(
        {
            "ts_ns": pa.array([r[0] for r in rows], type=pa.int64()),
            "price": pa.array([r[1] for r in rows], type=pa.float64()),
            "size": pa.array([r[2] for r in rows], type=pa.int32()),
            "is_buy_aggressor": pa.array([r[3] for r in rows], type=pa.bool_()),
            "role": pa.array(["NQ"] * len(rows), type=pa.string()),
            "symbol": pa.array(["NQZ6"] * len(rows), type=pa.string()),
            "alias": pa.array([""] * len(rows), type=pa.string()),
            "aggressor_order_id": pa.array([""] * len(rows), type=pa.string()),
            "is_exec_start": pa.array([True] * len(rows), type=pa.bool_()),
            "is_exec_end": pa.array([True] * len(rows), type=pa.bool_()),
            "session_id": pa.array(["010126"] * len(rows), type=pa.string()),
        }
    )


def _depth(rows):
    # rows: ts, is_bid, price_ticks, size
    return pa.table(
        {
            "ts_ns": pa.array([r[0] for r in rows], type=pa.int64()),
            "is_bid": pa.array([r[1] for r in rows], type=pa.bool_()),
            "price_ticks": pa.array([r[2] for r in rows], type=pa.int32()),
            "size": pa.array([r[3] for r in rows], type=pa.int32()),
            "role": pa.array(["NQ"] * len(rows), type=pa.string()),
            "symbol": pa.array(["NQZ6"] * len(rows), type=pa.string()),
            "alias": pa.array([""] * len(rows), type=pa.string()),
            "session_id": pa.array(["010126"] * len(rows), type=pa.string()),
        }
    )


def test_window_delta():
    t0 = 1_000 * SEC
    rows = [
        (t0 - 5 * SEC, 100.0, 10, True),
        (t0 - 3 * SEC, 100.25, 20, False),
        (t0 - 1 * SEC, 100.5, 5, True),
        (t0 + 1 * SEC, 101.0, 100, True),  # after stamp — must be ignored
    ]
    tr = _trades(rows)
    ts = tr.column("ts_ns").to_numpy()
    sz = tr.column("size").to_numpy().astype(float)
    buy = tr.column("is_buy_aggressor").to_numpy()
    d = window_delta(ts, sz, buy, t0, 10.0)
    assert d["buy_vol"] == 15.0
    assert d["sell_vol"] == 20.0
    assert d["delta"] == -5.0
    print("PASS window_delta")


def test_first_touch():
    t0 = 1_000 * SEC
    rows = [
        (t0, 100.0, 1, True),
        (t0 + 1 * SEC, 102.0, 1, True),
        (t0 + 2 * SEC, 104.5, 1, True),
    ]
    tr = _trades(rows)
    ts = tr.column("ts_ns").to_numpy()
    px = tr.column("price").to_numpy()
    hit = first_touch_ns(ts, px, t0, 100.0, +1, 4.0)
    assert hit == t0 + 2 * SEC
    print("PASS first_touch")


def test_truncation_causality():
    """Features at stamp must be identical when future data is truncated."""
    t0 = 5_000 * SEC
    entry_px = 25000.0
    entry_ticks = int(round(entry_px / 0.25))
    # Depth: support stack below entry
    depth_rows = [
        (t0 - 60 * SEC, True, entry_ticks - 20, 200),
        (t0 - 60 * SEC, True, entry_ticks - 16, 180),
        (t0 - 60 * SEC, True, entry_ticks - 12, 50),
        (t0 - 60 * SEC, False, entry_ticks + 8, 40),
        (t0 - 60 * SEC, False, entry_ticks + 40, 30),
        # Future depth change that must not affect stamp
        (t0 + 30 * SEC, True, entry_ticks - 20, 1),
    ]
    trade_rows = [
        (t0 - 20 * SEC, entry_px - 1.0, 10, False),
        (t0 - 5 * SEC, entry_px - 0.5, 15, True),
        (t0, entry_px, 5, True),
        (t0 + 10 * SEC, entry_px + 5.0, 50, True),
    ]
    depth_full = _depth(depth_rows)
    trades_full = _trades(trade_rows)
    # Truncate after stamp
    d_ts = depth_full.column("ts_ns").to_numpy()
    t_ts = trades_full.column("ts_ns").to_numpy()
    depth_cut = depth_full.take(np.where(d_ts <= t0)[0])
    trades_cut = trades_full.take(np.where(t_ts <= t0)[0])

    full = context_at_stamp(
        depth=depth_full,
        trades=trades_full,
        mbo=None,
        entry_ns=t0,
        entry_px_pts=entry_px,
        side=+1,
        stamp_ns=t0,
    )
    cut = context_at_stamp(
        depth=depth_cut,
        trades=trades_cut,
        mbo=None,
        entry_ns=t0,
        entry_px_pts=entry_px,
        side=+1,
        stamp_ns=t0,
    )
    for key in ("aligned_delta_10s", "bc_sup_size", "bc_path_size", "delta_10s"):
        a, b = full.get(key), cut.get(key)
        if a is None and b is None:
            continue
        if isinstance(a, float) and isinstance(b, float):
            if np.isnan(a) and np.isnan(b):
                continue
            assert abs(a - b) < 1e-9, (key, a, b)
        else:
            assert a == b, (key, a, b)
    print("PASS truncation_causality")


def test_extract_smoke():
    t0 = 5_000 * SEC
    entry_px = 25000.0
    entry_ticks = int(round(entry_px / 0.25))
    depth = _depth(
        [
            (t0 - 30 * SEC, True, entry_ticks - 16, 200),
            (t0 - 30 * SEC, True, entry_ticks - 12, 180),
            (t0 - 30 * SEC, False, entry_ticks + 40, 100),
            (t0 - 30 * SEC, False, entry_ticks + 44, 90),
        ]
    )
    trades = _trades(
        [
            (t0 - 10 * SEC, entry_px - 1, 10, True),
            (t0, entry_px, 5, True),
            (t0 + 3 * SEC, entry_px + 2, 8, True),
            (t0 + 9 * SEC, entry_px + 8.5, 12, True),
        ]
    )
    entry, cps = extract_trade_features(
        depth=depth,
        trades=trades,
        mbo=None,
        entry_ns=t0,
        entry_px_pts=entry_px,
        side=+1,
    )
    assert "bc_ready" in entry or "aligned_delta_10s" in entry
    assert any(c["checkpoint"] == "t+2s" for c in cps)
    print("PASS extract_smoke")


def test_policy_baseline_unit():
    from research.live_mgmt.policy_sim import baseline_race, SimConfig

    t0 = 1000 * SEC
    ts = np.array([t0, t0 + SEC, t0 + 2 * SEC, t0 + 3 * SEC], dtype=np.int64)
    # Long: rises 13 pts then falls — should hit 12.5 TP
    px = np.array([100.0, 105.0, 113.0, 90.0], dtype=np.float64)
    r = baseline_race(ts, px, t0, 100.0, +1, SimConfig(slip_ticks=0.0, commission_pts_rt=0.0))
    assert r.hit_tp, r
    assert abs(r.pnl_pts_gross - 12.5) < 1e-9
    print("PASS policy_baseline_unit")


if __name__ == "__main__":
    test_window_delta()
    test_first_touch()
    test_truncation_causality()
    test_extract_smoke()
    test_policy_baseline_unit()
    print("ALL PASS")
