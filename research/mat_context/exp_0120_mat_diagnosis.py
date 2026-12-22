"""EXP-0120 / H118 — frozen MAT profitability diagnosis.

Usage:
  python -m research.mat_context.exp_0120_mat_diagnosis
"""
from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import yaml

from research.backtest.mat_sim import detect_signals, simulate_session
from research.config import ROOT, load_config
from research.correlated import cfade_family as F
from research.correlated import harness as H
from research.features.regime import build_regime_index, lookup_regime

HORIZONS_MS = (10_000, 60_000, 300_000)
PRIMARY_H = 60_000
WINDOW_NS = 300_000_000_000
SEED = 120
N_BOOT = 2000
COMMISSION = F.COMMISSION
EXPECTED_N = 4038
EXPECTED_NET = -1253.0


def _load_exp() -> dict:
    path = Path(__file__).resolve().parents[1] / "experiments" / "EXP-0120.yaml"
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, np.floating):
        v = float(obj)
        return None if not np.isfinite(v) else v
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, float) and not np.isfinite(obj):
        return None
    return obj


def _write_json(path: Path, obj) -> None:
    path.write_text(json.dumps(_jsonable(obj), indent=2), encoding="utf-8")


def sim_path(nq: pa.Table) -> tuple[np.ndarray, np.ndarray]:
    """Simulator ordering: sort by timestamp and keep duplicate prints."""
    ts = nq.column("ts_ns").to_numpy().astype(np.int64)
    px = nq.column("price").to_numpy().astype(np.float64) * 0.25
    order = np.argsort(ts)
    return ts[order], px[order]


def label_signal(
    path_ts: np.ndarray,
    path_px: np.ndarray,
    t0: int,
    side: int,
    horizon_ms: int,
) -> dict[str, float] | None:
    """Signed return from the first print at/after t0. Incomplete horizons return None."""
    if len(path_ts) == 0:
        return None
    t0 = int(t0)
    side = int(side)
    h_ns = int(horizon_ms) * 1_000_000
    if int(path_ts[-1]) < t0 + h_ns:
        return None
    i0 = int(np.searchsorted(path_ts, t0, side="left"))
    if i0 >= len(path_ts):
        return None
    i1 = int(np.searchsorted(path_ts, t0 + h_ns, side="right") - 1)
    if i1 < i0:
        return None
    p0 = float(path_px[i0])
    window = path_px[i0 : i1 + 1]
    up = float(window.max() - p0)
    down = float(p0 - window.min())
    return {
        "ret": side * (float(path_px[i1]) - p0),
        "mfe": up if side > 0 else down,
        "mae": down if side > 0 else up,
        "fill_ts_ns": int(path_ts[i0]),
        "entry_px": p0,
    }


