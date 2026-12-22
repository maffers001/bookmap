"""EXP-0121 / H119 — unchanged CFADE on high prior-close SPX GEX days.

Usage:
  python -m research.mat_context.exp_0121_cfade_gex
"""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import yaml

from research.config import ROOT, load_config
from research.correlated import cfade_family as F
from research.correlated import harness as H
from research.features.regime import build_regime_index, lookup_regime
from research.mat_context.exp_0120_mat_diagnosis import (
    label_signal,
    window_control_means,
)

HORIZONS_MS = (10_000, 60_000, 300_000)
PRIMARY_H = 60_000
WINDOW_NS = 300_000_000_000
SEED = 121
N_BOOT = 2000
N_RANDOM_DAYS = 1000
MIN_TRADES = 20
MIN_DAYS = 10
COMMISSION = F.COMMISSION
EXPECTED_N = 586
EXPECTED_NET = 1028.25
EXPECTED_HIGH_DAYS = 43
EXPECTED_OTHER_DAYS = 105
EXPECTED_SHA256 = "db87f0c93ff6021f7a3dfa489120c98b7558d871363f8061f807d58f5a79a441"
GEX_CACHE = ROOT / "data" / "external" / "dix_gex.csv"


def _load_exp() -> dict:
    path = Path(__file__).resolve().parents[1] / "experiments" / "EXP-0121.yaml"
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


def _mean(vals: list[float]) -> float | None:
    return float(np.mean(vals)) if vals else None


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def day_means(rows: list[dict], key: str) -> dict[str, float]:
    buckets: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        if row.get(key) is None:
            continue
        buckets[row["sid"]].append(float(row[key]))
    return {sid: float(np.mean(vals)) for sid, vals in buckets.items() if vals}


def paired_day_lift(signal_rows: list[dict], *, seed: int = SEED, n_boot: int = N_BOOT) -> dict:
    """Day-averaged signal minus same-window control. Bootstrap days."""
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
            "signal_day_mean": None,
            "control_day_mean": None,
        }
    arr = np.asarray(day_lifts, dtype=np.float64)
    rng = np.random.default_rng(seed)
    boots = [float(np.mean(rng.choice(arr, size=len(arr), replace=True))) for _ in range(n_boot)]
    lo, hi = float(np.quantile(boots, 0.025)), float(np.quantile(boots, 0.975))
    lift = float(np.mean(arr))
    kept = [r for r in signal_rows if r.get("ret_60000") is not None and r.get("control_ret") is not None]
    return {
        "n_days": len(day_lifts),
        "n_signals": int(sum(len(v) for v in by_day.values())),
        "missing_control": missing,
        "lift": lift,
        "ci_low": lo,
        "ci_high": hi,
        "reliable": bool(lift > 0 and lo > 0),
        "signal_day_mean": _mean(list(day_means(kept, "ret_60000").values())),
        "control_day_mean": _mean([
            float(np.mean([r["control_ret"] for r in kept if r["sid"] == sid]))
            for sid in by_day
        ]),
    }


def population_summary(rows: list[dict], horizon_ms: int) -> dict:
    key = f"ret_{horizon_ms}"
    kept = [r for r in rows if r.get(key) is not None]
    long_rows = [r for r in kept if r["side"] > 0]
    short_rows = [r for r in kept if r["side"] < 0]
    return {
        "n": len(kept),
        "n_incomplete": len(rows) - len(kept),
        "n_days": len({r["sid"] for r in kept}),
        "day_mean_ret": _mean(list(day_means(kept, key).values())),
        "event_mean_ret": _mean([float(r[key]) for r in kept]),
        "day_mean_mfe": _mean(list(day_means(kept, f"mfe_{horizon_ms}").values())) if kept else None,
        "day_mean_mae": _mean(list(day_means(kept, f"mae_{horizon_ms}").values())) if kept else None,
        "long_day_mean": _mean(list(day_means(long_rows, key).values())),
        "short_day_mean": _mean(list(day_means(short_rows, key).values())),
        "n_long": len(long_rows),
        "n_short": len(short_rows),
    }


