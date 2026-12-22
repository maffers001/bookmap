import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from research.exp_0122_breakouts import (
    DELAY, SEC, ask_levels, controls, crossings, flow, outcomes, thinning,
)
from research.report_0122_breakouts import paired_lift, score


def test_intrabar_crossing_and_last_equal_high():
    ts = np.arange(106) * 15 * SEC
    px = np.full(len(ts), 100)
    px[96] = 110
    px[100:] = [111, 112, 113, 114, 115, 116]
    # Equal touch first, then a gap through. Later high of this bar is unknown.
    ts = np.insert(ts, 100, ts[100] - 1)
    px = np.insert(px, 100, 110)
    assert list(crossings(ts, px, 0, 1590 * SEC, 15, 100))[0] == (1500 * SEC, 110, 1, False)
    px[100] = 100
    events = list(crossings(ts, px, 0, 1590 * SEC, 15, 100))
    assert events == [(1500 * SEC, 110, 4, True), (1560 * SEC, 114, 1, False)]
    # Missing bar invalidates the 100-bar window.
    assert not list(crossings(np.delete(ts, 50), np.delete(px, 50), 0, 1590 * SEC, 15, 100))


def test_first_print_above_not_touch_or_bar_close():
    ts = np.array([0, 15, 30, 45, 60, 75, 76, 77, 78]) * SEC
    px = np.array([1, 2, 5, 4, 3, 5, 7, 14, 3])
    assert list(crossings(ts, px, 0, 90 * SEC, 15, 5)) == [(76 * SEC, 5, 3, True)]


def test_flow_ignores_entire_trigger_timestamp():
    ts = np.array([0, 30, 34, 35, 35]) * SEC
    sizes = np.array([12, 3, 2, 100, 100])
    buy = np.array([False, True, False, False, False])
    assert flow((ts, None, sizes, buy), 35 * SEC) == (0.6, 2.5)


def test_asks_same_feed_only_and_pre_break(tmp_path):
    path = tmp_path / "depth.parquet"
    pq.write_table(pa.table({
        "alias": ["nq", "nq", "other", "nq", "nq", "nq", "nq"],
        "price_ticks": [100, 100, 100, 100, 108, 108, 100],
        "size": [10, 2, 100, 200, 2, 4, 50],
        "ts_ns": np.array([5, 6, 7, 8, 8, 9, 10]) * SEC,
        "is_bid": [False, False, False, True, False, False, False],
    }), path)
    with duckdb.connect() as db:
        levels = ask_levels(db, path, "nq", 0, 11 * SEC, [{"level_ticks": 100}])
    assert thinning(levels, 10 * SEC, 100) == 0.6
    assert thinning(levels, 6 * SEC, 100) == 0


def test_reference_delay_point_units_barrier_order_and_censoring():
    ts = np.array([0, DELAY - 1, DELAY, 10 * SEC, 59 * SEC, 60 * SEC + DELAY,
                   60 * SEC + DELAY + 1, 300 * SEC + DELAY])
    px = np.array([20, 30, 100, 60, 180, 104, 120, 160])
    r = outcomes(ts, px, 0, ts[-1])
    assert (r["ret10"], r["ret60"], r["ret300"]) == (-10, 1, 15)
    assert (r["mfe"], r["mae"], r["run"], r["timeout"]) == (20, 10, False, False)
    px[3] = 180
    assert outcomes(ts, px, 0, ts[-1])["run"]
    assert outcomes(ts, px, 0, ts[-1] - 1) is None
    assert outcomes(ts[:-1], px[:-1], 0, ts[-1]) is None


def test_controls_same_delay_complete_horizon_and_clock_block():
    ts = np.arange(901) * SEC
    px = np.arange(901, dtype=float)
    px[361:] = 360
    result = controls(ts, px, 0, ts[-1])
    # The first 60 grid points gain 59..0 ticks; the other 240 are flat.
    assert result == {0: 15, 1: sum(range(60)) / 300 / 4}


def test_train_only_fit_and_shared_day_resampling():
    train = [{"x": x, "ret60": x} for x in range(4)]
    p = score(train, [{"x": 2}], ["x"])
    q = score(train, [{"x": 2, "ret60": -999}, {"x": 500}], ["x"])
    assert p[0] == q[0]
    rows = [{"sid": str(i), "ret60": i + offset} for i in range(10) for offset in (1, 0)]
    mask = np.arange(len(rows)) % 2 == 0
    diff = paired_lift(rows, mask, ~mask)
    assert diff["lift"] == 1
    np.testing.assert_allclose(diff["ci"], [1, 1])
