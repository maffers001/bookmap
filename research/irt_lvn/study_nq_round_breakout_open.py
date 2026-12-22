"""Check 2 (EXP-0115, H113): open-snapshot band12 NQ clusters traded as BREAKOUTS.

Mirror of ``study_nq_round_cluster_fade`` (NQ_ROUND100_FADE), same clusters, same NEAR/FAR split,
same open-distance filter and same dedupe. Only the direction and the fill rule change:

  level     = cluster centre (anchor "cluster")
  trigger   = first print THROUGH the level after the CME open snap, before 17:00 UK
              (ASK cluster: print >= level; BID cluster: print <= level)
  direction = +1 for ASK (break up, long), -1 for BID (break down, short)
  fill      = stop entry level +/- offset, aggressor print at/through the entry within 120 s
              of the trigger (frozen `_breakout`), TP/SL mirrored, flat at 21:00 UK
  dedupe    = `_dedupe_same_entry` then `_flat_only`, as in the fade study

Primary brackets (pre-registered): offset 4, SL30/TP20 and SL15/TP30.
Offset 8 is computed for the EXP-0110 offset-consistency gate.
Judgement = Aug-Oct; discovery = Apr-Jul; November export reported descriptively (census-thin).

    .venv\\Scripts\\python.exe -m research.irt_lvn.study_nq_round_breakout_open
"""
from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from research.config import ROOT, load_config
from research.correlated.harness import _prefer_single_feed
from research.irt_lvn.events import PTS_PER_TICK
from research.irt_lvn.load_irt import session_id_to_ymd
from research.irt_lvn.study_es_lvn_bracket_8_24 import (
    _dedupe_same_entry,
    _flat_only,
    _hhmm_ns,
    _md_table,
    _open_mid,
    _session_gate_hhmm,
)
from research.irt_lvn.study_nq_intraday_round_breakout import _breakout
from research.irt_lvn.study_nq_intraday_round_cluster import NS, _first_touch
from research.irt_lvn.study_nq_round_cluster_fade import _anchor, _load_clusters, _round_info
from research.run_experiment import _load_trades

PATTERN = str(ROOT / "results" / "open_clusters_nq_band12_*2026.csv")
OUT = ROOT / "results" / "NQ_BREAKOUT_FOLLOWUP" / "check2_open"
STEP, ROUND_NEAR, MIN_SIZE, MIN_OPEN_DIST = 100.0, 5.0, 40.0, 10.0
COMMISSION, EXIT_SLIP = 0.25, PTS_PER_TICK
FILL_WINDOW_S = 120.0
OFFSETS = (4.0, 8.0)
BRACKETS = ((30.0, 20.0), (15.0, 30.0))  # (SL, TP)
MAIN = {"APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT"}
JUDGE = {"AUG", "SEP", "OCT"}
DISC = {"APR", "MAY", "JUN", "JUL"}


def _bootstrap_p(a, b, n=10_000, seed=7):
    if len(a) < 5 or len(b) < 5:
        return None
    rng = np.random.default_rng(seed)
    ma = rng.choice(a, size=(n, len(a))).mean(axis=1)
    mb = rng.choice(b, size=(n, len(b))).mean(axis=1)
    return float((ma <= mb).mean())


def _stats(rows: list[dict]) -> dict[str, Any]:
    if not rows:
        return {"n": 0}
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
        "exits": {k: sum(1 for r in rows if r["exit"] == k) for k in ("tp", "sl", "endofsession")},
    }


def _f(v, f="{:+.2f}"):
    return "—" if v is None else f.format(v)


