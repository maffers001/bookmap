"""Check 4 (read-only): long/short and time-of-day split of the primary breakout cell.

Source: results/NQ_INTRADAY_ROUND100_BREAKOUT/trades_ALL.csv, bracket
A_cluster_off4_age5_sl15_tp30 (EXP-0110 primary). No new simulation.

Time buckets use t_entry_s (seconds after the CME-aligned open snap), so they are
DST-safe without re-deriving UK wall clock:
  first hour  : [0, 3600)
  later       : [3600, end)   (entry cutoff 17:00 UK)

  .venv\\Scripts\\python.exe -m research.irt_lvn.check_nq_breakout_sanity
"""
from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

import numpy as np

from research.config import ROOT

SRC = ROOT / "results" / "NQ_INTRADAY_ROUND100_BREAKOUT" / "trades_ALL.csv"
OUT = ROOT / "results" / "NQ_BREAKOUT_FOLLOWUP" / "check4_sanity.md"
BRACKET = "A_cluster_off4_age5_sl15_tp30"
JUDGE = {"AUG", "SEP", "OCT"}


def _stat(rows: list[dict]) -> list[str]:
    if not rows:
        return ["0", "—", "—", "—", "—"]
    p = np.array([float(r["pnl_net"]) for r in rows])
    j = [float(r["pnl_net"]) for r in rows if r["month"] in JUDGE]
    return [
        str(len(p)),
        f"{(p > 0).mean():.0%}",
        f"{p.sum():+.1f}",
        f"{p.mean():+.2f}",
        f"{np.mean(j):+.2f} (n={len(j)})" if j else "—",
    ]


def _md(headers, rows):
    w = [max(len(str(x)) for x in col) for col in zip(headers, *rows)]
    line = lambda cells: "| " + " | ".join(str(c).ljust(w[i]) for i, c in enumerate(cells)) + " |"
    sep = "| " + " | ".join("-" * w[i] for i in range(len(headers))) + " |"
    return [line(headers), sep, *[line(r) for r in rows]]


def main() -> None:
    rows = [r for r in csv.DictReader(SRC.open(encoding="utf-8")) if r["bracket"] == BRACKET]
    assert len(rows) == 46, f"expected 46 primary-cell trades, got {len(rows)}"
    headers = ["bucket", "n", "WR", "net", "avg", "avg Aug-Oct"]
    lines = [
        "# Check 4: long/short and time-of-day split (EXP-0110 primary cell)",
        "",
        f"Source: `{SRC.relative_to(ROOT)}`, bracket `{BRACKET}`, n={len(rows)}. "
        "Read-only, no new simulation. Long = ASK breakout (side ASK), short = BID.",
        "",
    ]

    side_rows = []
    for lab, side in (("long (ASK)", "ASK"), ("short (BID)", "BID")):
        side_rows.append([lab, *_stat([r for r in rows if r["side"] == side])])
    side_rows.append(["all", *_stat(rows)])
    lines += ["## By side", "", *_md(headers, side_rows), ""]

    tod_rows = []
    for lab, lo, hi in (("first hour (0-60 min after open)", 0, 3600), ("later (60 min+)", 3600, 1e12)):
        tod_rows.append([lab, *_stat([r for r in rows if lo <= float(r["t_entry_s"]) < hi])])
    lines += ["## By time of day (since CME open snap)", "", *_md(headers, tod_rows), ""]

    cross = []
    for side in ("ASK", "BID"):
        for lab, lo, hi in (("first hour", 0, 3600), ("later", 3600, 1e12)):
            sub = [r for r in rows if r["side"] == side and lo <= float(r["t_entry_s"]) < hi]
            cross.append([f"{'long' if side == 'ASK' else 'short'} / {lab}", *_stat(sub)])
    lines += ["## Side x time of day", "", *_md(headers, cross), ""]

    by_m = defaultdict(list)
    for r in rows:
        by_m[r["month"]].append(float(r["pnl_net"]))
    months = ["APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT"]
    lines += ["## Monthly net by side", ""]
    for side, lab in (("ASK", "long"), ("BID", "short")):
        cells = []
        for m in months:
            sub = [float(r["pnl_net"]) for r in rows if r["side"] == side and r["month"] == m]
            cells.append(f"{m} {sum(sub):+.0f} ({len(sub)})" if sub else f"{m} —")
        lines.append(f"- {lab}: " + " · ".join(cells))
    lines.append("")

    # stop-rule check
    longs = sum(1 for r in rows if r["side"] == "ASK")
    shorts = len(rows) - longs
    first = sum(1 for r in rows if float(r["t_entry_s"]) < 3600)
    concentrated = min(longs, shorts) == 0 or min(first, len(rows) - first) == 0
    lines += [
        "## Stop-rule check",
        "",
        f"Long n={longs}, short n={shorts}; first-hour n={first}, later n={len(rows) - first}.",
        "**Stop rule triggered: all trades on one side or one time bucket.**"
        if concentrated else "Stop rule not triggered: both sides and both time buckets are populated.",
        "",
    ]

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"Wrote {OUT}")


if __name__ == "__main__":
    main()
