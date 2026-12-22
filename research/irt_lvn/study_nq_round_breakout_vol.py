"""NQ hundred-level breakout with volatility-scaled SL/TP (secondary, descriptive).

Entry is frozen from EXP-0110: cluster anchor, offset 4, min-age 5, A vs B.
Vol unit u = median 1-min range of NQ prints in the 30 min *before the touch*
(causal; same definition as ``vol_unit_preopen`` / dwell ``vol_unit_at``).
Bracket: SL = clip(k·u, floor, cap), TP = rr·SL.

Not a re-freeze of the primary cell — report only.

  .venv\\Scripts\\python.exe -m research.irt_lvn.study_nq_round_breakout_vol
"""
from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

import numpy as np

from research.config import ROOT, load_config
from research.irt_lvn.events import PTS_PER_TICK
from research.irt_lvn.open_book import _clip, vol_unit_preopen
from research.irt_lvn.study_es_lvn_bracket_8_24 import _flat_only, _md_table
from research.irt_lvn.study_nq_intraday_round_breakout import _breakout
from research.irt_lvn.study_nq_intraday_round_cluster import (
    JUDGEMENT,
    NS,
    _first_touch,
    _fmt,
    _load_events,
    _load_tape,
    _session_times,
)

EVENTS = ROOT / "results" / "NQ_INTRADAY_ROUND100"
OUT = ROOT / "results" / "NQ_INTRADAY_ROUND100_BREAKOUT_VOL"
OFFSET = 4.0
MIN_AGE = 5.0
FILL_WINDOW_S = 120.0
VOL_LOOKBACK_MIN = 30
COMMISSION = 0.25
EXIT_SLIP = PTS_PER_TICK
MONTHS = ["APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT"]

# (name, kind, params, u_mode). fixed=(sl,tp); vol=(k,rr,floor,cap)
# u_mode: "touch" = prior 30 min at trigger; "open" = first 30 min of session (regime)
REGIMES = [
    ("fixed_15_30", "fixed", (15.0, 30.0), "touch"),
    # touch-vol: median u≈21.5, so k~0.7 targets ~15; wide caps so scaling can move
    ("touch_k0.7_rr2_f8c40", "vol", (0.7, 2.0, 8.0, 40.0), "touch"),
    ("touch_k1_rr2_f10c40", "vol", (1.0, 2.0, 10.0, 40.0), "touch"),
    ("touch_k0.7_rr3_f8c30", "vol", (0.7, 3.0, 8.0, 30.0), "touch"),
    # open-vol: calmer session regime (repo ES/MAT style)
    ("open_k2_rr2_f10c30", "vol", (2.0, 2.0, 10.0, 30.0), "open"),
    ("open_k1.5_rr2_f10c25", "vol", (1.5, 2.0, 10.0, 25.0), "open"),
    ("open_k2_rr3_f10c25", "vol", (2.0, 3.0, 10.0, 25.0), "open"),
]


def _vol_at(ts_full, px_full, t_ns: int) -> float:
    return vol_unit_preopen(ts_full, px_full, t_ns - VOL_LOOKBACK_MIN * 60 * NS, t_ns)


def _bracket(kind, params, u: float) -> tuple[float, float]:
    if kind == "fixed":
        return float(params[0]), float(params[1])
    k, rr, floor, cap = params
    sl = _clip(k * u, floor, cap)
    return sl, rr * sl


def _stat(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0, "wr": None, "net": 0.0, "avg": None, "avg_judge": None, "n_judge": 0,
                "med_sl": None, "med_tp": None, "med_u": None}
    p = np.array([r["pnl_net"] for r in rows])
    j = np.array([r["pnl_net"] for r in rows if r["month"] in JUDGEMENT])
    return {
        "n": len(p), "wr": float((p > 0).mean()), "net": float(p.sum()), "avg": float(p.mean()),
        "n_judge": len(j), "avg_judge": float(j.mean()) if len(j) else None,
        "med_sl": float(np.median([r["sl"] for r in rows])),
        "med_tp": float(np.median([r["tp"] for r in rows])),
        "med_u": float(np.median([r["vol_u"] for r in rows])),
    }


