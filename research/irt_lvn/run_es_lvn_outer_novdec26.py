"""Forward retest of frozen ES LVN outer, 16 Nov - 15 Dec 2026.

Same cluster export, LVN annotation and simulator as earlier months; only the
IRT source differs (ESZ6 Trade Review file to 11 Dec, ESH7 from 14 Dec).
No shift is applied to IRT prices: alignment is asserted on open-to-17:00 bars
(the Z6 file shows H7 prices after 17:06 on 11 Dec).

    .venv\\Scripts\\python.exe -m research.irt_lvn.run_es_lvn_outer_novdec26
"""
from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import numpy as np

from research.config import ROOT, load_config
from research.irt_lvn.export_open_clusters import session_clusters
from research.irt_lvn.load_irt import load_irt_csv, session_id_to_ymd
from research.irt_lvn.study_es_lvn_bracket_8_24 import _hhmm_ns, run as simulate
from research.irt_lvn.study_open_cluster_lvn_confluence import _nearest_lvn, _tape
from research.session_clock import cme_open_uk_hhmm, shift_uk_hhmm_for_cme_open

NOV = "161126 171126 181126 191126 201126 241126 251126 271126 301126".split()
DEC = "011226 021226 031226 041226 071226 081226 101226 111226 141226 151226".split()
PARTIAL = ["091226"]  # Bookmap recording stops 14:55

IRT_Z6 = ROOT / "data" / "irt" / "ES Trade Review M1_ESZ6_ALL.csv"
IRT_H7 = ROOT / "data" / "irt" / "ES Trade Review M1_ESH7_ALL.csv"
ANN = ROOT / "results" / "OPEN_CLUSTER_LVN_CONFLUENCE_NOVDEC26"
OUT = ROOT / "results" / "ES_LVN_OUTER_832_161126_151226"


def annotate(pq: Path, irt, sid: str) -> list[dict]:
    y, m, d = session_id_to_ymd(sid)
    d0 = date(y, m, d)
    snap = _hhmm_ns(y, m, d, cme_open_uk_hhmm(d0))
    until = _hhmm_ns(y, m, d, shift_uk_hhmm_for_cme_open(d0, "17:00"))

    ts, px = _tape(pq, sid, "ES", snap, until)
    w = irt.slice_range(snap + 60_000_000_000, until)
    i = np.searchsorted(ts, w.ts_ns, side="right") - 1
    seen = (i >= 0) & (w.ts_ns <= ts[-1])
    err = float(np.median(np.abs(w.close[seen] - px[i[seen]])))
    if err >= 2.0:
        raise SystemExit(f"{sid}: IRT/tape misaligned, median error {err:.2f} pts")

    day = irt.slice_range(_hhmm_ns(y, m, d, "00:00"), snap)
    rows = session_clusters(pq, sid, "ES")
    for r in rows:
        lv = _nearest_lvn(day, snap, float(r["centre_price"]))
        r.update({k: lv.get(k) for k in ("lvn_id", "lvn_px", "lvn_dist", "n_lvn", "all_lvn")})
        r["confluence_10"] = int(lv["lvn_dist"] is not None and lv["lvn_dist"] <= 10)
    near = sum(r["confluence_10"] for r in rows)
    print(
        f"{sid}: clusters {len(rows)} near LVN {near} | align {err:.2f} "
        f"| {rows[0].get('all_lvn') if rows else '-'}",
        flush=True,
    )
    return rows


def write(path: Path, rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return path


def main() -> None:
    pq = Path(load_config()["parquet_dir"])
    z6, h7 = load_irt_csv(IRT_Z6), load_irt_csv(IRT_H7)

    def build(sids: list[str]) -> list[dict]:
        out: list[dict] = []
        for sid in sids:
            y, m, d = session_id_to_ymd(sid)
            out += annotate(pq, z6 if date(y, m, d) <= date(2026, 12, 11) else h7, sid)
        return out

    frozen = dict(
        near_pts=10.0, offset=2.0, entry_until="17:00", eos="21:00", sls=[8.0],
        tps=[32.0], level_mode="outer", min_open_dist=3.0, market="ES", min_size=0.0,
    )
    months = {
        mo: write(ANN / mo / "clusters_with_lvn.csv", build(s))
        for mo, s in (("NOV", NOV), ("DEC", DEC))
    }
    simulate(out_dir=OUT, month_paths=months, **frozen)
    partial = write(ANN / "PARTIAL" / "clusters_with_lvn.csv", build(PARTIAL))
    simulate(out_dir=OUT / "partial_091226", month_paths={"DEC": partial}, **frozen)


if __name__ == "__main__":
    main()
