"""Breakout CI / drop-best-month + ES-alignment strata for breakout AND the dead fade.

Writes results/NQ_INTRADAY_ROUND100_BREAKOUT/es_filter_report.md (+ annotated CSVs).
"""
from __future__ import annotations

import csv
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import numpy as np

from research.config import ROOT, load_config
from research.irt_lvn.es_momentum_filter import annotate
from research.irt_lvn.study_es_lvn_bracket_8_24 import _md_table

BRK = ROOT / "results" / "NQ_INTRADAY_ROUND100_BREAKOUT"
FADE = ROOT / "results" / "NQ_INTRADAY_ROUND100"
MONTHS = ["APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT"]
JUDGE = {"AUG", "SEP", "OCT"}
STATES = ["confirming", "neutral", "diverging", "warmup"]
RNG = np.random.default_rng(11)


def _num(r: dict, keys=("offset", "min_age", "sl", "tp", "pnl_net")) -> dict:
    for k in keys:
        if k in r and r[k] != "":
            r[k] = float(r[k])
    return r


def _is_primary(r: dict, arm: str) -> bool:
    return (r["arm"] == arm and r["anchor"] == "cluster" and r["offset"] == 4.0 and r["min_age"] == 5.0
            and r["sl"] == 15.0 and r["tp"] == 30.0)


def _stat(rows: list[dict]) -> tuple[int, str, str, str]:
    if not rows:
        return 0, "—", "—", "—"
    p = np.array([r["pnl_net"] for r in rows])
    j = np.array([r["pnl_net"] for r in rows if r["month"] in JUDGE])
    return (len(p), f"{(p > 0).mean():.0%}", f"{p.mean():+.2f}", f"{j.mean():+.2f} (n={len(j)})" if len(j) else "—")


def _boot_ci(x: np.ndarray, n: int = 10000) -> tuple[float, float, float]:
    m = x[RNG.integers(0, len(x), size=(n, len(x)))].mean(axis=1)
    return float(x.mean()), float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))


def _boot_diff(a: np.ndarray, b: np.ndarray, n: int = 10000):
    ma = a[RNG.integers(0, len(a), size=(n, len(a)))].mean(axis=1)
    mb = b[RNG.integers(0, len(b), size=(n, len(b)))].mean(axis=1)
    d = ma - mb
    return float(a.mean() - b.mean()), float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5)), float((d <= 0).mean())


def _placebo(all_pnl: np.ndarray, kept_n: int, kept_avg: float, draws: int = 10000) -> str:
    if kept_n == 0 or kept_n >= len(all_pnl):
        return "n/a"
    idx = np.array([RNG.choice(len(all_pnl), size=kept_n, replace=False) for _ in range(draws)])
    avgs = all_pnl[idx].mean(axis=1)
    pct = float((avgs < kept_avg).mean())
    return f"p50 {np.median(avgs):+.2f} / p90 {np.percentile(avgs, 90):+.2f}; filtered avg ranks at {pct:.0%}"


def _load_breakout() -> list[dict]:
    rows = [_num(r) for r in csv.DictReader((BRK / "trades_ALL.csv").open(encoding="utf-8"))]
    for r in rows:
        r["touch_ns"] = int(float(r["touch_ns"]))
        r["fill_ns"] = int(float(r["fill_ns"]))
        r["push_dir"] = int(float(r["direction"]))
    return rows


def _load_fade() -> list[dict]:
    rows = [_num(r) for r in csv.DictReader((FADE / "trades_ALL.csv").open(encoding="utf-8"))]
    for r in rows:
        r["fill_ns"] = int(datetime.fromisoformat(r["entry_ts"]).timestamp() * 1e9)
        r["push_dir"] = 1 if r["side"] == "ASK" else -1  # direction price is pushing INTO the level
    return rows


def _strata_table(rows: list[dict], key: str) -> list[str]:
    out = []
    for arm in ("A", "B"):
        sub = [r for r in rows if r["arm"] == arm]
        n, wr, avg, jud = _stat(sub)
        out.append([arm, "ALL", str(n), wr, avg, jud])
        for s in STATES:
            ss = [r for r in sub if r[key] == s]
            n, wr, avg, jud = _stat(ss)
            out.append([arm, s, str(n), wr, avg, jud])
    return _md_table(["arm", "ES state", "n", "WR", "avg", "avg Aug-Oct"], out, right={2, 3, 4, 5})


