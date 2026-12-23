"""Read-only check: IRT 1-min OHLCV vs Bookmap tape aggregated to 1-min bars.

python -m research.irt_lvn.check_irt_vs_bookmap "data/irt/FILE.csv" 161126 171126
"""
from __future__ import annotations

import csv
import sys
from datetime import datetime
from pathlib import Path

import numpy as np

from research.config import load_config
from research.correlated.harness import _prefer_single_feed
from research.irt_lvn.load_irt import UK, _parse_ts_ns
from research.run_experiment import _load_trades


def irt_rows(path: str) -> dict[int, tuple[float, float, float, float, float]]:
    """minute index -> (open, high, low, close, volume)."""
    out = {}
    with open(path, encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        h = [x.strip() for x in next(r)]
        cols = [h.index(n) for n in ("Open", "High", "Low", "Close", "Volume")]
        di = h.index("Date")
        for p in r:
            if len(p) <= max(cols):
                continue
            t = datetime.fromtimestamp(_parse_ts_ns(p[di]) / 1e9, UK)  # bare date = 00:00
            out[int(t.timestamp()) // 60] = tuple(float(p[c] or 0) for c in cols)
    return out


def tape_bars(sid: str) -> dict[int, tuple[float, float, float, float, float]]:
    pq = Path(load_config()["parquet_dir"])
    tr = _prefer_single_feed(_load_trades(pq, sid, "ES"), pq, sid, "ES")
    ts = tr["ts_ns"].to_numpy()
    order = np.argsort(ts, kind="stable")
    m = ts[order] // 60_000_000_000
    px = tr["price"].to_numpy()[order] * 0.25
    sz = tr["size"].to_numpy()[order]
    keys, start = np.unique(m, return_index=True)
    end = np.append(start[1:], len(m))
    return {
        int(k): (px[a], px[a:b].max(), px[a:b].min(), px[b - 1], float(sz[a:b].sum()))
        for k, a, b in zip(keys, start, end)
    }


def main() -> None:
    irt = irt_rows(sys.argv[1])
    for sid in sys.argv[2:]:
        bm = tape_bars(sid)
        # IRT label L compared with tape minute L+k (k=-1: label is bar END)
        res = []
        for k in range(-3, 4):
            pairs = [(irt[t], bm[t + k]) for t in irt if t + k in bm]
            if len(pairs) < 100:
                continue
            a = np.array([p[0] for p in pairs])
            b = np.array([p[1] for p in pairs])
            same = np.mean(np.all(a[:, :4] == b[:, :4], axis=1))
            vol = np.corrcoef(a[:, 4], b[:, 4])[0, 1]
            res.append((same, vol, k, len(pairs), a, b, [t for t in irt if t + k in bm]))
        if not res:
            print(f"{sid}: fewer than 100 overlapping minutes")
            continue
        same, vol, k, n, a, b, times = max(res, key=lambda r: (r[0], r[1]))
        d = a[:, 3] - b[:, 3]
        print(
            f"{sid}: best k={k} n={n} OHLC identical {same:.0%} vol corr {vol:.3f} "
            f"close diff median {np.median(d):+.2f} mean|d| {np.mean(np.abs(d)):.2f} "
            f"vol ratio irt/tape {a[:, 4].sum() / b[:, 4].sum():.2f}"
        )
        # first sustained contract-sized gap (roll)
        big = np.abs(d) > 30
        if big.any():
            i = int(np.argmax(big))
            when = datetime.fromtimestamp(times[i] * 60, UK)
            print(f"    gap >30 pts from {when:%d %b %H:%M} UK ({big.sum()} bars)")


if __name__ == "__main__":
    main()
