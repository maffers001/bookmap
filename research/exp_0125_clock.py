"""EXP-0125: infer each export's clock from the US cash-open volume jump. No outcomes.

The largest one-minute volume increase in late morning (UTC-like file time) on
most days is the 08:30 release or cash open. Comparing its file time with the
true Chicago time gives the file's offset from UTC.

python -m research.exp_0125_clock
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import duckdb
import numpy as np

from research.exp_0125_data import BARS30, TICKS

CHI = ZoneInfo("America/Chicago")


def true_open_minute_utc(day: date) -> int:
    opening = datetime.combine(day, time(8, 30), tzinfo=CHI).astimezone(timezone.utc)
    return opening.hour * 60 + opening.minute


def daily_offsets(path) -> list[tuple[date, int, float]]:
    """For each weekday, the file-minus-UTC hour offset with the biggest open jump."""
    db = duckdb.connect()
    rows = db.execute(
        f"SELECT ts_s // 86400 AS d, (ts_s % 86400) // 60 AS mi, sum(vol) AS v "
        f"FROM '{path.as_posix()}' GROUP BY 1, 2"
    ).fetchall()
    days: dict[int, dict[int, float]] = {}
    for d, mi, v in rows:
        days.setdefault(d, {})[mi] = v
    out = []
    for d, minutes in sorted(days.items()):
        day = date(1970, 1, 1) + timedelta(days=int(d))
        if day.weekday() >= 5 or len(minutes) < 600:
            continue
        base = true_open_minute_utc(day)
        scores = {}
        for offset in (-2, -1, 0, 1, 2):
            start = base + 60 * offset
            after = [minutes.get(start + k, 0.0) for k in range(0, 5)]
            before = [minutes.get(start - k, 0.0) for k in range(1, 6)]
            scores[offset] = (np.mean(after) + 1.0) / (np.mean(before) + 1.0)
        best = max(scores, key=scores.get)
        out.append((day, best, float(scores[best])))
    return out


def runs(rows):
    out: list[list] = []
    for day, offset, _ in rows:
        if out and out[-1][0] == offset:
            out[-1][2] = day
            out[-1][3] += 1
        else:
            out.append([offset, day, day, 1])
    return out


def main() -> None:
    for path in (BARS30, TICKS):
        print(path.name)
        for offset, first, last, n in runs(daily_offsets(path)):
            print(f"   offset {offset:+d}h  {first} .. {last}  ({n} days)")


if __name__ == "__main__":
    main()
