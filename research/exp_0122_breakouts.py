"""EXP-0122: long NQ rolling-high events, before any strategy simulation."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import yaml

from research.config import ROOT, load_config
from research.correlated.harness import PTS_PER_TICK, load_pair
from research.features.vix import sid_to_date

SEC = 1_000_000_000
DELAY = SEC // 4
SPEC = yaml.safe_load(Path(__file__).with_name("experiments").joinpath("EXP-0122.yaml").read_text("utf8"))
OUT = ROOT / "results" / "EXP-0122"


def discovery():
    def frozen(key, checksum):
        raw = (ROOT / SPEC[key]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != SPEC[checksum]:
            raise ValueError(f"EXP-0119 {key} changed; check discovery inputs")
        return json.loads(raw)

    sessions = frozen("sample", "manifest_sha256")["discovery"]
    labels = {row["sid"]: row for row in frozen("labels", "labels_sha256")}
    for sid in sessions:
        row = labels[sid]
        day = sid_to_date(sid).isoformat()
        if not (row["gex_date"] < day == row["session_date"] <= "2026-11-13"):
            raise ValueError(f"{sid}: invalid session or GEX date")
        if (row["rank_252"] <= 1 / 3) != bool(row["low_tercile"]):
            raise ValueError(f"{sid}: invalid GEX label")
        yield row


def tape(table):
    ts, price, size, buy = (table[k].to_numpy() for k in
                            ("ts_ns", "price", "size", "is_buy_aggressor"))
    order = np.argsort(ts, kind="stable")
    return ts[order], price[order], size[order], buy[order]


def crossings(ts, px, start, end, seconds, lookback):
    """Scan only completed history for the level; use intrabar prints for the break."""
    edges = ts.searchsorted(np.arange(start, end + 1, seconds * SEC))
    highs = np.array([px[a:b].max() if b > a else np.nan
                      for a, b in zip(edges, edges[1:])])
    last = None
    for bar in range(lookback, len(highs)):
        history = highs[bar - lookback:bar]
        level = history.max()
        if not highs[bar] >= level + 1:  # includes gaps in the lookback
            continue
        a, b = edges[bar:bar + 2]
        i = a + np.argmax(px[a:b] >= level + 1)
        t = int(ts[i])
        if last is not None and t - last < 60 * SEC:
            continue
        last = t
        age = int(np.argmax(history[::-1])) + 1
        pivot = bar - age
        swing = age >= 3 and np.all(highs[pivot - 2:pivot] < level)
        yield t, int(level), age, bool(swing)


def flow(tape_data, t):
    ts, _, size, buy = tape_data
    a, b, c = ts.searchsorted([t - 35 * SEC, t - 5 * SEC, t])
    recent = size[b:c]
    total = recent.sum()
    share = float(recent[buy[b:c]].sum() / total) if total else None
    prior = size[a:b].sum()
    return share, float(total * 6 / prior) if prior else None


def thinning(levels, t, level):
    """Aggregate successive displayed ask changes, not inferred fills or pulls."""
    net = gross = 0
    for tick in range(level, level + 9):
        if tick not in levels:
            continue
        ts, size = levels[tick]
        a, b = ts.searchsorted([t - 5 * SEC, t])
        if b - a >= 2:
            net += int(size[a]) - int(size[b - 1])
            gross += int(np.abs(np.diff(size[a:b])).sum())
    return net / gross if gross else 0.0


def ask_levels(db, path, alias, start, end, events):
    """Read only relevant ask prices from the same feed as the NQ tape."""
    ticks = sorted({p for r in events for p in range(r["level_ticks"], r["level_ticks"] + 9)})
    if not ticks or not path.is_file():
        return {}
    # Physical row number breaks ties identically across DuckDB thread counts.
    data = db.execute(f"""
        SELECT price_ticks, ts_ns, size FROM read_parquet(?, file_row_number=true)
        WHERE alias=? AND NOT is_bid AND ts_ns>=? AND ts_ns<?
          AND price_ticks IN ({','.join(map(str, ticks))})
        ORDER BY price_ticks, ts_ns, file_row_number
    """, [str(path), alias, int(start), int(end)]).fetchnumpy()
    ticks, starts = np.unique(data["price_ticks"], return_index=True)
    return {int(p): (data["ts_ns"][a:b], data["size"][a:b])
            for p, a, b in zip(ticks, starts, [*starts[1:], None])}


def controls(ts, px, start, end):
    """Clock-sampled, not print-weighted, long returns in each five-minute block."""
    grid = np.arange(start, end, SEC)
    entry = ts.searchsorted(grid + DELAY)
    ok = (grid >= ts[0]) & (entry < len(ts))
    grid, entry = grid[ok], entry[ok]
    ok = ts[entry] + 300 * SEC <= min(end, ts[-1])
    grid, entry = grid[ok], entry[ok]
    exit_idx = ts.searchsorted(ts[entry] + 60 * SEC, side="right") - 1
    ret = (px[exit_idx] - px[entry]) * PTS_PER_TICK
    blocks = (grid - start) // (300 * SEC)
    return {k: float(ret[blocks == k].mean()) for k in np.unique(blocks)}


def outcomes(ts, px, t, end):
    i = ts.searchsorted(t + DELAY)
    if i == len(ts) or ts[i] + 300 * SEC > min(end, ts[-1]):
        return None
    horizons = (10, 60, 300)
    stops = ts.searchsorted(ts[i] + np.array(horizons) * SEC, side="right")
    path = (px[i:stops[-1]] - px[i]) * PTS_PER_TICK
    hits = np.flatnonzero((path >= 20) | (path <= -10))
    return {
        "ref_ns": int(ts[i]), "ref_points": float(px[i] * PTS_PER_TICK),
        **{f"ret{h}": float(path[j - i - 1]) for h, j in zip(horizons, stops)},
        "mfe": float(path.max()), "mae": float(-path.min()),
        "run": bool(hits.size and path[hits[0]] >= 20), "timeout": not hits.size,
    }


def extract_session(pair, label, seconds):
    start, end = pair.bounds
    nq = tape(pair.nq)
    es = tape(pair.es) if pair.es.num_rows else None
    ts, px = nq[:2]
    baseline = controls(ts, px, start, end)
    rows = []
    incomplete = 0
    for t, level, age, swing in crossings(ts, px, start, end, seconds, SPEC["lookback"]):
        result = outcomes(ts, px, t, end)
        block = (t - start) // (300 * SEC)
        if result is None or block not in baseline:
            incomplete += 1
            continue
        a, b, c, d = ts.searchsorted([t - 300 * SEC, t - 60 * SEC, t - 5 * SEC, t])
        share, pace = flow(nq, t)
        rows.append({
            "sid": pair.sid, "date": label["session_date"], "seconds": seconds,
            "ts_ns": t, "level_ticks": level, "age": age, "swing": swing,
            "minute": (t - start) / (60 * SEC), "log_age": float(np.log(age)),
            "move5": float((px[d - 1] - px[c - 1]) * PTS_PER_TICK),
            "move60": float((px[d - 1] - px[b - 1]) * PTS_PER_TICK),
            "range300": float(np.ptp(px[a:d]) * PTS_PER_TICK),
            "buy": share, "pace": pace, "es_buy": flow(es, t)[0] if es else None,
            "low": bool(label["low_tercile"]), "gex_date": label["gex_date"],
            "control": baseline[block], "excess": result["ret60"] - baseline[block],
            **result,
        })
    return rows, incomplete


def extract():
    folder = Path(load_config()["parquet_dir"])
    rows, census = [], []
    with duckdb.connect(config={"threads": 4}) as db:
        for n, label in enumerate(discovery(), 1):
            sid = label["sid"]
            pair = load_pair(folder, sid)
            if pair is None or not pair.nq.num_rows:
                raise ValueError(f"{sid}: missing discovery tape")
            events = []
            for seconds in SPEC["bars_seconds"]:
                group, incomplete = extract_session(pair, label, seconds)
                census.append(dict(sid=sid, seconds=seconds, complete=len(group), incomplete=incomplete))
                events.extend(group)
            alias = pair.nq["alias"][0].as_py()
            path = folder / f"session_id={sid}" / "depth.parquet"
            levels = ask_levels(db, path, alias, *pair.bounds, events)
            for r in events:
                r["thin"] = thinning(levels, r["ts_ns"], r["level_ticks"]) if levels else None
            rows.extend(events)
            if n == 1 or n % 10 == 0 or n == 148:
                print(f"{n}/148 sessions, {len(rows)} complete events", flush=True)
    OUT.mkdir(exist_ok=True, parents=True)
    pq.write_table(pa.Table.from_pylist(rows), OUT / "events.parquet")
    (OUT / "census.json").write_text(json.dumps(census, indent=2), "utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--extract-only", action="store_true")
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    if not args.report_only:
        extract()
    if not args.extract_only:
        from research.report_0122_breakouts import report
        report(OUT, SPEC)
