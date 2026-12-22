"""Census of NQ depth-size percentiles in the first 30 RTH minutes (no P&L)."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from research.config import load_config
from research.correlated.harness import list_sessions
from research.irt_lvn.load_irt import session_id_to_ymd
from research.irt_lvn.run_hold_break_of import load_depth_window_with_book
from research.irt_lvn.study_nq_intraday_round_cluster import NS, _session_times


def main() -> None:
    import sys

    market = sys.argv[1] if len(sys.argv) > 1 else "NQ"
    pq_dir = Path(load_config()["parquet_dir"])
    sess = [s for s in list_sessions(pq_dir) if session_id_to_ymd(s)[1] in (4, 7, 10)]
    sess = sess[::4]  # sample across Apr / Jul / Oct
    rows = []
    for sid in sess:
        _, open_ns, until_ns, _ = _session_times(sid, "17:00", "21:00")
        dep, _, _ = load_depth_window_with_book(pq_dir, sid, market, (open_ns, open_ns + 30 * 60 * NS))
        if dep.num_rows == 0:
            continue
        sz = dep.column("size").to_numpy().astype(np.float64)
        sz = sz[sz > 0]
        p = np.percentile(sz, [50, 90, 99, 99.5, 99.9])
        rows.append(p)
        print(f"{sid}: n={len(sz)} p50={p[0]:.0f} p90={p[1]:.0f} p99={p[2]:.0f} p99.5={p[3]:.0f} p99.9={p[4]:.0f}", flush=True)
    a = np.array(rows)
    print("median across sessions:", np.round(np.median(a, axis=0), 1), "(p50,p90,p99,p99.5,p99.9)")


if __name__ == "__main__":
    main()