def main() -> None:
    pq_dir = Path(load_config()["parquet_dir"])
    lines = ["# Breakout: CI, drop-best-month and ES-alignment filter (also applied to the dead fade)", ""]

    # --------------------------------------------------------- breakout annotate
    brk = _load_breakout()
    annotate(brk, pq_dir, ts_key="touch_ns", dir_key="push_dir")                    # at trigger
    annotate(brk, pq_dir, ts_key="fill_ns", dir_key="push_dir", suffix="_fill")     # at fill
    fade = _load_fade()
    annotate(fade, pq_dir, ts_key="fill_ns", dir_key="push_dir")
    for name, rows in (("breakout_annotated.csv", brk), ("fade_annotated.csv", fade)):
        fields = list(dict.fromkeys(k for r in rows for k in r.keys()))
        with (BRK / name).open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            w.writerows(rows)

    # --------------------------------------------------------- A. unfiltered CI
    A = [r for r in brk if _is_primary(r, "A")]
    B = [r for r in brk if _is_primary(r, "B")]
    a = np.array([r["pnl_net"] for r in A])
    b = np.array([r["pnl_net"] for r in B])
    lines += ["## 1. Unfiltered breakout, primary cell (cluster, off4, age5, SL15/TP30)", ""]
    rows = []
    for name, x in (("A (near hundreds)", a), ("B (control)", b)):
        m, lo, hi = _boot_ci(x)
        rows.append([name, str(len(x)), f"{m:+.2f}", f"[{lo:+.2f}, {hi:+.2f}]",
                     f"{m / (x.std(ddof=1) / np.sqrt(len(x))):+.2f}"])
    lines += _md_table(["arm", "n", "avg", "95% bootstrap CI", "t"], rows, right={1, 2, 3, 4})
    d, lo, hi, p_le = _boot_diff(a, b)
    lines += ["", f"A - B = **{d:+.2f}** pts/trade, 95% CI [{lo:+.2f}, {hi:+.2f}]; bootstrap P(A <= B) = {p_le:.3f}.", ""]

    by = {arm: defaultdict(list) for arm in ("A", "B")}
    for arm, T in (("A", A), ("B", B)):
        for r in T:
            by[arm][r["month"]].append(r["pnl_net"])
    lines += ["### By month (n / net)", ""]
    lines += _md_table(["arm", *MONTHS], [[arm] + [f"{len(by[arm][m])}/{sum(by[arm][m]):+.0f}" if m in by[arm] else "—"
                                                    for m in MONTHS] for arm in ("A", "B")],
                       right=set(range(1, 8))) + [""]
    lines += ["### Drop-best-month", ""]
    drows = []
    for arm, T in (("A", A), ("B", B)):
        net = {m: sum(v) for m, v in by[arm].items()}
        best = max(net, key=net.get)
        rest = [r["pnl_net"] for r in T if r["month"] != best]
        drows.append([arm, best, f"{net[best]:+.0f}", str(len(rest)), f"{np.mean(rest):+.2f}", f"{np.sum(rest):+.0f}"])
    lines += _md_table(["arm", "best month", "its net", "n left", "avg left", "net left"], drows, right={2, 3, 4, 5}) + [""]

    # grid-level robustness (cluster anchor)
    g = list(csv.DictReader((BRK / "grid.csv").open(encoding="utf-8")))
    cells: dict[tuple, dict] = {}
    for r in g:
        if r["anchor"] == "cluster" and r["avg"]:
            cells.setdefault((r["offset"], r["min_age"], r["sl"], r["tp"]), {})[r["arm"]] = r
    both = [(k, v) for k, v in cells.items() if "A" in v and "B" in v]
    for lab, sel in (("all cluster cells", both), ("offset 4", [x for x in both if float(x[0][0]) == 4.0]),
                     ("offset 8", [x for x in both if float(x[0][0]) == 8.0])):
        lines.append(f"- {lab} ({len(sel)}): A > B in **{sum(float(v['A']['avg']) > float(v['B']['avg']) for _, v in sel)}**, "
                     f"A avg > 0 in **{sum(float(v['A']['avg']) > 0 for _, v in sel)}**, "
                     f"A Aug-Oct avg > 0 in **{sum(bool(v['A']['avg_judge']) and float(v['A']['avg_judge']) > 0 for _, v in sel)}**.")
    lines.append("")

    # --------------------------------------------------------- B. ES strata (breakout)
    lines += ["## 2. Breakout primary cell by ES alignment at the trigger", "",
              "confirming = ES 5-min move (vol-normalised) agrees with the breakout direction by >= 0.5; "
              "diverging = against it by >= 0.5.", ""]
    lines += _strata_table([r for r in brk if _is_primary(r, "A") or _is_primary(r, "B")], "es_state") + [""]
    lines += ["Same, ES state taken at fill time (secondary):", ""]
    lines += _strata_table([r for r in brk if _is_primary(r, "A") or _is_primary(r, "B")], "es_state_fill") + [""]

    lines += ["### Random-skip placebo (arm A, same kept-n as the stratum)", ""]
    pr = []
    for s in ("confirming", "neutral", "diverging"):
        sub = [r["pnl_net"] for r in A if r["es_state"] == s]
        if sub:
            pr.append([s, str(len(sub)), f"{np.mean(sub):+.2f}", _placebo(a, len(sub), float(np.mean(sub)))])
    lines += _md_table(["stratum", "n", "avg", "random subsets of A of the same n"], pr, right={1, 2}) + [""]

    # robustness of the ES split across breakout cells (arm A, cluster)
    lines += ["### ES split across all cluster-anchor breakout cells (arm A, descriptive)", ""]
    cell_rows = []
    nbetter = 0
    ncell = 0
    for (off, age, sl, tp), v in sorted(both):
        T = [r for r in brk if r["arm"] == "A" and r["anchor"] == "cluster" and r["offset"] == float(off)
             and r["min_age"] == float(age) and r["sl"] == float(sl) and r["tp"] == float(tp)]
        c = [r["pnl_net"] for r in T if r["es_state"] == "confirming"]
        dv = [r["pnl_net"] for r in T if r["es_state"] == "diverging"]
        if len(c) >= 8 and len(dv) >= 8:
            ncell += 1
            nbetter += int(np.mean(c) > np.mean(dv))
        cell_rows.append([f"{float(off):g}", f"{float(age):g}", f"{float(sl):g}/{float(tp):g}", str(len(c)),
                          f"{np.mean(c):+.2f}" if c else "—", str(len(dv)), f"{np.mean(dv):+.2f}" if dv else "—"])
    lines += _md_table(["off", "age", "SL/TP", "conf n", "conf avg", "div n", "div avg"], cell_rows,
                       right=set(range(0, 7)))
    lines += ["", f"Confirming beats diverging in **{nbetter}/{ncell}** cells with >= 8 trades per stratum "
              "(cells overlap heavily; this is not 32 independent tests).", ""]

    # --------------------------------------------------------- C. fade strata
    lines += ["## 3. Does ES rescue the reversal fade? (primary fade cell, push = price moving INTO the level)", "",
              "ES alignment is measured at the fill; 'confirming' = ES also pushing into the level, "
              "'diverging' = ES not following.", ""]
    fprim = [r for r in fade if _is_primary(r, "A") or _is_primary(r, "B")]
    lines += _strata_table(fprim, "es_state") + [""]
    fa = np.array([r["pnl_net"] for r in fade if _is_primary(r, "A")])
    pr = []
    for s in ("confirming", "neutral", "diverging"):
        sub = [r["pnl_net"] for r in fade if _is_primary(r, "A") and r["es_state"] == s]
        if sub:
            pr.append([s, str(len(sub)), f"{np.mean(sub):+.2f}", _placebo(fa, len(sub), float(np.mean(sub)))])
    lines += ["Random-skip placebo for the fade (arm A):", ""]
    lines += _md_table(["stratum", "n", "avg", "random subsets of A of the same n"], pr, right={1, 2}) + [""]

    # fade across a few secondary cells
    lines += ["Fade, arm A, diverging-only vs rest across cluster cells (descriptive):", ""]
    frows = []
    for off in (4.0, 8.0):
        for age in (0.0, 5.0):
            for sl, tp in ((15.0, 30.0), (10.0, 20.0), (20.0, 30.0), (20.0, 40.0)):
                T = [r for r in fade if r["arm"] == "A" and r["anchor"] == "cluster" and r["offset"] == off
                     and r["min_age"] == age and r["sl"] == sl and r["tp"] == tp]
                dv = [r["pnl_net"] for r in T if r["es_state"] == "diverging"]
                rest = [r["pnl_net"] for r in T if r["es_state"] != "diverging"]
                frows.append([f"{off:g}", f"{age:g}", f"{sl:g}/{tp:g}", str(len(dv)),
                              f"{np.mean(dv):+.2f}" if dv else "—", str(len(rest)), f"{np.mean(rest):+.2f}" if rest else "—"])
    lines += _md_table(["off", "age", "SL/TP", "div n", "div avg", "rest n", "rest avg"], frows,
                       right=set(range(0, 7))) + [""]

    # --------------------------------------------------------- D. post-hoc median split (exploratory)
    lines += ["## 4. Post-hoc (NOT pre-registered): the frozen +/-0.5 thresholds are degenerate", "",
              "Almost every trigger already has ES moving the same way (alignment rarely < +0.5), so the frozen "
              "filter removes nothing. Exploratory split of arm A at the median alignment, primary cell:", ""]
    prows = []
    for lab, rows_ in (("breakout", [r for r in brk if _is_primary(r, "A")]),
                       ("fade", [r for r in fade if _is_primary(r, "A")])):
        ok = [r for r in rows_ if r["es_align"] == r["es_align"] and r["es_align"] is not None]
        al = np.array([float(r["es_align"]) for r in ok])
        med = float(np.median(al))
        hi_ = [r["pnl_net"] for r in ok if float(r["es_align"]) >= med]
        lo_ = [r["pnl_net"] for r in ok if float(r["es_align"]) < med]
        prows.append([lab, f"{med:+.2f}", str(len(hi_)), f"{np.mean(hi_):+.2f}", str(len(lo_)), f"{np.mean(lo_):+.2f}"])
    lines += _md_table(["book", "median align", "high n", "high avg", "low n", "low avg"], prows, right=set(range(1, 6)))
    lines += ["", "Treat as descriptive only; n is ~25 per half and this split was chosen after seeing the data.", ""]

    text = "\n".join(lines) + "\n"
    (BRK / "es_filter_report.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