def bootstrap_diff(a: list[float], b: list[float], rng: np.random.Generator) -> dict:
    if not a or not b:
        return {"diff": None, "ci_low": None, "ci_high": None, "p_diff_le_0": None}
    aa = np.asarray(a, dtype=np.float64)
    bb = np.asarray(b, dtype=np.float64)
    diff = float(np.mean(aa) - np.mean(bb))
    boots = []
    for _ in range(N_BOOT):
        da = rng.choice(aa, size=len(aa), replace=True)
        db = rng.choice(bb, size=len(bb), replace=True)
        boots.append(float(np.mean(da) - np.mean(db)))
    arr = np.asarray(boots, dtype=np.float64)
    return {
        "diff": diff,
        "ci_low": float(np.quantile(arr, 0.025)),
        "ci_high": float(np.quantile(arr, 0.975)),
        "p_diff_le_0": float(np.mean(arr <= 0.0)),
    }


def gate_flags(pair: H.Pair, ev_ts: np.ndarray, sides: np.ndarray) -> np.ndarray:
    """Independent ER60 eligibility, ignoring flat and cooldown state."""
    gate = F.frozen_gate()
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


def trade_rows(sim, sid: str) -> list[dict]:
    rows = []
    for t in sim.trades:
        rows.append({
            "sid": sid,
            "signal_ts_ns": int(t.entry_ts_ns),
            "side": int(t.side),
            "entry_px": float(t.entry_px),
            "exit_px": float(t.exit_px),
            "pnl_gross": float(t.pnl),
            "pnl_net": float(t.pnl) - COMMISSION,
            "exit_reason": t.reason,
            "hold_prints": int(t.bars_held),
            "tp_pts": float(t.tp_pts),
            "sl_pts": float(t.sl_pts),
            "exit_ts_ns": int(t.exit_ts_ns),
        })
    return rows


def book_from_trades(trades: list[dict], sessions: list[str]) -> dict:
    day_net = {sid: 0.0 for sid in sessions}
    day_gross = {sid: 0.0 for sid in sessions}
    for t in trades:
        day_net[t["sid"]] += float(t["pnl_net"])
        day_gross[t["sid"]] += float(t["pnl_gross"])
    nets = [day_net[sid] for sid in sessions]
    equity = np.cumsum(nets) if nets else np.asarray([0.0])
    start_peak = np.maximum.accumulate(np.concatenate([[0.0], equity]))
    start_eq = np.concatenate([[0.0], equity])
    dd = float(np.max(start_peak - start_eq))
    by_month: dict[str, float] = defaultdict(float)
    by_side = {"long": 0.0, "short": 0.0}
    for t in trades:
        by_month[t["sid"][2:4]] += float(t["pnl_net"])
        by_side["long" if t["side"] > 0 else "short"] += float(t["pnl_net"])
    wins = [float(t["pnl_net"]) for t in trades if float(t["pnl_net"]) > 0]
    losses = [float(t["pnl_net"]) for t in trades if float(t["pnl_net"]) <= 0]
    months = sorted(by_month)
    loo_month = {
        m: float(sum(v for k, v in by_month.items() if k != m)) for m in months
    }
    gross = float(sum(day_gross.values()))
    net = float(sum(nets))
    n = len(trades)
    return {
        "n_trades": n,
        "n_trade_days": len({t["sid"] for t in trades}),
        "gross": gross,
        "commission": COMMISSION * n,
        "net": net,
        "reconciled_net": gross - COMMISSION * n,
        "avg_trade": _mean([float(t["pnl_net"]) for t in trades]),
        "avg_win": _mean(wins),
        "avg_loss": _mean(losses),
        "wr": (len(wins) / n) if n else None,
        "max_dd_from_start": dd,
        "days_pos": int(sum(1 for x in nets if x > 0)),
        "month_nets": dict(by_month),
        "side_nets": by_side,
        "loo_month": loo_month,
        "march_net": by_month.get("03"),
        "june_net": by_month.get("06"),
        "day_nets": day_net,
    }


