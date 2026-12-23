"""EXP-0125: breaks of higher-timeframe NQ swing highs (rules in experiments/EXP-0125.yaml).

    python -m research.exp_0125_htf_swing_breaks count
    python -m research.exp_0125_htf_swing_breaks development
    python -m research.exp_0125_htf_swing_breaks holdout
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import numpy as np

from research.features.htf_swings import (
    EPS,
    TICK,
    atr_at,
    bracket_exit,
    chicago_seconds,
    first_break,
    range_swing_levels,
    stop_distance,
    time_bars,
    time_swing_levels,
    trading_day,
)

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results" / "EXP-0125"
OPEN_S, CLOSE_S = 8 * 3600 + 30 * 60, 15 * 3600
COSTS = (0.5, 1.0)
MAIN = ("m5", "m15")
DRAWS, SEED = 5000, 125


def utc(text: str) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp())


ROLLS = (utc("2026-06-14T22:00"), utc("2026-09-13T22:00"))
PERIODS = {
    "development": {"file": "nq_1tick.parquet", "ticks": True,
                    "from": "2026-04-20", "to": "2026-10-23"},
    "holdout": {"file": "nq_30s.parquet", "ticks": False,
                "from": "2025-12-29", "to": "2026-02-27"},
}


def day_number(text: str) -> int:
    return utc(text) // 86400


def load(period: str) -> dict:
    cfg = PERIODS[period]
    path = (ROOT / "data" / "irt" / cfg["file"]).as_posix()
    cols = "ts_s, price" if cfg["ticks"] else "ts_s, o, h, l, c"
    cut = utc(cfg["to"] + "T22:00")  # nothing after the period is read
    data = duckdb.connect().execute(
        f"SELECT {cols} FROM read_parquet('{path}') WHERE ts_s < {cut}").fetchnumpy()
    ts = np.asarray(data["ts_s"]).astype(np.int64)
    assert np.all(np.diff(ts) >= 0), "time goes backwards"
    if cfg["ticks"]:
        px = np.asarray(data["price"], dtype=float)
        return {"ts": ts, "o": px, "h": px, "l": px, "c": px}
    return {"ts": ts, **{k: np.asarray(data[k], dtype=float) for k in "ohlc"}}


class Market:
    def __init__(self, period: str):
        self.period, self.cfg = period, PERIODS[period]
        self.s = load(period)
        self.five = time_bars(self.s, 300)
        day = trading_day(self.s["ts"])
        first = np.flatnonzero(np.r_[True, day[1:] != day[:-1]])
        self.days = day[first]
        self.day_start = np.r_[first, len(day)]
        self.traded = [k for k, d in enumerate(self.days)
                       if day_number(self.cfg["from"]) <= d <= day_number(self.cfg["to"])]
        self.rth = [self._rth(k) for k in range(len(self.days))]

    def _rth(self, k: int) -> tuple[int, int]:
        """Stream index range of 08:30-15:00 Chicago within session k."""
        a, b = self.day_start[k], self.day_start[k + 1]
        ts = self.s["ts"][a:b]
        day_open = int(self.days[k]) * 86400
        # One UTC offset holds throughout any weekday regular session.
        offset = int(chicago_seconds(np.array([day_open + 18 * 3600]))[0]) - (day_open + 18 * 3600)
        lo, hi = np.searchsorted(ts, [day_open + OPEN_S - offset, day_open + CLOSE_S - offset])
        return a + int(lo), a + int(hi)

    def session(self, i: int) -> int:
        return int(np.searchsorted(self.day_start, i, side="right") - 1)

    def session_of_time(self, t: int) -> int:
        return self.session(int(np.searchsorted(self.s["ts"], t, side="left")))


def swing_levels(m: Market, kind: str) -> list[tuple[int, float, int]]:
    """(first usable index, level, last usable index + 1)."""
    s = m.s
    if kind == "prior_day":
        out = []
        for k in range(len(m.days) - 1):
            a, b = m.rth[k]
            if b > a:
                out.append((int(m.day_start[k + 1]), float(s["h"][a:b].max()), int(m.day_start[k + 2])))
    else:
        if kind == "range40":
            raw = range_swing_levels(s, 40.0)
        else:
            raw = time_swing_levels(s, {"m5": 300, "m15": 900}[kind])
        out = []
        for usable, level, pivot_t in raw:
            if usable < len(s["ts"]):
                last = min(m.session_of_time(pivot_t) + 5, len(m.days))
                out.append((usable, level, int(m.day_start[last])))
    rolled = []
    for usable, level, stop in out:
        # A level formed before a roll is not tradable after it.
        formed = int(s["ts"][usable - 1])
        for roll in ROLLS:
            if formed < roll:
                stop = min(stop, int(np.searchsorted(s["ts"], roll)))
                break
        rolled.append((usable, level, stop))
    return rolled


def swing_breaks(m: Market, kind: str) -> list[tuple[int, float]]:
    """(stream index, level) of each level's first break, at any hour."""
    hits = []
    for usable, level, stop in swing_levels(m, kind):
        i = first_break(m.s, usable, stop, level)
        if i is not None:
            hits.append((i, level))
    return sorted(hits)


