import numpy as np

from research.features.htf_swings import (
    atr_at,
    bracket_exit,
    chicago_seconds,
    first_break,
    range_swing_levels,
    swing_pivots,
    time_bars,
    time_swing_levels,
    trading_day,
)


def stream(prices, ts=None, o=None, h=None, l=None):
    c = np.asarray(prices, dtype=float)
    ts = np.arange(len(c)) if ts is None else np.asarray(ts)
    return {
        "ts": ts.astype(np.int64),
        "o": c if o is None else np.asarray(o, dtype=float),
        "h": c if h is None else np.asarray(h, dtype=float),
        "l": c if l is None else np.asarray(l, dtype=float),
        "c": c,
    }


def test_swing_needs_two_strictly_lower_bars_each_side():
    assert swing_pivots(np.array([1, 2, 5, 3, 2.0])).tolist() == [2]
    assert swing_pivots(np.array([1, 5, 5, 3, 2.0])).tolist() == []
    assert swing_pivots(np.array([9, 2, 5, 3, 2.0])).tolist() == []
    assert swing_pivots(np.array([1, 2, 5, 3.0])).tolist() == []


def test_level_is_usable_only_after_second_right_bar_closes():
    prices = [1, 2, 5, 3, 2, 4, 9]
    s = stream(prices, ts=np.arange(len(prices)) * 300)
    levels = time_swing_levels(s, 300)
    assert levels == [(5, 5.0, 600)]
    # Changing later prices cannot change a level already confirmed.
    later = stream(prices[:5] + [100, 200], ts=s["ts"])
    assert time_swing_levels(later, 300)[0] == levels[0]
    assert first_break(s, levels[0][0], len(prices), 5.0) == 6
    assert first_break(s, levels[0][0], 6, 5.0) is None


def test_break_needs_a_full_tick_above():
    s = stream([10, 10.0, 10.25])
    assert first_break(s, 0, 3, 10.0) == 2


def test_range_swing_is_confirmed_by_the_closing_print():
    prices = [100, 110, 100, 130, 120, 110, 120, 110, 100, 90, 100, 90, 80]
    s = stream(prices)
    for usable, level, _ in range_swing_levels(s, 10.0):
        assert usable <= len(prices) and level >= max(prices[usable - 1:usable])
        truncated = stream(prices[:usable])
        extended = stream(prices[:usable] + [500, 500])
        assert any(lv == level for _, lv, _ in range_swing_levels(extended, 10.0))
        assert len(truncated["c"]) == usable


def test_tick_stop_fills_at_the_traded_price_and_target_at_limit():
    s = stream([100, 101, 95])
    assert bracket_exit(s, 0, 100, 4, 8) == (2, 95.0, "stop")
    s = stream([100, 101, 110])
    assert bracket_exit(s, 0, 100, 4, 8) == (2, 108, "target")


def test_bar_touching_both_counts_the_stop():
    s = stream([100, 100], ts=[0, 30], o=[100, 100], h=[101, 120], l=[99, 80])
    assert bracket_exit(s, 0, 100, 4, 8) == (1, 96, "stop")


def test_entry_bar_low_counts_the_stop_even_if_target_also_traded():
    s = stream([110], ts=[0], o=[99], h=[120], l=[90])
    assert bracket_exit(s, 0, 100, 4, 8) == (0, 96, "stop")


def test_time_exit_uses_last_price_inside_the_hold():
    s = stream([100, 101, 102, 103], ts=[0, 1800, 3599, 3600])
    assert bracket_exit(s, 0, 100, 50, 100) == (2, 102.0, "time")


def test_atr_ignores_the_unfinished_bar():
    s = stream(list(range(20)) + [1000], ts=np.arange(21) * 300)
    five = time_bars(s, 300)
    assert atr_at(five, 20 * 300) == 1.0
    assert atr_at(five, 10 * 300) is None


def test_session_rolls_at_17_chicago_across_clock_change():
    # 2026-07-01 16:59 and 17:00 Chicago are 21:59 and 22:00 UTC.
    before = 1782943140
    days = trading_day(np.array([before, before + 60]))
    assert days[1] == days[0] + 1
    assert chicago_seconds(np.array([before]))[0] == before - 5 * 3600


def test_runner_breaks_do_not_change_when_the_future_changes():
    from types import SimpleNamespace

    from research.exp_0125_htf_swing_breaks import baseline_breaks

    rng = np.random.default_rng(1)
    prices = np.round(20000 + np.cumsum(rng.normal(0, 1, 6000)) * 4) / 4

    def market(px):
        s = stream(px, ts=np.arange(len(px)) * 5)
        return SimpleNamespace(s=s, cfg={"ticks": True}, day_start=np.array([0, len(px)]))

    full = baseline_breaks(market(prices))
    cut = 4000
    changed = np.r_[prices[:cut], prices[cut:] + 500]
    assert full and [h for h in full if h[0] < cut] == [h for h in baseline_breaks(market(changed)) if h[0] < cut]