def random_day_null(
    sessions: list[str],
    day_nets: dict[str, float],
    trades: list[dict],
    n_keep: int,
    rng: np.random.Generator,
) -> dict:
    if n_keep <= 0 or n_keep > len(sessions):
        return {"n_keep": n_keep, "mean_net": None, "mean_avg_trade": None}
    nets = []
    avgs = []
    trade_by_day: dict[str, list[float]] = defaultdict(list)
    for t in trades:
        trade_by_day[t["sid"]].append(float(t["pnl_net"]))
    for _ in range(N_RANDOM_DAYS):
        pick = set(rng.choice(sessions, size=n_keep, replace=False).tolist())
        nets.append(sum(float(day_nets.get(sid, 0.0)) for sid in pick))
        pnls = [p for sid in pick for p in trade_by_day.get(sid, [])]
        avgs.append(float(np.mean(pnls)) if pnls else 0.0)
    return {
        "n_keep": n_keep,
        "draws": N_RANDOM_DAYS,
        "mean_net": float(np.mean(nets)),
        "p90_net": float(np.quantile(nets, 0.90)),
        "mean_avg_trade": float(np.mean(avgs)),
        "p90_avg_trade": float(np.quantile(avgs, 0.90)),
    }


def verify_labels(sessions: list[str], labels: dict[str, dict]) -> dict:
    missing = [sid for sid in sessions if sid not in labels]
    if missing:
        raise SystemExit(f"session labels missing {missing[:5]}")
    high = [sid for sid in sessions if int(labels[sid].get("high_tercile") or 0) == 1]
    other = [sid for sid in sessions if sid not in set(high)]
    if len(high) != EXPECTED_HIGH_DAYS or len(other) != EXPECTED_OTHER_DAYS:
        raise SystemExit(
            f"label coverage mismatch high={len(high)} other={len(other)}"
        )
    lag_ok = [sid for sid in sessions if int(labels[sid].get("lag1_usable") or 0) == 1]
    lag_high = [
        sid for sid in lag_ok if int(labels[sid].get("lag1_high_tercile") or 0) == 1
    ]
    return {
        "n_sessions": len(sessions),
        "high_days": len(high),
        "other_days": len(other),
        "high_sids": high,
        "other_sids": other,
        "lag1_usable_days": len(lag_ok),
        "lag1_high_days": len(lag_high),
        "lag1_high_sids": lag_high,
        "lag1_ok_sids": lag_ok,
    }


def stage1_contrast(
    treat_rows: list[dict],
    other_rows: list[dict],
    treat_trades: int,
    other_trades: int,
    rng: np.random.Generator,
) -> dict:
    treat_complete = [r for r in treat_rows if r.get("ret_60000") is not None]
    other_complete = [r for r in other_rows if r.get("ret_60000") is not None]
    treat_days = list(day_means(treat_complete, "ret_60000").values())
    other_days = list(day_means(other_complete, "ret_60000").values())
    powered = (
        treat_trades >= MIN_TRADES
        and other_trades >= MIN_TRADES
        and len(treat_days) >= MIN_DAYS
        and len(other_days) >= MIN_DAYS
    )
    vs_other = bootstrap_diff(treat_days, other_days, rng)
    treat_mean = _mean(treat_days)
    other_mean = _mean(other_days)
    beat_other = bool(
        treat_mean is not None and other_mean is not None and treat_mean > other_mean
    )
    window = paired_day_lift(treat_complete)
    passed = bool(powered and beat_other and window.get("reliable"))
    return {
        "powered": powered,
        "treat_trades": treat_trades,
        "other_trades": other_trades,
        "treat_signal_days": len(treat_days),
        "other_signal_days": len(other_days),
        "treat": population_summary(treat_rows, PRIMARY_H),
        "other": population_summary(other_rows, PRIMARY_H),
        "vs_other": vs_other,
        "window_lift": window,
        "beat_other_days": beat_other,
        "beat_window_controls": bool(window.get("reliable")),
        "pass": passed,
    }


