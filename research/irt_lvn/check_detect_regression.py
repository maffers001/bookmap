"""Regression gate for ``detect_session`` defaults (EXP-0116 precondition).

With default options (band_ticks=0, sticky_sec=0) the detector must reproduce the frozen
``results/NQ_INTRADAY_ROUND100/events.csv`` rows exactly for the reference sessions.
If this fails, the band/sticky check must not run.

    .venv\\Scripts\\python.exe -m research.irt_lvn.check_detect_regression
"""
from __future__ import annotations

import csv
import sys
from collections import defaultdict
from pathlib import Path

from research.config import ROOT, load_config
from research.irt_lvn.study_nq_intraday_round_cluster import EVENT_FIELDS, detect_session

FROZEN = ROOT / "results" / "NQ_INTRADAY_ROUND100" / "events.csv"
SESSIONS = ("010426", "160426", "291026")
KW = dict(until="17:00", eos="21:00", large_pct=99.0, large_floor=40, min_dist=15.0,
          max_arm_min=90.0, near=10.0, far=25.0, step=100.0)


def _same(a: str, b: str) -> bool:
    if a == b:
        return True
    try:
        return float(a) == float(b)
    except ValueError:
        return False


def main() -> int:
    pq_dir = Path(load_config()["parquet_dir"])
    frozen: dict[str, list[dict]] = defaultdict(list)
    for r in csv.DictReader(FROZEN.open(encoding="utf-8")):
        if r["session_id"] in SESSIONS:
            frozen[r["session_id"]].append(r)
    ok = True
    for sid in SESSIONS:
        evs, _cen = detect_session(pq_dir, sid, **KW)
        new = [{k: str(e[k]) for k in EVENT_FIELDS} for e in evs]
        old = [{k: r[k] for k in EVENT_FIELDS} for r in frozen[sid]]
        same = len(new) == len(old) and all(
            all(_same(n[k], o[k]) for k in EVENT_FIELDS) for n, o in zip(new, old)
        )
        print(f"{sid}: frozen={len(old)} recomputed={len(new)} -> {'IDENTICAL' if same else 'DIFFERENT'}")
        ok &= same
    print("REGRESSION PASS" if ok else "REGRESSION FAIL: do not run check 3")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
