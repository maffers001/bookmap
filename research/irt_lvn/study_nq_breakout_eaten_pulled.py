"""Check 1 (EXP-0114, H112): consumed vs pulled resting order at the touch, NQ breakout primary cell.

Frozen spec (see docs/EXPERIMENT_LOG.md EXP-0114):
  events   results/NQ_INTRADAY_ROUND100/events.csv (A = near hundred, B = control)
  cell     cluster anchor, offset 4, min-age 5, SL15/TP30, fill window 120 s (EXP-0110 primary)
  classes  per touched event, from birth to touch, at the order's price:
             peak      = max(size at birth, max depth size at that price before touch)
             size_T    = depth size at that price just before touch
             traded    = sum of trade size at that price on the resting side (hits bid / lifts ask)
             consumed  : traded >= 50% of peak
             pulled    : traded < 10% of peak AND size_T <= 50% of peak
             mixed     : otherwise
  stats    per class and arm: n, WR, avg, A vs B, A Aug-Oct, drop-best-month, bootstrap P(A<=B) (10k)

Sanity: the un-split primary cell must reproduce trades_ALL.csv (A 46 trades, net +142; B net -128),
otherwise the script stops.

    .venv\\Scripts\\python.exe -m research.irt_lvn.study_nq_breakout_eaten_pulled
"""
from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

import numpy as np

from research.config import ROOT, load_config
from research.correlated.harness import _prefer_single_feed, list_sessions
from research.irt_lvn.events import PTS_PER_TICK
from research.irt_lvn.run_hold_break_of import load_depth_window_with_book
from research.irt_lvn.study_es_lvn_bracket_8_24 import _flat_only
from research.irt_lvn.study_nq_intraday_round_breakout import _breakout
from research.irt_lvn.study_nq_intraday_round_cluster import (
    NS,
    _first_touch,
    _load_events,
    _session_times,
)
from research.run_experiment import _load_trades

EVENTS = ROOT / "results" / "NQ_INTRADAY_ROUND100" / "events.csv"
OUT_DIR = ROOT / "results" / "NQ_BREAKOUT_FOLLOWUP"
FROZEN = ROOT / "results" / "NQ_INTRADAY_ROUND100_BREAKOUT" / "trades_ALL.csv"
OFFSET, MIN_AGE, SL, TP = 4.0, 5.0, 15.0, 30.0
COMMISSION, EXIT_SLIP = 0.25, PTS_PER_TICK
FILL_WINDOW_S = 120.0
CLASSES = ("consumed", "mixed", "pulled")
JUDGE = {"AUG", "SEP", "OCT"}


def _classify(e, d_ts, d_bid, d_px, d_sz, t_ts, t_px, t_buy, t_sz, t_ticks, touch_ns, birth_ns):
    pt = int(round(e["px"] / PTS_PER_TICK))
    is_bid = e["side"] == "BID"
    k = (d_px == pt) & (d_bid == is_bid)
    before_birth = k & (d_ts < birth_ns)
    in_win = k & (d_ts >= birth_ns) & (d_ts < touch_ns)
    seg = d_sz[in_win]
    peak = max(float(e["size"]), float(seg.max()) if len(seg) else 0.0)
    pre = k & (d_ts < touch_ns)
    size_t = float(d_sz[pre][-1]) if pre.any() else float(e["size"])
    if before_birth.any() and not pre.any():
        size_t = float(e["size"])
    # resting BID is hit by sellers (buy=False); resting ASK is lifted by buyers (buy=True)
    tw = (t_ts >= birth_ns) & (t_ts < touch_ns) & (t_ticks == pt) & (t_buy == (not is_bid))
    traded = float(t_sz[tw].sum())
    if peak <= 0:
        return "unknown", peak, size_t, traded
    if traded >= 0.5 * peak:
        cls = "consumed"
    elif traded < 0.10 * peak and size_t <= 0.5 * peak:
        cls = "pulled"
    else:
        cls = "mixed"
    return cls, peak, size_t, traded


def _bootstrap_p(a, b, n=10_000, seed=7):
    if len(a) < 5 or len(b) < 5:
        return None
    rng = np.random.default_rng(seed)
    ma = rng.choice(a, size=(n, len(a))).mean(axis=1)
    mb = rng.choice(b, size=(n, len(b))).mean(axis=1)
    return float((ma <= mb).mean())


def _stats(rows):
    if not rows:
        return {"n": 0}
    p = np.array([r["pnl_net"] for r in rows])
    by_m = defaultdict(float)
    for r in rows:
        by_m[r["month"]] += r["pnl_net"]
    best = max(by_m, key=by_m.get)
    rest = [r["pnl_net"] for r in rows if r["month"] != best]
    jud = [r["pnl_net"] for r in rows if r["month"] in JUDGE]
    return {
        "n": len(p), "wr": float((p > 0).mean()), "avg": float(p.mean()), "net": float(p.sum()),
        "avg_judge": float(np.mean(jud)) if jud else None, "n_judge": len(jud),
        "avg_drop_best": float(np.mean(rest)) if rest else None, "best_month": best,
    }


