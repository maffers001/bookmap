"""Tests for whole-hundred trapped-reclaim features (H101 / EXP-0103).

Run: python -m research.features.test_whole_hundred
"""
from __future__ import annotations

import sys

import numpy as np
import pyarrow as pa

from research.features.whole_hundred import (
    WholeHundredConfig,
    annotate_whole_hundred,
    breach_since_cross,
    find_crossing,
    nearest_level,
)


def _trades(ts, prices_pts, sizes=None) -> pa.Table:
    ticks = [int(round(p / 0.25)) for p in prices_pts]
    if sizes is None:
        sizes = [1] * len(ts)
    return pa.table({
        "ts_ns": np.asarray(ts, dtype=np.int64),
        "price": np.asarray(ticks, dtype=np.int64),
        "size": np.asarray(sizes, dtype=np.float64),
        "is_buy_aggressor": np.asarray([True] * len(ts), dtype=bool),
    })


def _ev(ts, sides) -> pa.Table:
    return pa.table({
        "event_ts_ns": np.asarray(ts, dtype=np.int64),
        "side": np.asarray(sides, dtype=np.int8),
    })


def test_nearest_level() -> None:
    assert nearest_level(26947.0) == 26900.0
    assert nearest_level(26951.0) == 27000.0
    assert nearest_level(27000.0) == 27000.0
    assert nearest_level(26947.0, offset=50.0) == 26950.0
    assert nearest_level(26980.0, offset=50.0) == 26950.0
    print("PASS nearest_level")


def test_find_crossing_up() -> None:
    # Cross 27000 up at t=30; reclaim down at t=50 — require up-pierce
    ts = np.asarray([10, 20, 30, 40, 50], dtype=np.int64) * 1_000_000_000
    px = np.asarray([26990.0, 26995.0, 27005.0, 27010.0, 26998.0])
    idx, d, cts = find_crossing(
        ts, px, int(ts[4]), 27000.0, window_sec=120.0, require_dir=1
    )
    assert d == 1 and idx == 2, (idx, d, cts)
    print("PASS find_crossing up")


def test_find_crossing_down() -> None:
    ts = np.asarray([10, 20, 30, 40], dtype=np.int64) * 1_000_000_000
    px = np.asarray([27010.0, 27005.0, 26995.0, 27002.0])
    idx, d, _ = find_crossing(
        ts, px, int(ts[3]), 27000.0, window_sec=120.0, require_dir=-1
    )
    assert d == -1 and idx == 2, (idx, d)
    print("PASS find_crossing down")


def test_breach_since_cross() -> None:
    px = np.asarray([26995.0, 27005.0, 27018.0, 26998.0])
    b = breach_since_cross(px, 1, 3, 27000.0, 1)
    assert abs(b - 18.0) < 1e-9
    px2 = np.asarray([27005.0, 26995.0, 26980.0, 27001.0])
    b2 = breach_since_cross(px2, 1, 3, 27000.0, -1)
    assert abs(b2 - 20.0) < 1e-9
    print("PASS breach_since_cross")


def test_short_reclaim_arm_a() -> None:
    """Up-pierce 27000 by 12 pts, reclaim below → short keep_A in downtrend.

    Build enough 1-min bars for SMA50: declining closes, then the pierce.
    """
    # 60 completed minutes declining into 26980, then pierce/reclaim prints
    base = 1_700_000_000_000_000_000  # arbitrary epoch ns
    minute = 60_000_000_000
    ts_list: list[int] = []
    px_list: list[float] = []
    # 55 minutes of declining closes (need ≥50 for SMA50)
    for m in range(55):
        t0 = base + m * minute
        # one print per minute near the close
        close = 27200.0 - m * 4.0  # steadily down
        ts_list.append(t0 + 30_000_000_000)
        px_list.append(close)
    # Final approach: climb into 27000, pierce to 27012, reclaim to 26998
    t_cross = base + 55 * minute + 10_000_000_000
    t_peak = t_cross + 2_000_000_000
    t_reclaim = t_peak + 3_000_000_000
    t_stamp = t_reclaim + 1_000_000_000
    ts_list += [t_cross - 1_000_000_000, t_cross, t_peak, t_reclaim]
    px_list += [26990.0, 27005.0, 27012.0, 26998.0]
    trades = _trades(ts_list, px_list)
    ev = _ev([t_stamp], [-1])  # short
    out = annotate_whole_hundred(ev, trades, cfg=WholeHundredConfig())
    assert out.column("wh_cross_dir")[0].as_py() == 1
    assert abs(out.column("wh_breach_pts")[0].as_py() - 12.0) < 1e-6
    assert out.column("wh_reclaimed")[0].as_py() == 1
    assert out.column("wh_keep_A")[0].as_py() == 1, (
        f"expected keep_A; trend={out.column('wh_trend_sma50')[0].as_py()} "
        f"dist={out.column('wh_dist')[0].as_py()} "
        f"still={out.column('wh_still_beyond')[0].as_py()}"
    )
    assert out.column("wh_keep_D")[0].as_py() == 0
    print("PASS short reclaim arm A")


