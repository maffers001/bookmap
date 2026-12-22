"""NQ intraday fresh large orders near round hundreds -> first-touch reversal fade.

Two stages (events are independent of bracket / anchor / offset / min-age, so
the expensive depth pass runs once):

  detect    walk NQ depth per session, emit **arm events**: a fresh large
            resting size (crosses the session threshold from below) that is
            >= ``--min-dist`` pts from the last price, on the correct side,
            at a price not yet traded through since the open. Each event is
            tagged with its distance to the nearest multiple of 100:
              A = within ``--near`` (10) pts   (hypothesis)
              B = more than ``--far`` (25) pts (control; 10..25 = grey, dropped)
  simulate  for every config (arm x anchor x offset x min-age x SL/TP) find the
            first eligible touch (print through the anchor level at >= min-age
            after birth while the order is still resting), then the limit fill
            (resting side must trade) and the SL/TP outcome via ``_fade``.

Anchors: ``cluster`` = the large order's price; ``round`` = the nearest hundred.
Entry = anchor -/+ offset outside. Primary cell (pre-registered): cluster, off 4,
min-age 5, SL15/TP30.

    .venv\\Scripts\\python.exe -m research.irt_lvn.study_nq_intraday_round_cluster detect --limit-months 10
    .venv\\Scripts\\python.exe -m research.irt_lvn.study_nq_intraday_round_cluster detect
    .venv\\Scripts\\python.exe -m research.irt_lvn.study_nq_intraday_round_cluster simulate
"""
from __future__ import annotations

import argparse
import csv
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np

from research.config import ROOT, load_config
from research.correlated.harness import _prefer_single_feed, list_sessions
from research.irt_lvn.events import PTS_PER_TICK
from research.irt_lvn.load_irt import session_id_to_ymd
from research.irt_lvn.run_hold_break_of import load_depth_window_with_book
from research.irt_lvn.study_es_lvn_bracket_8_24 import (
    _fade,
    _flat_only,
    _hhmm_ns,
    _md_table,
    _session_gate_hhmm,
)
from research.irt_lvn.study_es_lvn_vol_brackets import _pack
from research.run_experiment import _load_trades

DEFAULT_OUT = ROOT / "results" / "NQ_INTRADAY_ROUND100"
MONTH_NAMES = {4: "APR", 5: "MAY", 6: "JUN", 7: "JUL", 8: "AUG", 9: "SEP", 10: "OCT", 11: "NOV"}
DISCOVERY = {"APR", "MAY", "JUN", "JUL"}
JUDGEMENT = {"AUG", "SEP", "OCT"}

EVENT_FIELDS = [
    "session_id", "date", "month", "side", "px", "birth_ns", "end_ns", "end_reason",
    "size", "thr", "mid", "dist_mid", "rn", "rdist", "group", "rn_ok",
    "t_arm_s", "post30",
]
NS = 10**9


# --------------------------------------------------------------------------- IO
def _load_tape(pq_dir: Path, sid: str, market: str = "NQ"):
    tr = _prefer_single_feed(_load_trades(pq_dir, sid, market), pq_dir, sid, market)
    if tr.num_rows == 0:
        return None
    ts = tr.column("ts_ns").to_numpy().astype(np.int64)
    px = tr.column("price").to_numpy().astype(np.float64) * PTS_PER_TICK
    buy = tr.column("is_buy_aggressor").to_numpy().astype(bool)
    o = np.argsort(ts, kind="stable")
    return ts[o], px[o], buy[o]


def _session_times(sid: str, until: str, eos: str):
    y, m, d = session_id_to_ymd(sid)
    snap_h, entry_h, eos_h = _session_gate_hhmm(y, m, d, until, eos)
    return (
        date(y, m, d),
        _hhmm_ns(y, m, d, snap_h),
        _hhmm_ns(y, m, d, entry_h),
        _hhmm_ns(y, m, d, eos_h),
    )


