"""Penetration (race) analysis + CI / drop-best-month report for the NQ intraday round-hundred study."""
from __future__ import annotations

import csv
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

from research.config import ROOT, load_config
from research.irt_lvn.study_es_lvn_bracket_8_24 import _md_table
from research.irt_lvn.study_nq_intraday_round_cluster import (
    NS,
    _first_touch,
    _load_events,
    _load_tape,
    _session_times,
)

OUT = ROOT / "results" / "NQ_INTRADAY_ROUND100"
PRIMARY = dict(anchor="cluster", offset=4.0, min_age=5.0, sl=15.0, tp=30.0)
MONTH_ORDER = ["APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT"]
RNG = np.random.default_rng(7)


def _boot_mean(x: np.ndarray, n: int = 10000) -> tuple[float, float, float]:
    idx = RNG.integers(0, len(x), size=(n, len(x)))
    m = x[idx].mean(axis=1)
    return float(x.mean()), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def _boot_diff(a: np.ndarray, b: np.ndarray, n: int = 10000) -> tuple[float, float, float, float]:
    ma = a[RNG.integers(0, len(a), size=(n, len(a)))].mean(axis=1)
    mb = b[RNG.integers(0, len(b), size=(n, len(b)))].mean(axis=1)
    d = ma - mb
    return float(a.mean() - b.mean()), float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5)), float((d >= 0).mean())


def _load_trades_csv(path: Path) -> list[dict]:
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    for r in rows:
        r["pnl_net"] = float(r["pnl_net"])
        for k in ("offset", "min_age", "sl", "tp"):
            r[k] = float(r[k])
    return rows


def ci_section() -> list[str]:
    trades = _load_trades_csv(OUT / "trades_ALL.csv")

    def pick(arm):
        return [t for t in trades if t["arm"] == arm and t["anchor"] == PRIMARY["anchor"]
                and t["offset"] == PRIMARY["offset"] and t["min_age"] == PRIMARY["min_age"]
                and t["sl"] == PRIMARY["sl"] and t["tp"] == PRIMARY["tp"]]

    A, B = pick("A"), pick("B")
    a = np.array([t["pnl_net"] for t in A])
    b = np.array([t["pnl_net"] for t in B])
    lines = ["## Primary cell: confidence intervals (cluster, off4, age5, SL15/TP30)", ""]
    rows = []
    for name, x in (("A (near hundreds)", a), ("B (control)", b)):
        m, lo, hi = _boot_mean(x)
        rows.append([name, str(len(x)), f"{m:+.2f}", f"[{lo:+.2f}, {hi:+.2f}]",
                     f"{m / (x.std(ddof=1) / np.sqrt(len(x))):+.2f}"])
    lines += _md_table(["arm", "n", "avg", "95% bootstrap CI", "t"], rows, right={1, 2, 3, 4})
    d, lo, hi, p_ge = _boot_diff(a, b)
    lines += ["", f"A - B = **{d:+.2f}** pts/trade, 95% CI [{lo:+.2f}, {hi:+.2f}]; "
              f"bootstrap P(A >= B) = {p_ge:.3f}.", ""]

    lines += ["### By month (n / net)", ""]
    mrows = []
    for arm, T in (("A", A), ("B", B)):
        by = defaultdict(list)
        for t in T:
            by[t["month"]].append(t["pnl_net"])
        mrows.append([arm] + [f"{len(by[m])}/{sum(by[m]):+.0f}" if m in by else "—" for m in MONTH_ORDER])
    lines += _md_table(["arm", *MONTH_ORDER], mrows, right=set(range(1, 8))) + [""]

    lines += ["### Drop-best-month", ""]
    drows = []
    for arm, T in (("A", A), ("B", B)):
        by = defaultdict(float)
        for t in T:
            by[t["month"]] += t["pnl_net"]
        best = max(by, key=by.get)
        rest = [t["pnl_net"] for t in T if t["month"] != best]
        drows.append([arm, best, f"{by[best]:+.0f}", str(len(rest)),
                      f"{np.mean(rest):+.2f}", f"{np.sum(rest):+.0f}"])
    lines += _md_table(["arm", "best month", "its net", "n left", "avg left", "net left"], drows,
                       right={2, 3, 4, 5}) + [""]

    # Robustness across every cluster-anchor cell in the grid
    g = list(csv.DictReader((OUT / "grid.csv").open(encoding="utf-8")))
    cells = {}
    for r in g:
        if r["anchor"] != "cluster" or not r["avg"]:
            continue
        cells.setdefault((r["offset"], r["min_age"], r["sl"], r["tp"]), {})[r["arm"]] = r
    both = [(k, v) for k, v in cells.items() if "A" in v and "B" in v and v["A"]["avg"] and v["B"]["avg"]]
    a_gt_b = sum(float(v["A"]["avg"]) > float(v["B"]["avg"]) for _, v in both)
    a_pos = sum(float(v["A"]["avg"]) > 0 for _, v in both)
    aj_pos = sum(bool(v["A"]["avg_judge"]) and float(v["A"]["avg_judge"]) > 0 for _, v in both)
    # min-age >= 5 cells (the order-in-place filter)
    old = [(k, v) for k, v in both if float(k[1]) >= 5]
    lines += [
        "### Cluster-anchor grid robustness",
        "",
        f"- All {len(both)} cells: A > B in **{a_gt_b}**, A avg > 0 in **{a_pos}**, "
        f"A judgement-months avg > 0 in **{aj_pos}**.",
        f"- Min-age >= 5 only ({len(old)} cells): A > B in "
        f"**{sum(float(v['A']['avg']) > float(v['B']['avg']) for _, v in old)}**, A avg > 0 in "
        f"**{sum(float(v['A']['avg']) > 0 for _, v in old)}**.",
        "",
    ]
    return lines


