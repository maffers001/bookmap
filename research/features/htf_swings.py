"""Causal higher-timeframe swing highs, first breaks and bracket fills (EXP-0125).

A price stream is a dict of equal-length arrays ts, o, h, l, c ordered in time.
Ticks are a stream with o = h = l = c, so the same rules serve ticks and bars.
Times are UTC seconds; for bars, ts is the bar open.
"""
from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pyarrow as pa

from research.features.cd import trades_to_range_bars

TICK = 0.25
CHI = ZoneInfo("America/Chicago")
EPS = 1e-9


def chicago_seconds(ts: np.ndarray) -> np.ndarray:
    """UTC seconds shifted to Chicago wall time."""
    hours, inverse = np.unique(ts // 3600, return_inverse=True)
    offsets = np.array([
        int(datetime.fromtimestamp(int(h) * 3600, tz=timezone.utc)
            .astimezone(CHI).utcoffset().total_seconds())
        for h in hours
    ], dtype=np.int64)
    return ts + offsets[inverse]


def trading_day(ts: np.ndarray) -> np.ndarray:
    """CME session number (days since 1970); the session rolls at 17:00 Chicago."""
    return (chicago_seconds(ts) + 7 * 3600) // 86400


def time_bars(stream: dict, seconds: int) -> dict:
    bucket = stream["ts"] // seconds
    first = np.flatnonzero(np.r_[True, bucket[1:] != bucket[:-1]])
    last = np.r_[first[1:], len(bucket)] - 1
    return {
        "start": bucket[first] * seconds,
        "end": (bucket[first] + 1) * seconds,
        "first_i": first,
        "o": stream["o"][first],
        "h": np.maximum.reduceat(stream["h"], first),
        "l": np.minimum.reduceat(stream["l"], first),
        "c": stream["c"][last],
    }


def swing_pivots(high: np.ndarray) -> np.ndarray:
    """Indices of bars strictly higher than the two bars on each side."""
    if len(high) < 5:
        return np.zeros(0, dtype=np.int64)
    mid = high[2:-2]
    keep = ((mid > high[:-4]) & (mid > high[1:-3])
            & (mid > high[3:-1]) & (mid > high[4:]))
    return np.flatnonzero(keep) + 2


def time_swing_levels(stream: dict, seconds: int) -> list[tuple[int, float, int]]:
    """(first usable stream index, level, pivot time) for time-bar swing highs."""
    bars = time_bars(stream, seconds)
    pivots = swing_pivots(bars["h"])
    usable = np.searchsorted(stream["ts"], bars["end"][pivots + 2], side="left")
    return [(int(i), float(bars["h"][p]), int(bars["start"][p])) for i, p in zip(usable, pivots)]


def range_swing_levels(stream: dict, points: float) -> list[tuple[int, float, int]]:
    """Swing highs on range bars built from ticks."""
    px = stream["c"]
    # Repeated prints at one price cannot change a range bar.
    keep = np.flatnonzero(np.r_[True, px[1:] != px[:-1]])
    bars = trades_to_range_bars(
        pa.table({
            "ts_ns": keep,  # the builder's time axis is the stream index
            "price": px[keep],
            "size": np.zeros(len(keep)),
            "is_buy_aggressor": np.zeros(len(keep), dtype=bool),
        }),
        range_ticks=int(round(points / TICK)),
        tick_size=TICK,
    )
    high = bars["high"].to_numpy()
    closed_at = bars["ts_ns"].to_numpy()
    pivots = swing_pivots(high)
    return [(int(closed_at[p + 2]) + 1, float(high[p]), int(stream["ts"][closed_at[p]]))
            for p in pivots if closed_at[p + 2] + 1 < len(px)]


def first_break(stream: dict, start: int, stop: int, level: float, chunk: int = 200_000) -> int | None:
    """First index in [start, stop) that trades at least one tick above the level."""
    trigger = level + TICK - EPS
    i = start
    while i < stop:
        j = min(stop, i + chunk)
        hit = stream["h"][i:j] >= trigger
        if hit.any():
            return i + int(hit.argmax())
        i = j
    return None


def atr_at(five: dict, when: int, length: int = 14) -> float | None:
    """Mean true range of the last `length` 5-minute bars completed by `when`."""
    n = int(np.searchsorted(five["end"], when, side="right"))
    if n < length + 1:
        return None
    h, l = five["h"][n - length:n], five["l"][n - length:n]
    prev = five["c"][n - length - 1:n - 1]
    return float(np.mean(np.maximum(h, prev) - np.minimum(l, prev)))


def bracket_exit(stream: dict, entry_i: int, price: float, stop_dist: float,
                 target_dist: float, hold_s: int = 3600) -> tuple[int, float, str]:
    """(exit index, exit price, reason) for a long filled inside event entry_i."""
    ts, o, h, l, c = (stream[k] for k in ("ts", "o", "h", "l", "c"))
    stop, target = price - stop_dist, price + target_dist
    # Inside the entry event the order of prices is unknown: stop first.
    if l[entry_i] <= stop + EPS:
        return entry_i, stop, "stop"
    if h[entry_i] >= target - EPS:
        return entry_i, target, "target"
    end = int(np.searchsorted(ts, ts[entry_i] + hold_s, side="left"))
    a = entry_i + 1
    hit = (l[a:end] <= stop + EPS) | (h[a:end] >= target - EPS)
    if not hit.any():
        return end - 1, float(c[end - 1]), "time"
    i = a + int(hit.argmax())
    if o[i] <= stop + EPS:
        return i, float(o[i]), "stop"
    if o[i] >= target - EPS:
        return i, target, "target"
    if l[i] <= stop + EPS:
        return i, stop, "stop"
    return i, target, "target"


def stop_distance(atr: float) -> float:
    return max(TICK, round(2.0 * atr / TICK) * TICK)
