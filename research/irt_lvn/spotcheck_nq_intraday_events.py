"""Hand spot-check of armed events against raw NQ depth + tape (independent code path)."""
from __future__ import annotations

import csv
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pyarrow.compute as pc
import pyarrow.parquet as pq

from research.config import ROOT, load_config
from research.irt_lvn.events import PTS_PER_TICK
from research.irt_lvn.study_nq_intraday_round_cluster import NS, _load_tape, _session_times
from research.irt_lvn.study_es_lvn_bracket_8_24 import _fmt_uk


def main() -> None:
    pq_dir = Path(load_config()["parquet_dir"])
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "results" / "NQ_INTRADAY_ROUND100"
    evs = list(csv.DictReader((out / "events.csv").open(encoding="utf-8")))
    picks = []
    for want in ("A", "A", "B"):
        for e in evs:
            if e["group"] == want and e["end_reason"] == "pulled" and e not in picks and int(e["post30"]):
                picks.append(e)
                break
    for e in picks:
        sid = e["session_id"]
        px_t = int(round(float(e["px"]) / PTS_PER_TICK))
        is_bid = e["side"] == "BID"
        birth, end = int(e["birth_ns"]), int(e["end_ns"])
        print("=" * 78)
        print(f"{sid} {e['side']} {e['px']} size={e['size']} group={e['group']} rn={e['rn']} "
              f"rdist={e['rdist']} birth={_fmt_uk(birth)} end={_fmt_uk(end)} ({e['end_reason']})")
        # independent read of depth rows for that exact side/price around the event
        t = pq.read_table(
            pq_dir / f"session_id={sid}" / "depth.parquet",
            columns=["ts_ns", "role", "is_bid", "price_ticks", "size"],
            filters=[("role", "=", "NQ"), ("price_ticks", "=", px_t), ("is_bid", "=", is_bid)],
        )
        ts = t.column("ts_ns").to_numpy().astype(np.int64)
        sz = t.column("size").to_numpy().astype(np.int64)
        o = np.argsort(ts, kind="stable")
        ts, sz = ts[o], sz[o]
        k = (ts >= birth - 120 * NS) & (ts <= end + 5 * NS)
        print("  depth updates at this price (UK time, size):")
        shown = 0
        for a, b in zip(ts[k], sz[k]):
            print(f"    {_fmt_uk(int(a))[11:23]}  {int(b)}")
            shown += 1
            if shown >= 8:
                print("    ...")
                break
        pre = sz[ts < birth]
        print(f"  size just before birth: {int(pre[-1]) if len(pre) else 'n/a'}")
        # tape: price at birth, any print through level since open, first touch afterwards
        t_ts, t_px, _ = _load_tape(pq_dir, sid)
        _, open_ns, until_ns, _ = _session_times(sid, "17:00", "21:00")
        jb = int(np.searchsorted(t_ts, birth, side="right")) - 1
        seg = t_px[int(np.searchsorted(t_ts, open_ns - 60 * NS)): jb + 1]
        through = (seg <= float(e["px"])) if is_bid else (seg >= float(e["px"]))
        print(f"  last print at birth {t_px[jb]:.2f} (dist {abs(t_px[jb]-float(e['px'])):.2f}); "
              f"prints through level since open-60s: {int(through.sum())}")
        lo = int(np.searchsorted(t_ts, birth)); hi = int(np.searchsorted(t_ts, end))
        s2 = t_px[lo:hi]
        th = (s2 <= float(e["px"])) if is_bid else (s2 >= float(e["px"]))
        if th.any():
            jj = lo + int(np.argmax(th))
            print(f"  first touch while armed: {_fmt_uk(int(t_ts[jj]))[11:23]} @ {t_px[jj]:.2f}")
        else:
            print("  no touch while armed (pulled/expired first)")


if __name__ == "__main__":
    main()
