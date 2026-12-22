"""Open-snapshot NQ round-hundred reversal fade with volatility SL/TP.

Baseline that "worked" (EXP-0108 / NQ_ROUND100_FADE): cluster anchor, near≤5 of a
hundred, size≥40, offset 4, fixed SL30/TP20 → NEAR n=96 WR 67% net +272.

Vol unit u = median 1-min NQ range. Modes:
  open  — first 30 min after CME open snap (session regime; natural for open clusters)
  touch — 30 min before the fill (causal at entry)
Bracket: SL = clip(k·u, floor, cap), TP = rr·SL. Baseline rr = 20/30 ≈ 0.667.

Descriptive only — not a re-freeze of the open-snapshot fade.

  .venv\\Scripts\\python.exe -m research.irt_lvn.study_nq_round_fade_vol
"""
from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

import numpy as np

from research.config import ROOT, load_config
from research.correlated.harness import _prefer_single_feed
from research.irt_lvn.events import PTS_PER_TICK
from research.irt_lvn.load_irt import session_id_to_ymd
from research.irt_lvn.open_book import _clip, vol_unit_preopen
from research.irt_lvn.study_es_lvn_bracket_8_24 import (
    _dedupe_same_entry,
    _fade,
    _flat_only,
    _hhmm_ns,
    _md_table,
    _open_mid,
    _session_gate_hhmm,
)
from research.irt_lvn.study_nq_round_cluster_fade import _anchor, _load_clusters, _round_info
from research.run_experiment import _load_trades

OUT = ROOT / "results" / "NQ_ROUND100_FADE_VOL"
PATTERN = str(ROOT / "results" / "open_clusters_nq_band12_*2026.csv")  # same source as NQ_ROUND100_FADE
NS = 10**9
VOL_LOOKBACK_MIN = 30
OFFSET = 4.0
ROUND_NEAR = 5.0
MIN_SIZE = 40.0
MIN_OPEN_DIST = 10.0
STEP = 100.0
ANCHOR = "cluster"
COMMISSION = 0.25
EXIT_SLIP = PTS_PER_TICK
JUDGE = {"AUG", "SEP", "OCT"}
MONTHS = ["APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT"]
RR_BASE = 20.0 / 30.0  # matches the working fixed cell

# (name, kind, params, u_mode). fixed=(sl,tp); vol=(k, rr, floor, cap)
REGIMES = [
    ("fixed_30_20", "fixed", (30.0, 20.0), "open"),
    # open-vol: target med SL≈30; open u is typically high so keep room under cap
    ("open_k1_rr067_f15c45", "vol", (1.0, RR_BASE, 15.0, 45.0), "open"),
    ("open_k0.8_rr067_f15c40", "vol", (0.8, RR_BASE, 15.0, 40.0), "open"),
    ("open_k1.2_rr067_f20c50", "vol", (1.2, RR_BASE, 20.0, 50.0), "open"),
    ("open_k1_rr1_f15c40", "vol", (1.0, 1.0, 15.0, 40.0), "open"),       # symmetric alt
    ("open_k1_rr2_f10c30", "vol", (1.0, 2.0, 10.0, 30.0), "open"),       # flip to TP>SL
    # touch-vol at fill
    ("touch_k1_rr067_f15c45", "vol", (1.0, RR_BASE, 15.0, 45.0), "touch"),
    ("touch_k0.8_rr067_f15c40", "vol", (0.8, RR_BASE, 15.0, 40.0), "touch"),
    ("touch_k1_rr2_f10c30", "vol", (1.0, 2.0, 10.0, 30.0), "touch"),
]


def _bracket(kind, params, u: float) -> tuple[float, float]:
    if kind == "fixed":
        return float(params[0]), float(params[1])
    k, rr, floor, cap = params
    sl = _clip(k * u, floor, cap)
    return sl, rr * sl


def _stat(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0, "wr": None, "net": 0.0, "avg": None, "avg_judge": None,
                "med_sl": None, "med_tp": None, "med_u": None}
    p = np.array([r["pnl_net"] for r in rows])
    j = np.array([r["pnl_net"] for r in rows if r["month"] in JUDGE])
    return {
        "n": len(p), "wr": float((p > 0).mean()), "net": float(p.sum()), "avg": float(p.mean()),
        "avg_judge": float(j.mean()) if len(j) else None,
        "med_sl": float(np.median([r["sl"] for r in rows])),
        "med_tp": float(np.median([r["tp"] for r in rows])),
        "med_u": float(np.median([r["vol_u"] for r in rows])),
    }