def test_still_beyond_arm_d() -> None:
    """Pierce to 27012 then sit at 27003 (still beyond, in band) → keep_D."""
    base = 1_700_000_000_000_000_000
    minute = 60_000_000_000
    ts_list: list[int] = []
    px_list: list[float] = []
    for m in range(55):
        t0 = base + m * minute
        close = 27200.0 - m * 4.0
        ts_list.append(t0 + 30_000_000_000)
        px_list.append(close)
    t_cross = base + 55 * minute + 10_000_000_000
    t_peak = t_cross + 2_000_000_000
    t_hold = t_peak + 1_000_000_000
    t_stamp = t_hold + 1_000_000_000
    ts_list += [t_cross - 1_000_000_000, t_cross, t_peak, t_hold]
    px_list += [26990.0, 27005.0, 27012.0, 27003.0]  # still beyond, dist=3 ≤5
    trades = _trades(ts_list, px_list)
    ev = _ev([t_stamp], [-1])
    out = annotate_whole_hundred(ev, trades, cfg=WholeHundredConfig())
    assert out.column("wh_still_beyond")[0].as_py() == 1
    assert out.column("wh_reclaimed")[0].as_py() == 0
    assert out.column("wh_keep_A")[0].as_py() == 0
    assert out.column("wh_keep_D")[0].as_py() == 1, (
        f"dist={out.column('wh_dist')[0].as_py()} "
        f"trend={out.column('wh_trend_sma50')[0].as_py()} "
        f"breach={out.column('wh_breach_pts')[0].as_py()}"
    )
    print("PASS still-beyond arm D")


def test_long_mirror() -> None:
    """Down-pierce + reclaim above → long keep_A in uptrend."""
    base = 1_700_000_000_000_000_000
    minute = 60_000_000_000
    ts_list: list[int] = []
    px_list: list[float] = []
    for m in range(55):
        t0 = base + m * minute
        close = 26800.0 + m * 4.0  # rising
        ts_list.append(t0 + 30_000_000_000)
        px_list.append(close)
    t_cross = base + 55 * minute + 10_000_000_000
    t_trough = t_cross + 2_000_000_000
    t_reclaim = t_trough + 3_000_000_000
    t_stamp = t_reclaim + 1_000_000_000
    ts_list += [t_cross - 1_000_000_000, t_cross, t_trough, t_reclaim]
    px_list += [27010.0, 26995.0, 26988.0, 27002.0]
    trades = _trades(ts_list, px_list)
    ev = _ev([t_stamp], [1])
    out = annotate_whole_hundred(ev, trades, cfg=WholeHundredConfig())
    assert out.column("wh_cross_dir")[0].as_py() == -1
    assert out.column("wh_reclaimed")[0].as_py() == 1
    assert out.column("wh_keep_A")[0].as_py() == 1, (
        f"trend={out.column('wh_trend_sma50')[0].as_py()} "
        f"breach={out.column('wh_breach_pts')[0].as_py()} "
        f"dist={out.column('wh_dist')[0].as_py()}"
    )
    print("PASS long mirror")


def test_at_level_reclaimed() -> None:
    """Exact-at-L after up-pierce counts as reclaimed."""
    base = 1_700_000_000_000_000_000
    minute = 60_000_000_000
    ts_list: list[int] = []
    px_list: list[float] = []
    for m in range(55):
        ts_list.append(base + m * minute + 30_000_000_000)
        px_list.append(27200.0 - m * 4.0)
    t_cross = base + 55 * minute + 10_000_000_000
    t_stamp = t_cross + 5_000_000_000
    ts_list += [t_cross - 1_000_000_000, t_cross, t_stamp]
    px_list += [26990.0, 27008.0, 27000.0]
    trades = _trades(ts_list, px_list)
    ev = _ev([t_stamp], [-1])
    out = annotate_whole_hundred(ev, trades)
    assert out.column("wh_reclaimed")[0].as_py() == 1
    assert out.column("wh_still_beyond")[0].as_py() == 0
    print("PASS at-level reclaimed")