def baseline_breaks(m: Market) -> list[tuple[int, float]]:
    """Break of the previous 25 minutes of bars in the same session, 60s cooldown."""
    seconds = 15 if m.cfg["ticks"] else 30
    lookback = 1500 // seconds
    bars = time_bars(m.s, seconds)
    ends = np.r_[bars["first_i"][1:], len(m.s["ts"])]
    session = np.searchsorted(m.day_start, bars["first_i"], side="right") - 1
    hits, last = [], None
    high = bars["h"]
    prior = np.full(len(high), np.inf)
    prior[lookback:] = np.lib.stride_tricks.sliding_window_view(high, lookback)[:-1].max(axis=1)
    candidates = np.flatnonzero(high >= prior + TICK - EPS)
    for bar in candidates:
        if session[bar - lookback] != session[bar]:
            continue
        a, b = bars["first_i"][bar], ends[bar]
        i = int(a + np.argmax(m.s["h"][a:b] >= prior[bar] + TICK - EPS))
        t = int(m.s["ts"][i])
        if last is not None and t - last < 60:
            continue
        last = t
        hits.append((i, float(prior[bar])))
    return hits


def in_window(m: Market, i: int) -> bool:
    k = m.session(i)
    return k in m.traded_set and m.rth[k][0] <= i < m.rth[k][1]


def make_trade(m: Market, i: int, price: float) -> dict | None:
    s = m.s
    atr = atr_at(m.five, int(s["ts"][i]))
    if atr is None:
        return None
    stop = stop_distance(atr)
    exit_i, exit_px, reason = bracket_exit(s, i, price, stop, 2 * stop)
    t = int(s["ts"][i])
    local = int(chicago_seconds(np.array([t]))[0])
    return {
        "i": i, "exit_i": exit_i, "ts": t, "session": m.session(i),
        "month": datetime.fromtimestamp(local, tz=timezone.utc).strftime("%Y-%m"),
        "bin": (local % 86400 - OPEN_S) // 1800,
        "atr": atr, "price": price, "exit": exit_px, "reason": reason,
        "gross": exit_px - price,
    }


def trades_from_breaks(m: Market, hits: list[tuple[int, float]]) -> list[dict]:
    """One position at a time; breaks while long or out of hours are dropped."""
    trades, busy_until = [], -1
    for i, level in hits:
        if i <= busy_until or not in_window(m, i):
            continue
        price = max(level + TICK, float(m.s["o"][i]))
        trade = make_trade(m, i, price)
        if trade:
            trades.append(trade)
            busy_until = trade["exit_i"]
    return trades


def random_entries(m: Market) -> list[dict]:
    out = []
    ts = m.s["ts"]
    for k in m.traded:
        a, b = m.rth[k]
        if b <= a:
            continue
        day_open = int(m.days[k]) * 86400
        offset = int(chicago_seconds(np.array([day_open + 18 * 3600]))[0]) - (day_open + 18 * 3600)
        for t in range(day_open + OPEN_S - offset, day_open + CLOSE_S - offset, 60):
            i = int(np.searchsorted(ts, t, side="left"))
            if i < b and ts[i] - t < 60:
                trade = make_trade(m, i, float(m.s["o"][i]))
                if trade:
                    out.append(trade)
    return out


def match(trades: list[dict], controls: list[dict]) -> int:
    """Attach the matched random mean to each trade; returns coarse-match count."""
    cuts = np.quantile([c["atr"] for c in controls], [1 / 3, 2 / 3])
    fine, coarse = {}, {}
    for c in controls:
        tercile = int(np.searchsorted(cuts, c["atr"]))
        fine.setdefault((c["month"], c["bin"], tercile), []).append(c["gross"])
        coarse.setdefault((c["month"], c["bin"]), []).append(c["gross"])
    missing = 0
    for t in trades:
        cell = fine.get((t["month"], t["bin"], int(np.searchsorted(cuts, t["atr"]))))
        if cell is None:
            missing += 1
            cell = coarse[(t["month"], t["bin"])]
        t["random"] = float(np.mean(cell))
    return missing