def main() -> None:
    pq_dir = Path(load_config()["parquet_dir"])
    clusters = _load_clusters(PATTERN, MIN_SIZE)
    for lv in clusters:
        lv["rn"], lv["rdist"] = _round_info(lv, STEP)
        lv["near"] = lv["rdist"] <= ROUND_NEAR
    n_near = sum(1 for lv in clusters if lv["near"])
    print(f"{len(clusters)} NQ clusters (size>={MIN_SIZE:g}); NEAR {n_near}, FAR {len(clusters) - n_near}",
          flush=True)

    tapes: dict[str, tuple] = {}
    for sid in sorted({lv["session_id"] for lv in clusters}):
        y, m, d = session_id_to_ymd(sid)
        snap_h, entry_h, eos_h = _session_gate_hhmm(y, m, d, "17:00", "21:00")
        snap_ns, entry_ns, eos_ns = _hhmm_ns(y, m, d, snap_h), _hhmm_ns(y, m, d, entry_h), _hhmm_ns(y, m, d, eos_h)
        tr = _prefer_single_feed(_load_trades(pq_dir, sid, "NQ"), pq_dir, sid, "NQ")
        ts = tr.column("ts_ns").to_numpy().astype(np.int64)
        px = tr.column("price").to_numpy().astype(np.float64) * PTS_PER_TICK
        buy = tr.column("is_buy_aggressor").to_numpy().astype(bool)
        o = np.argsort(ts, kind="stable")
        ts, px, buy = ts[o], px[o], buy[o]
        om = _open_mid(ts, px, snap_ns)
        msk = (ts >= snap_ns) & (ts < eos_ns)
        tapes[sid] = (ts[msk], px[msk], buy[msk], snap_ns, entry_ns, om)
    print(f"loaded {len(tapes)} NQ session tapes", flush=True)

    raw: list[dict[str, Any]] = []
    n_touch = defaultdict(int)  # (group, month) -> touched clusters (cluster-level census)
    n_open_skip = 0
    for lv in clusters:
        ts, px, buy, snap_ns, entry_ns, om = tapes[lv["session_id"]]
        if om is None:
            continue
        level = _anchor(lv, lv["rn"], "cluster")
        if abs(level - om) < MIN_OPEN_DIST:
            n_open_skip += 1
            continue
        group = "NEAR" if lv["near"] else "FAR"
        direction = 1 if lv["side"] == "ASK" else -1
        j = _first_touch(ts, px, lv["side"], level, snap_ns, entry_ns)
        if j is None:
            continue
        n_touch[(group, lv["month"])] += 1
        touch_ns = int(ts[j])
        deadline = min(entry_ns, touch_ns + int(FILL_WINDOW_S * NS))
        for off in OFFSETS:
            entry = level + direction * off
            for sl, tp in BRACKETS:
                trd = _breakout(
                    ts[j:], px[j:], buy[j:], direction=direction, entry=entry, tp=tp, sl=sl,
                    snap_ns=snap_ns, deadline_ns=deadline, exit_slip=EXIT_SLIP, commission=COMMISSION,
                )
                if trd is None:
                    continue
                raw.append({
                    **trd, "date": lv["date"], "session_id": lv["session_id"], "month": lv["month"],
                    "side": lv["side"], "centre": lv["centre"], "size": lv["size"], "level_px": level,
                    "level_src": group, "entry": entry, "touch_ns": touch_ns,
                    "bracket": f"{group}_off{off:g}_sl{sl:g}_tp{tp:g}", "group": group,
                    "offset": off, "sl_": sl, "tp_": tp,
                })

    # dedupe per (group, offset, sl, tp) exactly as the fade study, then flat-only
    keyed: dict[tuple, list[dict]] = defaultdict(list)
    for t in raw:
        keyed[(t["group"], t["offset"], t["sl_"], t["tp_"])].append(t)
    trades: dict[tuple, list[dict]] = {}
    for k, rows in keyed.items():
        trades[k] = _flat_only(_dedupe_same_entry(rows))

    OUT.mkdir(parents=True, exist_ok=True)
    fields = ["group", "offset", "sl_", "tp_", "bracket", "session_id", "date", "month", "side", "centre",
              "level_px", "entry", "size", "touch_ns", "exit", "pnl_net", "t_entry_s", "entry_ts", "exit_ts"]
    with (OUT / "trades_ALL.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for k in sorted(trades):
            for t in sorted(trades[k], key=lambda r: (r["date"], r["t_entry_s"])):
                w.writerow(t)

    lines = [
        "# Check 2: open-snapshot band12 clusters traded as breakouts (EXP-0115, H113)",
        "",
        f"Clusters: {len(clusters)} (size >= {MIN_SIZE:g}); NEAR {n_near}, FAR {len(clusters) - n_near}. "
        f"Dropped by |level - open| < {MIN_OPEN_DIST:g}: {n_open_skip}. "
        "Breakout: first print through the cluster centre after the snap, stop entry at +/- offset, "
        "120 s fill window, TP/SL mirrored, flat at 21:00 UK. Main stats = Apr-Oct; November is descriptive.",
        "",
        "## Touched clusters (trigger census)",
        "",
    ]
    months = ["APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV"]
    cen_rows = []
    for g in ("NEAR", "FAR"):
        cen_rows.append([g, *[str(n_touch.get((g, m), 0)) for m in months],
                         str(sum(n_touch.get((g, m), 0) for m in months if m in MAIN))])
    lines += _md_table(["group", *months, "Apr-Oct"], cen_rows, right=set(range(1, 10))) + [""]

    hdr = ["group", "off", "SL/TP", "n", "WR", "net", "avg", "+mo", "n(Apr-Jul)", "avg(Apr-Jul)",
           "n(Aug-Oct)", "avg(Aug-Oct)", "drop-best avg", "tp/sl/eos"]
    lines += ["## Grid (Apr-Oct)", ""]
    rows_out = []
    stats_by: dict[tuple, dict] = {}
    for off in OFFSETS:
        for sl, tp in BRACKETS:
            for g in ("NEAR", "FAR"):
                rows = [t for t in trades.get((g, off, sl, tp), []) if t["month"] in MAIN]
                s = _stats(rows)
                stats_by[(g, off, sl, tp)] = {"s": s, "rows": rows}
                if not s["n"]:
                    rows_out.append([g, f"{off:g}", f"{sl:g}/{tp:g}", "0", *["—"] * 10])
                    continue
                rows_out.append([
                    g, f"{off:g}", f"{sl:g}/{tp:g}", str(s["n"]), f"{s['wr']:.0%}", f"{s['net']:+.0f}",
                    f"{s['avg']:+.2f}", f"{s['mo_pos']}/{s['mo_n']}", str(s["n_disc"]), _f(s["avg_disc"]),
                    str(s["n_judge"]), _f(s["avg_judge"]), _f(s["avg_drop_best"]),
                    f"{s['exits']['tp']}/{s['exits']['sl']}/{s['exits']['endofsession']}",
                ])
    lines += _md_table(hdr, rows_out, right=set(range(3, 14))) + [""]

    lines += ["## November (export is direction only; census-thin, descriptive)", ""]
    nov_rows = []
    for off in OFFSETS:
        for sl, tp in BRACKETS:
            for g in ("NEAR", "FAR"):
                nv = [t for t in trades.get((g, off, sl, tp), []) if t["month"] == "NOV"]
                if nv:
                    nov_rows.append([g, f"{off:g}", f"{sl:g}/{tp:g}", str(len(nv)),
                                     f"{np.mean([t['pnl_net'] for t in nv]):+.2f}"])
    lines += _md_table(["group", "off", "SL/TP", "n", "avg"], nov_rows or [["—", "—", "—", "0", "—"]],
                       right=set(range(3, 5))) + [""]

    lines += ["## Gate check (EXP-0110 gates, offset 4 primary; offset 8 = consistency)", "",
              "| bracket | NEAR avg | FAR avg | NEAR-FAR | NEAR Aug-Oct > 0 | NEAR beats FAR | "
              "drop-best NEAR > 0 | P(NEAR<=FAR) | NEAR off8 > 0 | verdict |",
              "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    survivors = []
    mult_count = 0
    for sl, tp in BRACKETS:
        a = stats_by[("NEAR", 4.0, sl, tp)]
        b = stats_by[("FAR", 4.0, sl, tp)]
        a8 = stats_by[("NEAR", 8.0, sl, tp)]["s"]
        sa, sb = a["s"], b["s"]
        mult_count += 1
        if not sa["n"] or not sb["n"]:
            lines.append(f"| SL{sl:g}/TP{tp:g} | — | — | — | — | — | — | — | — | no trades |")
            continue
        pa = _bootstrap_p([t["pnl_net"] for t in a["rows"]], [t["pnl_net"] for t in b["rows"]])
        d = sa["avg"] - sb["avg"]
        g_judge = sa["avg_judge"] is not None and sa["avg_judge"] > 0
        g_beats = d > 0
        g_drop = sa["avg_drop_best"] is not None and sa["avg_drop_best"] > 0
        g_p = pa is not None and pa < 0.10
        g_off8 = a8["avg"] is not None and a8["avg"] > 0
        small = sa["n"] < 30
        passes = g_judge and g_beats and g_drop and g_p and g_off8
        verdict = ("descriptive (n<30)" if small else
                   ("discovered, needs holdout" if passes else "fails gates"))
        if passes and not small:
            survivors.append(f"SL{sl:g}/TP{tp:g}")
        lines.append(
            f"| SL{sl:g}/TP{tp:g} | {sa['avg']:+.2f} | {sb['avg']:+.2f} | {d:+.2f} | "
            f"{'yes' if g_judge else 'no'} | {'yes' if g_beats else 'no'} | {'yes' if g_drop else 'no'} | "
            f"{_f(pa, '{:.3f}')} | {'yes' if g_off8 else 'no'} ({_f(a8['avg'])}, n={a8['n']}) | {verdict} |"
        )
    lines += ["", f"Survivors: {', '.join(survivors) or 'none'}. Brackets tested: {mult_count} (x2 groups, x2 offsets).", ""]
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"Wrote {OUT / 'summary.md'}", flush=True)


if __name__ == "__main__":
    main()
