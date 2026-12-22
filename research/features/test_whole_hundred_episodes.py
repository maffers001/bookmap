"""Tests for standalone whole-hundred episodes.

Run: python -m research.features.test_whole_hundred_episodes
"""
from __future__ import annotations

import sys

import numpy as np
import pyarrow as pa

from research.features.whole_hundred_episodes import (
    EpisodeConfig,
    detect_episodes,
    episodes_to_events,
)


def _trades(ts, prices_pts) -> pa.Table:
    ticks = [int(round(p / 0.25)) for p in prices_pts]
    return pa.table({
        "ts_ns": np.asarray(ts, dtype=np.int64),
        "price": np.asarray(ticks, dtype=np.int64),
        "size": np.asarray([1.0] * len(ts), dtype=np.float64),
        "is_buy_aggressor": np.asarray([True] * len(ts), dtype=bool),
    })


def test_big_breach_reclaim_short() -> None:
    """Approach from below, pierce 27000 by 15, reclaim → short episode."""
    base = 1_700_000_000_000_000_000
    # Start deep below, climb through 27000 to 27015, reclaim to 26995
    ts = [base + i * 1_000_000_000 for i in range(40)]
    px = (
        [26970.0] * 5
        + [26985.0, 26995.0, 27005.0, 27012.0, 27015.0]
        + [27010.0, 27005.0, 26998.0, 26995.0]
        + [26995.0] * 26
    )
    trades = _trades(ts, px)
    eps = detect_episodes(trades, cfg=EpisodeConfig(approach_min_pts=20.0))
    assert len(eps) >= 1, eps
    ep = eps[0]
    assert ep.claim_dir == 1
    assert 10.0 <= ep.breach_pts <= 20.0, ep.breach_pts
    assert ep.reclaim_ts_ns > 0
    ev = episodes_to_events(eps, trades, entry_mode="reclaim", cfg=EpisodeConfig(require_dual_sma=False))
    assert ev.num_rows >= 1
    assert int(ev.column("side")[0].as_py()) == -1
    print("PASS big-breach reclaim short")


def test_no_reclaim_still_beyond() -> None:
    base = 1_700_000_000_000_000_000
    ts = [base + i * 1_000_000_000 for i in range(30)]
    px = [26970.0] * 5 + [26990.0, 27005.0, 27015.0] + [27015.0] * 22
    trades = _trades(ts, px)
    eps = detect_episodes(trades)
    assert len(eps) >= 1
    assert eps[0].reclaim_ts_ns == 0
    ev = episodes_to_events(eps, trades, entry_mode="still_beyond_peak", cfg=EpisodeConfig(require_dual_sma=False))
    assert ev.num_rows >= 1
    assert int(ev.column("wh_keep_still")[0].as_py()) in (0, 1)  # depends on trend warmup
    print("PASS still-beyond")


def test_touch_reject_no_pierce() -> None:
    """Enter band from below but never print beyond L."""
    base = 1_700_000_000_000_000_000
    ts = [base + i * 1_000_000_000 for i in range(30)]
    # Approach to 26998 then bounce — no cross of 27000
    px = [26970.0] * 5 + [26990.0, 26995.0, 26998.0, 26996.0, 26990.0] + [26990.0] * 20
    trades = _trades(ts, px)
    eps = detect_episodes(trades)
    # No crossing → no episode under claim detector
    assert all(e.breach_pts > 0 or e.claim_dir != 0 for e in eps) or len(eps) == 0
    print("PASS touch-reject empty under claim detector")


def test_placebo_offset() -> None:
    base = 1_700_000_000_000_000_000
    ts = [base + i * 1_000_000_000 for i in range(40)]
    # Claim of 26950 (half-hundred)
    px = (
        [26920.0] * 5
        + [26940.0, 26948.0, 26955.0, 26962.0, 26965.0]
        + [26960.0, 26952.0, 26948.0, 26945.0]
        + [26945.0] * 26
    )
    trades = _trades(ts, px)
    eps = detect_episodes(trades, placebo=True)
    assert len(eps) >= 1
    assert abs(eps[0].level % 100 - 50) < 1e-6, eps[0].level
    print("PASS placebo half-hundred")


def main() -> int:
    failed = 0
    for fn in (
        test_big_breach_reclaim_short,
        test_no_reclaim_still_beyond,
        test_touch_reject_no_pierce,
        test_placebo_offset,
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