def decide(stage1: dict, books: dict, stage2: dict | None, mismatch: str | None) -> dict:
    if mismatch:
        return {
            "action": "baseline_mismatch",
            "why": mismatch,
            "confirmation": "require_fresh_data",
            "stage2_ran": False,
            "cannot_promote": True,
        }
    if not stage1.get("pass"):
        why = "High-GEX CFADE did not clear the frozen Stage 1 bars after five-minute controls."
        if not stage1.get("powered"):
            why = "Stage 1 was underpowered, which is not a pass."
        elif not stage1.get("beat_other_days"):
            why = "High-GEX CFADE day-mean 60s return did not exceed other days."
        elif not stage1.get("beat_window_controls"):
            why = "High-GEX CFADE did not show a reliable 60s lift versus same-window controls."
        return {
            "action": "reject_day_type",
            "why": why,
            "confirmation": "discovery_only_no_fresh_sample",
            "stage2_ran": False,
            "cannot_promote": True,
        }
    month_dependent = False
    filtered = (stage2 or {}).get("filtered_slip1") or {}
    if filtered.get("net") is not None and filtered["net"] > 0:
        month_dependent = any(v <= 0 for v in (filtered.get("loo_month") or {}).values())
    vs_other = stage1.get("vs_other") or {}
    inconclusive = bool(
        vs_other.get("ci_low") is not None
        and vs_other.get("ci_high") is not None
        and vs_other["ci_low"] <= 0 <= vs_other["ci_high"]
    )
    freshness = (
        "require_fresh_data"
        if month_dependent or inconclusive
        else "discovery_only_no_fresh_sample"
    )
    return {
        "action": "day_type_descriptive_only",
        "why": (
            "Stage 1 passed on this discovery sample, but EXP-0119 already scored the "
            "costed high-GEX CFADE book and no unused holdout exists, so no keep-gate is promoted."
        ),
        "confirmation": freshness,
        "month_dependent": month_dependent,
        "inconclusive_vs_other": inconclusive,
        "stage2_ran": True,
        "stage2_bars": {
            "net_positive": bool((stage2 or {}).get("net_positive")),
            "beats_base_avg": bool((stage2 or {}).get("beats_base_avg")),
            "beats_random_day_avg": bool((stage2 or {}).get("beats_random_day_avg")),
        },
        "cannot_promote": True,
        "unfiltered_net": books["1"]["net"],
    }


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
    d = summary["decision"]
    s1 = summary["stage1"]
    lag = summary["stage1_extra_lag"]
    base = summary["baseline"]
    lines = [
        "# EXP-0121 / H119 — unchanged CFADE on high prior-close SPX GEX days",
        "",
        f"**Decision:** `{d['action']}`",
        "",
        d["why"],
        "",
        f"Confirmation: {d['confirmation']}. Discovery sample only; later sessions untouched.",
        "This sample cannot promote a CFADE GEX keep-gate.",
        "",
        "## Baseline",
        "",
        f"- Sessions: {summary['sessions']}",
        f"- GEX hash matched: {summary['gex_hash_matched']}",
        f"- High / other days: {summary['coverage']['high_days']} / {summary['coverage']['other_days']}",
        f"- One-tick CFADE: n={base['n']} gross {_fmt(base['gross'])} "
        f"commission {_fmt(base['commission'])} net {_fmt(base['net'])}",
        f"- Reconciled to frozen expectation 586 / +1028.25: {base['matched']}",
        "",
        "## Stage 1 at 60 seconds (gated CFADE)",
        "",
        f"- Powered: {s1['powered']}; high trades {s1['treat_trades']} / other trades {s1['other_trades']}",
        f"- High-GEX day-mean {_fmt(s1['treat']['day_mean_ret'])} vs other days "
        f"{_fmt(s1['other']['day_mean_ret'])} (diff {_fmt(s1['vs_other']['diff'])}, "
        f"CI {_fmt(s1['vs_other']['ci_low'])} to {_fmt(s1['vs_other']['ci_high'])})",
        f"- Other-days paired lift vs same-window controls: "
        f"{_fmt(summary['descriptive']['gated_window_other']['lift'])} "
        f"(95% CI {_fmt(summary['descriptive']['gated_window_other']['ci_low'])} to "
        f"{_fmt(summary['descriptive']['gated_window_other']['ci_high'])})",
        f"- High-GEX paired lift vs same-window controls: {_fmt(s1['window_lift']['lift'])} "
        f"(95% CI {_fmt(s1['window_lift']['ci_low'])} to {_fmt(s1['window_lift']['ci_high'])}; "
        f"reliable={s1['window_lift']['reliable']})",
        f"- High-GEX signal / control day-mean: {_fmt(s1['window_lift'].get('signal_day_mean'))} / "
        f"{_fmt(s1['window_lift'].get('control_day_mean'))}",
        f"- Stage 1 pass: {s1['pass']}",
        "",
        "## Extra one-session lag (robustness only)",
        "",
        f"- Powered: {lag['powered']}; pass: {lag['pass']}",
        f"- Lag high-GEX day-mean {_fmt(lag['treat']['day_mean_ret'])} vs other "
        f"{_fmt(lag['other']['day_mean_ret'])}",
        f"- Lag paired lift: {_fmt(lag['window_lift']['lift'])} "
        f"(CI {_fmt(lag['window_lift']['ci_low'])} to {_fmt(lag['window_lift']['ci_high'])})",
        "",
        "## Descriptive populations",
        "",
        f"- Ungated exhaust high-GEX @60s day-mean: "
        f"{_fmt(summary['descriptive']['ungated_high']['day_mean_ret'])}",
        f"- Executed slip1 high-GEX @60s day-mean: "
        f"{_fmt(summary['descriptive']['executed_high']['day_mean_ret'])}",
        "",
    ]
    if summary.get("stage2"):
        s2 = summary["stage2"]
        filt = s2["filtered_slip1"]
        baseb = s2["base_slip1"]
        lines.extend([
            "## Costed book",
            "",
            f"- Unfiltered one-tick: n={baseb['n_trades']} net {_fmt(baseb['net'])} "
            f"avg {_fmt(baseb['avg_trade'])}",
            f"- High-GEX one-tick: n={filt['n_trades']} net {_fmt(filt['net'])} "
            f"avg {_fmt(filt['avg_trade'])}",
            f"- High-GEX two-tick net {_fmt(s2['filtered_slip2']['net'])} "
            f"n={s2['filtered_slip2']['n_trades']}",
            f"- Random-day mean avg {_fmt(s2['random_day_null']['mean_avg_trade'])}",
            f"- Beats unfiltered avg: {s2['beats_base_avg']}; beats random-day avg: "
            f"{s2['beats_random_day_avg']}; net positive: {s2['net_positive']}",
            f"- March filtered {_fmt(filt.get('march_net'))}; June filtered {_fmt(filt.get('june_net'))}",
            f"- Known EXP-0119 secondary averages remain binding as already-read discovery numbers.",
            "",
        ])
    else:
        lines.extend([
            "## Costed book",
            "",
            "- Stage 2 averages were not used to rescue a failed Stage 1.",
            f"- Unfiltered one-tick book still reconciled: n={base['n']} net {_fmt(base['net'])}.",
            "",
        ])
    lines.extend([
        "## Notes",
        "",
        "- Signal timestamp is the CFADE bar-end; fill is the first NQ print at or after that stamp.",
        "- Slippage is inside gross P&L and is not subtracted again.",
        "- Controls are a timing benchmark, not a tradable alternative.",
        "- Other-days CFADE also beat same-window controls; the high-versus-other day-mean CI includes zero.",
        "- No GEX threshold search, MAT filter, XML screen, or live change.",
        "",
    ])
    path.write_text("\n".join(lines), encoding="utf-8")