def main() -> None:
    pq_dir = Path(load_config()["parquet_dir"])
    events = [e for e in _load_events(EVENTS / "events.csv") if e["group"] in ("A", "B")]
    by_sess: dict[str, list] = defaultdict(list)
    for e in events:
        by_sess[e["session_id"]].append(e)
    win_ns = int(FILL_WINDOW_S * NS)
    book: dict[tuple, list[dict]] = defaultdict(list)
    u_samples: list[float] = []

    for sid, evs in sorted(by_sess.items()):
        _, snap_ns, until_ns, eos_ns = _session_times(sid, "17:00", "21:00")
        tape = _load_tape(pq_dir, sid)
        if tape is None:
            continue
        ts_all, px_all, buy_all = tape
        m = (ts_all >= snap_ns) & (ts_all < eos_ns)
        ts, px, buy = ts_all[m], px_all[m], buy_all[m]
        if len(ts) == 0:
            continue
        u_open = vol_unit_preopen(ts_all, px_all, snap_ns, snap_ns + VOL_LOOKBACK_MIN * 60 * NS)
        for e in evs:
            level = e["px"]
            direction = 1 if e["side"] == "ASK" else -1
            j = _first_touch(ts, px, e["side"], level, e["birth_ns"] + int(MIN_AGE * 60 * NS), e["end_ns"])
            if j is None:
                continue
            touch_ns = int(ts[j])
            u_touch = _vol_at(ts_all, px_all, touch_ns)
            u_samples.append(u_touch)
            entry = level + direction * OFFSET
            deadline = min(until_ns, touch_ns + win_ns)
            for name, kind, params, u_mode in REGIMES:
                u = u_touch if u_mode == "touch" else u_open
                sl, tp = _bracket(kind, params, u)
                trd = _breakout(
                    ts[j:], px[j:], buy[j:], direction=direction, entry=entry, tp=tp, sl=sl,
                    snap_ns=snap_ns, deadline_ns=deadline, exit_slip=EXIT_SLIP, commission=COMMISSION,
                )
                if trd is None:
                    continue
                row = {
                    **trd, "date": e["date"], "session_id": sid, "month": e["month"],
                    "arm": e["group"], "anchor": "cluster", "offset": OFFSET, "min_age": MIN_AGE,
                    "side": e["side"], "direction": direction, "level_px": level, "rn": e["rn"],
                    "entry": entry, "touch_ns": touch_ns, "vol_u": round(u, 3), "u_mode": u_mode,
                    "regime": name, "sl": sl, "tp": tp,
                }
                book[(name, e["group"])].append(row)
        print(f"  {sid}: {len(evs)} events", flush=True)

    OUT.mkdir(parents=True, exist_ok=True)
    all_trades: list[dict] = []
    grid_rows: list[list[str]] = []
    for name, kind, params, u_mode in REGIMES:
        cells = {}
        for arm in ("A", "B"):
            rows = sorted(book.get((name, arm), []), key=lambda r: (r["session_id"], r["t_entry_s"]))
            seen, keep = set(), []
            for r in rows:
                k = (r["session_id"], r["side"], r["rn"])
                if k in seen:
                    continue
                seen.add(k)
                keep.append(r)
            keep = _flat_only(keep)
            for r in keep:
                r["bracket"] = f"{name}_{arm}"
            all_trades.extend(keep)
            cells[arm] = _stat(keep)
        a, b = cells["A"], cells["B"]
        ab = (a["avg"] - b["avg"]) if a["avg"] is not None and b["avg"] is not None else None
        grid_rows.append([
            name, str(a["n"]), _fmt(a["wr"], "{:.0%}"), _fmt(a["avg"]), _fmt(a["avg_judge"]),
            _fmt(a["med_sl"], "{:.1f}"), _fmt(a["med_tp"], "{:.1f}"), _fmt(a["med_u"], "{:.2f}"),
            str(b["n"]), _fmt(b["avg"]), _fmt(b["avg_judge"]), _fmt(ab),
        ])

    fields = list(dict.fromkeys(k for t in all_trades for k in t.keys()))
    with (OUT / "trades_ALL.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(sorted(all_trades, key=lambda r: (r["regime"], r["arm"], r["date"], r["t_entry_s"])))

    # monthly for each regime, arm A
    month_lines = ["## Arm A by month (n / WR / net)", ""]
    for name, _, _, _ in REGIMES:
        by = defaultdict(list)
        for r in all_trades:
            if r["regime"] == name and r["arm"] == "A":
                by[r["month"]].append(r["pnl_net"])
        cells = []
        for m in MONTHS:
            p = by.get(m, [])
            cells.append(f"{len(p)}/{100 * sum(x > 0 for x in p) / len(p):.0f}%/{sum(p):+.0f}" if p else "—")
        month_lines.append(f"- **{name}**: " + " · ".join(f"{m} {c}" for m, c in zip(MONTHS, cells)))

    u = np.array(u_samples) if u_samples else np.array([0.0])
    lines = [
        "# NQ hundred-level breakout — volatility-scaled SL/TP",
        "",
        "Entry frozen from EXP-0110 (cluster, offset 4, min-age 5). Vol unit `u` = median "
        f"1-min NQ range over the {VOL_LOOKBACK_MIN} min before the touch (causal). "
        "Vol regimes: SL = clip(k·u, floor, cap), TP = rr·SL. Fixed 15/30 included as baseline. "
        "**Descriptive only — not a re-freeze.**",
        "",
        f"Vol unit at touch (all A/B touches before fill filter): n={len(u)}, "
        f"p10/p50/p90 = {np.percentile(u, 10):.2f} / {np.median(u):.2f} / {np.percentile(u, 90):.2f} pts.",
        "",
        "## Grid",
        "",
    ]
    lines += _md_table(
        ["regime", "A n", "A WR", "A avg", "A Aug-Oct", "med SL", "med TP", "med u",
         "B n", "B avg", "B Aug-Oct", "A−B"],
        grid_rows, right=set(range(1, 12)),
    )
    lines += ["", *month_lines, ""]
    # clip share for primary vol regime
    open_by_sess = {}
    for r in all_trades:
        if r.get("u_mode") == "open":
            open_by_sess[r["session_id"]] = r["vol_u"]
    open_u = np.array(list(open_by_sess.values())) if open_by_sess else np.array([0.0])
    lines.insert(
        lines.index("## Grid"),
        f"Open-30m vol unit (sessions with fills): n={len(open_u)}, "
        f"p10/p50/p90 = {np.percentile(open_u, 10):.2f} / {np.median(open_u):.2f} / {np.percentile(open_u, 90):.2f} pts.",
    )
    lines.insert(lines.index("## Grid"), "")
    for name, kind, params, u_mode in REGIMES:
        if kind != "vol":
            continue
        k, rr, floor, cap = params
        rows = [r for r in all_trades if r["regime"] == name and r["arm"] == "A"]
        if not rows:
            continue
        raw = np.array([k * r["vol_u"] for r in rows])
        hit_lo = float((raw <= floor).mean())
        hit_hi = float((raw >= cap).mean())
        lines.append(
            f"- {name} ({u_mode}): med SL/TP {_fmt(float(np.median([r['sl'] for r in rows])), '{:.1f}')}/"
            f"{_fmt(float(np.median([r['tp'] for r in rows])), '{:.1f}')}; "
            f"raw k·u hit floor {hit_lo:.0%} / cap {hit_hi:.0%}."
        )
    lines.append("")
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"Wrote {OUT}", flush=True)


if __name__ == "__main__":
    main()
