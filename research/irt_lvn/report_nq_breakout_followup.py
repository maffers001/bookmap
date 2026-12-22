"""Gate statistics for the NQ breakout follow-up checks (EXP-0113..0116).

Reads the frozen-cell trade files and writes ``results/NQ_BREAKOUT_FOLLOWUP/check3_bands.md``
with the EXP-0110 promote gates for the band/sticky events (check 3). Checks 1 and 2 write
their own markdown (``check1_eaten_pulled.md``, ``check2_open/summary.md``).

    .venv\\Scripts\\python.exe -m research.irt_lvn.report_nq_breakout_followup
"""
from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

import numpy as np

from research.config import ROOT

OUT = ROOT / "results" / "NQ_BREAKOUT_FOLLOWUP"
CHECK3 = OUT / "check3_breakout" / "trades_ALL.csv"
JUDGE = {"AUG", "SEP", "OCT"}
DISC = {"APR", "MAY", "JUN", "JUL"}
BRACKET = "{arm}_cluster_off4_age5_sl15_tp30"


def _load(arm: str) -> list[dict]:
    rows = [r for r in csv.DictReader(CHECK3.open(encoding="utf-8")) if r["bracket"] == BRACKET.format(arm=arm)]
    for r in rows:
        r["pnl_net"] = float(r["pnl_net"])
    return rows


def _boot_p(a, b, n=10_000, seed=7):
    rng = np.random.default_rng(seed)
    ma = rng.choice(a, size=(n, len(a))).mean(axis=1)
    mb = rng.choice(b, size=(n, len(b))).mean(axis=1)
    return float((ma <= mb).mean())


def _summ(rows):
    p = np.array([r["pnl_net"] for r in rows])
    by_m: dict[str, float] = defaultdict(float)
    for r in rows:
        by_m[r["month"]] += r["pnl_net"]
    best = max(by_m, key=by_m.get)
    rest = [r["pnl_net"] for r in rows if r["month"] != best]
    jud = [r["pnl_net"] for r in rows if r["month"] in JUDGE]
    disc = [r["pnl_net"] for r in rows if r["month"] in DISC]
    return {
        "n": len(p), "wr": float((p > 0).mean()), "avg": float(p.mean()), "net": float(p.sum()),
        "mo_pos": sum(1 for v in by_m.values() if v > 0), "mo_n": len(by_m),
        "avg_disc": float(np.mean(disc)) if disc else None, "n_disc": len(disc),
        "avg_judge": float(np.mean(jud)) if jud else None, "n_judge": len(jud),
        "avg_drop_best": float(np.mean(rest)) if rest else None, "best_month": best,
        "by_month": dict(by_m),
    }


def _f(v, f="{:+.2f}"):
    return "—" if v is None else f.format(v)


def main() -> None:
    A, B = _load("A"), _load("B")
    sa, sb = _summ(A), _summ(B)
    pa = _boot_p([r["pnl_net"] for r in A], [r["pnl_net"] for r in B])
    d = sa["avg"] - sb["avg"]
    gates = {
        "A positive Aug-Oct": (sa["avg_judge"] or 0) > 0,
        "A beats B same cell": d > 0,
        "A positive after dropping best month": (sa["avg_drop_best"] or 0) > 0,
        "bootstrap P(A<=B) < 0.10": pa < 0.10,
    }
    lines = [
        "# Check 3: aggregated bands + sticky age (EXP-0116, H114)",
        "",
        "Events: `results/NQ_BREAKOUT_FOLLOWUP/check3_events/events.csv` (8-tick bins, p99 threshold, "
        "sticky end on a 60 s dip below 50%). Frozen primary breakout cell: cluster, offset 4, min-age 5, "
        "SL15/TP30, 120 s fill window. Apr-Oct only.",
        "",
        "| arm | n | WR | net | avg | +mo | Apr-Jul avg (n) | Aug-Oct avg (n) | drop-best avg (best month) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for lab, s in (("A (near hundreds)", sa), ("B (control)", sb)):
        lines.append(
            f"| {lab} | {s['n']} | {s['wr']:.0%} | {s['net']:+.0f} | {s['avg']:+.2f} | {s['mo_pos']}/{s['mo_n']} | "
            f"{_f(s['avg_disc'])} ({s['n_disc']}) | {_f(s['avg_judge'])} ({s['n_judge']}) | "
            f"{_f(s['avg_drop_best'])} ({s['best_month']}) |"
        )
    lines += ["", f"A - B = {d:+.2f} pts/trade; bootstrap P(A <= B) = {pa:.3f} (10k draws, seed 7).", "",
              "## Gate table", "", "| gate | result | pass |", "| --- | --- | --- |"]
    for g, ok in gates.items():
        val = {
            "A positive Aug-Oct": _f(sa["avg_judge"]),
            "A beats B same cell": f"{d:+.2f}",
            "A positive after dropping best month": _f(sa["avg_drop_best"]),
            "bootstrap P(A<=B) < 0.10": f"{pa:.3f}",
        }[g]
        lines.append(f"| {g} | {val} | {'yes' if ok else 'no'} |")
    passed = all(gates.values())
    lines += ["", f"Overall: **{'passes all four gates' if passed else 'fails'}** "
              f"({sum(gates.values())}/4 gates). Offset consistency not computed for this check "
              "(only offset 4 was run on the band events).", ""]
    (OUT / "check3_bands.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"Wrote {OUT / 'check3_bands.md'}")


if __name__ == "__main__":
    main()
