"""EXP-0112 report: ES whole-number levels (ROUND_ALL vs CTRL), fade and breakout.

Writes results/ES_INTRADAY_ROUND_LEVELS/report.md and a machine-readable gates.json.
Gate logic follows the frozen spec in docs/EXPERIMENT_LOG.md (EXP-0112).
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

from research.config import ROOT
from research.irt_lvn.study_es_lvn_bracket_8_24 import _md_table

BASE = ROOT / "results" / "ES_INTRADAY_ROUND_LEVELS"
NQ_BRK = ROOT / "results" / "NQ_INTRADAY_ROUND100_BREAKOUT"
NQ_FADE = ROOT / "results" / "NQ_INTRADAY_ROUND100"
MONTHS = ["APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT"]
JUDGE = {"AUG", "SEP", "OCT"}
RNG = np.random.default_rng(112)
PRIMARY = ("cluster", 1.0, 5.0, 4.0, 8.0)


def _load(path: Path) -> list[dict]:
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    for r in rows:
        for k in ("offset", "min_age", "sl", "tp", "pnl_net", "t_entry_s"):
            if k in r and r[k] != "":
                r[k] = float(r[k])
        if "fill_ns" in r and r["fill_ns"] != "":
            r["fill_ns"] = int(float(r["fill_ns"]))
        if "direction" in r and r["direction"] != "":
            r["direction"] = int(float(r["direction"]))
    return rows


def _sel(rows, arm, anchor, off, age, sl, tp):
    return [r for r in rows if r["arm"] == arm and r["anchor"] == anchor and r["offset"] == off
            and r["min_age"] == age and r["sl"] == sl and r["tp"] == tp]


def _pnl(rows):
    return np.array([r["pnl_net"] for r in rows], dtype=float)


def _boot_ci(x, n=10000):
    if len(x) == 0:
        return (float("nan"),) * 3
    m = x[RNG.integers(0, len(x), size=(n, len(x)))].mean(axis=1)
    return float(x.mean()), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def _boot_diff(a, b, n=10000):
    ma = a[RNG.integers(0, len(a), size=(n, len(a)))].mean(axis=1)
    mb = b[RNG.integers(0, len(b), size=(n, len(b)))].mean(axis=1)
    d = ma - mb
    return float(a.mean() - b.mean()), float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5)), float((d <= 0).mean())


def _month_cells(rows):
    by = defaultdict(list)
    for r in rows:
        by[r["month"]].append(r["pnl_net"])
    out = []
    for m in MONTHS:
        p = by.get(m, [])
        out.append(f"{len(p)} / {100 * sum(x > 0 for x in p) / len(p):.0f}% / {sum(p):+.0f}" if p else "—")
    return out, by


def _direction_fade(r):
    return 1 if r["side"] == "BID" else -1


def _ts_from_iso(s: str) -> int:
    return int(datetime.fromisoformat(s).timestamp() * 1e9)


def _nq_overlap(es_rows, book: str):
    """Share of ES primary trades with a same-direction NQ primary-A trade within 15 min, plus daily corr."""
    if book == "breakout":
        p = NQ_BRK / "trades_ALL.csv"
        nq = [r for r in _load(p) if r["arm"] == "A" and r["anchor"] == "cluster" and r["offset"] == 4.0
              and r["min_age"] == 5.0 and r["sl"] == 15.0 and r["tp"] == 30.0]
        nq_dir = lambda r: r["direction"]
        nq_t = lambda r: r["fill_ns"]
    else:
        p = NQ_FADE / "trades_ALL.csv"
        nq = [r for r in _load(p) if r["arm"] == "A" and r["anchor"] == "cluster" and r["offset"] == 4.0
              and r["min_age"] == 5.0 and r["sl"] == 15.0 and r["tp"] == 30.0]
        nq_dir = _direction_fade
        nq_t = lambda r: _ts_from_iso(r["entry_ts"])
    if not nq or not es_rows:
        return None
    nq_by = defaultdict(list)
    for r in nq:
        nq_by[r["session_id"]].append((nq_t(r), nq_dir(r)))
    hit = 0
    for r in es_rows:
        d = r["direction"] if book == "breakout" else _direction_fade(r)
        t = r["fill_ns"]
        if any(abs(t - tt) <= 15 * 60 * 1e9 and dd == d for tt, dd in nq_by.get(r["session_id"], [])):
            hit += 1
    days = sorted({r["session_id"] for r in es_rows} | set(nq_by))
    es_d = defaultdict(float)
    nq_d = defaultdict(float)
    for r in es_rows:
        es_d[r["session_id"]] += r["pnl_net"]
    for r in nq:
        nq_d[r["session_id"]] += r["pnl_net"]
    xs = np.array([es_d.get(d, 0.0) for d in days])
    ys = np.array([nq_d.get(d, 0.0) for d in days])
    corr = float(np.corrcoef(xs, ys)[0, 1]) if len(days) > 5 and xs.std() > 0 and ys.std() > 0 else float("nan")
    return {"n_es": len(es_rows), "n_nq": len(nq), "overlap": hit, "share": hit / len(es_rows), "daily_corr": corr}


def _stress_rows(book: str):
    rows = []
    items = [("baseline (slip 0.25)", BASE / book)]
    for lab, d in (("zero exit slip", BASE / "STRESS" / "slip0"), ("slip 0.50 (+1 tick)", BASE / "STRESS" / "slip2")):
        items.append((lab, d / book))
    if book == "breakout":
        items += [("fill +500 ms", BASE / "STRESS" / "brk_d500" / book),
                  ("fill +500 ms, +1 tick entry", BASE / "STRESS" / "brk_d500s1" / book)]
    for lab, d in items:
        p = d / "trades_ALL.csv"
        if not p.exists():
            continue
        t = _load(p)
        a = _pnl(_sel(t, "ROUND_ALL", *PRIMARY))
        c = _pnl(_sel(t, "CTRL", *PRIMARY))
        aj = _pnl([r for r in _sel(t, "ROUND_ALL", *PRIMARY) if r["month"] in JUDGE])
        rows.append([lab, str(len(a)), f"{a.mean():+.2f}" if len(a) else "—",
                     f"{aj.mean():+.2f}" if len(aj) else "—", str(len(c)), f"{c.mean():+.2f}" if len(c) else "—"])
    return rows


def book_report(book: str, lines: list[str]) -> dict:
    rows = _load(BASE / book / "trades_ALL.csv")
    anchor, off, age, sl, tp = PRIMARY
    A = _sel(rows, "ROUND_ALL", anchor, off, age, sl, tp)
    C = _sel(rows, "CTRL", anchor, off, age, sl, tp)
    a, c = _pnl(A), _pnl(C)
    lines += [f"## {book.capitalize()} book", "",
              f"Primary cell: {anchor} anchor, offset {off:g}, min-age {age:g}, SL{sl:g}/TP{tp:g}. ROUND_ALL = H100+H50+H20; CTRL = non-round control.", "",
              "### Primary cell, ROUND_ALL vs CTRL", ""]
    tab = []
    for name, x, R in (("ROUND_ALL", a, A), ("CTRL", c, C)):
        m, lo, hi = _boot_ci(x)
        aj = _pnl([r for r in R if r["month"] in JUDGE])
        tab.append([name, str(len(x)), f"{(x > 0).mean():.0%}" if len(x) else "—", f"{x.sum():+.1f}", f"{m:+.2f}",
                    f"[{lo:+.2f}, {hi:+.2f}]", f"{m / (x.std(ddof=1) / np.sqrt(len(x))):+.2f}" if len(x) > 1 else "—",
                    f"{aj.mean():+.2f} (n={len(aj)})" if len(aj) else "—"])
    lines += _md_table(["arm", "n", "WR", "net", "avg", "95% CI", "t", "avg Aug-Oct"], tab, right=set(range(1, 8))) + [""]
    d, lo, hi, p_le = _boot_diff(a, c)
    lines += [f"ROUND_ALL - CTRL = **{d:+.2f}** pts/trade, 95% CI [{lo:+.2f}, {hi:+.2f}]; bootstrap P(A <= C) = {p_le:.3f}.", "",
              "### By month (n / WR / net pts)", ""]
    ca, by_a = _month_cells(A)
    cc, by_c = _month_cells(C)
    lines += _md_table(["arm", *[m.title() for m in MONTHS]], [["ROUND_ALL", *ca], ["CTRL", *cc]],
                       right=set(range(1, 8))) + [""]
    net_m = {m: sum(v) for m, v in by_a.items()}
    best = max(net_m, key=net_m.get) if net_m else None
    rest = [r["pnl_net"] for r in A if r["month"] != best]
    dbm = float(np.mean(rest)) if rest else float("nan")
    lines += [f"Drop-best-month (ROUND_ALL): best month {best} ({net_m.get(best, 0):+.0f}); remaining n={len(rest)}, avg {dbm:+.2f}.", ""]

    # per class / dose-response
    lines += ["### Per class and dose-response (descriptive)", ""]
    dr = []
    for arm in ("H100", "H50", "H20", "CTRL"):
        S = _sel(rows, arm, *PRIMARY)
        x = _pnl(S)
        j = _pnl([r for r in S if r["month"] in JUDGE])
        dr.append([arm, str(len(x)), f"{(x > 0).mean():.0%}" if len(x) else "—", f"{x.mean():+.2f}" if len(x) else "—",
                   f"{j.mean():+.2f} (n={len(j)})" if len(j) else "—", "descriptive (<15)" if len(x) < 15 else ""])
    lines += _md_table(["class", "n", "WR", "avg", "avg Aug-Oct", "note"], dr, right=set(range(1, 5))) + [""]

    # grid robustness
    g = list(csv.DictReader((BASE / book / "grid.csv").open(encoding="utf-8")))
    cells: dict[tuple, dict] = {}
    for r in g:
        if r["anchor"] == "cluster" and r["avg"] not in ("", None):
            cells.setdefault((r["offset"], r["min_age"], r["sl"], r["tp"]), {})[r["arm"]] = r
    both = [(k, v) for k, v in cells.items() if "ROUND_ALL" in v and "CTRL" in v]
    lines += ["### Grid robustness (cluster anchor)", ""]
    stats = {}
    for lab, sel in (("all cluster cells", both), ("offset 1", [x for x in both if float(x[0][0]) == 1.0]),
                     ("offset 2", [x for x in both if float(x[0][0]) == 2.0])):
        n = len(sel)
        pos = sum(float(v["ROUND_ALL"]["avg"]) > 0 for _, v in sel)
        beat = sum(float(v["ROUND_ALL"]["avg"]) > float(v["CTRL"]["avg"]) for _, v in sel)
        jud = sum(bool(v["ROUND_ALL"]["avg_judge"]) and float(v["ROUND_ALL"]["avg_judge"]) > 0 for _, v in sel)
        stats[lab] = (n, pos, beat, jud)
        lines.append(f"- {lab} ({n}): ROUND_ALL avg > 0 in **{pos}**, ROUND_ALL > CTRL in **{beat}**, Aug-Oct avg > 0 in **{jud}**.")
    lines.append("")

    # stress
    lines += ["### Cost / latency stress (primary cell)", ""]
    lines += _md_table(["model", "A n", "A avg", "A Aug-Oct", "C n", "C avg"], _stress_rows(book),
                       right=set(range(1, 6))) + [""]

    # NQ overlap
    ov = _nq_overlap(A, book)
    lines += ["### Overlap with the NQ book (same direction, within 15 min of fill)", ""]
    if ov:
        lines += [f"- {ov['overlap']} of {ov['n_es']} ES ROUND_ALL trades ({ov['share']:.0%}) have a same-direction NQ primary trade "
                  f"(NQ n={ov['n_nq']}) within 15 min; daily P&L correlation ES vs NQ = {ov['daily_corr']:+.2f}. "
                  "ES and NQ are not independent books: a pass here would be a near-replication, and running both would roughly double the same risk.", ""]
    else:
        lines += ["- no overlap data.", ""]

    # gates
    n1, pos1, _, _ = stats["offset 1"]
    gates = {
        "aug_oct_positive": bool(len(a) and _pnl([r for r in A if r["month"] in JUDGE]).mean() > 0),
        "beats_ctrl": bool(a.mean() > c.mean()),
        "drop_best_month_positive": bool(dbm > 0),
        "p_a_le_c_below_0.10": bool(p_le < 0.10),
        "offset1_cells_positive_ge_75pct": bool(n1 and pos1 / n1 >= 0.75),
    }
    gates["PROMOTE"] = all(gates.values())
    lines += ["### Gates (frozen)", ""]
    lines += _md_table(["gate", "result"], [[k, "PASS" if v else "FAIL"] for k, v in gates.items()]) + [""]
    return {"book": book, "n_A": len(a), "avg_A": float(a.mean()), "n_C": len(c), "avg_C": float(c.mean()),
            "diff": d, "diff_ci": [lo, hi], "p_a_le_c": p_le, "gates": gates, "stats": {k: list(v) for k, v in stats.items()}}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(BASE / "report.md"))
    args = ap.parse_args()
    lines = ["# EXP-0112: ES whole-number levels (100s / 50s / 20s) - fade and breakout", "",
             "Frozen spec: `docs/EXPERIMENT_LOG.md` (EXP-0112). Discovery Apr-Jul, judgement Aug-Oct. "
             "ES commission 0.125, slip 0.25 (stress below).", ""]
    res = {}
    for book in ("fade", "breakout"):
        res[book] = book_report(book, lines)
    any_pass = any(r["gates"]["PROMOTE"] for r in res.values())
    lines += ["## Decision (computed from the frozen gates)", "",
              f"- fade: {'PROMOTE' if res['fade']['gates']['PROMOTE'] else 'no'}; "
              f"breakout: {'PROMOTE' if res['breakout']['gates']['PROMOTE'] else 'no'}.",
              f"- ES round-number idea: **{'at least one book passes' if any_pass else 'CLOSED (neither book passes the frozen gates)'}**.", ""]
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    (BASE / "gates.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