def _fmt(v, f="{:+.2f}"):
    return "—" if v is None else f.format(v)


def main() -> None:
    pq_dir = Path(load_config()["parquet_dir"])
    events = [e for e in _load_events(EVENTS) if e["group"] in ("A", "B")]
    by_sess: dict[str, list[dict]] = defaultdict(list)
    for e in events:
        by_sess[e["session_id"]].append(e)

    raw: dict[str, list[dict]] = {"A": [], "B": []}
    ev_log: list[dict] = []
    n_nodepth = 0
    for sid in sorted(by_sess):
        evs = by_sess[sid]
        _, open_ns, until_ns, eos_ns = _session_times(sid, "17:00", "21:00")
        tr = _prefer_single_feed(_load_trades(pq_dir, sid, "NQ"), pq_dir, sid, "NQ")
        if tr.num_rows == 0:
            continue
        ts = tr.column("ts_ns").to_numpy().astype(np.int64)
        px = tr.column("price").to_numpy().astype(np.float64) * PTS_PER_TICK
        buy = tr.column("is_buy_aggressor").to_numpy().astype(bool)
        sz = tr.column("size").to_numpy().astype(np.float64)
        o = np.argsort(ts, kind="stable")
        ts, px, buy, sz = ts[o], px[o], buy[o], sz[o]
        m = (ts >= open_ns) & (ts < eos_ns)
        ts, px, buy, sz = ts[m], px[m], buy[m], sz[m]
        t_ticks = np.rint(px / PTS_PER_TICK).astype(np.int64)

        depth, _ib, _ia = load_depth_window_with_book(pq_dir, sid, "NQ", (open_ns, until_ns))
        have_depth = depth.num_rows > 0
        if have_depth:
            d_ts = depth.column("ts_ns").to_numpy().astype(np.int64)
            d_bid = depth.column("is_bid").to_numpy().astype(bool)
            d_px = depth.column("price_ticks").to_numpy().astype(np.int64)
            d_sz = depth.column("size").to_numpy().astype(np.float64)
            od = np.argsort(d_ts, kind="stable")
            d_ts, d_bid, d_px, d_sz = d_ts[od], d_bid[od], d_px[od], d_sz[od]

        for e in evs:
            level = e["px"]
            direction = 1 if e["side"] == "ASK" else -1
            j = _first_touch(ts, px, e["side"], level, e["birth_ns"] + int(MIN_AGE * 60 * NS), e["end_ns"])
            if j is None:
                continue
            touch_ns = int(ts[j])
            if have_depth:
                cls, peak, size_t, traded = _classify(
                    e, d_ts, d_bid, d_px, d_sz, ts, px, buy, sz, t_ticks, touch_ns, e["birth_ns"])
            else:
                n_nodepth += 1
                cls, peak, size_t, traded = "unknown", 0.0, 0.0, 0.0
            ev_log.append({
                "arm": e["group"], "session_id": sid, "month": e["month"], "side": e["side"],
                "level_px": level, "birth_ns": e["birth_ns"], "touch_ns": touch_ns, "cls": cls,
                "peak": peak, "size_at_touch": size_t, "traded": traded,
            })
            deadline = min(until_ns, touch_ns + int(FILL_WINDOW_S * NS))
            trd = _breakout(
                ts[j:], px[j:], buy[j:], direction=direction, entry=level + direction * OFFSET,
                tp=TP, sl=SL, snap_ns=open_ns, deadline_ns=deadline,
                exit_slip=EXIT_SLIP, commission=COMMISSION,
            )
            if trd is None:
                continue
            raw[e["group"]].append({
                **trd, "arm": e["group"], "session_id": sid, "month": e["month"], "side": e["side"],
                "rn": e["rn"], "level_px": level, "touch_ns": touch_ns, "cls": cls,
            })
        print(f"  {sid}: {len(evs)} events", flush=True)

    # dedupe exactly as the frozen study: one trade per (session, side, rn), earliest fill, then flat-only
    trades: dict[str, list[dict]] = {}
    for arm in ("A", "B"):
        rows = sorted(raw[arm], key=lambda r: (r["session_id"], r["t_entry_s"]))
        seen, keep = set(), []
        for r in rows:
            k = (r["session_id"], r["side"], r["rn"])
            if k in seen:
                continue
            seen.add(k)
            keep.append(r)
        trades[arm] = _flat_only(keep)

    # sanity against the frozen primary cell
    frozen_all = list(csv.DictReader(FROZEN.open(encoding="utf-8")))
    f = {a: [r for r in frozen_all if r["bracket"] == f"{a}_cluster_off4_age5_sl15_tp30"] for a in ("A", "B")}
    for arm in ("A", "B"):
        net_f = sum(float(r["pnl_net"]) for r in f[arm])
        net_r = sum(r["pnl_net"] for r in trades[arm])
        ok = len(f[arm]) == len(trades[arm]) and abs(net_f - net_r) < 0.05
        print(f"sanity {arm}: frozen n={len(f[arm])} net={net_f:+.2f} | recomputed n={len(trades[arm])} "
              f"net={net_r:+.2f} -> {'OK' if ok else 'MISMATCH'}", flush=True)
        if not ok:
            raise SystemExit(f"Recomputed primary cell does not match frozen trades for arm {arm}; stop.")

    # class stats
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with (OUT_DIR / "check1_trades.csv").open("w", newline="", encoding="utf-8") as fh:
        fields = ["arm", "session_id", "month", "side", "rn", "level_px", "cls", "pnl_net", "exit",
                  "t_entry_s", "entry_ts", "exit_ts"]
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for arm in ("A", "B"):
            for r in trades[arm]:
                w.writerow(r)

    cls_counts = defaultdict(lambda: defaultdict(int))
    for ev in ev_log:
        cls_counts[ev["arm"]][ev["cls"]] += 1

    lines = [
        "# Check 1: consumed vs pulled resting order at the touch (EXP-0114, H112)",
        "",
        "Primary cell only: cluster anchor, offset 4, min-age 5, SL15/TP30, 120 s fill window. "
        "Class from birth to touch (see `study_nq_breakout_eaten_pulled.py`). "
        "Sanity check passed: un-split trades reproduce `trades_ALL.csv` for both arms.",
        "",
        "## Touched events by class",
        "",
        "| arm | touched | consumed | mixed | pulled | unknown |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for arm in ("A", "B"):
        c = cls_counts[arm]
        tot = sum(c.values())
        lines.append(f"| {arm} | {tot} | {c['consumed']} | {c['mixed']} | {c['pulled']} | {c['unknown']} |")
    lines += ["", f"Events without depth (excluded as unknown): {n_nodepth}", ""]

    lines += ["## Breakout result by class (deduped, flat-only trades)", "",
              "| class | arm | n | WR | avg | net | Aug-Oct avg (n) | drop-best-month avg | best month |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    gate_rows = []
    for cls in (*CLASSES, "ALL"):
        per = {}
        for arm in ("A", "B"):
            rows = [r for r in trades[arm] if cls == "ALL" or r["cls"] == cls]
            per[arm] = (rows, _stats(rows))
        for arm in ("A", "B"):
            s = per[arm][1]
            if not s["n"]:
                lines.append(f"| {cls} | {arm} | 0 | — | — | — | — | — | — |")
                continue
            lines.append(
                f"| {cls} | {arm} | {s['n']} | {s['wr']:.0%} | {s['avg']:+.2f} | {s['net']:+.0f} | "
                f"{_fmt(s['avg_judge'])} ({s['n_judge']}) | {_fmt(s['avg_drop_best'])} | {s['best_month']} |"
            )
        pa = _bootstrap_p([r["pnl_net"] for r in per["A"][0]], [r["pnl_net"] for r in per["B"][0]])
        gate_rows.append((cls, per["A"][1], per["B"][1], pa))

    lines += ["", "## Gate check per class (EXP-0110 gates, descriptive where n < 15)", "",
              "| class | A avg | B avg | A-B | A Aug-Oct > 0 | A beats B | drop-best A>0 | P(A<=B) | verdict |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    survivors = []
    for cls, sa, sb, pa in gate_rows:
        if not sa["n"] or not sb["n"]:
            lines.append(f"| {cls} | — | — | — | — | — | — | — | no trades |")
            continue
        d = sa["avg"] - sb["avg"]
        g_judge = sa["avg_judge"] is not None and sa["avg_judge"] > 0
        g_beats = d > 0
        g_drop = sa["avg_drop_best"] is not None and sa["avg_drop_best"] > 0
        g_p = pa is not None and pa < 0.10
        small = min(sa["n"], sb["n"]) < 15
        all_gates = g_judge and g_beats and g_drop and g_p
        verdict = ("descriptive (n<15)" if small else
                   ("discovered, needs holdout" if all_gates else "fails gates"))
        if all_gates and not small:
            survivors.append(cls)
        lines.append(
            f"| {cls} | {sa['avg']:+.2f} | {sb['avg']:+.2f} | {d:+.2f} | {'yes' if g_judge else 'no'} | "
            f"{'yes' if g_beats else 'no'} | {'yes' if g_drop else 'no'} | "
            f"{_fmt(pa, '{:.3f}')} | {verdict} |"
        )
    lines += ["", f"Survivors (labelled discovered, needs holdout): {', '.join(survivors) or 'none'}", ""]

    (OUT_DIR / "check1_eaten_pulled.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"Wrote {OUT_DIR / 'check1_eaten_pulled.md'}")


if __name__ == "__main__":
    main()