# ----------------------------------------------------------------------- detect
def _band_candidates(
    ts_s, sz_s, prev, px_s, bid_s, init_b, init_a, *, width: int, large_pct: float, thr_floor: int,
    open_ns: int, until_ns: int, max_arm_ns: int, sticky_ns: int,
) -> tuple[list[tuple], int]:
    """Aggregated-band candidates (EXP-0116, H114) with sticky age.

    Bins = ``width`` ticks on one side (aligned). Bin total is maintained from the same
    per-row size deltas as the single-tick detector. Threshold = max(``thr_floor``,
    session ``large_pct`` percentile of positive bin totals in the first 30 min).
    Event: bin total crosses thr from below. Sticky age: an event ends only on a dip
    below thr/2 that lasts >= ``sticky_ns`` (end = dip start); brief dips do not restart age.

    Inputs are in (price, side, ts) key order, as built in ``detect_session``.
    Returns (candidates, band_thr); candidates are tuples (birth_ns, end_ns, why, is_bid, px_ticks, size).
    """
    bk_k = (px_s // width) * 2 + bid_s.astype(np.int64)
    delta_k = sz_s - prev
    ob = np.lexsort((ts_s, bk_k))
    bk, ts, dl, pxb = bk_k[ob], ts_s[ob], delta_k[ob], px_s[ob]
    n = len(bk)
    if n == 0:
        return [], int(thr_floor)
    new = np.ones(n, dtype=bool)
    new[1:] = bk[1:] != bk[:-1]
    starts = np.flatnonzero(new)
    gid = np.cumsum(new) - 1
    init_tot: dict[int, int] = {}
    for p, s in init_b.items():
        k = (p // width) * 2 + 1
        init_tot[k] = init_tot.get(k, 0) + int(s)
    for p, s in init_a.items():
        k = (p // width) * 2
        init_tot[k] = init_tot.get(k, 0) + int(s)
    init_row = np.array([init_tot.get(int(k), 0) for k in bk[starts]], dtype=np.int64)[gid]
    cs = np.cumsum(dl)
    before = cs[starts] - dl[starts]
    tot = init_row + (cs - before[gid])
    prev_tot = np.empty(n, dtype=np.int64)
    prev_tot[1:] = tot[:-1]
    prev_tot[starts] = init_row[starts]
    early = (ts < open_ns + 30 * 60 * NS) & (tot > 0)
    p_hi = float(np.percentile(tot[early], large_pct)) if early.any() else 0.0
    thr = int(max(thr_floor, p_hi))
    cross_idx = np.flatnonzero((tot >= thr) & (prev_tot < thr))
    half = 0.5 * thr
    out: list[tuple] = []

    def _emit(birth, end, why, is_bid, px_t, size):
        if end - birth > max_arm_ns:
            end, why = birth + max_arm_ns, "expired"
        out.append((int(birth), int(min(end, until_ns)), why, is_bid, int(px_t), int(size)))

    for g in np.unique(gid[cross_idx]):
        s0 = int(starts[g])
        s1 = int(starts[g + 1]) if g + 1 < len(starts) else n
        T, V, PV, PX = ts[s0:s1].tolist(), tot[s0:s1].tolist(), prev_tot[s0:s1].tolist(), pxb[s0:s1].tolist()
        is_bid = bool(bk[s0] % 2)
        alive, birth, dip, b_px, b_sz = False, 0, None, 0, 0
        for k in range(len(T)):
            t, v, pv = T[k], V[k], PV[k]
            if alive:
                if v < half:
                    if dip is None:
                        dip = t
                    if t - dip >= sticky_ns:
                        _emit(birth, dip, "pulled", is_bid, b_px, b_sz)
                        alive = False
                else:
                    if dip is not None and t - dip >= sticky_ns:
                        _emit(birth, dip, "pulled", is_bid, b_px, b_sz)
                        alive = False
                    dip = None
                if alive and t - birth > max_arm_ns:
                    _emit(birth, birth + max_arm_ns, "expired", is_bid, b_px, b_sz)
                    alive = False
            if (not alive) and v >= thr and pv < thr:
                alive, birth, dip, b_px, b_sz = True, t, None, PX[k], v
        if alive:
            if dip is not None and until_ns - dip >= sticky_ns:
                _emit(birth, dip, "pulled", is_bid, b_px, b_sz)
            else:
                _emit(birth, until_ns, "until", is_bid, b_px, b_sz)
    return out, thr


def detect_session(
    pq_dir: Path, sid: str, *, until: str, eos: str, large_pct: float, large_floor: int,
    min_dist: float, max_arm_min: float, near: float, far: float, step: float,
    market: str = "NQ", classify=None, band_ticks: int = 0, sticky_sec: float = 0.0,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """``classify(level) -> (group, rn, rdist)`` overrides the NQ hundred A/B/G tagging (used for ES).

    ``band_ticks > 0`` switches to aggregated-band candidates (EXP-0116) with sticky age
    ``sticky_sec``. Default (0) is the frozen single-tick detector, unchanged.
    """
    d0, open_ns, until_ns, _eos_ns = _session_times(sid, until, eos)
    census: dict[str, Any] = {
        "session_id": sid, "date": d0.isoformat(), "thr": 0, "crossings": 0,
        "gated_dist": 0, "gated_side": 0, "gated_touched": 0, "armed": 0,
        "armed_A": 0, "armed_B": 0, "armed_grey": 0, "pulled": 0, "expired": 0,
    }
    tape = _load_tape(pq_dir, sid, market)
    if tape is None:
        return [], census
    t_ts, t_px, _ = tape

    depth, init_b, init_a = load_depth_window_with_book(pq_dir, sid, market, (open_ns, until_ns))
    if depth.num_rows == 0:
        return [], census
    d_ts = depth.column("ts_ns").to_numpy().astype(np.int64)
    d_bid = depth.column("is_bid").to_numpy().astype(bool)
    d_px = depth.column("price_ticks").to_numpy().astype(np.int64)
    d_sz = depth.column("size").to_numpy().astype(np.int64)
    o = np.argsort(d_ts, kind="stable")
    d_ts, d_bid, d_px, d_sz = d_ts[o], d_bid[o], d_px[o], d_sz[o]

    # Session-large threshold: percentile of positive sizes in first 30 min.
    first30 = (d_ts < open_ns + 30 * 60 * NS) & (d_sz > 0)
    sz30 = d_sz[first30].astype(np.float64)
    thr = int(max(large_floor, np.percentile(sz30, large_pct))) if len(sz30) else int(large_floor)
    census["thr"] = thr

    # Per-(side,price) sequences in time order.
    key = d_px * 2 + d_bid.astype(np.int64)
    order = np.argsort(key, kind="stable")  # stable keeps ts order within a key
    k_s, ts_s, sz_s, bid_s, px_s = key[order], d_ts[order], d_sz[order], d_bid[order], d_px[order]
    n = len(k_s)
    new_grp = np.ones(n, dtype=bool)
    new_grp[1:] = k_s[1:] != k_s[:-1]
    grp_start = np.flatnonzero(new_grp)
    grp_id = np.cumsum(new_grp) - 1
    grp_end = np.append(grp_start[1:], n)  # exclusive
    prev = np.empty(n, dtype=np.int64)
    prev[1:] = sz_s[:-1]
    for gi, s in enumerate(grp_start):
        pxk = int(px_s[s])
        book = init_b if bid_s[s] else init_a
        prev[s] = int(book.get(pxk, 0))
    cross = np.flatnonzero((sz_s >= thr) & (prev < thr))
    census["crossings"] = int(len(cross))
    below_idx = np.flatnonzero(sz_s < thr)

    # Running min/max of prints from open-60s for "not yet traded through".
    i0 = int(np.searchsorted(t_ts, open_ns - 60 * NS, side="left"))
    run_min = np.minimum.accumulate(t_px[i0:])
    run_max = np.maximum.accumulate(t_px[i0:])

    max_arm_ns = int(max_arm_min * 60 * NS)
    events: list[dict[str, Any]] = []
    if band_ticks > 0:
        cands, band_thr = _band_candidates(
            ts_s, sz_s, prev, px_s, bid_s, init_b, init_a, width=int(band_ticks), large_pct=large_pct,
            thr_floor=int(large_floor), open_ns=open_ns, until_ns=until_ns, max_arm_ns=max_arm_ns,
            sticky_ns=int(sticky_sec * NS),
        )
        thr = band_thr  # band events carry the band threshold, not the single-tick one
        census["thr"] = thr
        census["crossings"] = len(cands)
    else:
        cands = []
        for i in cross:
            birth = int(ts_s[i])
            if birth < open_ns or birth >= until_ns:
                continue
            # end of life: pulled (size < thr) or expired
            j = int(np.searchsorted(below_idx, i, side="right"))
            end_ns, why = until_ns, "until"
            if j < len(below_idx) and below_idx[j] < grp_end[grp_id[i]]:
                end_ns, why = int(ts_s[below_idx[j]]), "pulled"
            if end_ns - birth > max_arm_ns:
                end_ns, why = birth + max_arm_ns, "expired"
            end_ns = min(end_ns, until_ns)
            cands.append((birth, end_ns, why, bool(bid_s[i]), int(px_s[i]), int(sz_s[i])))
    for birth, end_ns, why, is_bid, px_t, size in cands:
        if birth < open_ns or birth >= until_ns:
            continue
        side = "BID" if is_bid else "ASK"
        level = float(px_t) * PTS_PER_TICK
        jb = int(np.searchsorted(t_ts, birth, side="right")) - 1
        if jb < i0:
            continue
        mid = float(t_px[jb])
        dist = abs(level - mid)
        if dist < min_dist:
            census["gated_dist"] += 1
            continue
        if (is_bid and level >= mid) or ((not is_bid) and level <= mid):
            census["gated_side"] += 1
            continue
        rmin, rmax = float(run_min[jb - i0]), float(run_max[jb - i0])
        if (is_bid and rmin <= level) or ((not is_bid) and rmax >= level):
            census["gated_touched"] += 1
            continue
        if why == "pulled":
            census["pulled"] += 1
        elif why == "expired":
            census["expired"] += 1
        if classify is None:
            rn = round(level / step) * step
            rdist = abs(level - rn)
            group = "A" if rdist <= near else ("B" if rdist > far else "G")
        else:
            group, rn, rdist = classify(level)
        if is_bid:
            rn_ok = (rn < mid) and (rmin > rn)
        else:
            rn_ok = (rn > mid) and (rmax < rn)
        census["armed"] += 1
        ck = f"armed_{group if group != 'G' else 'grey'}"
        census[ck] = census.get(ck, 0) + 1
        events.append({
            "session_id": sid, "date": d0.isoformat(), "month": MONTH_NAMES.get(d0.month, str(d0.month)),
            "side": side, "px": level, "birth_ns": birth, "end_ns": end_ns, "end_reason": why,
            "size": int(size), "thr": thr, "mid": mid, "dist_mid": round(dist, 2),
            "rn": rn, "rdist": round(rdist, 2), "group": group, "rn_ok": int(rn_ok),
            "t_arm_s": round((birth - open_ns) / NS, 1),
            "post30": int(birth >= open_ns + 30 * 60 * NS),
        })
    return events, census


def run_detect(args) -> None:
    cfg = load_config()
    pq_dir = Path(cfg["parquet_dir"])
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    ev_path = out / "events.csv"
    cen_path = out / "census.csv"

    sessions = []
    for sid in list_sessions(pq_dir):
        try:
            y, m, d = session_id_to_ymd(sid)
        except Exception:
            continue
        if not (args.m_from <= m <= args.m_to):
            continue
        if args.limit_months and m not in args.limit_months:
            continue
        base = pq_dir / f"session_id={sid}"
        if (base / "depth.parquet").exists() and (base / "trades.parquet").exists():
            sessions.append((y, m, d, sid))
    sessions.sort()
    done: set[str] = set()
    if ev_path.exists() and not args.restart:
        with cen_path.open(encoding="utf-8") as f:
            done = {r["session_id"] for r in csv.DictReader(f)}
    elif cen_path.exists() and args.restart:
        cen_path.unlink()
        if ev_path.exists():
            ev_path.unlink()
    if args.max_sessions:
        sessions = sessions[: args.max_sessions]
    print(f"{len(sessions)} sessions ({len(done)} already done)", flush=True)

    cen_fields = ["session_id", "date", "thr", "crossings", "gated_dist", "gated_side",
                  "gated_touched", "armed", "armed_A", "armed_B", "armed_grey", "pulled", "expired"]
    first_ev = not ev_path.exists()
    first_cen = not cen_path.exists()
    for y, m, d, sid in sessions:
        if sid in done:
            continue
        evs, cen = detect_session(
            pq_dir, sid, until=args.until, eos=args.eos, large_pct=args.large_pct,
            large_floor=args.large_floor, min_dist=args.min_dist,
            max_arm_min=args.max_arm_min, near=args.near, far=args.far, step=args.step,
            band_ticks=args.band_ticks, sticky_sec=args.sticky_sec,
        )
        with ev_path.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=EVENT_FIELDS)
            if first_ev:
                w.writeheader()
                first_ev = False
            w.writerows(evs)
        with cen_path.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cen_fields, extrasaction="ignore")
            if first_cen:
                w.writeheader()
                first_cen = False
            w.writerow(cen)
        print(
            f"  {sid} thr={cen['thr']} crossings={cen['crossings']} armed={cen['armed']} "
            f"(A={cen['armed_A']} B={cen['armed_B']} grey={cen['armed_grey']}) "
            f"pulled={cen['pulled']}", flush=True,
        )
    print(f"events -> {ev_path}", flush=True)


# --------------------------------------------------------------------- simulate
def _load_events(path: Path) -> list[dict[str, Any]]:
    rows = list(csv.DictReader(path.open(encoding="utf-8")))
    for r in rows:
        for k in ("px", "mid", "dist_mid", "rn", "rdist", "t_arm_s"):
            r[k] = float(r[k])
        for k in ("birth_ns", "end_ns", "size", "thr", "rn_ok", "post30"):
            r[k] = int(float(r[k]))
    return rows


def _first_touch(ts, px, side, level, lo_ns, hi_ns) -> int | None:
    lo = int(np.searchsorted(ts, lo_ns, side="left"))
    hi = int(np.searchsorted(ts, hi_ns, side="left"))
    if hi <= lo:
        return None
    seg = px[lo:hi]
    through = (seg <= level) if side == "BID" else (seg >= level)
    if not through.any():
        return None
    return lo + int(np.argmax(through))


def run_simulate(args) -> None:
    cfg = load_config()
    pq_dir = Path(cfg["parquet_dir"])
    out = Path(args.out)
    events = [e for e in _load_events(out / "events.csv") if e["group"] in ("A", "B")]
    offsets = [float(x) for x in args.offsets.split(",")]
    min_ages = [float(x) for x in args.min_ages.split(",")]
    brackets = [tuple(float(v) for v in b.split("/")) for b in args.brackets.split(",")]  # SL/TP
    anchors = ["cluster", "round"]
    commission, exit_slip = 0.25, PTS_PER_TICK
    print(f"{len(events)} A/B events; {len(offsets)} off x {len(min_ages)} age x "
          f"{len(brackets)} brackets x {len(anchors)} anchors", flush=True)

    by_sess: dict[str, list[dict]] = {}
    for e in events:
        by_sess.setdefault(e["session_id"], []).append(e)

    # fills[(arm,anchor,off,age,sl,tp)] -> trades
    book: dict[tuple, list[dict]] = {}
    for sid, evs in sorted(by_sess.items()):
        d0, snap_ns, until_ns, eos_ns = _session_times(sid, args.until, args.eos)
        tape = _load_tape(pq_dir, sid)
        if tape is None:
            continue
        ts, px, buy = tape
        msk = (ts >= snap_ns) & (ts < eos_ns)
        ts, px, buy = ts[msk], px[msk], buy[msk]
        if len(ts) == 0:
            continue
        for e in evs:
            for anchor in anchors:
                if anchor == "round" and not e["rn_ok"]:
                    continue
                level = e["px"] if anchor == "cluster" else e["rn"]
                for age in min_ages:
                    j = _first_touch(ts, px, e["side"], level,
                                     e["birth_ns"] + int(age * 60 * NS), e["end_ns"])
                    if j is None:
                        continue
                    for off in offsets:
                        entry = level - off if e["side"] == "BID" else level + off
                        for sl, tp in brackets:
                            trd = _fade(
                                ts[j:], px[j:], side=e["side"], entry=entry, tp=tp, sl=sl,
                                snap_ns=snap_ns, entry_until_ns=until_ns,
                                exit_slip=exit_slip, commission=commission,
                                is_buy_aggressor=buy[j:],
                            )
                            if trd is None:
                                continue
                            row = {
                                **trd, "date": e["date"], "session_id": sid, "month": e["month"],
                                "arm": e["group"], "anchor": anchor, "offset": off, "min_age": age,
                                "side": e["side"], "level_px": level, "cluster_px": e["px"],
                                "rn": e["rn"], "rdist": e["rdist"], "size": e["size"],
                                "dist_mid": e["dist_mid"], "entry": entry,
                                "t_arm_s": e["t_arm_s"], "post30": e["post30"],
                                "wait_s": round((int(ts[j]) - e["birth_ns"]) / NS, 1),
                            }
                            book.setdefault((e["group"], anchor, off, age, sl, tp), []).append(row)
        print(f"  {sid}: simulated {len(evs)} events", flush=True)

    grid: list[dict[str, Any]] = []
    all_trades: list[dict[str, Any]] = []
    for (arm, anchor, off, age, sl, tp), rows in sorted(book.items()):
        # one trade per (session, side, hundred): earliest fill wins
        rows = sorted(rows, key=lambda r: (r["session_id"], r["t_entry_s"]))
        seen: set[tuple] = set()
        keep = []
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
    # configs with zero fills are absent from `book`; fill them in for completeness
    have = {(g["arm"], g["anchor"], g["offset"], g["min_age"], g["sl"], g["tp"]) for g in grid}
    for arm in ("A", "B"):
        for anchor in anchors:
            for off in offsets:
                for age in min_ages:
                    for sl, tp in brackets:
                        if (arm, anchor, off, age, sl, tp) not in have:
                            grid.append(_grid_row(arm, anchor, off, age, sl, tp, []))

    _write_outputs(out, grid, all_trades, args)


def _grid_row(arm, anchor, off, age, sl, tp, trades) -> dict[str, Any]:
    p = _pack(trades)
    by_mo: dict[str, float] = {}
    for t in trades:
        by_mo[t["month"]] = by_mo.get(t["month"], 0.0) + t["pnl_net"]
    disc = [t for t in trades if t["month"] in DISCOVERY]
    judg = [t for t in trades if t["month"] in JUDGEMENT]
    ex = {"tp": 0, "sl": 0, "endofsession": 0}
    for t in trades:
        ex[t["exit"]] = ex.get(t["exit"], 0) + 1

    def _avg(L):
        return float(np.mean([t["pnl_net"] for t in L])) if L else None

    return {
        "arm": arm, "anchor": anchor, "offset": off, "min_age": age, "sl": sl, "tp": tp,
        "n": p["n"], "wr": p["wr"], "net": p["net"], "avg": p["avg"], "maxDD": p["maxDD"],
        "mo_pos": sum(1 for v in by_mo.values() if v > 0), "mo_n": len(by_mo),
        "n_tp": ex["tp"], "n_sl": ex["sl"], "n_eos": ex["endofsession"],
        "n_disc": len(disc), "avg_disc": _avg(disc),
        "n_judge": len(judg), "avg_judge": _avg(judg),
        "net_judge": float(sum(t["pnl_net"] for t in judg)),
    }


def _fmt(v, f="{:+.2f}"):
    return "—" if v is None else f.format(v)


def _write_outputs(out: Path, grid, all_trades, args) -> None:
    grid.sort(key=lambda g: (g["anchor"], g["offset"], g["min_age"], g["sl"], g["tp"], g["arm"]))
    with (out / "grid.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(grid[0].keys()))
        w.writeheader()
        w.writerows(grid)
    if all_trades:
        fields = list(all_trades[0].keys())
        fields = list(dict.fromkeys(fields + [k for t in all_trades for k in t.keys()]))
        with (out / "trades_ALL.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            w.writeheader()
            for t in sorted(all_trades, key=lambda r: (r["bracket"], r["date"], r["t_entry_s"])):
                w.writerow(t)

    def cell(arm, anchor, off, age, sl, tp):
        return next((g for g in grid if (g["arm"], g["anchor"], g["offset"], g["min_age"], g["sl"], g["tp"])
                     == (arm, anchor, off, age, sl, tp)), None)

    lines = [
        "# NQ intraday fresh large orders near hundreds — reversal fade",
        "",
        "Arm A = within 10 pts of a multiple of 100; arm B = more than 25 pts from one "
        "(control). Same detector, gates and fills for both. Primary pre-registered cell: "
        "**cluster anchor, offset 4, min-age 5, SL15/TP30**. Discovery = Apr-Jul, judgement = Aug-Oct.",
        "",
        "## Primary cell",
        "",
    ]
    hdr = ["arm", "n", "WR", "net", "avg", "+mo", "maxDD", "tp/sl/eos", "n(Apr-Jul)", "avg(Apr-Jul)",
           "n(Aug-Oct)", "avg(Aug-Oct)"]

    def row(g):
        return [g["arm"], str(g["n"]), _fmt(g["wr"], "{:.0%}"), _fmt(g["net"], "{:+.0f}"),
                _fmt(g["avg"]), f"{g['mo_pos']}/{g['mo_n']}", f"{g['maxDD']:.0f}",
                f"{g['n_tp']}/{g['n_sl']}/{g['n_eos']}", str(g["n_disc"]), _fmt(g["avg_disc"]),
                str(g["n_judge"]), _fmt(g["avg_judge"])]

    prim = [cell(a, "cluster", 4.0, 5.0, 15.0, 30.0) for a in ("A", "B")]
    lines += _md_table(hdr, [row(g) for g in prim if g], right=set(range(1, 12))) + [""]

    lines += ["## All cells (A vs B avg pts/trade; judgement months in brackets)", ""]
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
                    rows2.append([anchor, f"{off:g}", f"{age:g}", f"{sl:g}/{tp:g}", str(a["n"]),
                                  _fmt(a["avg"]), _fmt(a["avg_judge"]), str(b["n"]), _fmt(b["avg"]),
                                  _fmt(b["avg_judge"]), _fmt(d)])
    lines += _md_table(hdr2, rows2, right=set(range(1, 11))) + [""]
    (out / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:30]))
    print(f"Wrote {out / 'summary.md'}, grid.csv, trades_ALL.csv", flush=True)


# -------------------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("detect")
    d.add_argument("--out", default=str(DEFAULT_OUT))
    d.add_argument("--m-from", type=int, default=4)
    d.add_argument("--m-to", type=int, default=10)
    d.add_argument("--limit-months", type=lambda s: [int(x) for x in s.split(",")], default=None)
    d.add_argument("--max-sessions", type=int, default=0)
    d.add_argument("--restart", action="store_true", help="delete events/census and start over")
    d.add_argument("--until", default="17:00")
    d.add_argument("--eos", default="21:00")
    d.add_argument("--large-pct", type=float, default=99.0)
    d.add_argument("--large-floor", type=int, default=40)
    d.add_argument("--min-dist", type=float, default=15.0)
    d.add_argument("--max-arm-min", type=float, default=90.0)
    d.add_argument("--near", type=float, default=10.0)
    d.add_argument("--far", type=float, default=25.0)
    d.add_argument("--step", type=float, default=100.0)
    d.add_argument("--band-ticks", type=int, default=0,
                   help="EXP-0116: aggregate same-side bins of this many ticks (0 = single-tick detector)")
    d.add_argument("--sticky-sec", type=float, default=0.0,
                   help="EXP-0116: event ends only on a dip below thr/2 lasting this long")

    s = sub.add_parser("simulate")
    s.add_argument("--out", default=str(DEFAULT_OUT))
    s.add_argument("--until", default="17:00")
    s.add_argument("--eos", default="21:00")
    s.add_argument("--offsets", default="4,8")
    s.add_argument("--min-ages", default="0,1,5,10")
    s.add_argument("--brackets", default="15/30,10/20,20/30,20/40", help="SL/TP list")

    a = ap.parse_args()
    if a.cmd == "detect":
        run_detect(a)
    else:
        run_simulate(a)


if __name__ == "__main__":
    main()