def window_control_means(
    path_ts: np.ndarray,
    path_px: np.ndarray,
    session_open_ns: int,
    horizon_ms: int,
) -> dict[tuple[int, int], float]:
    """Mean signed return of complete-horizon timestamps in each 5-minute window."""
    out: dict[tuple[int, int], float] = {}
    if len(path_ts) == 0:
        return out
    h_ns = int(horizon_ms) * 1_000_000
    idx = np.arange(len(path_ts))
    complete = path_ts + h_ns <= int(path_ts[-1])
    i1 = np.searchsorted(path_ts, path_ts + h_ns, side="right") - 1
    valid = complete & (i1 >= idx)
    if not valid.any():
        return out
    ret_long = path_px[i1[valid]] - path_px[valid]
    buckets = ((path_ts[valid] - int(session_open_ns)) // WINDOW_NS).astype(np.int64)
    for bucket in np.unique(buckets):
        mask = buckets == bucket
        mean_long = float(np.mean(ret_long[mask]))
        out[(int(bucket), 1)] = mean_long
        out[(int(bucket), -1)] = -mean_long
    return out


def gate_flags(pair: H.Pair, ev_ts: np.ndarray, sides: np.ndarray) -> np.ndarray:
    """Independent trend+VWAP eligibility, ignoring flat and cooldown state."""
    gate = F.mat_frozen_gate()
    bars, bar_ts, cum_pv, cum_v, trade_ts, trade_px, trade_sz = build_regime_index(
        pair.nq, pts_per_tick=0.25
    )
    kw = dict(
        vwap_from_ns=pair.vwap_from_ns,
        trade_ts=trade_ts,
        trade_px=trade_px,
        trade_sz=trade_sz,
    )
    snaps_r = lookup_regime(bars, bar_ts, cum_pv, cum_v, ev_ts, window_min=60, **kw)
    snaps_t = lookup_regime(bars, bar_ts, cum_pv, cum_v, ev_ts, window_min=30, **kw)
    ok = np.zeros(len(ev_ts), dtype=np.int8)
    for i in range(len(ev_ts)):
        ok[i] = 1 if gate(int(sides[i]), snaps_r[i], snaps_t[i], snaps_r[i].last_px) else 0
    return ok


def trace_session(pair: H.Pair, events: pa.Table, *, slip_ticks: float) -> list[dict]:
    """Replay frozen MAT rejection order and record the first reason for each burst."""
    cfg = F.mat_sim_cfg(slip_ticks=slip_ticks)
    gate = F.mat_frozen_gate()
    bracket_fn = F.mat_vol_bracket()
    if events.num_rows == 0:
        return []
    order = np.argsort(events.column("event_ts_ns").to_numpy().astype(np.int64), kind="stable")
    events = events.take(order)
    ts, px = sim_path(pair.nq)
    ev_ts = events.column("event_ts_ns").to_numpy().astype(np.int64)
    sides = events.column("side").to_numpy().astype(int)
    bars, bar_ts, cum_pv, cum_v, trade_ts, trade_px, trade_sz = build_regime_index(
        pair.nq, pts_per_tick=0.25
    )
    kw = dict(
        vwap_from_ns=pair.vwap_from_ns,
        trade_ts=trade_ts,
        trade_px=trade_px,
        trade_sz=trade_sz,
    )
    snaps_r = lookup_regime(bars, bar_ts, cum_pv, cum_v, ev_ts, window_min=60, **kw)
    snaps_t = lookup_regime(bars, bar_ts, cum_pv, cum_v, ev_ts, window_min=30, **kw)
    snaps_v = lookup_regime(bars, bar_ts, cum_pv, cum_v, ev_ts, window_min=30, **kw)
    last_exit_ts = -1
    last_signal_ts = -10**18
    cool_ns = int(cfg.signal_cooldown_sec * 1e9)
    slip_pts = cfg.slip_ticks * cfg.pts_per_tick
    rows: list[dict] = []
    for i in range(len(ev_ts)):
        t0 = int(ev_ts[i])
        side = int(sides[i])
        reason = "accepted"
        if cfg.flat_only and t0 < last_exit_ts:
            reason = "in_trade"
        elif t0 - last_signal_ts < cool_ns:
            reason = "cooldown"
        elif not gate(side, snaps_r[i], snaps_t[i], snaps_r[i].last_px):
            reason = "gate"
        else:
            entry_i = int(np.searchsorted(ts, t0, side="left"))
            if entry_i >= len(ts):
                reason = "no_fill"
        row = {
            "sid": pair.sid,
            "signal_ts_ns": t0,
            "side": side,
            "gate_eligible": int(gate(side, snaps_r[i], snaps_t[i], snaps_r[i].last_px)),
            "reject": reason,
            "slip_ticks": float(slip_ticks),
            "fill_ts_ns": None,
            "fill_px": None,
            "exit_ts_ns": None,
            "exit_px": None,
            "pnl_gross": None,
            "pnl_net": None,
            "exit_reason": None,
            "tp_pts": None,
            "sl_pts": None,
            "hold_prints": None,
        }
        if reason == "accepted":
            entry_i = int(np.searchsorted(ts, t0, side="left"))
            tp_pts, sl_pts = bracket_fn(snaps_v[i])
            from research.backtest.mat_sim import _simulate_path

            exit_px, pnl, _win, held, exit_reason = _simulate_path(
                ts, px, entry_i, side, tp_pts, sl_pts, slip_pts
            )
            exit_i = min(entry_i + held, len(ts) - 1)
            last_exit_ts = int(ts[exit_i])
            last_signal_ts = t0
            row.update({
                "fill_ts_ns": int(ts[entry_i]),
                "fill_px": float(px[entry_i]) + side * slip_pts,
                "exit_ts_ns": int(ts[exit_i]),
                "exit_px": float(exit_px),
                "pnl_gross": float(pnl),
                "pnl_net": float(pnl) - COMMISSION,
                "exit_reason": str(exit_reason),
                "tp_pts": float(tp_pts),
                "sl_pts": float(sl_pts),
                "hold_prints": int(held),
            })
        rows.append(row)
    return rows


def assert_parity(traced: list[dict], sim) -> None:
    accepted = [r for r in traced if r["reject"] == "accepted"]
    if len(accepted) != sim.n:
        raise AssertionError(f"trade count mismatch trace={len(accepted)} sim={sim.n}")
    for row, trade in zip(accepted, sim.trades):
        if int(row["signal_ts_ns"]) != int(trade.entry_ts_ns) or int(row["side"]) != int(trade.side):
            raise AssertionError(
                f"trade identity mismatch {row['sid']} {row['signal_ts_ns']} vs {trade.entry_ts_ns}"
            )
        if abs(float(row["pnl_gross"]) - float(trade.pnl)) > 1e-9:
            raise AssertionError(f"pnl mismatch {row['sid']} {row['signal_ts_ns']}")
        if str(row["exit_reason"]) != str(trade.reason):
            raise AssertionError(f"exit mismatch {row['sid']} {row['signal_ts_ns']}")


def _day_mean(rows: list[dict], key: str) -> dict[str, float]:
    buckets: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        buckets[row["sid"]].append(float(row[key]))
    return {sid: float(np.mean(vals)) for sid, vals in buckets.items() if vals}


def paired_day_lift(signal_rows: list[dict]) -> dict:
    by_day: dict[str, list[float]] = defaultdict(list)
    missing = 0
    for row in signal_rows:
        if row.get("control_ret") is None or row.get("ret_60000") is None:
            missing += 1
            continue
        by_day[row["sid"]].append(float(row["ret_60000"]) - float(row["control_ret"]))
    day_lifts = [float(np.mean(v)) for v in by_day.values() if v]
    if not day_lifts:
        return {
            "n_days": 0,
            "n_signals": 0,
            "missing_control": missing,
            "lift": None,
            "ci_low": None,
            "ci_high": None,
            "reliable": False,
        }
    arr = np.asarray(day_lifts, dtype=np.float64)
    rng = np.random.default_rng(SEED)
    boots = [float(np.mean(rng.choice(arr, size=len(arr), replace=True))) for _ in range(N_BOOT)]
    lo, hi = float(np.quantile(boots, 0.025)), float(np.quantile(boots, 0.975))
    lift = float(np.mean(arr))
    return {
        "n_days": len(day_lifts),
        "n_signals": int(sum(len(v) for v in by_day.values())),
        "missing_control": missing,
        "lift": lift,
        "ci_low": lo,
        "ci_high": hi,
        "reliable": bool(lift > 0 and lo > 0),
        "signal_day_mean": float(np.mean(list(_day_mean(
            [r for r in signal_rows if r.get("ret_60000") is not None], "ret_60000"
        ).values()))) if signal_rows else None,
        "control_day_mean": float(np.mean([
            float(np.mean([r["control_ret"] for r in signal_rows if r["sid"] == sid and r.get("control_ret") is not None]))
            for sid in by_day
        ])) if by_day else None,
    }


def _mean(vals: list[float]) -> float | None:
    return float(np.mean(vals)) if vals else None


def population_summary(rows: list[dict], horizon_ms: int) -> dict:
    key = f"ret_{horizon_ms}"
    kept = [r for r in rows if r.get(key) is not None]
    long_rows = [r for r in kept if r["side"] > 0]
    short_rows = [r for r in kept if r["side"] < 0]
    return {
        "n": len(kept),
        "n_incomplete": len(rows) - len(kept),
        "n_days": len({r["sid"] for r in kept}),
        "day_mean_ret": _mean(list(_day_mean(kept, key).values())),
        "event_mean_ret": _mean([float(r[key]) for r in kept]),
        "day_mean_mfe": _mean(list(_day_mean(kept, f"mfe_{horizon_ms}").values())) if kept else None,
        "day_mean_mae": _mean(list(_day_mean(kept, f"mae_{horizon_ms}").values())) if kept else None,
        "long_day_mean": _mean(list(_day_mean(long_rows, key).values())),
        "short_day_mean": _mean(list(_day_mean(short_rows, key).values())),
        "n_long": len(long_rows),
        "n_short": len(short_rows),
    }


def book_from_trades(trades: list[dict], sessions: list[str]) -> dict:
    day_net = {sid: 0.0 for sid in sessions}
    day_gross = {sid: 0.0 for sid in sessions}
    for t in trades:
        day_net[t["sid"]] += float(t["pnl_net"])
        day_gross[t["sid"]] += float(t["pnl_gross"])
    nets = [day_net[sid] for sid in sessions]
    equity = np.cumsum(nets) if nets else np.asarray([0.0])
    peak = np.maximum.accumulate(np.concatenate([[0.0], equity]))[1:]
    dd = float(np.max(peak - equity)) if len(equity) else 0.0
    # Starting equity is zero, so a first losing stretch is included.
    start_peak = np.maximum.accumulate(np.concatenate([[0.0], equity]))
    start_eq = np.concatenate([[0.0], equity])
    dd = float(np.max(start_peak - start_eq))
    by_month: dict[str, float] = defaultdict(float)
    by_side = {"long": 0.0, "short": 0.0}
    by_exit: dict[str, dict] = {}
    for t in trades:
        by_month[t["sid"][2:4]] += float(t["pnl_net"])
        by_side["long" if t["side"] > 0 else "short"] += float(t["pnl_net"])
        slot = by_exit.setdefault(t["exit_reason"], {"n": 0, "net": 0.0, "wins": 0, "hold": [], "bracket": []})
        slot["n"] += 1
        slot["net"] += float(t["pnl_net"])
        slot["wins"] += int(float(t["pnl_net"]) > 0)
        slot["hold"].append(float(t["hold_prints"]))
        slot["bracket"].append(float(t["tp_pts"]))
    exit_summary = {}
    for reason, slot in by_exit.items():
        exit_summary[reason] = {
            "n": slot["n"],
            "net": slot["net"],
            "avg": slot["net"] / slot["n"],
            "wr": slot["wins"] / slot["n"],
            "mean_hold_prints": float(np.mean(slot["hold"])),
            "mean_bracket": float(np.mean(slot["bracket"])),
        }
    wins = [float(t["pnl_net"]) for t in trades if float(t["pnl_net"]) > 0]
    losses = [float(t["pnl_net"]) for t in trades if float(t["pnl_net"]) <= 0]
    worst = sorted(((sid, day_net[sid]) for sid in sessions), key=lambda x: x[1])[:5]
    loo_day = {sid: float(sum(day_net[s] for s in sessions if s != sid)) for sid in sessions}
    months = sorted(by_month)
    loo_month = {
        m: float(sum(v for k, v in by_month.items() if k != m)) for m in months
    }
    gross = float(sum(day_gross.values()))
    net = float(sum(nets))
    return {
        "n_trades": len(trades),
        "gross": gross,
        "commission": COMMISSION * len(trades),
        "net": net,
        "reconciled_net": gross - COMMISSION * len(trades),
        "avg_trade": _mean([float(t["pnl_net"]) for t in trades]),
        "avg_win": _mean(wins),
        "avg_loss": _mean(losses),
        "wr": (len(wins) / len(trades)) if trades else None,
        "max_dd_from_start": dd,
        "days_pos": int(sum(1 for x in nets if x > 0)),
        "month_nets": dict(by_month),
        "side_nets": by_side,
        "exits": exit_summary,
        "worst_days": [{"sid": s, "net": v} for s, v in worst],
        "loo_day_min": min(loo_day.values()) if loo_day else None,
        "loo_month": loo_month,
        "march_net": by_month.get("03"),
        "june_net": by_month.get("06"),
    }


def trade_set_delta(a: list[dict], b: list[dict]) -> dict:
    def key(t):
        return (t["sid"], int(t["signal_ts_ns"]), int(t["side"]))
    sa, sb = {key(t) for t in a}, {key(t) for t in b}
    return {
        "n_a": len(sa),
        "n_b": len(sb),
        "only_a": len(sa - sb),
        "only_b": len(sb - sa),
        "shared": len(sa & sb),
    }


def decide(raw_lift: dict, accepted_lift: dict, books: dict) -> dict:
    book1 = books["1"]
    month_dependent = False
    if book1["net"] < 0:
        # Headline loss depends on one month if dropping that month flips the sign.
        month_dependent = any(v >= 0 for v in book1["loo_month"].values())
    if not raw_lift.get("reliable"):
        action = "pause_exit_tuning"
        why = "Raw bursts do not show reliable 60s continuation versus same-window controls."
    elif not accepted_lift.get("reliable"):
        action = "investigate_selection"
        why = "Raw bursts beat controls, but accepted entries do not."
    else:
        action = "attribute_brackets_or_costs"
        why = "Accepted entries retain a 60s edge; remaining loss is in brackets or costs."
    if month_dependent or raw_lift.get("ci_low") is None or (
        raw_lift.get("ci_low") is not None and raw_lift["ci_low"] <= 0 <= (raw_lift.get("ci_high") or 0)
    ):
        freshness = "require_fresh_data"
    else:
        freshness = "discovery_only_no_fresh_sample"
    return {
        "action": action,
        "why": why,
        "month_dependent": month_dependent,
        "confirmation": freshness,
        "no_new_rules": True,
    }


def run() -> dict:
    exp = _load_exp()
    cfg = load_config()
    parquet_dir = Path(cfg["parquet_dir"])
    out_dir = ROOT / "results" / "EXP-0120"
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((ROOT / "results" / "EXP-0119" / "manifest.json").read_text(encoding="utf-8"))
    sessions = [str(s).zfill(6) for s in manifest["discovery"]]
    if len(sessions) != 148 or sessions[0] != "020326" or sessions[-1] != "131126":
        raise SystemExit(f"manifest mismatch: n={len(sessions)} {sessions[0]}..{sessions[-1]}")

    signal_rows: list[dict] = []
    trades_by_slip: dict[str, list[dict]] = {"0": [], "1": [], "2": []}
    session_summaries = []
    reject_counts = {k: defaultdict(int) for k in ("0", "1", "2")}

    print(f"EXP-0120 sessions: {len(sessions)}", flush=True)
    for i, sid in enumerate(sessions, 1):
        pair = H.load_pair(parquet_dir, sid)
        if pair is None or pair.es.num_rows == 0:
            raise SystemExit(f"missing pair {sid}")
        raw = detect_signals(pair.nq, pair.es, F.mat_sim_cfg())
        path_ts, path_px = pair.path()
        controls = {h: window_control_means(path_ts, path_px, pair.bounds[0], h) for h in HORIZONS_MS}
        if raw.num_rows:
            order = np.argsort(raw.column("event_ts_ns").to_numpy().astype(np.int64), kind="stable")
            raw = raw.take(order)
            ev_ts = raw.column("event_ts_ns").to_numpy().astype(np.int64)
            sides = raw.column("side").to_numpy().astype(int)
            gates = gate_flags(pair, ev_ts, sides)
        else:
            ev_ts = np.asarray([], dtype=np.int64)
            sides = np.asarray([], dtype=int)
            gates = np.asarray([], dtype=np.int8)

        traces = {}
        for slip in (0.0, 1.0, 2.0):
            traced = trace_session(pair, raw, slip_ticks=slip)
            sim = F.simulate_mat(pair, slip_ticks=slip)
            assert_parity(traced, sim)
            traces[str(int(slip))] = traced
            for row in traced:
                reject_counts[str(int(slip))][row["reject"]] += 1
                if row["reject"] == "accepted":
                    trades_by_slip[str(int(slip))].append(row)

        accepted_slip1 = {
            (r["signal_ts_ns"], r["side"])
            for r in traces["1"]
            if r["reject"] == "accepted"
        }
        reject_slip1 = {
            (r["signal_ts_ns"], r["side"]): r["reject"]
            for r in traces["1"]
        }
        for j in range(len(ev_ts)):
            t0 = int(ev_ts[j])
            side = int(sides[j])
            bucket = int((t0 - int(pair.bounds[0])) // WINDOW_NS)
            row = {
                "sid": sid,
                "signal_ts_ns": t0,
                "side": side,
                "gate_eligible": int(gates[j]),
                "reject_slip1": reject_slip1.get((t0, side), "missing"),
                "executed_slip1": int((t0, side) in accepted_slip1),
                "window": bucket,
            }
            for h in HORIZONS_MS:
                lab = label_signal(path_ts, path_px, t0, side, h)
                row[f"ret_{h}"] = None if lab is None else float(lab["ret"])
                row[f"mfe_{h}"] = None if lab is None else float(lab["mfe"])
                row[f"mae_{h}"] = None if lab is None else float(lab["mae"])
                row[f"fill_ts_{h}"] = None if lab is None else int(lab["fill_ts_ns"])
            ctrl = controls[PRIMARY_H].get((bucket, side))
            row["control_ret"] = None if ctrl is None else float(ctrl)
            signal_rows.append(row)

        session_summaries.append({
            "sid": sid,
            "n_raw": int(len(ev_ts)),
            "n_gate": int(gates.sum()) if len(gates) else 0,
            "n_exec_slip1": sum(1 for r in traces["1"] if r["reject"] == "accepted"),
            "net_slip1": float(sum(r["pnl_net"] for r in traces["1"] if r["reject"] == "accepted")),
        })
        if i % 10 == 0 or i == len(sessions):
            print(f"  {i}/{len(sessions)} {sid}", flush=True)

    books = {slip: book_from_trades(trades_by_slip[slip], sessions) for slip in ("0", "1", "2")}
    if books["1"]["n_trades"] != EXPECTED_N or abs(books["1"]["net"] - EXPECTED_NET) > 0.011:
        _write_json(out_dir / "baseline_mismatch.json", books["1"])
        raise SystemExit(
            f"baseline mismatch n={books['1']['n_trades']} net={books['1']['net']}"
        )
    for slip, book in books.items():
        if abs(book["net"] - book["reconciled_net"]) > 1e-6:
            raise SystemExit(f"commission reconcile failed at slip {slip}")

    raw_rows = signal_rows
    gate_rows = [r for r in signal_rows if r["gate_eligible"] == 1]
    exec_rows = [r for r in signal_rows if r["executed_slip1"] == 1]
    raw_lift = paired_day_lift(raw_rows)
    gate_lift = paired_day_lift(gate_rows)
    exec_lift = paired_day_lift(exec_rows)
    decision = decide(raw_lift, exec_lift, books)

    horizon_table = {}
    for h in HORIZONS_MS:
        horizon_table[str(h)] = {
            "raw": population_summary(raw_rows, h),
            "gate_eligible": population_summary(gate_rows, h),
            "executed_slip1": population_summary(exec_rows, h),
        }

    # Fixed-horizon movement versus realised bracket P&L on the same accepted entries.
    exec_with_ret = [r for r in exec_rows if r.get("ret_60000") is not None]
    trade_index = {(t["sid"], int(t["signal_ts_ns"]), int(t["side"])): t for t in trades_by_slip["1"]}
    paired_exit = []
    for r in exec_with_ret:
        t = trade_index.get((r["sid"], int(r["signal_ts_ns"]), int(r["side"])))
        if t is None:
            continue
        paired_exit.append({
            "sid": r["sid"],
            "ret_60000": r["ret_60000"],
            "pnl_gross": t["pnl_gross"],
            "pnl_net": t["pnl_net"],
        })

    slip_sets = {
        "0_vs_1": trade_set_delta(trades_by_slip["0"], trades_by_slip["1"]),
        "1_vs_2": trade_set_delta(trades_by_slip["1"], trades_by_slip["2"]),
    }

    summary = {
        "experiment": "EXP-0120",
        "hypothesis": "H118",
        "sessions": len(sessions),
        "baseline": {
            "expected_n": EXPECTED_N,
            "expected_net": EXPECTED_NET,
            "n": books["1"]["n_trades"],
            "net": books["1"]["net"],
            "gross": books["1"]["gross"],
            "commission": books["1"]["commission"],
            "matched": True,
        },
        "rejections_slip1": dict(reject_counts["1"]),
        "entry_quality_60s": {
            "raw": raw_lift,
            "gate_eligible": gate_lift,
            "executed_slip1": exec_lift,
        },
        "horizons": horizon_table,
        "books": books,
        "accepted_60s_vs_bracket": {
            "n": len(paired_exit),
            "mean_ret_60000": _mean([p["ret_60000"] for p in paired_exit]),
            "mean_gross": _mean([p["pnl_gross"] for p in paired_exit]),
            "mean_net": _mean([p["pnl_net"] for p in paired_exit]),
        },
        "slip_trade_set_changes": slip_sets,
        "decision": decision,
        "freeze": exp["decision"],
    }

    table = pa.Table.from_pylist(signal_rows) if signal_rows else pa.table({})
    pq.write_table(table, out_dir / "signal_ledger.parquet")
    trade_table = pa.Table.from_pylist(trades_by_slip["1"]) if trades_by_slip["1"] else pa.table({})
    pq.write_table(trade_table, out_dir / "trade_ledger_slip1.parquet")
    _write_json(out_dir / "session_summaries.json", session_summaries)
    _write_json(out_dir / "summary.json", summary)
    _write_verdict(out_dir / "verdict.md", summary)
    print(f"DECISION {decision['action']}", flush=True)
    return summary


def _fmt(x, nd=2):
    if x is None:
        return "n/a"
    try:
        v = float(x)
    except (TypeError, ValueError):
        return str(x)
    if not np.isfinite(v):
        return "n/a"
    return f"{v:.{nd}f}"


def _write_verdict(path: Path, summary: dict) -> None:
    b = summary["books"]["1"]
    raw = summary["entry_quality_60s"]["raw"]
    gate = summary["entry_quality_60s"]["gate_eligible"]
    exe = summary["entry_quality_60s"]["executed_slip1"]
    d = summary["decision"]
    lines = [
        "# EXP-0120 / H118 — frozen MAT profitability diagnosis",
        "",
        f"**Decision:** `{d['action']}`",
        "",
        d["why"],
        "",
        f"Confirmation: {d['confirmation']}. Discovery sample only; later sessions untouched.",
        "",
        "## Baseline",
        "",
        f"- Sessions: {summary['sessions']}",
        f"- One-tick MAT: n={summary['baseline']['n']} gross {_fmt(summary['baseline']['gross'])} "
        f"commission {_fmt(summary['baseline']['commission'])} net {_fmt(summary['baseline']['net'])}",
        f"- Reconciled to frozen expectation 4038 / -1253.00: {summary['baseline']['matched']}",
        f"- Slip 0 net {_fmt(summary['books']['0']['net'])} n={summary['books']['0']['n_trades']}; "
        f"slip 2 net {_fmt(summary['books']['2']['net'])} n={summary['books']['2']['n_trades']}",
        "",
        "## Entry quality at 60 seconds",
        "",
        f"- Raw paired lift vs same-window controls: {_fmt(raw['lift'])} "
        f"(95% CI {_fmt(raw['ci_low'])} to {_fmt(raw['ci_high'])}; reliable={raw['reliable']})",
        f"- Gate-eligible paired lift: {_fmt(gate['lift'])} "
        f"(95% CI {_fmt(gate['ci_low'])} to {_fmt(gate['ci_high'])}; reliable={gate['reliable']})",
        f"- Executed paired lift: {_fmt(exe['lift'])} "
        f"(95% CI {_fmt(exe['ci_low'])} to {_fmt(exe['ci_high'])}; reliable={exe['reliable']})",
        f"- Raw day-mean signal / control: {_fmt(raw.get('signal_day_mean'))} / {_fmt(raw.get('control_day_mean'))}",
        "",
        "## Realised book at one tick",
        "",
        f"- Net {_fmt(b['net'])}; avg/trade {_fmt(b['avg_trade'])}; win rate {_fmt(b['wr'], 3)}",
        f"- Avg win {_fmt(b['avg_win'])}; avg loss {_fmt(b['avg_loss'])}",
        f"- March {_fmt(b['march_net'])}; June {_fmt(b['june_net'])}",
        f"- Long {_fmt(b['side_nets']['long'])}; short {_fmt(b['side_nets']['short'])}",
        f"- Max DD from start {_fmt(b['max_dd_from_start'])}; days+ {b['days_pos']}",
        f"- Leave-one-month nets: {b['loo_month']}",
        f"- Month-dependent headline: {d['month_dependent']}",
        "",
        "### Exits",
        "",
    ]
    for reason, slot in b["exits"].items():
        lines.append(
            f"- {reason}: n={slot['n']} net {_fmt(slot['net'])} avg {_fmt(slot['avg'])} "
            f"wr {_fmt(slot['wr'], 3)} hold {_fmt(slot['mean_hold_prints'], 1)} prints "
            f"bracket {_fmt(slot['mean_bracket'])}"
        )
    acc = summary["accepted_60s_vs_bracket"]
    lines.extend([
        "",
        "## 60-second path versus bracket P&L on accepted entries",
        "",
        f"- n={acc['n']}; mean 60s return {_fmt(acc['mean_ret_60000'])}; "
        f"mean gross {_fmt(acc['mean_gross'])}; mean net {_fmt(acc['mean_net'])}",
        "",
        "## Slippage trade-set changes",
        "",
        f"- 0 vs 1 tick: {summary['slip_trade_set_changes']['0_vs_1']}",
        f"- 1 vs 2 tick: {summary['slip_trade_set_changes']['1_vs_2']}",
        "",
        "## Notes",
        "",
        "- Signal timestamp and fill timestamp are stored separately.",
        "- Slippage is inside gross P&L and is not subtracted again.",
        "- Controls are a timing benchmark, not a tradable alternative.",
        "- No GEX optimisation, new trading rule, or live change.",
        "",
    ])
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    run()


if __name__ == "__main__":
    main()
