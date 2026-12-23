"""Causal NQ rolling-high breaks for EXP-0123 and EXP-0124.

Swing confirmation requires two finite, strictly lower highs on each side of
the pivot. An empty slice is not confirmation. EXP-0122 keeps its original
labels; this module is the corrected detector.
"""
from __future__ import annotations

import numpy as np

SEC = 1_000_000_000
DELAY_NS = SEC // 4
MAX_REF_DELAY_NS = 2 * SEC
QUOTE_MAX_AGE_NS = SEC
BAR_SECONDS = 15
LOOKBACK = 100
HOLD_NS = 2 * SEC
PTS_PER_TICK = 0.25


def confirmed_swing(highs: np.ndarray, pivot: int, level: float) -> bool:
    """True only when bars pivot-2, pivot-1, pivot+1 and pivot+2 all exist and are lower."""
    if pivot < 2 or pivot + 2 >= len(highs):
        return False
    neighbors = highs[[pivot - 2, pivot - 1, pivot + 1, pivot + 2]]
    return bool(np.all(np.isfinite(neighbors)) and np.all(neighbors < level))


def bar_highs(ts: np.ndarray, px: np.ndarray, start: int, end: int, seconds: int = BAR_SECONDS):
    edges = ts.searchsorted(np.arange(start, end + 1, seconds * SEC))
    highs = np.array([
        px[a:b].max() if b > a else np.nan for a, b in zip(edges, edges[1:])
    ])
    return edges, highs


def crossings(ts, px, start, end, seconds=BAR_SECONDS, lookback=LOOKBACK):
    """First trade at least one tick above the prior lookback high. One candidate per bar.

    Yields decision time, level ticks, age in bars, corrected swing flag, and the
    EXP-0122 swing flag so the label change can be counted. Cooldown is 60s.
    """
    edges, highs = bar_highs(ts, px, start, end, seconds)
    last = None
    for bar in range(lookback, len(highs)):
        history = highs[bar - lookback:bar]
        level = history.max()
        if not highs[bar] >= level + 1:
            continue
        a, b = edges[bar:bar + 2]
        i = a + int(np.argmax(px[a:b] >= level + 1))
        t = int(ts[i])
        if last is not None and t - last < 60 * SEC:
            continue
        last = t
        age = int(np.argmax(history[::-1])) + 1
        pivot = bar - age
        legacy = bool(age >= 3 and np.all(highs[pivot - 2:pivot] < level))
        swing = bool(age >= 3 and confirmed_swing(highs, pivot, level))
        yield {
            "ts_ns": t,
            "level_ticks": int(level),
            "age": age,
            "pivot": int(pivot),
            "bar": int(bar),
            "swing": swing,
            "legacy_swing": legacy,
            "highs": highs,
        }


def last_print_at_or_before(ts: np.ndarray, px: np.ndarray, t: int):
    i = int(ts.searchsorted(t, side="right") - 1)
    if i < 0:
        return None
    return int(ts[i]), int(px[i])


def reference(ts: np.ndarray, decision_ns: int, end_ns: int, last_tape_ns: int):
    """First print at least 250ms after the decision. Late or incomplete paths are excluded."""
    i = int(ts.searchsorted(decision_ns + DELAY_NS))
    if i >= len(ts):
        return None
    ref = int(ts[i])
    if ref - decision_ns > MAX_REF_DELAY_NS:
        return None
    if ref + 300 * SEC > min(end_ns, last_tape_ns):
        return None
    return i, ref


def path_outcome(ts: np.ndarray, px: np.ndarray, ref_i: int) -> dict:
    ref_ts = int(ts[ref_i])
    stops = ts.searchsorted(ts[ref_i] + np.array([10, 60, 300]) * SEC, side="right")
    path = (px[ref_i:stops[-1]] - px[ref_i]) * PTS_PER_TICK
    hits = np.flatnonzero((path >= 20) | (path <= -10))
    run = bool(hits.size and path[hits[0]] >= 20)
    stop = bool(hits.size and path[hits[0]] <= -10)
    return {
        "ref_ns": ref_ts,
        "ref_points": float(px[ref_i] * PTS_PER_TICK),
        "ret10": float(path[stops[0] - ref_i - 1]),
        "ret60": float(path[stops[1] - ref_i - 1]),
        "ret300": float(path[stops[2] - ref_i - 1]),
        "mfe": float(path.max()),
        "mae": float(-path.min()),
        "run": run,
        "stop": stop,
        "timeout": not bool(hits.size),
        "resolved_run": (1.0 if run else 0.0) if hits.size else None,
    }


def approach_features(ts, px, highs, event, start):
    t = event["ts_ns"]
    level = event["level_ticks"]
    pivot = event["pivot"]
    a, b, c, d = ts.searchsorted([t - 300 * SEC, t - 60 * SEC, t - 5 * SEC, t])
    if d == 0 or a == d:
        return None
    # Pullback is the lowest trade from the pivot bar through the print before the break.
    edges_start = start + pivot * BAR_SECONDS * SEC
    p0 = int(ts.searchsorted(edges_start))
    window = px[p0:d]
    pullback = float((level - window.min()) * PTS_PER_TICK) if window.size else None
    prior = highs[max(0, event["bar"] - LOOKBACK):event["bar"]]
    tests = int(np.sum(np.isfinite(prior) & (prior >= level - 1) & (prior <= level)))
    recent = highs[max(0, event["bar"] - 8):event["bar"]]
    recent = recent[np.isfinite(recent)]
    compression = float(np.ptp(recent) * PTS_PER_TICK) if recent.size else None
    return {
        "minute": (t - start) / (60 * SEC),
        "move5": float((px[d - 1] - px[c - 1]) * PTS_PER_TICK) if c else None,
        "move60": float((px[d - 1] - px[b - 1]) * PTS_PER_TICK) if b else None,
        "range300": float(np.ptp(px[a:d]) * PTS_PER_TICK),
        "pullback": pullback,
        "tests": tests,
        "compression": compression,
    }


def tercile_cuts(values: np.ndarray) -> tuple[float, float]:
    clean = values[np.isfinite(values)]
    if clean.size < 3:
        raise ValueError("need three finite values for tercile cuts")
    q1, q2 = np.quantile(clean, [1 / 3, 2 / 3])
    return float(q1), float(q2)


def tercile(value: float, cuts: tuple[float, float]) -> int | None:
    if value is None or not np.isfinite(value):
        return None
    if value <= cuts[0]:
        return 0
    if value <= cuts[1]:
        return 1
    return 2


def time_bin(minute: float) -> int:
    return int(minute // 30)
