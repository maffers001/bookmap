import numpy as np

from research.features.high_breaks import (
    DELAY_NS,
    SEC,
    confirmed_swing,
    crossings,
    path_outcome,
    reference,
)


def test_empty_left_slice_is_not_a_swing():
    highs = np.array([5.0, 4.0, 3.0, 10.0, 8.0, 7.0])
    assert confirmed_swing(highs, 3, 10)
    # Pivot in the first two bars has no two left neighbors. np.all([]) is True.
    early = np.array([10.0, 8.0, 7.0, 6.0, 12.0])
    assert not confirmed_swing(early, 0, 10)
    assert not confirmed_swing(early, 1, 10)
    assert np.all(early[1 - 2:1] < 10)


def test_missing_neighbor_and_future_bar_do_not_confirm():
    highs = np.array([1.0, 2.0, 9.0, np.nan, 4.0, 11.0])
    assert not confirmed_swing(highs, 2, 9)
    base = np.array([1.0, 2.0, 9.0, 4.0, 3.0, 8.0])
    assert confirmed_swing(base, 2, 9)
    later = np.append(base, 20.0)
    assert confirmed_swing(later, 2, 9) == confirmed_swing(base, 2, 9)


def test_session_open_high_cannot_confirm_without_left_bars():
    ts = np.arange(106) * 15 * SEC
    px = np.full(len(ts), 100)
    px[1] = 120  # high inside the second bar
    px[100] = 121
    events = list(crossings(ts, px, 0, 1590 * SEC))
    assert events[0]["age"] >= 99
    assert events[0]["legacy_swing"]
    assert not events[0]["swing"]


def test_reference_rejects_a_gap_over_two_seconds():
    ts = np.array([0, 3 * SEC, 3 * SEC + 300 * SEC])
    assert reference(ts, 0, ts[-1], ts[-1]) is None
    ts = np.array([0, DELAY_NS, DELAY_NS + 10 * SEC, DELAY_NS + 300 * SEC])
    px = np.array([100, 104, 184, 184])
    ref = reference(ts, 0, ts[-1], ts[-1])
    assert ref is not None and ref[1] == DELAY_NS
    out = path_outcome(ts, px, ref[0])
    assert out["run"] and not out["stop"] and out["resolved_run"] == 1.0
