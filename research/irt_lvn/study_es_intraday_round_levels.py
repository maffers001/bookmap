"""ES intraday fresh large orders at whole 100s / 50s / 20s -> reversal FADE and BREAKOUT.

EXP-0112 / H110 (frozen design in docs/EXPERIMENT_LOG.md). ES counterpart of the NQ
round-hundred studies (EXP-0109 fade, EXP-0110 breakout).

Level classes of the large order's price (tol = 2.5 pts, mutually exclusive):
  H100  within tol of a multiple of 100
  H50   within tol of a multiple of 50 that is not a multiple of 100
  H20   within tol of a multiple of 20 that is not a multiple of 100
  CTRL  >= 3.5 pts from every multiple of 10 (non-round control)
  G     everything else (dropped)
Primary arm ROUND_ALL = H100 u H50 u H20 against CTRL.

Subcommands
  detect    walk ES depth per session, emit arm events (reuses the NQ detector)
  census    P&L-free fillable-event counts (census gate)
  simulate  fade and/or breakout grids -> <out>/fade, <out>/breakout

  .venv\\Scripts\\python.exe -m research.irt_lvn.study_es_intraday_round_levels detect
  .venv\\Scripts\\python.exe -m research.irt_lvn.study_es_intraday_round_levels census
  .venv\\Scripts\\python.exe -m research.irt_lvn.study_es_intraday_round_levels simulate
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any

import numpy as np

from research.config import ROOT, load_config
from research.correlated.harness import list_sessions
from research.irt_lvn.events import PTS_PER_TICK
from research.irt_lvn.load_irt import session_id_to_ymd
from research.irt_lvn.study_es_lvn_bracket_8_24 import _fade, _flat_only, _md_table
from research.irt_lvn.study_nq_intraday_round_breakout import _breakout, _fill_index
from research.irt_lvn.study_nq_intraday_round_cluster import (
    EVENT_FIELDS,
    NS,
    _first_touch,
    _fmt,
    _grid_row,
    _load_events,
    _load_tape,
    _session_times,
    detect_session,
)

DEFAULT_OUT = ROOT / "results" / "ES_INTRADAY_ROUND_LEVELS"
MARKET = "ES"
TOL = 2.5
CTRL_MIN = 3.5
MIN_DIST = 4.0
ROUND_CLASSES = ("H100", "H50", "H20")
ARMS = ("ROUND_ALL", "H100", "H50", "H20", "CTRL")
PRIMARY = ("cluster", 1.0, 5.0, 4.0, 8.0)  # anchor, offset, min_age, SL, TP
COMMISSION = 0.125
EXIT_SLIP = PTS_PER_TICK


# --------------------------------------------------------------------- classify
def classify_es(level: float, tol: float = TOL) -> tuple[str, float, float]:
    """Return (group, nearest level, distance). CTRL uses its own price as the level key."""
    r100 = round(level / 100.0) * 100.0
    if abs(level - r100) <= tol:
        return "H100", r100, abs(level - r100)
    r50 = round(level / 50.0) * 50.0
    if abs(level - r50) <= tol and r50 % 100.0 != 0:
        return "H50", r50, abs(level - r50)
    r20 = round(level / 20.0) * 20.0
    if abs(level - r20) <= tol and r20 % 100.0 != 0:
        return "H20", r20, abs(level - r20)
    r10 = round(level / 10.0) * 10.0
    d10 = abs(level - r10)
    if d10 >= CTRL_MIN:
        return "CTRL", level, d10
    return "G", r10, d10


# ----------------------------------------------------------------------- detect
CEN_FIELDS = [
    "session_id", "date", "thr", "crossings", "gated_dist", "gated_side", "gated_touched",
    "armed", "armed_H100", "armed_H50", "armed_H20", "armed_CTRL", "armed_grey", "pulled", "expired",
]


def run_detect(args) -> None:
    pq_dir = Path(load_config()["parquet_dir"])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    ev_path, cen_path = out / "events.csv", out / "census_detect.csv"
    sessions = []
    for sid in list_sessions(pq_dir):
        try:
            y, m, d = session_id_to_ymd(sid)
        except Exception:
            continue
        if not (args.m_from <= m <= args.m_to):
            continue
        base = pq_dir / f"session_id={sid}"
        if (base / "depth.parquet").exists() and (base / "trades.parquet").exists():
            sessions.append((y, m, d, sid))
    sessions.sort()
    done: set[str] = set()
    if args.restart:
        for p in (ev_path, cen_path):
            if p.exists():
                p.unlink()
    elif ev_path.exists() and cen_path.exists():
        with cen_path.open(encoding="utf-8") as f:
            done = {r["session_id"] for r in csv.DictReader(f)}
    if args.max_sessions:
        sessions = sessions[: args.max_sessions]
    print(f"{len(sessions)} ES sessions ({len(done)} already done)", flush=True)
    first_ev, first_cen = not ev_path.exists(), not cen_path.exists()
    for y, m, d, sid in sessions:
        if sid in done:
            continue
        evs, cen = detect_session(
            pq_dir, sid, until=args.until, eos=args.eos, large_pct=args.large_pct,
            large_floor=args.large_floor, min_dist=args.min_dist, max_arm_min=args.max_arm_min,
            near=0.0, far=0.0, step=100.0, market=MARKET, classify=classify_es,
        )
        evs = [e for e in evs if e["group"] != "G"]
        with ev_path.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=EVENT_FIELDS)
            if first_ev:
                w.writeheader()
                first_ev = False
            w.writerows(evs)
        with cen_path.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=CEN_FIELDS, extrasaction="ignore")
            if first_cen:
                w.writeheader()
                first_cen = False
            w.writerow({k: cen.get(k, 0) for k in CEN_FIELDS})
        print(
            f"  {sid} thr={cen['thr']} crossings={cen['crossings']} armed={cen['armed']} "
            f"(H100={cen.get('armed_H100', 0)} H50={cen.get('armed_H50', 0)} H20={cen.get('armed_H20', 0)} "
            f"CTRL={cen.get('armed_CTRL', 0)} grey={cen.get('armed_grey', 0)})", flush=True,
        )
    print(f"events -> {ev_path}", flush=True)


# ------------------------------------------------------------------------ common
def _session_tape(pq_dir, sid, until, eos):
    _, snap_ns, until_ns, eos_ns = _session_times(sid, until, eos)
    tape = _load_tape(pq_dir, sid, MARKET)
    if tape is None:
        return None
    ts, px, buy = tape
    m = (ts >= snap_ns) & (ts < eos_ns)
    ts, px, buy = ts[m], px[m], buy[m]
    if len(ts) == 0:
        return None
    return ts, px, buy, snap_ns, until_ns


def _prepare(args):
    pq_dir = Path(load_config()["parquet_dir"])
    events = [e for e in _load_events(Path(args.events) / "events.csv") if e["group"] in ("H100", "H50", "H20", "CTRL")]
    by_sess: dict[str, list[dict]] = {}
    for e in events:
        by_sess.setdefault(e["session_id"], []).append(e)
    return pq_dir, events, by_sess


def _anchors_for(e) -> list[str]:
    return ["cluster"] if (e["group"] == "CTRL" or not e["rn_ok"]) else ["cluster", "round"]


def _level(e, anchor) -> float:
    return e["px"] if anchor == "cluster" else e["rn"]


def _pool(group: str) -> list[str]:
    return list(ROUND_CLASSES) if group == "ROUND_ALL" else [group]


# ------------------------------------------------------------------------ census
def run_census(args) -> None:
    pq_dir, events, by_sess = _prepare(args)
    ages = [float(x) for x in args.min_ages.split(",")]
    off = 1.0
    win_ns = int(args.fill_window * NS)
    cnt: dict[tuple, dict[str, int]] = {}
    for sid, evs in sorted(by_sess.items()):
        st = _session_tape(pq_dir, sid, args.until, args.eos)
        if st is None:
            continue
        ts, px, buy, snap_ns, until_ns = st
        for e in evs:
            direction = 1 if e["side"] == "ASK" else -1
            for anchor in _anchors_for(e):
                level = _level(e, anchor)
                for age in ages:
                    for grp in {e["group"], "ROUND_ALL" if e["group"] in ROUND_CLASSES else e["group"]}:
                        c = cnt.setdefault((grp, anchor, age), {"events": 0, "touched": 0, "fade_fill": 0, "brk_fill": 0})
                        c["events"] += 1
                        j = _first_touch(ts, px, e["side"], level, e["birth_ns"] + int(age * 60 * NS), e["end_ns"])
                        if j is None:
                            continue
                        c["touched"] += 1
                        entry_f = level - off if e["side"] == "BID" else level + off
                        if _fade(ts[j:], px[j:], side=e["side"], entry=entry_f, tp=8.0, sl=4.0, snap_ns=snap_ns,
                                 entry_until_ns=until_ns, exit_slip=EXIT_SLIP, commission=COMMISSION,
                                 is_buy_aggressor=buy[j:]) is not None:
                            c["fade_fill"] += 1
                        if _fill_index(ts[j:], px[j:], buy[j:], direction, level + direction * off,
                                       min(until_ns, int(ts[j]) + win_ns)) is not None:
                            c["brk_fill"] += 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cols = ["group", "anchor", "min_age", "events", "touched", "fade_fill", "brk_fill"]
    rows = [[g, a, f"{age:g}", *[str(c[k]) for k in cols[3:]]] for (g, a, age), c in sorted(cnt.items())]
    with (out / "census.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for (g, a, age), c in sorted(cnt.items()):
            w.writerow([g, a, age, *[c[k] for k in cols[3:]]])
    print("\n".join(_md_table(cols, rows, right=set(range(2, len(cols))))))
    prim = cnt.get(("ROUND_ALL", "cluster", 5.0), {})
    for book, key in (("fade", "fade_fill"), ("breakout", "brk_fill")):
        n = prim.get(key, 0)
        print(f"\nGATE {book}: ROUND_ALL cluster age5 off1 fillable = {n} (threshold 30) -> "
              f"{'PROCEED' if n >= 30 else 'STOP: too few'}")
    for g in ROUND_CLASSES + ("CTRL",):
        c = cnt.get((g, "cluster", 5.0), {})
        print(f"  class {g}: fade {c.get('fade_fill', 0)} / breakout {c.get('brk_fill', 0)} "
              f"-> {'ok' if min(c.get('fade_fill', 0), c.get('brk_fill', 0)) >= 15 else 'descriptive only (<15)'}")


# ---------------------------------------------------------------------- simulate
def _dedupe_flat(rows: list[dict]) -> list[dict]:
    rows = sorted(rows, key=lambda r: (r["session_id"], r["t_entry_s"]))
    seen, keep = set(), []
    for r in rows:
        k = (r["session_id"], r["side"], r["rn"])
        if k in seen:
            continue
        seen.add(k)
        keep.append(r)
    return _flat_only(keep)


def run_simulate(args) -> None:
    pq_dir, events, by_sess = _prepare(args)
    offsets = [float(x) for x in args.offsets.split(",")]
    ages = [float(x) for x in args.min_ages.split(",")]
    brackets = [tuple(float(v) for v in b.split("/")) for b in args.brackets.split(",")]  # SL/TP
    books = [b for b in args.books.split(",") if b]
    win_ns = int(args.fill_window * NS)
    exit_slip = args.exit_slip
    cand: dict[tuple, list[dict]] = {}  # (book, group, anchor, off, age, sl, tp) -> rows
    for sid, evs in sorted(by_sess.items()):
        st = _session_tape(pq_dir, sid, args.until, args.eos)
        if st is None:
            continue
        ts, px, buy, snap_ns, until_ns = st
        for e in evs:
            direction = 1 if e["side"] == "ASK" else -1
            for anchor in _anchors_for(e):
                level = _level(e, anchor)
                for age in ages:
                    j = _first_touch(ts, px, e["side"], level, e["birth_ns"] + int(age * 60 * NS), e["end_ns"])
                    if j is None:
                        continue
                    touch_ns = int(ts[j])
                    deadline = min(until_ns, touch_ns + win_ns)
                    for off in offsets:
                        for sl, tp in brackets:
                            for book in books:
                                if book == "fade":
                                    entry = level - off if e["side"] == "BID" else level + off
                                    trd = _fade(ts[j:], px[j:], side=e["side"], entry=entry, tp=tp, sl=sl,
                                                snap_ns=snap_ns, entry_until_ns=until_ns, exit_slip=exit_slip,
                                                commission=COMMISSION, is_buy_aggressor=buy[j:])
                                    if trd is not None:
                                        trd["fill_ns"] = int(snap_ns + trd["t_entry_s"] * 1e9)
                                else:
                                    entry = level + direction * off
                                    trd = _breakout(ts[j:], px[j:], buy[j:], direction=direction, entry=entry,
                                                    tp=tp, sl=sl, snap_ns=snap_ns, deadline_ns=deadline,
                                                    exit_slip=exit_slip, commission=COMMISSION,
                                                    delay_ns=int(args.fill_delay_ms * 1e6),
                                                    entry_slip=args.entry_slip_ticks * PTS_PER_TICK)
                                if trd is None:
                                    continue
                                row = {
                                    **trd, "book": book, "date": e["date"], "session_id": sid, "month": e["month"],
                                    "group": e["group"], "anchor": anchor, "offset": off, "min_age": age,
                                    "side": e["side"], "direction": direction, "level_px": level,
                                    "cluster_px": e["px"], "rn": e["rn"], "rdist": e["rdist"], "size": e["size"],
                                    "dist_mid": e["dist_mid"], "entry": entry, "touch_ns": touch_ns,
                                    "t_arm_s": e["t_arm_s"], "post30": e["post30"],
                                }
                                cand.setdefault((book, e["group"], anchor, off, age, sl, tp), []).append(row)
        print(f"  {sid}: {len(evs)} events", flush=True)

    out = Path(args.out)
    for book in books:
        grid, trades_all = [], []
        cells = {(a, o, g, s, t) for (b, _, a, o, g, s, t) in cand if b == book}
        cells |= {(a, o, g, s, t) for a in ("cluster", "round") for o in offsets for g in ages for s, t in brackets}
        for anchor, off, age, sl, tp in sorted(cells):
            for arm in ARMS:
                rows = []
                for grp in _pool(arm):
                    rows += cand.get((book, grp, anchor, off, age, sl, tp), [])
                keep = [dict(r, arm=arm) for r in _dedupe_flat(rows)]
                for r in keep:
                    r["bracket"] = f"{arm}_{anchor}_off{off:g}_age{age:g}_sl{sl:g}_tp{tp:g}"
                trades_all.extend(keep)
                grid.append(_grid_row(arm, anchor, off, age, sl, tp, keep))
        _write_book(out / book, book, grid, trades_all)


def _write_book(out: Path, book: str, grid, trades_all) -> None:
    out.mkdir(parents=True, exist_ok=True)
    grid.sort(key=lambda g: (g["anchor"], g["offset"], g["min_age"], g["sl"], g["tp"], g["arm"]))
    with (out / "grid.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(grid[0].keys()))
        w.writeheader()
        w.writerows(grid)
    if trades_all:
        fields = list(dict.fromkeys(k for t in trades_all for k in t.keys()))
        with (out / "trades_ALL.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            for t in sorted(trades_all, key=lambda r: (r["bracket"], r["date"], r["t_entry_s"])):
                w.writerow(t)

    def cell(arm, anchor, off, age, sl, tp):
        return next((g for g in grid if (g["arm"], g["anchor"], g["offset"], g["min_age"], g["sl"], g["tp"])
                     == (arm, anchor, off, age, sl, tp)), None)

    anchor, off, age, sl, tp = PRIMARY
    hdr = ["arm", "n", "WR", "net", "avg", "+mo", "maxDD", "tp/sl/eos", "avg(Apr-Jul)", "n(Aug-Oct)", "avg(Aug-Oct)"]
    prim_rows = []
    for arm in ARMS:
        g = cell(arm, anchor, off, age, sl, tp)
        if g:
            prim_rows.append([g["arm"], str(g["n"]), _fmt(g["wr"], "{:.0%}"), _fmt(g["net"], "{:+.0f}"), _fmt(g["avg"]),
                              f"{g['mo_pos']}/{g['mo_n']}", f"{g['maxDD']:.0f}", f"{g['n_tp']}/{g['n_sl']}/{g['n_eos']}",
                              _fmt(g["avg_disc"]), str(g["n_judge"]), _fmt(g["avg_judge"])])
    lines = [f"# ES whole-number levels - {book} book (EXP-0112)", "",
             f"Primary cell (frozen): ROUND_ALL vs CTRL, **{anchor} anchor, offset {off:g}, min-age {age:g}, SL{sl:g}/TP{tp:g}**. "
             "Commission 0.125, exit slip 0.25 (see args). Discovery Apr-Jul, judgement Aug-Oct.", "",
             "## Primary cell", ""]
    lines += _md_table(hdr, prim_rows, right=set(range(1, 11))) + ["", "## ROUND_ALL vs CTRL, all cells", ""]
    rows2 = []
    for an in ("cluster", "round"):
        for o in sorted({g["offset"] for g in grid}):
            for ag in sorted({g["min_age"] for g in grid}):
                for s, t in sorted({(g["sl"], g["tp"]) for g in grid}):
                    a, b = cell("ROUND_ALL", an, o, ag, s, t), cell("CTRL", an, o, ag, s, t)
                    if not a or not b:
                        continue
                    d = (a["avg"] - b["avg"]) if a["avg"] is not None and b["avg"] is not None else None
                    rows2.append([an, f"{o:g}", f"{ag:g}", f"{s:g}/{t:g}", str(a["n"]), _fmt(a["avg"]),
                                  _fmt(a["avg_judge"]), str(b["n"]), _fmt(b["avg"]), _fmt(b["avg_judge"]), _fmt(d)])
    lines += _md_table(["anchor", "off", "age", "SL/TP", "A n", "A avg", "A judge", "C n", "C avg", "C judge", "A-C"],
                       rows2, right=set(range(1, 11))) + [""]
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:16]))
    print(f"Wrote {out / 'summary.md'}, grid.csv, trades_ALL.csv", flush=True)


# --------------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("detect")
    d.add_argument("--out", default=str(DEFAULT_OUT))
    d.add_argument("--m-from", type=int, default=4)
    d.add_argument("--m-to", type=int, default=10)
    d.add_argument("--max-sessions", type=int, default=0)
    d.add_argument("--restart", action="store_true")
    d.add_argument("--until", default="17:00")
    d.add_argument("--eos", default="21:00")
    d.add_argument("--large-pct", type=float, default=99.0)
    d.add_argument("--large-floor", type=int, default=40)
    d.add_argument("--min-dist", type=float, default=MIN_DIST)
    d.add_argument("--max-arm-min", type=float, default=90.0)
    for name in ("census", "simulate"):
        s = sub.add_parser(name)
        s.add_argument("--events", default=str(DEFAULT_OUT))
        s.add_argument("--out", default=str(DEFAULT_OUT))
        s.add_argument("--until", default="17:00")
        s.add_argument("--eos", default="21:00")
        s.add_argument("--min-ages", default="0,1,5,10")
        s.add_argument("--fill-window", type=float, default=120.0)
        if name == "simulate":
            s.add_argument("--offsets", default="1,2")
            s.add_argument("--brackets", default="4/8,2.5/5,5/7.5,5/10,8/16", help="SL/TP list")
            s.add_argument("--books", default="fade,breakout")
            s.add_argument("--exit-slip", type=float, default=EXIT_SLIP)
            s.add_argument("--fill-delay-ms", type=float, default=0.0)
            s.add_argument("--entry-slip-ticks", type=float, default=0.0)
    a = ap.parse_args()
    {"detect": run_detect, "census": run_census, "simulate": run_simulate}[a.cmd](a)


if __name__ == "__main__":
    main()
