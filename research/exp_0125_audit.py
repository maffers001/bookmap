"""EXP-0125 data audit: time zone, gaps, Bookmap agreement, rolls, bar agreement. No outcomes.

python -m research.exp_0125_audit
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import numpy as np

from research.config import ROOT, load_config
from research.exp_0125_data import BARS30, TICKS
from research.features.vix import sid_to_date

OUT = ROOT / "results" / "EXP-0125"
CHI = ZoneInfo("America/Chicago")


def utc(ts: int) -> datetime:
    return datetime.fromtimestamp(int(ts), tz=timezone.utc)


def halt_starts(db, path: Path) -> dict:
    """Chicago clock time of the last print before each gap of 45-90 minutes."""
    rows = db.execute(f"""
        SELECT prev, ts_s FROM (
            SELECT ts_s, lag(ts_s) OVER (ORDER BY ts_s) AS prev
            FROM (SELECT DISTINCT ts_s FROM '{path.as_posix()}'))
        WHERE ts_s - prev BETWEEN 2700 AND 5400 ORDER BY ts_s
    """).fetchall()
    out: dict[str, dict[str, int]] = {}
    for prev, _ in rows:
        local = utc(prev).astimezone(CHI)
        month = local.strftime("%Y-%m")
        key = local.strftime("%H:%M")
        out.setdefault(month, {}).setdefault(key, 0)
        out[month][key] += 1
    return out


def long_gaps(db, path: Path, seconds: int = 600) -> list[dict]:
    """Gaps over ten minutes that are not the daily halt or a weekend."""
    rows = db.execute(f"""
        SELECT prev, ts_s FROM (
            SELECT ts_s, lag(ts_s) OVER (ORDER BY ts_s) AS prev
            FROM (SELECT DISTINCT ts_s FROM '{path.as_posix()}'))
        WHERE ts_s - prev > {seconds} ORDER BY ts_s
    """).fetchall()
    out = []
    for prev, now in rows:
        a, b = utc(prev).astimezone(CHI), utc(now).astimezone(CHI)
        hours = (now - prev) / 3600
        daily_halt = a.hour == 15 and b.hour == 17 and hours < 1.2
        weekend = a.weekday() == 4 and b.weekday() == 6 and hours < 50
        if not (daily_halt or weekend):
            out.append({"from_chicago": a.isoformat(), "to_chicago": b.isoformat(),
                        "hours": round(hours, 2)})
    return out


def bookmap_match(db) -> list[dict]:
    """Per session: share of Bookmap seconds whose last NQ price matches IRT."""
    folder = Path(load_config()["parquet_dir"])
    out = []
    for path in sorted(folder.glob("session_id=*")):
        sid = path.name.split("=", 1)[1]
        if len(sid) != 6 or not sid.isdigit():
            continue
        day = sid_to_date(sid)
        trades = (path / "trades.parquet").as_posix()
        bm = db.execute(f"""
            SELECT ts_ns // 1000000000 AS ts_s, last(price) * 0.25 AS px, any_value(symbol)
            FROM read_parquet('{trades}', file_row_number=true, hive_partitioning=false)
            WHERE role='NQ' AND alias=(
                SELECT alias FROM read_parquet('{trades}', hive_partitioning=false)
                WHERE role='NQ' GROUP BY alias ORDER BY count(*) DESC LIMIT 1)
            GROUP BY 1 ORDER BY 1
        """).fetchall()
        if not bm:
            continue
        ts = np.array([r[0] for r in bm], dtype=np.int64)
        px = np.array([r[1] for r in bm], dtype=float)
        irt = db.execute(f"""
            SELECT ts_s, price FROM read_parquet('{TICKS.as_posix()}', file_row_number=true)
            WHERE ts_s BETWEEN {int(ts[0]) - 7300} AND {int(ts[-1]) + 7300}
            ORDER BY ts_s, file_row_number
        """).fetchnumpy()
        if len(irt["ts_s"]) == 0:
            continue
        its, ipx = irt["ts_s"], irt["price"]
        step = slice(None, None, max(1, len(ts) // 3000))
        # The export may be price-adjusted, so judge a time shift by how constant
        # the price difference is, not by the difference itself.
        results = {}
        for shift in (-7200, -3600, -1, 0, 1, 3600, 7200):
            hi = its.searchsorted(ts[step] + shift, side="right") - 1
            ok = (hi >= 0) & (np.abs(its[np.clip(hi, 0, None)] - ts[step] - shift) <= 5)
            if ok.mean() < 0.5:
                continue
            diff = ipx[hi[ok]] - px[step][ok]
            centre = float(np.median(diff))
            results[shift] = (float(np.mean(np.abs(diff - centre) <= 1.0)), centre,
                              float(ok.mean()))
        if not results:
            continue
        best = max(results, key=lambda s: results[s][0])
        share, centre, covered = results[best]
        out.append({"sid": sid, "date": day.isoformat(), "symbol": bm[0][2],
                    "best_shift_s": best, "within_1pt_of_offset": round(share, 3),
                    "price_offset": centre, "coverage": round(covered, 3)})
    return out


def roll_candidates(db, path: Path, column: str) -> list[dict]:
    """Price jumps across the daily halt, large ones only, near quarterly expiry months."""
    rows = db.execute(f"""
        WITH t AS (SELECT ts_s, {column} AS px, row_number() OVER () AS n FROM '{path.as_posix()}'),
        g AS (SELECT ts_s, px, lag(ts_s) OVER (ORDER BY ts_s, n) AS pts,
                     lag(px) OVER (ORDER BY ts_s, n) AS ppx FROM t)
        SELECT pts, ts_s, ppx, px FROM g WHERE ts_s - pts > 2700 AND abs(px - ppx) > 100 ORDER BY ts_s
    """).fetchall()
    return [{"before": utc(a).isoformat(), "after": utc(b).isoformat(),
             "jump_pts": round(d - c, 2)} for a, b, c, d in rows
            if utc(b).month in (3, 6, 9, 12) and 5 <= utc(b).day <= 22]


def bar_agreement(db) -> dict:
    """30-second bars built from ticks against the exported 30-second bars.

    Each day's median high difference is removed first, because one export may
    be price-adjusted.
    """
    out = {}
    for label, shift in (("aligned", 0), ("one_bar_early", -30), ("one_bar_late", 30)):
        row = db.execute(f"""
            WITH b AS (SELECT (ts_s // 30) * 30 AS t, max(price) AS h, min(price) AS l
                       FROM '{TICKS.as_posix()}' GROUP BY 1),
            j AS (SELECT e.ts_s // 86400 AS d, b.h - e.h AS dh, b.l - e.l AS dl
                  FROM '{BARS30.as_posix()}' e JOIN b ON b.t = e.ts_s + {shift}),
            m AS (SELECT d, median(dh) AS off FROM j GROUP BY d)
            SELECT count(*), avg((abs(dh - off) <= 0.5 AND abs(dl - off) <= 0.5)::INT)
            FROM j JOIN m USING (d)
        """).fetchone()
        out[label] = {"bars": row[0], "high_low_within_2_ticks": row[1]}
    return out


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    db = duckdb.connect()
    sessions = bookmap_match(db)
    report = {
        "halts_ticks": halt_starts(db, TICKS),
        "halts_30s": halt_starts(db, BARS30),
        "gaps_ticks": long_gaps(db, TICKS),
        "gaps_30s": long_gaps(db, BARS30),
        "rolls_ticks": roll_candidates(db, TICKS, "price"),
        "rolls_30s": roll_candidates(db, BARS30, "c"),
        "bar_agreement": bar_agreement(db),
        "bookmap": sessions,
    }
    (OUT / "data_audit.json").write_text(json.dumps(report, indent=2), "utf8")
    shifts = {}
    for row in sessions:
        shifts[row["best_shift_s"]] = shifts.get(row["best_shift_s"], 0) + 1
    print("sessions", len(sessions), "shifts", shifts, "median share",
          float(np.median([r["within_1pt_of_offset"] for r in sessions])))
    for row in sessions:
        print("  ", row["date"], row["symbol"], row["best_shift_s"],
              row["within_1pt_of_offset"], row["price_offset"])
    for key in ("halts_ticks", "halts_30s", "rolls_ticks", "rolls_30s", "bar_agreement"):
        print(key, report[key])
    for key in ("gaps_ticks", "gaps_30s"):
        print(key, len(report[key]))
        for gap in report[key]:
            print("  ", gap)


if __name__ == "__main__":
    main()