def run() -> dict:
    exp = _load_exp()
    cfg = load_config()
    parquet_dir = Path(cfg["parquet_dir"])
    out_dir = ROOT / "results" / "EXP-0121"
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = json.loads((ROOT / "results" / "EXP-0119" / "manifest.json").read_text(encoding="utf-8"))
    sessions = [str(s).zfill(6) for s in manifest["discovery"]]
    if len(sessions) != 148 or sessions[0] != "020326" or sessions[-1] != "131126":
        raise SystemExit(f"manifest mismatch: n={len(sessions)} {sessions[0]}..{sessions[-1]}")

    digest = file_sha256(GEX_CACHE)
    if digest != EXPECTED_SHA256 or digest != manifest.get("gex_sha256"):
        _write_json(out_dir / "baseline_mismatch.json", {"gex_sha256": digest})
        raise SystemExit(f"GEX hash mismatch: {digest}")

    labels_list = json.loads((ROOT / "results" / "EXP-0119" / "session_labels.json").read_text(encoding="utf-8"))
    labels = {str(r["sid"]).zfill(6): r for r in labels_list}
    coverage = verify_labels(sessions, labels)
    high_sids = set(coverage["high_sids"])
    lag_ok = set(coverage["lag1_ok_sids"])
    lag_high = set(coverage["lag1_high_sids"])

    signal_rows: list[dict] = []
    trades_1: list[dict] = []
    trades_2: list[dict] = []
    session_summaries = []

    print(f"EXP-0121 sessions: {len(sessions)}", flush=True)
    for i, sid in enumerate(sessions, 1):
        pair = H.load_pair(parquet_dir, sid)
        if pair is None or pair.es.num_rows == 0:
            raise SystemExit(f"missing pair {sid}")
        events = F.cfade_events(pair)
        path_ts, path_px = pair.path()
        controls = {h: window_control_means(path_ts, path_px, pair.bounds[0], h) for h in HORIZONS_MS}
        if events.num_rows:
            order = np.argsort(events.column("event_ts_ns").to_numpy().astype(np.int64), kind="stable")
            events = events.take(order)
            ev_ts = events.column("event_ts_ns").to_numpy().astype(np.int64)
            sides = events.column("side").to_numpy().astype(int)
            gates = gate_flags(pair, ev_ts, sides)
        else:
            ev_ts = np.asarray([], dtype=np.int64)
            sides = np.asarray([], dtype=int)
            gates = np.asarray([], dtype=np.int8)

        sim1 = F.simulate_cfade(pair, slip_ticks=1.0)
        sim2 = F.simulate_cfade(pair, slip_ticks=2.0)
        rows1 = trade_rows(sim1, sid)
        rows2 = trade_rows(sim2, sid)
        trades_1.extend(rows1)
        trades_2.extend(rows2)
        executed = {(r["signal_ts_ns"], r["side"]) for r in rows1}

        lab = labels[sid]
        for j in range(len(ev_ts)):
            t0 = int(ev_ts[j])
            side = int(sides[j])
            bucket = int((t0 - int(pair.bounds[0])) // WINDOW_NS)
            row = {
                "sid": sid,
                "signal_ts_ns": t0,
                "side": side,
                "gate_eligible": int(gates[j]),
                "executed_slip1": int((t0, side) in executed),
                "high_tercile": int(lab.get("high_tercile") or 0),
                "lag1_usable": int(lab.get("lag1_usable") or 0),
                "lag1_high_tercile": (
                    int(lab["lag1_high_tercile"])
                    if lab.get("lag1_high_tercile") is not None
                    else None
                ),
                "rank_252": lab.get("rank_252"),
                "window": bucket,
            }
            for h in HORIZONS_MS:
                labelled = label_signal(path_ts, path_px, t0, side, h)
                row[f"ret_{h}"] = None if labelled is None else float(labelled["ret"])
                row[f"mfe_{h}"] = None if labelled is None else float(labelled["mfe"])
                row[f"mae_{h}"] = None if labelled is None else float(labelled["mae"])
                row[f"fill_ts_{h}"] = None if labelled is None else int(labelled["fill_ts_ns"])
            ctrl = controls[PRIMARY_H].get((bucket, side))
            row["control_ret"] = None if ctrl is None else float(ctrl)
            signal_rows.append(row)

        session_summaries.append({
            "sid": sid,
            "high_tercile": int(lab.get("high_tercile") or 0),
            "n_cfade_events": int(len(ev_ts)),
            "n_gated": int(gates.sum()) if len(gates) else 0,
            "n_exec_slip1": len(rows1),
            "net_slip1": float(sum(r["pnl_net"] for r in rows1)),
        })
        if i % 10 == 0 or i == len(sessions):
            print(f"  {i}/{len(sessions)} {sid}", flush=True)

    book1 = book_from_trades(trades_1, sessions)
    book2 = book_from_trades(trades_2, sessions)
    mismatch = None
    if book1["n_trades"] != EXPECTED_N or abs(book1["net"] - EXPECTED_NET) > 0.011:
        mismatch = f"CFADE baseline mismatch n={book1['n_trades']} net={book1['net']}"
        _write_json(out_dir / "baseline_mismatch.json", book1)
        raise SystemExit(mismatch)
    if abs(book1["net"] - book1["reconciled_net"]) > 1e-6:
        raise SystemExit("commission reconcile failed at slip 1")

    gated = [r for r in signal_rows if r["gate_eligible"] == 1]
    ungated = signal_rows
    executed_rows = [r for r in signal_rows if r["executed_slip1"] == 1]
    gated_high = [r for r in gated if r["sid"] in high_sids]
    gated_other = [r for r in gated if r["sid"] not in high_sids]
    treat_trades = sum(1 for t in trades_1 if t["sid"] in high_sids)
    other_trades = sum(1 for t in trades_1 if t["sid"] not in high_sids)

    rng = np.random.default_rng(SEED)
    stage1 = stage1_contrast(gated_high, gated_other, treat_trades, other_trades, rng)

    lag_rows = [r for r in gated if r["sid"] in lag_ok]
    lag_high_rows = [r for r in lag_rows if r["sid"] in lag_high]
    lag_other_rows = [r for r in lag_rows if r["sid"] not in lag_high]
    lag_treat_trades = sum(1 for t in trades_1 if t["sid"] in lag_high)
    lag_other_trades = sum(1 for t in trades_1 if t["sid"] in lag_ok and t["sid"] not in lag_high)
    stage1_lag = stage1_contrast(
        lag_high_rows, lag_other_rows, lag_treat_trades, lag_other_trades, rng
    )

    horizon_table = {}
    for h in HORIZONS_MS:
        horizon_table[str(h)] = {
            "gated_high": population_summary(gated_high, h),
            "gated_other": population_summary(gated_other, h),
            "ungated_high": population_summary([r for r in ungated if r["sid"] in high_sids], h),
            "executed_high": population_summary(
                [r for r in executed_rows if r["sid"] in high_sids], h
            ),
        }

    stage2 = None
    filtered_1 = [t for t in trades_1 if t["sid"] in high_sids]
    filtered_2 = [t for t in trades_2 if t["sid"] in high_sids]
    # Always compute the descriptive book after Stage 1 is scored, but do not
    # let it rescue a failed Stage 1. Promotion is forbidden on this sample.
    day_nets = book1["day_nets"]
    null = random_day_null(sessions, day_nets, trades_1, len(high_sids), rng)
    filt_book = book_from_trades(filtered_1, sessions)
    filt_book2 = book_from_trades(filtered_2, sessions)
    # Keep skipped non-high days at zero in the filtered book, matching EXP-0119.
    stage2_payload = {
        "base_slip1": {k: v for k, v in book1.items() if k != "day_nets"},
        "filtered_slip1": {k: v for k, v in filt_book.items() if k != "day_nets"},
        "base_slip2": {k: v for k, v in book2.items() if k != "day_nets"},
        "filtered_slip2": {k: v for k, v in filt_book2.items() if k != "day_nets"},
        "random_day_null": null,
        "beats_base_avg": bool(
            filt_book["avg_trade"] is not None
            and book1["avg_trade"] is not None
            and filt_book["avg_trade"] > book1["avg_trade"]
        ),
        "beats_random_day_avg": bool(
            filt_book["avg_trade"] is not None
            and null.get("mean_avg_trade") is not None
            and filt_book["avg_trade"] > null["mean_avg_trade"]
        ),
        "net_positive": bool(filt_book["net"] > 0),
        "note": "Descriptive only. Cannot promote a keep-gate on this sample.",
    }
    if stage1["pass"]:
        stage2 = stage2_payload

    decision = decide(stage1, {"1": book1, "2": book2}, stage2, None)

    summary = {
        "experiment": "EXP-0121",
        "hypothesis": "H119",
        "sessions": len(sessions),
        "gex_sha256": digest,
        "gex_hash_matched": True,
        "coverage": {
            "high_days": coverage["high_days"],
            "other_days": coverage["other_days"],
            "lag1_usable_days": coverage["lag1_usable_days"],
            "lag1_high_days": coverage["lag1_high_days"],
        },
        "baseline": {
            "expected_n": EXPECTED_N,
            "expected_net": EXPECTED_NET,
            "n": book1["n_trades"],
            "net": book1["net"],
            "gross": book1["gross"],
            "commission": book1["commission"],
            "matched": True,
        },
        "stage1": stage1,
        "stage1_extra_lag": stage1_lag,
        "horizons": horizon_table,
        "descriptive": {
            "ungated_high": population_summary(
                [r for r in ungated if r["sid"] in high_sids], PRIMARY_H
            ),
            "executed_high": population_summary(
                [r for r in executed_rows if r["sid"] in high_sids], PRIMARY_H
            ),
            "gated_window_other": paired_day_lift(
                [r for r in gated_other if r.get("ret_60000") is not None]
            ),
        },
        "books": {
            "unfiltered_slip1": {k: v for k, v in book1.items() if k != "day_nets"},
            "unfiltered_slip2": {k: v for k, v in book2.items() if k != "day_nets"},
        },
        "stage2": stage2,
        "stage2_descriptive_even_if_stage1_failed": None if stage1["pass"] else stage2_payload,
        "decision": decision,
        "freeze": {
            "high_tercile_min": exp["gex"]["high_tercile_min"],
            "seed": SEED,
            "cannot_promote_on_this_sample": True,
        },
    }

    table = pa.Table.from_pylist(signal_rows) if signal_rows else pa.table({})
    pq.write_table(table, out_dir / "signal_ledger.parquet")
    trade_table = pa.Table.from_pylist(trades_1) if trades_1 else pa.table({})
    pq.write_table(trade_table, out_dir / "trade_ledger_slip1.parquet")
    _write_json(out_dir / "session_summaries.json", session_summaries)
    _write_json(out_dir / "manifest.json", {
        "discovery": sessions,
        "source_manifest": "results/EXP-0119/manifest.json",
        "gex_sha256": digest,
        "high_days": coverage["high_days"],
        "other_days": coverage["other_days"],
        "note": "Discovery locked to EXP-0119 148 sessions. Later sessions untouched.",
    })
    _write_json(out_dir / "summary.json", summary)
    _write_verdict(out_dir / "verdict.md", summary)
    print(f"DECISION {decision['action']}", flush=True)
    return summary


def main() -> None:
    run()


if __name__ == "__main__":
    main()
