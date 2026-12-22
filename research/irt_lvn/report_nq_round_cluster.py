"""Drill-down for NQ round-100 cluster fade: key brackets, size cuts, monthly split."""
from __future__ import annotations

import csv
import subprocess
import sys
from collections import defaultdict

import numpy as np

from research.config import ROOT

BR = [(10, 20), (15, 30), (20, 40), (20, 30), (30, 60)]


def run(name: str, size: int, near: float = 5.0, anchor: str = "cluster") -> None:
    out = ROOT / "results" / f"NQ_ROUND100_{name}"
    subprocess.run(
        [sys.executable, "-m", "research.irt_lvn.study_nq_round_cluster_fade",
         "--out", str(out), "--anchor", anchor, "--round-near", str(near),
         "--min-size", str(size), "--offsets", "4,8",
         "--sls", ",".join(str(s) for s in sorted({b[0] for b in BR})),
         "--tps", ",".join(str(t) for t in sorted({b[1] for b in BR}))],
        stdout=subprocess.DEVNULL, check=True, cwd=ROOT,
    )
    g = list(csv.DictReader((out / "grid.csv").open(encoding="utf-8")))
    tr = list(csv.DictReader((out / "trades_ALL.csv").open(encoding="utf-8")))
    print(f"\n=== {name}  size>={size} near<={near} anchor={anchor} ===")
    print(f"{'off':>3} {'SL/TP':>6} | {'NEAR n':>6} {'WR':>4} {'net':>6} {'avg':>6} {'+mo':>4} | "
          f"{'FAR n':>5} {'avg':>6}")
    for off in (4.0, 8.0):
        for sl, tp in BR:
            def cell(grp):
                return next((x for x in g if x["group"] == grp and float(x["offset"]) == off
                             and float(x["sl"]) == sl and float(x["tp"]) == tp), None)
            a, b = cell("NEAR"), cell("FAR")
            if not a or int(a["n"]) == 0:
                continue
            far = f"{int(b['n']):>5} {float(b['avg']):>+6.2f}" if b and int(b["n"]) else "    -      -"
            print(f"{off:>3g} {sl:>3}/{tp:<3}| {int(a['n']):>6} {float(a['wr']):>4.0%} "
                  f"{float(a['net']):>+6.0f} {float(a['avg']):>+6.2f} {a['mo_pos']}/{a['mo_n']:<2} | {far}")
    # monthly split for 15/30 off 4 and 8
    for off in (4, 8):
        key = f"NEAR_off{off}_sl15_tp30"
        by = defaultdict(list)
        for t in tr:
            if t["bracket"] == key:
                by[t["month"]].append(float(t["pnl_net"]))
        if by:
            parts = " ".join(f"{m}:{len(v)}/{sum(v):+.0f}" for m, v in sorted(
                by.items(), key=lambda kv: ["APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT"].index(kv[0])))
            v = np.array([x for L in by.values() for x in L])
            se = v.std(ddof=1) / np.sqrt(len(v))
            print(f"  15/30 off{off} by month (n/net): {parts}  | avg {v.mean():+.2f} ± {se:.2f} SE (t={v.mean()/se:+.1f})")


if __name__ == "__main__":
    run("R70", 70)
    run("R100", 100)
    run("R70_near3", 70, near=3.0)
    run("R70_round", 70, anchor="round")