def test_no_cross_in_window() -> None:
    base = 1_700_000_000_000_000_000
    ts = [base + i * 1_000_000_000 for i in range(10)]
    px = [26950.0 + i for i in range(10)]  # never crosses 27000
    trades = _trades(ts, px)
    ev = _ev([ts[-1]], [-1])
    out = annotate_whole_hundred(ev, trades)
    assert out.column("wh_cross_dir")[0].as_py() == 0
    assert out.column("wh_keep_A")[0].as_py() == 0
    print("PASS no-cross-in-window")


def test_proximity_only_arm_c() -> None:
    """In band + trend aligned, no cross → keep_C, not A."""
    base = 1_700_000_000_000_000_000
    minute = 60_000_000_000
    ts_list: list[int] = []
    px_list: list[float] = []
    for m in range(55):
        ts_list.append(base + m * minute + 30_000_000_000)
        px_list.append(27200.0 - m * 4.0)
    # Stay just below 27000 without crossing
    t_stamp = base + 55 * minute + 10_000_000_000
    ts_list.append(t_stamp)
    px_list.append(26997.0)
    trades = _trades(ts_list, px_list)
    ev = _ev([t_stamp], [-1])
    out = annotate_whole_hundred(ev, trades)
    assert out.column("wh_keep_C")[0].as_py() == 1
    assert out.column("wh_keep_A")[0].as_py() == 0
    print("PASS proximity-only arm C")


def test_truncation_invariance() -> None:
    """Features at stamp must ignore future prints (cut trades at stamp)."""
    base = 1_700_000_000_000_000_000
    minute = 60_000_000_000
    ts_list: list[int] = []
    px_list: list[float] = []
    for m in range(55):
        ts_list.append(base + m * minute + 30_000_000_000)
        px_list.append(27200.0 - m * 4.0)
    t_cross = base + 55 * minute + 10_000_000_000
    t_peak = t_cross + 2_000_000_000
    t_reclaim = t_peak + 3_000_000_000
    t_stamp = t_reclaim + 1_000_000_000
    t_future = t_stamp + 5_000_000_000
    ts_list += [t_cross - 1_000_000_000, t_cross, t_peak, t_reclaim, t_future]
    px_list += [26990.0, 27005.0, 27012.0, 26998.0, 27100.0]  # future spike
    full = _trades(ts_list, px_list)
    cut_mask = np.asarray(ts_list) <= t_stamp
    cut = _trades(
        list(np.asarray(ts_list)[cut_mask]),
        list(np.asarray(px_list)[cut_mask]),
    )
    ev = _ev([t_stamp], [-1])
    a = annotate_whole_hundred(ev, full)
    b = annotate_whole_hundred(ev, cut)
    for col in (
        "wh_level", "wh_dist", "wh_cross_dir", "wh_breach_pts",
        "wh_reclaimed", "wh_keep_A", "wh_keep_D", "wh_trend_sma50",
    ):
        va, vb = a.column(col)[0].as_py(), b.column(col)[0].as_py()
        if isinstance(va, float):
            assert (np.isnan(va) and np.isnan(vb)) or abs(va - vb) < 1e-9, (col, va, vb)
        else:
            assert va == vb, (col, va, vb)
    print("PASS truncation invariance")


def test_breach_measured_only_cross_to_stamp() -> None:
    """Pre-cross spike above L must not inflate breach."""
    ts = np.asarray([1, 2, 3, 4, 5, 6], dtype=np.int64) * 1_000_000_000
    # Pre-cross visit to 27050, then drop below, then cross and pierce only to 27008
    px = np.asarray([27050.0, 26980.0, 26990.0, 27005.0, 27008.0, 26997.0])
    idx, d, _ = find_crossing(
        ts, px, int(ts[5]), 27000.0, window_sec=120.0, require_dir=1
    )
    assert d == 1 and idx == 3, (idx, d)
    b = breach_since_cross(px, idx, 5, 27000.0, d)
    assert abs(b - 8.0) < 1e-9, b  # not 50
    print("PASS breach only cross→stamp")


def main() -> int:
    failed = 0
    for fn in (
        test_nearest_level,
        test_find_crossing_up,
        test_find_crossing_down,
        test_breach_since_cross,
        test_short_reclaim_arm_a,
        test_still_beyond_arm_d,
        test_long_mirror,
        test_at_level_reclaimed,
        test_no_cross_in_window,
        test_proximity_only_arm_c,
        test_truncation_invariance,
        test_breach_measured_only_cross_to_stamp,
    ):
        try:
            fn()
        except Exception as e:
            failed += 1
            print(f"FAIL {fn.__name__}: {e}")
    print("All passed." if not failed else f"{failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
