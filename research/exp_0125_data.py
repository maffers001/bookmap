"""EXP-0125 data preparation: cache the two IRT exports as UTC parquet (no outcomes).

The exports are not in one time zone. Offsets (file time minus UTC, hours) were
inferred from the daily halt and the US cash-open volume jump
(research/exp_0125_clock.py) and are applied here.

python -m research.exp_0125_data
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import duckdb

from research.config import ROOT

TICK_CSV = ROOT / "data" / "irt" / "@NQ#_Export_1tick.csv"
TICKS = ROOT / "data" / "irt" / "nq_1tick.parquet"
BAR_CSV = Path(r"C:\Work\Mat\trade-processor\irt\exports\@NQ#_Export.csv")
BARS30 = ROOT / "data" / "irt" / "nq_30s.parquet"

# (file time from which the offset applies, hours to subtract)
TICK_OFFSETS = (("2026-01-01T00:00", 1), ("2026-04-27T22:00", 0))
BAR_OFFSETS = (("2025-01-01T00:00", -1), ("2026-03-08T00:00", 0), ("2026-03-23T22:00", 1))


def _epoch(text: str) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp())


def _utc_sql(column: str, table) -> str:
    cases = " ".join(
        f"WHEN {column} >= {_epoch(start)} THEN {column} - {hours * 3600}"
        for start, hours in reversed(table)
    )
    return f"CASE {cases} END"


def build() -> None:
    db = duckdb.connect()
    if not TICKS.exists():
        # File order is preserved, so prints within one second keep their sequence.
        db.execute(f"""
            COPY (SELECT {_utc_sql('f', TICK_OFFSETS)} AS ts_s, price, vol FROM (
                SELECT epoch_ms(CAST("DATE" AS TIMESTAMP)) // 1000 AS f,
                       "PRICE" AS price, "TICKVOL" AS vol
                FROM read_csv('{TICK_CSV.as_posix()}', delim='\t', header=true)))
            TO '{TICKS.as_posix()}' (FORMAT parquet, COMPRESSION zstd)
        """)
    if not BARS30.exists():
        # The export stamps a 30-second bar at its close; t is the bar open in UTC.
        db.execute(f"""
            COPY (SELECT {_utc_sql('f', BAR_OFFSETS)} - 30 AS ts_s, o, h, l, c, vol FROM (
                SELECT epoch_ms(CAST("Date Time" AS TIMESTAMP)) // 1000 AS f,
                       "Open" AS o, "High" AS h, "Low" AS l, "Last" AS c, "Volume" AS vol
                FROM read_csv('{BAR_CSV.as_posix()}', header=true)))
            TO '{BARS30.as_posix()}' (FORMAT parquet, COMPRESSION zstd)
        """)
    for path in (TICKS, BARS30):
        print(path.name, db.execute(
            f"SELECT count(*), make_timestamp(min(ts_s)*1000000), "
            f"make_timestamp(max(ts_s)*1000000) FROM '{path.as_posix()}'"
        ).fetchall())


if __name__ == "__main__":
    build()