def _fmt(v, f="{:+.2f}"):
    return "—" if v is None else f.format(v)


def main() -> None:
    cfg = load_config()
    pq_dir = Path(cfg["parquet_dir"])
    clusters = _load_clusters(PATTERN, MIN_SIZE)
    for lv in clusters:
        lv["rn"], lv["rdist"] = _round_info(lv, STEP)
        lv["near"] = lv["rdist"] <= ROUND_NEAR
    n_near = sum(1 for lv in clusters if lv["near"])
    print(f"{len(clusters)} clusters; NEAR {n_near}, FAR {len(clusters) - n_near}", flush=True)

    tapes: dict[str, tuple] = {}
    u_open_by: dict[str, float] = {}
    for sid in sorted({lv["session_id"] for lv in clusters}):
        y, m, d = session_id_to_ymd(sid)
        snap_h, entry_h, eos_h = _session_gate_hhmm(y, m, d, "17:00", "21:00")
        snap_ns = _hhmm_ns(y, m, d, snap_h)
        entry_ns = _hhmm_ns(y, m, d, entry_h)
        eos_ns = _hhmm_ns(y, m, d, eos_h)
        tr = _prefer_single_feed(_load_trades(pq_dir, sid, "NQ"), pq_dir, sid, "NQ")
        ts = tr.column("ts_ns").to_numpy().astype(np.int64)
        px = tr.column("price").to_numpy().astype(np.float64) * PTS_PER_TICK
        buy = tr.column("is_buy_aggressor").to_numpy().astype(bool)
        o = np.argsort(ts, kind="stable")
        ts, px, buy = ts[o], px[o], buy[o]
        om = _open_mid(ts, px, snap_ns)
        u_open_by[sid] = vol_unit_preopen(ts, px, snap_ns, snap_ns + VOL_LOOKBACK_MIN * 60 * NS)
        msk = (ts >= snap_ns) & (ts < eos_ns)
        tapes[sid] = (ts[msk], px[msk], buy[msk], snap_ns, entry_ns, om, ts, px)
    print(f"loaded {len(tapes)} tapes", flush=True)

    book: dict[tuple, list[dict]] = defaultdict(list)
    u_touch_samples: list[float] = []
    for lv in clusters:
        pack = tapes.get(lv["session_id"])
        if pack is None or pack[5] is None:
            continue
        ts, px, buy, snap_ns, entry_ns, om, ts_all, px_all = pack
        lvl_px = _anchor(lv, lv["rn"], ANCHOR)
        if abs(lvl_px - om) < MIN_OPEN_DIST:
            continue
        entry = lvl_px - OFFSET if lv["side"] == "BID" else lvl_px + OFFSET
        group = "NEAR" if lv["near"] else "FAR"
        # probe fill time with a wide throwaway bracket so vol-at-touch is causal to entry
        probe = _fade(ts, px, side=lv["side"], entry=entry, tp=20.0, sl=30.0,
                      snap_ns=snap_ns, entry_until_ns=entry_ns, exit_slip=EXIT_SLIP,
                      commission=COMMISSION, is_buy_aggressor=buy)
        if probe is None:
            continue
        fill_ns = int(snap_ns + probe["t_entry_s"] * 1e9)
        u_touch = vol_unit_preopen(ts_all, px_all, fill_ns - VOL_LOOKBACK_MIN * 60 * NS, fill_ns)
        u_open = u_open_by[lv["session_id"]]
        u_touch_samples.append(u_touch)
        for name, kind, params, u_mode in REGIMES:
            u = u_open if u_mode == "open" else u_touch
            sl, tp = _bracket(kind, params, u)
            trd = _fade(ts, px, side=lv["side"], entry=entry, tp=tp, sl=sl,
                        snap_ns=snap_ns, entry_until_ns=entry_ns, exit_slip=EXIT_SLIP,
                        commission=COMMISSION, is_buy_aggressor=buy)
            if trd is None:
                continue
            book[(name, group)].append({
                **trd, "date": lv["date"], "session_id": lv["session_id"], "month": lv["month"],
                "side": lv["side"], "level_px": lvl_px, "rn": lv["rn"], "entry": entry,
                "group": group, "regime": name, "u_mode": u_mode, "vol_u": round(u, 3),
                "sl": sl, "tp": tp,
            })

    OUT.mkdir(parents=True, exist_ok=True)
    all_trades: list[dict] = []
    grid_rows: list[list[str]] = []
    for name, kind, params, u_mode in REGIMES:
        cells = {}
        for group in ("NEAR", "FAR"):
            rows = book.get((name, group), [])
            rows = _dedupe_same_entry(rows)
            rows = _flat_only(rows)
            for r in rows:
                r["bracket"] = f"{name}_{group}"
            all_trades.extend(rows)
            cells[group] = _stat(rows)
        a, b = cells["NEAR"], cells["FAR"]
        d = (a["avg"] - b["avg"]) if a["avg"] is not None and b["avg"] is not None else None
        grid_rows.append([
            name, str(a["n"]), _fmt(a["wr"], "{:.0%}"), _fmt(a["net"], "{:+.0f}"), _fmt(a["avg"]),
            _fmt(a["avg_judge"]), _fmt(a["med_sl"], "{:.1f}"), _fmt(a["med_tp"], "{:.1f}"),
            _fmt(a["med_u"], "{:.2f}"),
            str(b["n"]), _fmt(b["avg"]), _fmt(b["avg_judge"]), _fmt(d),
        ])

    fields = list(dict.fromkeys(k for t in all_trades for k in t.keys()))
    with (OUT / "trades_ALL.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(sorted(all_trades, key=lambda r: (r["regime"], r["group"], r["date"], r["t_entry_s"])))

    u_t = np.array(u_touch_samples) if u_touch_samples else np.array([0.0])
    u_o = np.array(list(u_open_by.values())) if u_open_by else np.array([0.0])
    lines = [
        "# NQ open-snapshot round-hundred fade — volatility SL/TP",
        "",
        "Baseline from `results/NQ_ROUND100_FADE`: cluster anchor, near≤5 of a hundred, "
        "size≥40, offset 4, fixed **SL30/TP20** (NEAR n=96, +272, WR 67%). "
        "Vol: SL=clip(k·u,floor,cap), TP=rr·SL. **Descriptive only.**",
        "",
        f"Open-30m u: n={len(u_o)} sessions, p10/p50/p90 = "
        f"{np.percentile(u_o, 10):.2f} / {np.median(u_o):.2f} / {np.percentile(u_o, 90):.2f}.",
        f"Touch-30m u (fills): n={len(u_t)}, p10/p50/p90 = "
        f"{np.percentile(u_t, 10):.2f} / {np.median(u_t):.2f} / {np.percentile(u_t, 90):.2f}.",
        "",
        "## Grid",
        "",
    ]
    lines += _md_table(
        ["regime", "NEAR n", "WR", "net", "avg", "Aug-Oct", "med SL", "med TP", "med u",
         "FAR n", "FAR avg", "FAR Aug-Oct", "NEAR−FAR"],
        grid_rows, right=set(range(1, 13)),
    ) + [""]

    lines += ["## NEAR by month (n / WR / net)", ""]
    for name, _, _, _ in REGIMES:
        by = defaultdict(list)
        for r in all_trades:
            if r["regime"] == name and r["group"] == "NEAR":
                by[r["month"]].append(r["pnl_net"])
        cells = []
        for m in MONTHS:
            p = by.get(m, [])
            cells.append(
                f"{len(p)}/{100 * sum(x > 0 for x in p) / len(p):.0f}%/{sum(p):+.0f}" if p else "—"
            )
        lines.append(f"- **{name}**: " + " · ".join(f"{m} {c}" for m, c in zip(MONTHS, cells)))
    lines.append("")

    for name, kind, params, u_mode in REGIMES:
        if kind != "vol":
            continue
        k, rr, floor, cap = params
        rows = [r for r in all_trades if r["regime"] == name and r["group"] == "NEAR"]
        if not rows:
            continue
        raw = np.array([k * r["vol_u"] for r in rows])
        lines.append(
            f"- {name}: med SL/TP {np.median([r['sl'] for r in rows]):.1f}/"
            f"{np.median([r['tp'] for r in rows]):.1f}; "
            f"raw k·u hit floor {(raw <= floor).mean():.0%} / cap {(raw >= cap).mean():.0%}."
        )
    lines.append("")
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"Wrote {OUT}", flush=True)


if __name__ == "__main__":
    main()