def penetration_section() -> list[str]:
    cfg = load_config()
    pq_dir = Path(cfg["parquet_dir"])
    events = [e for e in _load_events(OUT / "events.csv") if e["group"] in ("A", "B")]
    by_s: dict[str, list] = defaultdict(list)
    for e in events:
        by_s[e["session_id"]].append(e)

    age_ns = int(PRIMARY["min_age"] * 60 * NS)
    win_ns = 90 * 60 * NS  # follow-through window after first touch
    recs = []  # dict per touched event
    for sid, evs in by_s.items():
        _, snap_ns, until_ns, eos_ns = _session_times(sid, "17:00", "21:00")
        tape = _load_tape(pq_dir, sid)
        if tape is None:
            continue
        ts, px, _ = tape
        m = (ts >= snap_ns) & (ts < eos_ns)
        ts, px = ts[m], px[m]
        seen = set()
        for e in sorted(evs, key=lambda r: r["birth_ns"]):
            key = (e["side"], e["px"])
            if key in seen:
                continue
            j = _first_touch(ts, px, e["side"], e["px"], e["birth_ns"] + age_ns, e["end_ns"])
            if j is None:
                continue
            seen.add(key)
            hi = int(np.searchsorted(ts, ts[j] + win_ns, side="left"))
            seg = px[j:hi]
            L = e["px"]
            if e["side"] == "BID":
                pen = np.maximum.accumulate(np.maximum(L - seg, 0.0))   # penetration below level
                rev = np.maximum(seg - L, 0.0)                            # fade-direction move
            else:
                pen = np.maximum.accumulate(np.maximum(seg - L, 0.0))
                rev = np.maximum(L - seg, 0.0)
            revmax = np.maximum.accumulate(rev)
            rec = {"arm": e["group"], "month": e["month"], "pen_final": float(pen[-1])}
            for tgt in (20, 30):
                hit = np.flatnonzero(revmax >= tgt)
                rec[f"pen_before_{tgt}"] = float(pen[hit[0]]) if len(hit) else None
            recs.append(rec)

    lines = ["## Penetration analysis (touched events, age >= 5 min, cluster level, 90 min follow-through)", "",
             "Measured from the large order's price (not the offset entry). "
             "'Reached +30' = price moves 30 pts back in the fade direction at some point within 90 min; "
             "'pen before +30' = deepest push THROUGH the level before that happened.", ""]
    rows = []
    for arm in ("A", "B"):
        R = [r for r in recs if r["arm"] == arm]
        if not R:
            continue
        fin = np.array([r["pen_final"] for r in R])
        w30 = np.array([r["pen_before_30"] for r in R if r["pen_before_30"] is not None])
        w20 = np.array([r["pen_before_20"] for r in R if r["pen_before_20"] is not None])

        def pc(x, q):
            return f"{np.percentile(x, q):.1f}" if len(x) else "—"

        rows.append([
            arm, str(len(R)),
            f"{(fin >= 4).mean():.0%}", f"{(fin >= 8).mean():.0%}", f"{(fin >= 19).mean():.0%}",
            pc(fin, 50), pc(fin, 75), pc(fin, 90),
            f"{len(w30)}/{len(R)} ({len(w30) / len(R):.0%})", pc(w30, 50), pc(w30, 75), pc(w30, 90),
            f"{(w30 <= 19).mean():.0%}" if len(w30) else "—",
        ])
    lines += _md_table(
        ["arm", "touched", "pen>=4", "pen>=8", "pen>=19", "pen p50", "p75", "p90",
         "reached +30", "pen|win p50", "p75", "p90", "wins w/ pen<=19"], rows,
        right=set(range(1, 13))) + [""]
    lines += [
        "Read: 'pen>=19' is the share of touches that push at least 19 pts through the level at some "
        "point in 90 min (= offset 4 + SL 15, the stop zone). If the winners' penetration p75/p90 sits "
        "well above 15, a 15 pt stop is inside the noise for this setup.", "",
    ]
    return lines


def main() -> None:
    lines = ["# NQ intraday round-hundred: CI, drop-best-month and penetration", ""]
    lines += ci_section()
    lines += penetration_section()
    (OUT / "penetration_and_ci.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
