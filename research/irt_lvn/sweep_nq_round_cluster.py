"""Sensitivity sweep for study_nq_round_cluster_fade (anchor / near / size / offset)."""
from __future__ import annotations

import csv
import subprocess
import sys
from pathlib import Path

from research.config import ROOT

CFGS = {
    "A_cluster_near5_sz40": ["--anchor", "cluster", "--round-near", "5", "--min-size", "40"],
    "B_round_near5_sz40": ["--anchor", "round", "--round-near", "5", "--min-size", "40"],
    "C_outer_near5_sz40": ["--anchor", "outer", "--round-near", "5", "--min-size", "40"],
    "D_cluster_near2_sz40": ["--anchor", "cluster", "--round-near", "2", "--min-size", "40"],
    "E_cluster_near5_sz70": ["--anchor", "cluster", "--round-near", "5", "--min-size", "70"],
    "F_cluster_near8_sz40": ["--anchor", "cluster", "--round-near", "8", "--min-size", "40"],
}
COMMON = ["--offsets", "0,4,8", "--sls", "10,15,20,30", "--tps", "20,30,40,60"]


def main() -> None:
    for name, args in CFGS.items():
        out = ROOT / "results" / f"NQ_ROUND100_{name}"
        subprocess.run(
            [sys.executable, "-m", "research.irt_lvn.study_nq_round_cluster_fade",
             "--out", str(out), *args, *COMMON],
            stdout=subprocess.DEVNULL, check=True, cwd=ROOT,
        )
        g = list(csv.DictReader((out / "grid.csv").open(encoding="utf-8")))

        def pick(grp: str, asym: bool):
            return [x for x in g if x["group"] == grp and int(x["n"]) > 0
                    and ((float(x["tp"]) > float(x["sl"])) == asym)]

        def mean_avg(L):
            return sum(float(x["avg"]) for x in L) / len(L) if L else float("nan")

        an, af = pick("NEAR", True), pick("FAR", True)
        sn, sf = pick("NEAR", False), pick("FAR", False)
        n_cell = sum(int(x["n"]) for x in an) // max(len(an), 1)
        print(f"{name}  (~{n_cell} trades/NEAR cell)")
        print(f"   ASYM TP>SL  mean avg  NEAR {mean_avg(an):+.2f}  FAR {mean_avg(af):+.2f}  "
              f"| +cells NEAR {sum(float(x['avg'])>0 for x in an)}/{len(an)}  "
              f"FAR {sum(float(x['avg'])>0 for x in af)}/{len(af)}")
        print(f"   SYM/rev TP<=SL mean avg NEAR {mean_avg(sn):+.2f}  FAR {mean_avg(sf):+.2f}  "
              f"| +cells NEAR {sum(float(x['avg'])>0 for x in sn)}/{len(sn)}")
        for b in sorted(an, key=lambda x: -float(x["avg"]))[:3]:
            print(f"   best asym: off{b['offset']} SL{b['sl']}/TP{b['tp']} n={b['n']} "
                  f"WR={100*float(b['wr']):.0f}% net={float(b['net']):+.0f} "
                  f"avg={float(b['avg']):+.2f} +mo={b['mo_pos']}/{b['mo_n']}")


if __name__ == "__main__":
    main()
