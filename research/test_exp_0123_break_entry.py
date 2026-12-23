import numpy as np

from research.exp_0123_break_entry import best_bid_asof, matched_lift, supply_from_updates
from research.features.high_breaks import SEC


def test_best_bid_ignores_updates_after_the_decision_and_stale_quotes():
    ts = np.array([0, SEC, 3 * SEC])
    bid = np.array([True, True, True])
    px = np.array([100, 101, 110])
    sz = np.array([5, 4, 9])
    quote = best_bid_asof(ts, bid, px, sz, 2 * SEC, max_age_ns=SEC)
    assert quote == (101, SEC)
    assert best_bid_asof(ts, bid, px, sz, 2 * SEC + SEC // 2, max_age_ns=SEC) is None


def test_first_ask_update_is_baseline_not_a_withdrawal():
    ts = np.array([0, SEC, 2 * SEC])
    px = np.array([100, 100, 100])
    sz = np.array([10, 4, 7])
    out = supply_from_updates(ts, px, sz, level=100, start=0, end=3 * SEC)
    assert out["ask_withdraw"] == 6
    assert out["ask_add"] == 3
    assert out["reloads"] == 1
    assert supply_from_updates(ts[:0], px[:0], sz[:0], 100, 0, SEC) is None


def test_matched_lift_uses_only_days_with_both_groups():
    rows = [
        {"sid": "a", "run": 1.0, "support": True, "stratum": (0, 0, 0)},
        {"sid": "a", "run": 0.0, "support": False, "stratum": (0, 0, 0)},
        {"sid": "b", "run": 1.0, "support": True, "stratum": (0, 0, 0)},
        {"sid": "c", "run": 0.0, "support": False, "stratum": (1, 0, 0)},
    ]
    out = matched_lift(rows, "support", seed=123)
    assert out["paired_days"] == 1
    assert out["lift"] == 1.0
