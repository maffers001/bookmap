"""Tests for causal prior-close GEX features.

Run: python -m research.features.test_gex
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np

from research.features.gex import (
    GexSeries,
    features_at_index,
    inclusive_rank,
    prior_index,
    session_gex_features,
)


def _series(start: date, values: list[float]) -> GexSeries:
    dates = [start + timedelta(days=i) for i in range(len(values))]
    return GexSeries(
        dates=dates,
        values=np.asarray(values, dtype=np.float64),
        source_url="test",
        cache_path="test",
        sha256="test",
        retrieved_utc="test",
        n_rows=len(values),
        n_valid=len(values),
    )


def test_prior_close_never_uses_same_day() -> None:
    dates = [date(2026, 3, 2), date(2026, 3, 3), date(2026, 3, 4)]
    assert prior_index(dates, date(2026, 3, 3)) == 0
    assert prior_index(dates, date(2026, 3, 4)) == 1
    assert prior_index(dates, date(2026, 3, 2)) == -1


def test_weekend_and_holiday_walk_back() -> None:
    dates = [date(2026, 3, 5), date(2026, 3, 6)]  # Thu, Fri
    # Monday session uses Friday close
    assert dates[prior_index(dates, date(2026, 3, 9))] == date(2026, 3, 6)


def test_extra_lag_steps_one_more_close() -> None:
    dates = [date(2026, 3, 2), date(2026, 3, 3), date(2026, 3, 4)]
    assert prior_index(dates, date(2026, 3, 4), extra_lag=1) == 0


def test_inclusive_rank_ties() -> None:
    window = np.asarray([1.0, 2.0, 2.0, 3.0])
    assert inclusive_rank(window, 2.0) == 0.75
    assert inclusive_rank(window, 3.0) == 1.0
    assert inclusive_rank(window, 0.0) == 0.0


def test_warmup_requires_252() -> None:
    vals = np.arange(252, dtype=np.float64)
    early = features_at_index(vals, 250)
    ready = features_at_index(vals, 251)
    assert early["ready"] == 0.0
    assert ready["ready"] == 1.0
    assert ready["rank_252"] == 1.0
    assert ready["low_tercile"] == 0.0
    assert ready["high_tercile"] == 1.0


def test_low_tercile_and_xml_flags() -> None:
    vals = np.linspace(100.0, 1.0, 252)
    feat = features_at_index(vals, 251)
    assert feat["rank_252"] <= 1.0 / 3.0
    assert feat["low_tercile"] == 1.0
    assert feat["GEX_10_percentile"] == 1.0
    assert feat["GEX_NewLow_20"] == 1.0
    assert feat["GEX_Below_Min_Prior2"] == 1.0
    assert feat["falling"] == 1.0


def test_future_values_do_not_change_past_features() -> None:
    vals = np.arange(260, dtype=np.float64)
    before = features_at_index(vals, 251)
    mutated = vals.copy()
    mutated[252:] = -9999.0
    after = features_at_index(mutated, 251)
    assert before == after


def test_stale_and_missing_are_unusable() -> None:
    series = _series(date(2025, 1, 1), list(np.linspace(1.0, 10.0, 260)))
    # Session far after the last GEX date
    far = session_gex_features(series, "200326")  # 2026-03-20
    assert far["usable"] == 0
    assert far["reason"] == "stale"
    empty = GexSeries([], np.asarray([], dtype=np.float64), "t", "t", "t", "t", 0, 0)
    missing = session_gex_features(empty, "020326")
    assert missing["usable"] == 0
    assert missing["reason"] == "no_prior_gex"


def test_session_uses_prior_market_date_not_previous_recording() -> None:
    # GEX exists on Friday; Monday session must use Friday, even if the
    # previous Bookmap recording was Thursday.
    start = date(2025, 6, 2)
    values = list(np.linspace(50.0, 1.0, 252))
    series = _series(start, values)
    friday = series.dates[-1]
    monday = friday + timedelta(days=3)
    sid = monday.strftime("%d%m%y")
    feat = session_gex_features(series, sid)
    assert feat["usable"] == 1
    assert feat["gex_date"] == friday.isoformat()
    assert feat["gex"] == values[-1]


def main() -> None:
    tests = [
        test_prior_close_never_uses_same_day,
        test_weekend_and_holiday_walk_back,
        test_extra_lag_steps_one_more_close,
        test_inclusive_rank_ties,
        test_warmup_requires_252,
        test_low_tercile_and_xml_flags,
        test_future_values_do_not_change_past_features,
        test_stale_and_missing_are_unusable,
        test_session_uses_prior_market_date_not_previous_recording,
    ]
    for fn in tests:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"{len(tests)} passed")


if __name__ == "__main__":
    main()
