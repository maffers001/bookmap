"""Tests for EXP-0121 CFADE high-GEX day-type helpers.

Run: python -m research.mat_context.test_exp_0121_cfade_gex
"""
from __future__ import annotations

import numpy as np

from research.mat_context.exp_0120_mat_diagnosis import label_signal, window_control_means
from research.mat_context.exp_0121_cfade_gex import (
    book_from_trades,
    paired_day_lift,
    stage1_contrast,
)


def test_label_uses_first_print_at_or_after_stamp() -> None:
    ts = np.asarray([10, 20, 30, 40], dtype=np.int64)
    px = np.asarray([100.0, 101.0, 102.0, 103.0])
    lab = label_signal(ts, px, 15, 1, 0)
    assert lab is None
    lab = label_signal(ts, px, 20, -1, 0)
    assert lab is not None
    assert lab["fill_ts_ns"] == 20
    assert abs(lab["ret"] - 0.0) < 1e-9


def test_incomplete_horizon_is_dropped() -> None:
    ts = np.asarray([0, 1_000_000, 2_000_000], dtype=np.int64)
    px = np.asarray([10.0, 11.0, 12.0])
    assert label_signal(ts, px, 0, 1, 10) is None
    lab = label_signal(ts, px, 0, 1, 2)
    assert lab is not None
    rows = [
        {"sid": "020326", "side": 1, "ret_60000": None, "control_ret": 0.0},
        {"sid": "020326", "side": 1, "ret_60000": 1.0, "control_ret": 0.0},
    ]
    lift = paired_day_lift(rows, n_boot=50)
    assert lift["n_signals"] == 1
    assert lift["missing_control"] == 1


def test_five_minute_bucket_uses_session_open() -> None:
    open_ns = 1_000_000_000_000
    window_ns = 300_000_000_000
    t0 = open_ns + window_ns + 5
    bucket = int((t0 - open_ns) // window_ns)
    assert bucket == 1
    ts = np.asarray([open_ns, open_ns + 500_000, open_ns + 1_000_000, open_ns + 1_500_000], dtype=np.int64)
    px = np.asarray([100.0, 101.0, 103.0, 104.0])
    means = window_control_means(ts, px, open_ns, 1)
    long0 = label_signal(ts, px, open_ns, 1, 1)
    long1 = label_signal(ts, px, open_ns + 500_000, 1, 1)
    assert long0 is not None and long1 is not None
    assert abs(means[(0, 1)] - 0.5 * (long0["ret"] + long1["ret"])) < 1e-9
    assert means[(0, -1)] == -means[(0, 1)]


def test_paired_lift_and_commission() -> None:
    rows = [
        {"sid": "020326", "ret_60000": 1.0, "control_ret": 0.0},
        {"sid": "020326", "ret_60000": 3.0, "control_ret": 1.0},
        {"sid": "030326", "ret_60000": -1.0, "control_ret": -1.0},
    ]
    lift = paired_day_lift(rows, n_boot=200)
    assert lift["n_days"] == 2
    assert abs(lift["lift"] - 0.75) < 1e-9
    trades = [
        {"sid": "020326", "side": 1, "pnl_gross": 2.0, "pnl_net": 1.75},
        {"sid": "030326", "side": -1, "pnl_gross": -1.0, "pnl_net": -1.25},
    ]
    book = book_from_trades(trades, ["020326", "030326"])
    assert abs(book["gross"] - 1.0) < 1e-9
    assert abs(book["net"] - 0.5) < 1e-9
    assert abs(book["reconciled_net"] - book["net"]) < 1e-9
    assert book["march_net"] == 0.5


def test_stage1_requires_window_lift_ci() -> None:
    treat = []
    other = []
    for i in range(12):
        sid = f"{i+1:02d}0326"
        treat.append({
            "sid": sid,
            "side": 1,
            "ret_60000": 2.0,
            "mfe_60000": 3.0,
            "mae_60000": 1.0,
            "control_ret": 0.5,
        })
        other.append({
            "sid": f"{i+1:02d}0426",
            "side": -1,
            "ret_60000": 0.2,
            "mfe_60000": 1.0,
            "mae_60000": 1.0,
            "control_ret": 0.1,
        })
    rng = np.random.default_rng(121)
    out = stage1_contrast(treat, other, 24, 24, rng)
    assert out["powered"] is True
    assert out["beat_other_days"] is True
    assert out["window_lift"]["reliable"] is True
    assert out["pass"] is True

    weak = [dict(r, control_ret=3.0) for r in treat]
    fail = stage1_contrast(weak, other, 24, 24, rng)
    assert fail["beat_other_days"] is True
    assert fail["window_lift"]["reliable"] is False
    assert fail["pass"] is False


def main() -> None:
    tests = [
        test_label_uses_first_print_at_or_after_stamp,
        test_incomplete_horizon_is_dropped,
        test_five_minute_bucket_uses_session_open,
        test_paired_lift_and_commission,
        test_stage1_requires_window_lift_ci,
    ]
    for fn in tests:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"{len(tests)} passed")


if __name__ == "__main__":
    main()
