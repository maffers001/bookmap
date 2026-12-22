"""Tests for EXP-0120 MAT diagnosis helpers.

Run: python -m research.mat_context.test_exp_0120_mat_diagnosis
"""
from __future__ import annotations

import numpy as np
import pyarrow as pa

from research.mat_context.exp_0120_mat_diagnosis import (
    book_from_trades,
    label_signal,
    paired_day_lift,
    sim_path,
    window_control_means,
)


def test_fill_uses_first_print_at_or_after_signal() -> None:
    ts = np.asarray([10, 20, 30, 40], dtype=np.int64)
    px = np.asarray([100.0, 101.0, 102.0, 103.0])
    # horizon 0 is not used; 10ms from t=15 lands on print 20 as entry and print 20 as horizon end if 15+10ms
    lab = label_signal(ts, px, 15, 1, 0)
    # horizon 0: t0+0, last print <= 15 is none after entry at 20? path last is 40 >= 15
    # i0 = first ts >= 15 = 20; i1 = last ts <= 15 = index of 10, which is < i0, so None
    assert lab is None
    lab = label_signal(ts, px, 20, 1, 0)
    assert lab is not None
    assert lab["fill_ts_ns"] == 20
    assert lab["entry_px"] == 101.0


def test_duplicate_timestamps_keep_simulator_order() -> None:
    nq = pa.table({
        "ts_ns": pa.array([2, 1, 2], type=pa.int64()),
        "price": pa.array([8.0, 4.0, 12.0]),
    })
    ts, px = sim_path(nq)
    assert list(ts) == [1, 2, 2]
    assert list(px) == [1.0, 2.0, 3.0]


def test_incomplete_horizon_is_excluded() -> None:
    ts = np.asarray([0, 1_000_000, 2_000_000], dtype=np.int64)
    px = np.asarray([10.0, 11.0, 12.0])
    assert label_signal(ts, px, 0, 1, 10) is None
    lab = label_signal(ts, px, 0, 1, 2)
    assert lab is not None
    assert abs(lab["ret"] - 2.0) < 1e-9


def test_window_control_is_mean_not_one_draw() -> None:
    # 5-minute window = 300e9 ns. Build a short path inside one window with complete 1ms horizon.
    open_ns = 0
    ts = np.asarray([0, 500_000, 1_000_000, 1_500_000], dtype=np.int64)
    px = np.asarray([100.0, 101.0, 103.0, 104.0])
    means = window_control_means(ts, px, open_ns, 1)
    # timestamps with complete 1ms horizon: 0 and 500_000
    long0 = label_signal(ts, px, 0, 1, 1)
    long1 = label_signal(ts, px, 500_000, 1, 1)
    assert long0 is not None and long1 is not None
    assert abs(means[(0, 1)] - 0.5 * (long0["ret"] + long1["ret"])) < 1e-9


def test_paired_lift_and_commission_reconcile() -> None:
    rows = [
        {"sid": "020326", "ret_60000": 1.0, "control_ret": 0.0},
        {"sid": "020326", "ret_60000": 3.0, "control_ret": 1.0},
        {"sid": "030326", "ret_60000": -1.0, "control_ret": -1.0},
    ]
    lift = paired_day_lift(rows)
    assert lift["n_days"] == 2
    assert abs(lift["lift"] - 0.75) < 1e-9
    trades = [
        {
            "sid": "020326",
            "side": 1,
            "pnl_gross": 2.0,
            "pnl_net": 1.75,
            "exit_reason": "tp",
            "hold_prints": 3,
            "tp_pts": 6.0,
        },
        {
            "sid": "030326",
            "side": -1,
            "pnl_gross": -1.0,
            "pnl_net": -1.25,
            "exit_reason": "sl",
            "hold_prints": 2,
            "tp_pts": 6.0,
        },
    ]
    book = book_from_trades(trades, ["020326", "030326"])
    assert abs(book["gross"] - 1.0) < 1e-9
    assert abs(book["net"] - 0.5) < 1e-9
    assert abs(book["reconciled_net"] - book["net"]) < 1e-9
    assert book["march_net"] == 0.5


def test_rejection_order_constants() -> None:
    # Documented order is enforced by trace_session; this guards the freeze text.
    from research.mat_context.exp_0120_mat_diagnosis import _load_exp

    exp = _load_exp()
    assert exp["trace"]["rejection_order"] == ["in_trade", "cooldown", "gate", "no_fill"]


def main() -> None:
    tests = [
        test_fill_uses_first_print_at_or_after_signal,
        test_duplicate_timestamps_keep_simulator_order,
        test_incomplete_horizon_is_excluded,
        test_window_control_is_mean_not_one_draw,
        test_paired_lift_and_commission_reconcile,
        test_rejection_order_constants,
    ]
    for fn in tests:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"{len(tests)} passed")


if __name__ == "__main__":
    main()