def bootstrap(trades: list[dict], sessions: list[int], values: np.ndarray) -> list[float]:
    """97.5% interval for the mean per trade, resampling whole trading days."""
    index = {k: n for n, k in enumerate(sessions)}
    day = np.array([index[t["session"]] for t in trades])
    total = np.bincount(day, weights=values, minlength=len(sessions))
    count = np.bincount(day, minlength=len(sessions))
    pick = np.random.default_rng(SEED).integers(0, len(sessions), (DRAWS, len(sessions)))
    n = count[pick].sum(axis=1)
    means = total[pick].sum(axis=1)[n > 0] / n[n > 0]
    return [float(x) for x in np.quantile(means, [0.0125, 0.9875])]


def drawdown(values: np.ndarray) -> float:
    equity = np.r_[0.0, np.cumsum(values)]
    return float(np.max(np.maximum.accumulate(equity) - equity))


def summarise(trades: list[dict], sessions: list[int]) -> dict:
    if not trades:
        return {"trades": 0}
    gross = np.array([t["gross"] for t in trades])
    excess = gross - np.array([t["random"] for t in trades])
    out = {
        "trades": len(trades),
        "gross": float(gross.sum()),
        "gross_per_trade": float(gross.mean()),
        "random_per_trade": float(gross.mean() - excess.mean()),
        "excess_per_trade": float(excess.mean()),
        "excess_ci975": bootstrap(trades, sessions, excess),
        "win_rate": float((gross > 0).mean()),
        "median_stop": float(np.median([stop_distance(t["atr"]) for t in trades])),
        "reasons": {r: sum(t["reason"] == r for t in trades) for r in ("stop", "target", "time")},
    }
    for cost in COSTS:
        net = gross - cost
        out[f"net_{cost}"] = float(net.sum())
        out[f"drawdown_{cost}"] = drawdown(net)
    out["months"] = {}
    for month in sorted({t["month"] for t in trades}):
        pick = np.array([t["month"] == month for t in trades])
        out["months"][month] = {
            "trades": int(pick.sum()),
            "gross": float(gross[pick].sum()),
            **{f"net_{c}": float((gross[pick] - c).sum()) for c in COSTS},
            "drawdown_0.5": drawdown(gross[pick] - 0.5),
            "excess": float(excess[pick].sum()),
        }
    return out


def kinds(m: Market) -> list[str]:
    extra = ["range40"] if m.cfg["ticks"] else []
    return [*MAIN, *extra, "prior_day", "base25m"]


def run(period: str, count_only: bool) -> dict:
    m = Market(period)
    m.traded_set = set(m.traded)
    hits = {k: baseline_breaks(m) if k == "base25m" else swing_breaks(m, k) for k in kinds(m)}
    controls = random_entries(m)
    result = {"period": period, "sessions": len(m.traded), "random_entries": len(controls)}
    if count_only:
        # Break counts and the spread of random entries only; no break is exited.
        sd = float(np.std([c["gross"] for c in controls]))
        result["random_sd"] = sd
        result["levels"] = {}
        for kind, found in hits.items():
            n = sum(in_window(m, i) for i, _ in found)
            result["levels"][kind] = {
                "breaks_any_hour": len(found), "breaks_in_hours": n,
                # 97.5% two-sided, 80% power, independent trades (a lower bound).
                "min_detectable_points": float((2.241 + 0.842) * sd / np.sqrt(n)) if n else None,
            }
        return result
    result["levels"] = {}
    for kind, found in hits.items():
        trades = trades_from_breaks(m, found)
        missing = match(trades, controls)
        result["levels"][kind] = {**summarise(trades, m.traded), "coarse_matches": missing}
        columns = ["ts", "month", "price", "exit", "reason", "atr", "gross", "random"]
        lines = [",".join(columns)] + [",".join(str(t[c]) for c in columns) for t in trades]
        (OUT / f"trades_{period}_{kind}.csv").write_text("\n".join(lines) + "\n")
    return result


def main() -> None:
    mode = sys.argv[1]
    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / f"{'counts' if mode == 'count' else mode}.json"
    if mode == "holdout" and target.exists():
        raise SystemExit("the held-back period has already been opened")
    if mode == "count":
        result = {p: run(p, True) for p in ("development",)}
    else:
        result = run(mode, False)
    target.write_text(json.dumps(result, indent=2, default=np.generic.item))
    print(json.dumps(result, indent=2, default=np.generic.item))


if __name__ == "__main__":
    main()
