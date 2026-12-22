"""NQ intraday breakout through fresh large orders at round hundreds (mirror of the fade).

Reuses the arm events produced by ``study_nq_intraday_round_cluster detect``
(``results/NQ_INTRADAY_ROUND100/events.csv``): fresh large resting size, >= 15 pts
from the last print, level untouched since the open, tagged A (within 10 pts of a
hundred) or B (> 25 pts, control).

Trade logic (continuation, opposite of the fade):
  * trigger = first print through the level while the order is still resting and at
    least ``min_age`` after birth (identical touch index to the fade study);
  * ASK level broken up -> long, BID level broken down -> short;
  * stop entry ``offset`` pts beyond the level, filled only by an aggressor print in
    the breakout direction at/through the entry, within ``--fill-window`` seconds of
    the trigger and before 17:00 UK (CME-aligned). A trigger that does not fill is a
    census "unfilled trigger", never a trade;
  * exits SL/TP (mirrored brackets), otherwise flatten at 21:00 UK EOS.

    .venv\\Scripts\\python.exe -m research.irt_lvn.study_nq_intraday_round_breakout census
    .venv\\Scripts\\python.exe -m research.irt_lvn.study_nq_intraday_round_breakout simulate
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path
from typing import Any

import numpy as np

from research.config import ROOT, load_config
from research.irt_lvn.events import PTS_PER_TICK
from research.irt_lvn.study_es_lvn_bracket_8_24 import _flat_only, _fmt_uk, _md_table
from research.irt_lvn.study_nq_intraday_round_cluster import (
    DISCOVERY,
    JUDGEMENT,
    NS,
    _first_touch,
    _fmt,
    _grid_row,
    _load_events,
    _load_tape,
    _session_times,
)

EVENTS_DIR = ROOT / "results" / "NQ_INTRADAY_ROUND100"
OUT_DIR = ROOT / "results" / "NQ_INTRADAY_ROUND100_BREAKOUT"
PRIMARY = ("A", "cluster", 4.0, 5.0, 15.0, 30.0)  # arm, anchor, offset, min_age, SL, TP


def _fill_index(ts, px, buy, direction: int, entry: float, deadline_ns: int) -> int | None:
    """First index with an aggressor print in ``direction`` at/through ``entry`` before deadline."""
    if len(ts) == 0:
        return None
    if direction > 0:
        ok = (px >= entry) & buy
    else:
        ok = (px <= entry) & (~buy)
    ok &= ts < deadline_ns
    if not ok.any():
        return None
    return int(np.argmax(ok))


def _breakout(
    ts, px, buy, *, direction: int, entry: float, tp: float, sl: float, snap_ns: int,
    deadline_ns: int, exit_slip: float, commission: float,
    delay_ns: int = 0, entry_slip: float = 0.0,
) -> dict[str, Any] | None:
    i = _fill_index(ts, px, buy, direction, entry, deadline_ns)
    if i is None:
        return None
    if delay_ns > 0:
        # stop triggered at ts[i]; the order actually fills at the first print >= delay later, at that price
        i2 = int(np.searchsorted(ts, int(ts[i]) + delay_ns, side="left"))
        if i2 >= len(ts):
            return None
        i = i2
        fill = float(px[i])
    else:
        fill = entry
    # TP/SL levels stay anchored to the intended stop price; stress costs show up in the realised fill
    fill = fill + direction * entry_slip
    px2 = px[i:]
    tp_lvl, sl_lvl = entry + direction * tp, entry - direction * sl
    if direction > 0:
        hit_tp, hit_sl = px2 >= tp_lvl, px2 <= sl_lvl
        mfe, mae = float(px2.max() - fill), float(fill - px2.min())
    else:
        hit_tp, hit_sl = px2 <= tp_lvl, px2 >= sl_lvl
        mfe, mae = float(fill - px2.min()), float(px2.max() - fill)
    big = 10**18
    j_tp = int(np.argmax(hit_tp)) if hit_tp.any() else big
    j_sl = int(np.argmax(hit_sl)) if hit_sl.any() else big
    if j_tp < big or j_sl < big:
        if j_sl <= j_tp:  # stop wins ties (conservative)
            reason, pnl, j = "sl", direction * (sl_lvl - fill) - exit_slip, j_sl
        else:
            reason, pnl, j = "tp", direction * (tp_lvl - fill) - exit_slip, j_tp
    else:
        reason, pnl, j = "endofsession", direction * (float(px2[-1]) - fill) - exit_slip, len(px2) - 1
    entry_ns, exit_ns = int(ts[i]), int(ts[i + j])
    return {
        "pnl_net": pnl - commission, "exit": reason, "mfe": mfe, "mae": mae, "sl": sl, "tp": tp,
        "t_entry_s": (entry_ns - snap_ns) / 1e9, "duration_s": (exit_ns - entry_ns) / 1e9,
        "entry_ts": _fmt_uk(entry_ns), "exit_ts": _fmt_uk(exit_ns), "fill_ns": entry_ns,
    }


def _prepare(args):
    cfg = load_config()
    pq_dir = Path(cfg["parquet_dir"])
    events = [e for e in _load_events(Path(args.events) / "events.csv") if e["group"] in ("A", "B")]
    by_sess: dict[str, list[dict]] = {}
    for e in events:
        by_sess.setdefault(e["session_id"], []).append(e)
    return pq_dir, events, by_sess


def _session_tape(pq_dir, sid, until, eos):
    _, snap_ns, until_ns, eos_ns = _session_times(sid, until, eos)
    tape = _load_tape(pq_dir, sid)
    if tape is None:
        return None
    ts, px, buy = tape
    m = (ts >= snap_ns) & (ts < eos_ns)
    ts, px, buy = ts[m], px[m], buy[m]
    if len(ts) == 0:
        return None
    return ts, px, buy, snap_ns, until_ns


# ----------------------------------------------------------------------- census
def run_census(args) -> None:
    pq_dir, events, by_sess = _prepare(args)
    offsets = [float(x) for x in args.offsets.split(",")]
    ages = [float(x) for x in args.min_ages.split(",")]
    win_ns = int(args.fill_window * NS)
    cnt: dict[tuple, dict[str, int]] = {}
    for sid, evs in sorted(by_sess.items()):
        st = _session_tape(pq_dir, sid, args.until, args.eos)
        if st is None:
            continue
        ts, px, buy, snap_ns, until_ns = st
        for e in evs:
            for anchor in ("cluster", "round"):
                if anchor == "round" and not e["rn_ok"]:
                    continue
                level = e["px"] if anchor == "cluster" else e["rn"]
                direction = 1 if e["side"] == "ASK" else -1
                for age in ages:
                    key = (e["group"], anchor, age)
                    c = cnt.setdefault(key, {"events": 0, "touched": 0, **{f"fill_off{o:g}": 0 for o in offsets}})
                    c["events"] += 1
                    j = _first_touch(ts, px, e["side"], level, e["birth_ns"] + int(age * 60 * NS), e["end_ns"])
                    if j is None:
                        continue
                    c["touched"] += 1
                    for off in offsets:
                        entry = level + direction * off
                        if _fill_index(ts[j:], px[j:], buy[j:], direction, entry,
                                       min(until_ns, int(ts[j]) + win_ns)) is not None:
                            c[f"fill_off{off:g}"] += 1
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cols = ["arm", "anchor", "min_age", "events", "touched", *[f"fill_off{o:g}" for o in offsets]]
    with (OUT_DIR / "census.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for (arm, anchor, age), c in sorted(cnt.items()):
            w.writerow([arm, anchor, age, *[c[k] for k in cols[3:]]])
    rows = [[arm, anchor, f"{age:g}", *[str(c[k]) for k in cols[3:]]] for (arm, anchor, age), c in sorted(cnt.items())]
    print("\n".join(_md_table(cols, rows, right=set(range(2, len(cols))))))
    a5 = cnt.get(("A", "cluster", 5.0), {})
    f4 = a5.get("fill_off4", 0)
    print(f"\nGATE: arm A cluster age5 fillable (off4) = {f4} (threshold 30) -> "
          f"{'PROCEED' if f4 >= 30 else 'STOP: too few'}")


# --------------------------------------------------------------------- simulate
def run_simulate(args) -> None:
    pq_dir, events, by_sess = _prepare(args)
    offsets = [float(x) for x in args.offsets.split(",")]
    ages = [float(x) for x in args.min_ages.split(",")]
    brackets = [tuple(float(v) for v in b.split("/")) for b in args.brackets.split(",")]  # SL/TP
    win_ns = int(args.fill_window * NS)
    commission, slip = 0.25, PTS_PER_TICK
    book: dict[tuple, list[dict]] = {}
    for sid, evs in sorted(by_sess.items()):
        st = _session_tape(pq_dir, sid, args.until, args.eos)
        if st is None:
            continue
        ts, px, buy, snap_ns, until_ns = st
        for e in evs:
            direction = 1 if e["side"] == "ASK" else -1
            for anchor in ("cluster", "round"):
                if anchor == "round" and not e["rn_ok"]:
                    continue
                level = e["px"] if anchor == "cluster" else e["rn"]
                for age in ages:
                    j = _first_touch(ts, px, e["side"], level, e["birth_ns"] + int(age * 60 * NS), e["end_ns"])
                    if j is None:
                        continue
                    touch_ns = int(ts[j])
                    deadline = min(until_ns, touch_ns + win_ns)
                    for off in offsets:
                        entry = level + direction * off
                        for sl, tp in brackets:
                            trd = _breakout(
                                ts[j:], px[j:], buy[j:], direction=direction, entry=entry, tp=tp, sl=sl,
                                snap_ns=snap_ns, deadline_ns=deadline, exit_slip=slip, commission=commission,
                                delay_ns=int(args.fill_delay_ms * 1e6), entry_slip=args.entry_slip_ticks * PTS_PER_TICK,
                            )
                            if trd is None:
                                continue
                            row = {
                                **trd, "date": e["date"], "session_id": sid, "month": e["month"],
                                "arm": e["group"], "anchor": anchor, "offset": off, "min_age": age,
                                "side": e["side"], "direction": direction, "level_px": level,
                                "cluster_px": e["px"], "rn": e["rn"], "rdist": e["rdist"], "size": e["size"],
                                "dist_mid": e["dist_mid"], "entry": entry, "touch_ns": touch_ns,
                                "t_arm_s": e["t_arm_s"], "post30": e["post30"],
                            }
                            book.setdefault((e["group"], anchor, off, age, sl, tp), []).append(row)
        print(f"  {sid}: {len(evs)} events", flush=True)

    grid, all_trades = [], []
    for (arm, anchor, off, age, sl, tp), rows in sorted(book.items()):
        rows = sorted(rows, key=lambda r: (r["session_id"], r["t_entry_s"]))
        seen, keep = set(), []
        for r in rows:
            k = (r["session_id"], r["side"], r["rn"])
            if k in seen:
                continue
            seen.add(k)
            keep.append(r)
        keep = _flat_only(keep)
        for r in keep:
            r["bracket"] = f"{arm}_{anchor}_off{off:g}_age{age:g}_sl{sl:g}_tp{tp:g}"
        all_trades.extend(keep)
        grid.append(_grid_row(arm, anchor, off, age, sl, tp, keep))
    have = {(g["arm"], g["anchor"], g["offset"], g["min_age"], g["sl"], g["tp"]) for g in grid}
    for arm in ("A", "B"):
        for anchor in ("cluster", "round"):
            for off in offsets:
                for age in ages:
                    for sl, tp in brackets:
                        if (arm, anchor, off, age, sl, tp) not in have:
                            grid.append(_grid_row(arm, anchor, off, age, sl, tp, []))
    _write_outputs(grid, all_trades)


def _write_outputs(grid, all_trades) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    grid.sort(key=lambda g: (g["anchor"], g["offset"], g["min_age"], g["sl"], g["tp"], g["arm"]))
    with (OUT_DIR / "grid.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(grid[0].keys()))
        w.writeheader()
        w.writerows(grid)
    if all_trades:
        fields = list(dict.fromkeys(k for t in all_trades for k in t.keys()))
        with (OUT_DIR / "trades_ALL.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            for t in sorted(all_trades, key=lambda r: (r["bracket"], r["date"], r["t_entry_s"])):
                w.writerow(t)

    def cell(arm, anchor, off, age, sl, tp):
        return next((g for g in grid if (g["arm"], g["anchor"], g["offset"], g["min_age"], g["sl"], g["tp"])
                     == (arm, anchor, off, age, sl, tp)), None)

    lines = [
        "# NQ intraday breakout through large orders at hundreds",
        "",
        "Continuation entry (stop `offset` beyond the level, aggressor fill) after first touch of a "
        "fresh large order. Arm A = within 10 pts of a hundred; arm B = more than 25 pts (control). "
        "Primary pre-registered cell: **cluster anchor, offset 4, min-age 5, SL15/TP30**. "
        "Discovery = Apr-Jul, judgement = Aug-Oct.",
        "",
        "## Primary cell",
        "",
    ]
    hdr = ["arm", "n", "WR", "net", "avg", "+mo", "maxDD", "tp/sl/eos", "n(Apr-Jul)", "avg(Apr-Jul)",
           "n(Aug-Oct)", "avg(Aug-Oct)"]

    def row(g):
        return [g["arm"], str(g["n"]), _fmt(g["wr"], "{:.0%}"), _fmt(g["net"], "{:+.0f}"), _fmt(g["avg"]),
                f"{g['mo_pos']}/{g['mo_n']}", f"{g['maxDD']:.0f}", f"{g['n_tp']}/{g['n_sl']}/{g['n_eos']}",
                str(g["n_disc"]), _fmt(g["avg_disc"]), str(g["n_judge"]), _fmt(g["avg_judge"])]

    prim = [cell(a, "cluster", 4.0, 5.0, 15.0, 30.0) for a in ("A", "B")]
    lines += _md_table(hdr, [row(g) for g in prim if g], right=set(range(1, 12))) + ["", "## All cells", ""]
    hdr2 = ["anchor", "off", "age", "SL/TP", "A n", "A avg", "A judge", "B n", "B avg", "B judge", "A-B"]
    rows2 = []
    for anchor in ("cluster", "round"):
        for off in sorted({g["offset"] for g in grid}):
            for age in sorted({g["min_age"] for g in grid}):
                for sl, tp in sorted({(g["sl"], g["tp"]) for g in grid}):
                    a, b = cell("A", anchor, off, age, sl, tp), cell("B", anchor, off, age, sl, tp)
                    if not a or not b:
                        continue
                    d = (a["avg"] - b["avg"]) if a["avg"] is not None and b["avg"] is not None else None
                    rows2.append([anchor, f"{off:g}", f"{age:g}", f"{sl:g}/{tp:g}", str(a["n"]), _fmt(a["avg"]),
                                  _fmt(a["avg_judge"]), str(b["n"]), _fmt(b["avg"]), _fmt(b["avg_judge"]), _fmt(d)])
    lines += _md_table(hdr2, rows2, right=set(range(1, 11))) + [""]
    (OUT_DIR / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:16]))
    print(f"Wrote {OUT_DIR / 'summary.md'}, grid.csv, trades_ALL.csv", flush=True)


def main() -> None:
    global OUT_DIR
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("census", "simulate"):
        s = sub.add_parser(name)
        s.add_argument("--events", default=str(EVENTS_DIR))
        s.add_argument("--until", default="17:00")
        s.add_argument("--eos", default="21:00")
        s.add_argument("--offsets", default="4,8")
        s.add_argument("--min-ages", default="0,1,5,10")
        s.add_argument("--fill-window", type=float, default=120.0,
                       help="seconds after the trigger within which the stop entry may fill")
        s.add_argument("--brackets", default="15/30,10/20,20/30,20/40", help="SL/TP list")
        s.add_argument("--out", default=str(OUT_DIR))
        s.add_argument("--fill-delay-ms", type=float, default=0.0,
                       help="stress: entry fills this long after the stop triggers, at that print's price")
        s.add_argument("--entry-slip-ticks", type=float, default=0.0, help="stress: extra adverse ticks on entry")
    a = ap.parse_args()
    OUT_DIR = Path(a.out)
    run_census(a) if a.cmd == "census" else run_simulate(a)


if __name__ == "__main__":
    main()
