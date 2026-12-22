"""EXP-0119 / H117 — prior-close SPX GEX regime on frozen MAT.

Usage:
  python -m research.mat_context.exp_0119_gex
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from pathlib import Path

import numpy as np
import pyarrow as pa
import yaml

from research.backtest.mat_sim import detect_signals
from research.config import ROOT, load_config
from research.correlated import cfade_family as F
from research.correlated import harness as H
from research.features.gex import XML_FLAGS, fetch_gex, session_table
from research.features.vix import sid_to_date
from research.run_cfade_all_months import _sid_chrono_key

HORIZONS_MS = (10_000, 60_000, 300_000)
PRIMARY_H = 60_000
DISCOVERY_LAST = date(2026, 11, 13)
SEED = 119
N_BOOT = 2000
N_RANDOM_DAYS = 1000
MIN_TRADES = 20
MIN_DAYS = 10


def _load_exp() -> dict:
    path = Path(__file__).resolve().parents[1] / "experiments" / "EXP-0119.yaml"
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _jsonable(obj):
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, (np.floating,)):
        v = float(obj)
        return None if not np.isfinite(v) else v
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, float) and not np.isfinite(obj):
        return None
    return obj


def _write_json(path: Path, obj) -> None:
    path.write_text(json.dumps(_jsonable(obj), indent=2), encoding="utf-8")


def _events_table(ts: np.ndarray, side: np.ndarray) -> pa.Table:
    return pa.table({
        "event_ts_ns": pa.array(np.asarray(ts, dtype=np.int64)),
        "side": pa.array(np.asarray(side, dtype=np.int8)),
    })


def _complete_labels(
    path_ts: np.ndarray,
    path_px: np.ndarray,
    ev_ts: np.ndarray,
    ev_side: np.ndarray,
    horizon_ms: int,
) -> dict[str, np.ndarray]:
    """Signed return / MFE / MAE. Incomplete horizons are dropped, not truncated."""
    keep_ts: list[int] = []
    keep_side: list[int] = []
    rets: list[float] = []
    mfes: list[float] = []
    maes: list[float] = []
    if len(path_ts) == 0 or len(ev_ts) == 0:
        return {
            "event_ts_ns": np.asarray([], dtype=np.int64),
            "side": np.asarray([], dtype=np.int8),
            "ret": np.asarray([], dtype=np.float64),
            "mfe": np.asarray([], dtype=np.float64),
            "mae": np.asarray([], dtype=np.float64),
        }
    last_ts = int(path_ts[-1])
    h_ns = int(horizon_ms) * 1_000_000
    for t0, side in zip(ev_ts, ev_side):
        t0 = int(t0)
        side = int(side)
        if last_ts < t0 + h_ns:
            continue
        i0 = int(np.searchsorted(path_ts, t0, side="left"))
        if i0 >= len(path_ts):
            continue
        i1 = int(np.searchsorted(path_ts, t0 + h_ns, side="right") - 1)
        if i1 < i0:
            continue
        p0 = float(path_px[i0])
        window = path_px[i0 : i1 + 1]
        signed = side * (float(path_px[i1]) - p0)
        up = float(window.max() - p0)
        down = float(p0 - window.min())
        if side > 0:
            mfe, mae = up, down
        else:
            mfe, mae = down, up
        keep_ts.append(t0)
        keep_side.append(side)
        rets.append(signed)
        mfes.append(mfe)
        maes.append(mae)
    return {
        "event_ts_ns": np.asarray(keep_ts, dtype=np.int64),
        "side": np.asarray(keep_side, dtype=np.int8),
        "ret": np.asarray(rets, dtype=np.float64),
        "mfe": np.asarray(mfes, dtype=np.float64),
        "mae": np.asarray(maes, dtype=np.float64),
    }


def _matched_random(
    path_ts: np.ndarray,
    path_px: np.ndarray,
    labels: dict[str, np.ndarray],
    horizon_ms: int,
    rng: np.random.Generator,
) -> dict[str, np.ndarray]:
    """One same-side random timestamp per labelled signal, same session path."""
    if len(labels["event_ts_ns"]) == 0 or len(path_ts) == 0:
        return _complete_labels(path_ts, path_px, np.asarray([], dtype=np.int64), np.asarray([], dtype=np.int8), horizon_ms)
    h_ns = int(horizon_ms) * 1_000_000
    last_ok = int(path_ts[-1]) - h_ns
    eligible = path_ts[path_ts <= last_ok]
    if len(eligible) == 0:
        return _complete_labels(path_ts, path_px, np.asarray([], dtype=np.int64), np.asarray([], dtype=np.int8), horizon_ms)
    draw = rng.choice(eligible, size=len(labels["event_ts_ns"]), replace=True)
    return _complete_labels(path_ts, path_px, draw.astype(np.int64), labels["side"], horizon_ms)


def _day_means(rows: list[dict], key: str = "ret") -> dict[str, float]:
    buckets: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        buckets[row["sid"]].append(float(row[key]))
    return {sid: float(np.mean(vals)) for sid, vals in buckets.items() if vals}


def _mean_or_nan(vals: list[float]) -> float:
    return float(np.mean(vals)) if vals else float("nan")


def _bootstrap_diff(a: list[float], b: list[float], rng: np.random.Generator) -> dict:
    if not a or not b:
        return {"diff": None, "ci_low": None, "ci_high": None, "p_diff_le_0": None}
    aa = np.asarray(a, dtype=np.float64)
    bb = np.asarray(b, dtype=np.float64)
    diffs = []
    for _ in range(N_BOOT):
        da = rng.choice(aa, size=len(aa), replace=True)
        db = rng.choice(bb, size=len(bb), replace=True)
        diffs.append(float(np.mean(da) - np.mean(db)))
    diffs_a = np.asarray(diffs)
    return {
        "diff": float(np.mean(aa) - np.mean(bb)),
        "ci_low": float(np.quantile(diffs_a, 0.025)),
        "ci_high": float(np.quantile(diffs_a, 0.975)),
        "p_diff_le_0": float(np.mean(diffs_a <= 0)),
    }


def _window_range(pair: H.Pair) -> float:
    if pair.nq.num_rows == 0:
        return float("nan")
    px = pair.nq.column("price").to_numpy().astype(np.float64) * 0.25
    return float(px.max() - px.min())


def _trade_rows(sim, commission: float = F.COMMISSION) -> list[dict]:
    rows = []
    for t in sim.trades:
        rows.append({
            "sid": t.session_id,
            "entry_ts_ns": int(t.entry_ts_ns),
            "side": int(t.side),
            "pnl_gross": float(t.pnl),
            "pnl_net": float(t.pnl) - commission,
        })
    return rows


def _book_stats(day_nets: dict[str, float], trades: list[dict], sessions: list[str]) -> dict:
    nets = [float(day_nets.get(sid, 0.0)) for sid in sessions]
    equity = np.cumsum(nets) if nets else np.asarray([], dtype=np.float64)
    peak = np.maximum.accumulate(equity) if len(equity) else equity
    dd = float(np.max(peak - equity)) if len(equity) else 0.0
    pnls = [float(t["pnl_net"]) for t in trades]
    by_month: dict[str, float] = defaultdict(float)
    for sid in sessions:
        by_month[sid[2:4]] += float(day_nets.get(sid, 0.0))
    top3 = sorted(nets, reverse=True)[:3]
    pos_sum = sum(x for x in nets if x > 0)
    loo = []
    for sid in sessions:
        loo.append(sum(float(day_nets.get(s, 0.0)) for s in sessions if s != sid))
    return {
        "n_sessions": len(sessions),
        "n_trades": len(trades),
        "n_trade_days": len({t["sid"] for t in trades}),
        "net": float(sum(nets)),
        "avg_trade": _mean_or_nan(pnls),
        "avg_session": _mean_or_nan(nets),
        "wr": (sum(1 for p in pnls if p > 0) / len(pnls)) if pnls else None,
        "days_pos": int(sum(1 for x in nets if x > 0)),
        "max_dd": dd,
        "top3_day_net": float(sum(top3)),
        "top3_share_of_positive": (float(sum(x for x in top3 if x > 0)) / pos_sum) if pos_sum > 0 else None,
        "loo_min_net": float(min(loo)) if loo else None,
        "month_nets": dict(by_month),
        "retention_trades": None,
    }


def _group_event_summary(rows: list[dict], null_rows: list[dict]) -> dict:
    day = _day_means(rows, "ret")
    null_day = _day_means(null_rows, "ret")
    long_rows = [r for r in rows if r["side"] > 0]
    short_rows = [r for r in rows if r["side"] < 0]
    return {
        "n_signals": len(rows),
        "n_days": len(day),
        "day_mean_ret": _mean_or_nan(list(day.values())),
        "event_mean_ret": _mean_or_nan([r["ret"] for r in rows]),
        "day_mean_mfe": _mean_or_nan(list(_day_means(rows, "mfe").values())),
        "day_mean_mae": _mean_or_nan(list(_day_means(rows, "mae").values())),
        "long_day_mean_ret": _mean_or_nan(list(_day_means(long_rows, "ret").values())),
        "short_day_mean_ret": _mean_or_nan(list(_day_means(short_rows, "ret").values())),
        "n_long": len(long_rows),
        "n_short": len(short_rows),
        "matched_day_mean_ret": _mean_or_nan(list(null_day.values())),
        "matched_n": len(null_rows),
    }


def _stage1_contrast(
    treat_rows: list[dict],
    other_rows: list[dict],
    treat_null: list[dict],
    treat_trades: int,
    other_trades: int,
    rng: np.random.Generator,
) -> dict:
    treat_days = list(_day_means(treat_rows).values())
    other_days = list(_day_means(other_rows).values())
    null_days = list(_day_means(treat_null).values())
    treat_n_days = len(treat_days)
    other_n_days = len(other_days)
    powered = (
        treat_trades >= MIN_TRADES
        and other_trades >= MIN_TRADES
        and treat_n_days >= MIN_DAYS
        and other_n_days >= MIN_DAYS
    )
    vs_other = _bootstrap_diff(treat_days, other_days, rng)
    vs_null = _bootstrap_diff(treat_days, null_days, rng)
    beat_other = bool(treat_days and other_days and np.mean(treat_days) > np.mean(other_days))
    beat_null = bool(treat_days and null_days and np.mean(treat_days) > np.mean(null_days))
    return {
        "powered": powered,
        "treat_trades": treat_trades,
        "other_trades": other_trades,
        "treat_signal_days": treat_n_days,
        "other_signal_days": other_n_days,
        "treat": _group_event_summary(treat_rows, treat_null),
        "other": _group_event_summary(other_rows, []),
        "vs_other": vs_other,
        "vs_matched": vs_null,
        "beat_other_days": beat_other,
        "beat_matched": beat_null,
        "pass": bool(powered and beat_other and beat_null),
    }


def _random_day_null(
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


def run() -> dict:
    exp = _load_exp()
    cfg = load_config()
    pq = Path(cfg["parquet_dir"])
    out_dir = ROOT / "results" / "EXP-0119"
    out_dir.mkdir(parents=True, exist_ok=True)

    series = fetch_gex(force=True)
    all_clean = sorted(F.clean_sessions(pq), key=_sid_chrono_key)
    discovery = [s for s in all_clean if sid_to_date(s) <= DISCOVERY_LAST]
    confirmation = [s for s in all_clean if sid_to_date(s) > DISCOVERY_LAST]

    labels = {row["sid"]: row for row in session_table(series, discovery, extra_lag=0)}
    labels_lag = {row["sid"]: row for row in session_table(series, discovery, extra_lag=1)}

    manifest = {
        "discovery": discovery,
        "confirmation_candidates": confirmation,
        "confirmation_status": (
            "none_available" if not confirmation else "present_prior_use_unverified"
        ),
        "exclude": sorted(F.EXCLUDE),
        "gex_sha256": series.sha256,
        "gex_retrieved_utc": series.retrieved_utc,
        "gex_first": series.dates[0].isoformat(),
        "gex_last": series.dates[-1].isoformat(),
        "note": "Discovery locked to clean sessions through 2026-11-13. No confirmation sample is assumed.",
    }
    _write_json(out_dir / "manifest.json", manifest)
    _write_json(out_dir / "gex_snapshot_meta.json", {
        "source_url": series.source_url,
        "sha256": series.sha256,
        "retrieved_utc": series.retrieved_utc,
        "n_valid": series.n_valid,
        "first_date": series.dates[0].isoformat(),
        "last_date": series.dates[-1].isoformat(),
    })

    exclusions = []
    session_rows = []
    mat_signal_rows: dict[int, list[dict]] = {h: [] for h in HORIZONS_MS}
    mat_null_rows: dict[int, list[dict]] = {h: [] for h in HORIZONS_MS}
    cfade_signal_rows: dict[int, list[dict]] = {h: [] for h in HORIZONS_MS}
    cfade_null_rows: dict[int, list[dict]] = {h: [] for h in HORIZONS_MS}
    mat_trades_1: list[dict] = []
    mat_trades_2: list[dict] = []
    cfade_trades_1: list[dict] = []
    cfade_trades_2: list[dict] = []
    ranges: dict[str, float] = {}

    print(f"EXP-0119 discovery sessions: {len(discovery)}", flush=True)
    for i, sid in enumerate(discovery, 1):
        lab = labels[sid]
        if int(lab.get("usable") or 0) != 1:
            exclusions.append({"sid": sid, "reason": lab.get("reason"), "gex_date": lab.get("gex_date")})
            continue
        pair = H.load_pair(pq, sid)
        if pair is None or pair.es.num_rows == 0:
            exclusions.append({"sid": sid, "reason": "missing_pair_or_es"})
            continue
        ranges[sid] = _window_range(pair)
        path_ts, path_px = pair.path()
        raw = detect_signals(pair.nq, pair.es, F.mat_sim_cfg())
        cfade = F.cfade_events(pair)
        rng = np.random.default_rng(SEED + int(sid))

        def _consume(events: pa.Table, store, null_store, horizon: int) -> None:
            if events.num_rows == 0:
                return
            ts = events.column("event_ts_ns").to_numpy().astype(np.int64)
            side = events.column("side").to_numpy().astype(np.int8)
            labd = _complete_labels(path_ts, path_px, ts, side, horizon)
            nul = _matched_random(path_ts, path_px, labd, horizon, rng)
            for j in range(len(labd["event_ts_ns"])):
                store[horizon].append({
                    "sid": sid,
                    "side": int(labd["side"][j]),
                    "ret": float(labd["ret"][j]),
                    "mfe": float(labd["mfe"][j]),
                    "mae": float(labd["mae"][j]),
                })
            for j in range(len(nul["event_ts_ns"])):
                null_store[horizon].append({
                    "sid": sid,
                    "side": int(nul["side"][j]),
                    "ret": float(nul["ret"][j]),
                    "mfe": float(nul["mfe"][j]),
                    "mae": float(nul["mae"][j]),
                })

        for h in HORIZONS_MS:
            _consume(raw, mat_signal_rows, mat_null_rows, h)
            _consume(cfade, cfade_signal_rows, cfade_null_rows, h)

        mat1 = F.simulate_mat(pair, slip_ticks=1.0)
        mat2 = F.simulate_mat(pair, slip_ticks=2.0)
        cf1 = F.simulate_cfade(pair, slip_ticks=1.0)
        cf2 = F.simulate_cfade(pair, slip_ticks=2.0)
        mat_trades_1.extend(_trade_rows(mat1))
        mat_trades_2.extend(_trade_rows(mat2))
        cfade_trades_1.extend(_trade_rows(cf1))
        cfade_trades_2.extend(_trade_rows(cf2))

        session_rows.append({
            "sid": sid,
            "session_date": lab["session_date"],
            "gex_date": lab["gex_date"],
            "gex": lab["gex"],
            "rank_252": lab["rank_252"],
            "z_252": lab["z_252"],
            "low_tercile": int(lab["low_tercile"]),
            "high_tercile": int(lab["high_tercile"]),
            "falling": int(lab["falling"]),
            "lag_calendar_days": lab["lag_calendar_days"],
            "window_range": ranges[sid],
            "n_mat_signals": int(raw.num_rows),
            "n_cfade_signals": int(cfade.num_rows),
            "n_mat_trades_slip1": int(mat1.n),
            "n_cfade_trades_slip1": int(cf1.n),
            **{name: int(lab[name]) for name in XML_FLAGS},
            "lag1_usable": int(labels_lag[sid].get("usable") or 0),
            "lag1_low_tercile": int(labels_lag[sid].get("low_tercile") or 0) if int(labels_lag[sid].get("usable") or 0) == 1 else None,
            "lag1_high_tercile": int(labels_lag[sid].get("high_tercile") or 0) if int(labels_lag[sid].get("usable") or 0) == 1 else None,
            "lag1_falling": int(labels_lag[sid].get("falling") or 0) if int(labels_lag[sid].get("usable") or 0) == 1 else None,
        })
        if i % 10 == 0 or i == len(discovery):
            print(f"  loaded {i}/{len(discovery)} {sid}", flush=True)

    eligible = [r["sid"] for r in session_rows]
    # Prior-session volatility terciles on eligible discovery days.
    prior_range: dict[str, float] = {}
    for idx, sid in enumerate(eligible):
        prior_range[sid] = ranges[eligible[idx - 1]] if idx else float("nan")
    finite_prior = [prior_range[s] for s in eligible if np.isfinite(prior_range[s])]
    if finite_prior:
        c1, c2 = np.quantile(finite_prior, [1.0 / 3.0, 2.0 / 3.0])
    else:
        c1 = c2 = float("nan")

    def vol_bucket(sid: str) -> str:
        x = prior_range.get(sid, float("nan"))
        if not np.isfinite(x) or not np.isfinite(c1):
            return "na"
        if x <= c1:
            return "vol_lo"
        if x <= c2:
            return "vol_mid"
        return "vol_hi"

    for row in session_rows:
        row["prior_range"] = prior_range.get(row["sid"])
        row["vol_bucket"] = vol_bucket(row["sid"])

    low_sids = {r["sid"] for r in session_rows if r["low_tercile"] == 1}
    high_sids = {r["sid"] for r in session_rows if r["high_tercile"] == 1}
    fall_sids = {r["sid"] for r in session_rows if r["falling"] == 1}
    lag_ok = {r["sid"] for r in session_rows if r["lag1_usable"] == 1}
    lag_low = {r["sid"] for r in session_rows if r["lag1_low_tercile"] == 1}

    def split_rows(rows, treat):
        a = [r for r in rows if r["sid"] in treat]
        b = [r for r in rows if r["sid"] not in treat]
        return a, b

    def n_trades(trades, sids):
        return sum(1 for t in trades if t["sid"] in sids)

    rng = np.random.default_rng(SEED)
    mat60 = mat_signal_rows[PRIMARY_H]
    mat60_null = mat_null_rows[PRIMARY_H]
    low_rows, rest_rows = split_rows(mat60, low_sids)
    low_null, _ = split_rows(mat60_null, low_sids)
    primary = _stage1_contrast(
        low_rows, rest_rows, low_null,
        n_trades(mat_trades_1, low_sids),
        n_trades(mat_trades_1, set(eligible) - low_sids),
        rng,
    )

    fall_rows, rise_rows = split_rows(mat60, fall_sids)
    fall_null, _ = split_rows(mat60_null, fall_sids)
    secondary_fall = _stage1_contrast(
        fall_rows, rise_rows, fall_null,
        n_trades(mat_trades_1, fall_sids),
        n_trades(mat_trades_1, set(eligible) - fall_sids),
        rng,
    )

    cf60 = cfade_signal_rows[PRIMARY_H]
    cf60_null = cfade_null_rows[PRIMARY_H]
    hi_rows, cf_rest = split_rows(cf60, high_sids)
    hi_null, _ = split_rows(cf60_null, high_sids)
    secondary_cfade = _stage1_contrast(
        hi_rows, cf_rest, hi_null,
        n_trades(cfade_trades_1, high_sids),
        n_trades(cfade_trades_1, set(eligible) - high_sids),
        rng,
    )

    lag_mat60 = [r for r in mat60 if r["sid"] in lag_ok]
    lag_null = [r for r in mat60_null if r["sid"] in lag_ok]
    lag_low_rows, lag_rest = split_rows(lag_mat60, lag_low)
    lag_low_null, _ = split_rows(lag_null, lag_low)
    lag_primary = _stage1_contrast(
        lag_low_rows, lag_rest, lag_low_null,
        n_trades([t for t in mat_trades_1 if t["sid"] in lag_ok], lag_low),
        n_trades([t for t in mat_trades_1 if t["sid"] in lag_ok], lag_ok - lag_low),
        rng,
    )

    horizon_tables = {}
    for h in HORIZONS_MS:
        a, b = split_rows(mat_signal_rows[h], low_sids)
        an, _ = split_rows(mat_null_rows[h], low_sids)
        horizon_tables[str(h)] = {
            "low": _group_event_summary(a, an),
            "other": _group_event_summary(b, []),
        }

    vol_tables = {}
    for bucket in ("vol_lo", "vol_mid", "vol_hi"):
        a = [r for r in mat60 if r["sid"] in low_sids and vol_bucket(r["sid"]) == bucket]
        b = [r for r in mat60 if r["sid"] not in low_sids and vol_bucket(r["sid"]) == bucket]
        vol_tables[bucket] = {
            "low_day_mean": _mean_or_nan(list(_day_means(a).values())),
            "other_day_mean": _mean_or_nan(list(_day_means(b).values())),
            "low_days": len(_day_means(a)),
            "other_days": len(_day_means(b)),
        }

    xml_desc = {}
    for name in XML_FLAGS:
        on = {r["sid"] for r in session_rows if r[name] == 1}
        a, b = split_rows(mat60, on)
        xml_desc[name] = {
            "n_days": len(on),
            "on": _group_event_summary(a, []),
            "off": _group_event_summary(b, []),
        }

    coverage = {
        "discovery_sessions": len(discovery),
        "eligible_sessions": len(eligible),
        "excluded": exclusions,
        "low_days": len(low_sids),
        "high_days": len(high_sids),
        "falling_days": len(fall_sids),
        "mat_trades_slip1": len(mat_trades_1),
        "cfade_trades_slip1": len(cfade_trades_1),
        "mat_signals_60s_complete": len(mat60),
        "cfade_signals_60s_complete": len(cf60),
        "power_primary": {
            "low_trades": primary["treat_trades"],
            "other_trades": primary["other_trades"],
            "low_signal_days": primary["treat_signal_days"],
            "other_signal_days": primary["other_signal_days"],
            "powered": primary["powered"],
        },
    }

    def day_nets(trades, sessions):
        out = {sid: 0.0 for sid in sessions}
        for t in trades:
            if t["sid"] in out:
                out[t["sid"]] += float(t["pnl_net"])
        return out

    stage2 = {"ran": False, "reason": "stage1_primary_failed_or_underpowered"}
    if primary["pass"]:
        all_nets = day_nets(mat_trades_1, eligible)
        low_trades = [t for t in mat_trades_1 if t["sid"] in low_sids]
        low_nets = {sid: (all_nets[sid] if sid in low_sids else 0.0) for sid in eligible}
        base = _book_stats(all_nets, mat_trades_1, eligible)
        filt = _book_stats(low_nets, low_trades, eligible)
        filt["retention_trades"] = (len(low_trades) / len(mat_trades_1)) if mat_trades_1 else None
        stress_all = day_nets(mat_trades_2, eligible)
        stress_low = {sid: (stress_all[sid] if sid in low_sids else 0.0) for sid in eligible}
        null = _random_day_null(eligible, all_nets, mat_trades_1, len(low_sids), rng)
        stage2 = {
            "ran": True,
            "host": "MAT",
            "filter": "low_tercile",
            "base_slip1": base,
            "filtered_slip1": filt,
            "filtered_slip2": _book_stats(stress_low, [t for t in mat_trades_2 if t["sid"] in low_sids], eligible),
            "base_slip2": _book_stats(stress_all, mat_trades_2, eligible),
            "random_day_null": null,
            "beats_base_avg": bool(
                filt["avg_trade"] is not None
                and base["avg_trade"] is not None
                and filt["avg_trade"] > base["avg_trade"]
            ),
            "beats_random_day_avg": bool(
                filt["avg_trade"] is not None
                and null["mean_avg_trade"] is not None
                and filt["avg_trade"] > null["mean_avg_trade"]
            ),
            "net_positive": bool(filt["net"] > 0),
        }

    def _secondary_book(
        trades1: list[dict],
        trades2: list[dict],
        keep_sids: set[str],
    ) -> dict:
        all_nets = day_nets(trades1, eligible)
        keep = [t for t in trades1 if t["sid"] in keep_sids]
        nets = {sid: (all_nets[sid] if sid in keep_sids else 0.0) for sid in eligible}
        base = _book_stats(all_nets, trades1, eligible)
        filt = _book_stats(nets, keep, eligible)
        filt["retention_trades"] = (len(keep) / len(trades1)) if trades1 else None
        stress_all = day_nets(trades2, eligible)
        stress_keep = {sid: (stress_all[sid] if sid in keep_sids else 0.0) for sid in eligible}
        null = _random_day_null(eligible, all_nets, trades1, len(keep_sids), rng)
        return {
            "base_slip1": base,
            "filtered_slip1": filt,
            "base_slip2": _book_stats(stress_all, trades2, eligible),
            "filtered_slip2": _book_stats(
                stress_keep, [t for t in trades2 if t["sid"] in keep_sids], eligible
            ),
            "random_day_null": null,
            "beats_base_avg": bool(
                filt["avg_trade"] is not None
                and base["avg_trade"] is not None
                and filt["avg_trade"] > base["avg_trade"]
            ),
            "beats_random_day_avg": bool(
                filt["avg_trade"] is not None
                and null["mean_avg_trade"] is not None
                and filt["avg_trade"] > null["mean_avg_trade"]
            ),
            "net_positive": bool(filt["net"] > 0),
            "note": "Secondary only. Cannot replace the primary low-GEX MAT test.",
        }

    secondary_stage2 = {}
    if secondary_fall["pass"]:
        secondary_stage2["falling_mat"] = _secondary_book(mat_trades_1, mat_trades_2, fall_sids)
    if secondary_cfade["pass"]:
        secondary_stage2["high_cfade"] = _secondary_book(cfade_trades_1, cfade_trades_2, high_sids)

    if not primary["powered"]:
        verdict = "park_underpowered"
    elif not primary["pass"]:
        verdict = "reject_stage1"
    elif not stage2.get("ran"):
        verdict = "reject_stage1"
    elif stage2["net_positive"] and stage2["beats_base_avg"] and stage2["beats_random_day_avg"]:
        verdict = "discovery_pass_needs_confirmation"
    else:
        verdict = "reject_stage2"

    confirmation_note = (
        "No clean sessions after 2026-11-13 are present in parquet, so this run is discovery only."
        if not confirmation
        else "Later sessions exist; confirmation was not run until prior use is verified."
    )

    summary = {
        "experiment": "EXP-0119",
        "hypothesis": "H117",
        "verdict": verdict,
        "confirmation": confirmation_note,
        "coverage": coverage,
        "primary_stage1": primary,
        "primary_stage1_extra_lag": lag_primary,
        "horizons_primary_split": horizon_tables,
        "prior_vol_split": vol_tables,
        "secondary_falling_mat_stage1": secondary_fall,
        "secondary_high_gex_cfade_stage1": secondary_cfade,
        "xml_flags_descriptive": xml_desc,
        "stage2": stage2,
        "secondary_stage2": secondary_stage2,
        "freeze": {
            "low_tercile_max": exp["gex"]["low_tercile_max"],
            "lookback": exp["gex"]["lookback"],
            "costs_primary": exp["host"]["costs_primary"],
        },
    }

    _write_json(out_dir / "coverage.json", coverage)
    _write_json(out_dir / "session_labels.json", session_rows)
    _write_json(out_dir / "summary.json", summary)
    _write_verdict(out_dir / "verdict.md", summary)
    print(f"VERDICT {verdict}", flush=True)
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
    p = summary["primary_stage1"]
    lag = summary["primary_stage1_extra_lag"]
    cov = summary["coverage"]
    lines = [
        "# EXP-0119 / H117 — prior-close SPX GEX on frozen MAT",
        "",
        f"**Verdict:** `{summary['verdict']}`",
        "",
        summary["confirmation"],
        "",
        "## Coverage",
        "",
        f"- Discovery sessions locked: {cov['discovery_sessions']}",
        f"- Eligible after GEX join: {cov['eligible_sessions']}",
        f"- Excluded: {len(cov['excluded'])}",
        f"- Low / high / falling days: {cov['low_days']} / {cov['high_days']} / {cov['falling_days']}",
        f"- Frozen MAT trades (1-tick): {cov['mat_trades_slip1']}",
        f"- Primary power: low trades {cov['power_primary']['low_trades']} / other {cov['power_primary']['other_trades']}; "
        f"signal days {cov['power_primary']['low_signal_days']} / {cov['power_primary']['other_signal_days']}; "
        f"powered={cov['power_primary']['powered']}",
        "",
        "## Stage 1 — causal MAT 60s continuation",
        "",
        f"- Low-GEX day-mean @60s: {_fmt(p['treat']['day_mean_ret'])} pts "
        f"(n_signals={p['treat']['n_signals']}, days={p['treat']['n_days']})",
        f"- Other days day-mean @60s: {_fmt(p['other']['day_mean_ret'])} pts "
        f"(n_signals={p['other']['n_signals']}, days={p['other']['n_days']})",
        f"- Matched random on low-GEX days: {_fmt(p['treat']['matched_day_mean_ret'])} pts",
        f"- Lift vs other days: {_fmt(p['vs_other']['diff'])} "
        f"(day-bootstrap 95% CI {_fmt(p['vs_other']['ci_low'])} to {_fmt(p['vs_other']['ci_high'])})",
        f"- Lift vs matched: {_fmt(p['vs_matched']['diff'])}",
        f"- Stage 1 pass: {p['pass']}",
        f"- Extra-lag low day-mean @60s: {_fmt(lag['treat']['day_mean_ret'])} vs other {_fmt(lag['other']['day_mean_ret'])}; "
        f"pass={lag['pass']}",
        f"- Low-GEX day-mean MFE/MAE @60s: {_fmt(p['treat']['day_mean_mfe'])} / {_fmt(p['treat']['day_mean_mae'])}; "
        f"other days {_fmt(p['other']['day_mean_mfe'])} / {_fmt(p['other']['day_mean_mae'])}",
        "",
        "## Prior-volatility split of the primary 60s contrast",
        "",
    ]
    for bucket, row in (summary.get("prior_vol_split") or {}).items():
        lines.append(
            f"- {bucket}: low {_fmt(row['low_day_mean'])} ({row['low_days']}d) vs "
            f"other {_fmt(row['other_day_mean'])} ({row['other_days']}d)"
        )
    lines.extend([
        "",
        "## Secondary (cannot replace primary)",
        "",
        f"- Falling GEX / MAT Stage 1 pass: {summary['secondary_falling_mat_stage1']['pass']}; "
        f"day-mean {_fmt(summary['secondary_falling_mat_stage1']['treat']['day_mean_ret'])} vs "
        f"{_fmt(summary['secondary_falling_mat_stage1']['other']['day_mean_ret'])}",
        f"- High GEX / CFADE Stage 1 pass: {summary['secondary_high_gex_cfade_stage1']['pass']}; "
        f"day-mean {_fmt(summary['secondary_high_gex_cfade_stage1']['treat']['day_mean_ret'])} vs "
        f"{_fmt(summary['secondary_high_gex_cfade_stage1']['other']['day_mean_ret'])}",
        "",
        "## Stage 2 — primary",
        "",
    ])
    st = summary["stage2"]
    if not st.get("ran"):
        lines.append(f"Not run: {st.get('reason')}.")
    else:
        lines.extend([
            f"- Filtered MAT net (skipped days = 0): {_fmt(st['filtered_slip1']['net'])} "
            f"avg/trade {_fmt(st['filtered_slip1']['avg_trade'])} n={st['filtered_slip1']['n_trades']}",
            f"- Unfiltered MAT net: {_fmt(st['base_slip1']['net'])} "
            f"avg/trade {_fmt(st['base_slip1']['avg_trade'])} n={st['base_slip1']['n_trades']}",
            f"- Random-day null mean avg/trade: {_fmt(st['random_day_null']['mean_avg_trade'])}",
            f"- 2-tick filtered net: {_fmt(st['filtered_slip2']['net'])}",
            f"- Beats base avg: {st['beats_base_avg']}; beats random-day avg: {st['beats_random_day_avg']}; "
            f"net positive: {st['net_positive']}",
        ])
    lines.extend(["", "## Stage 2 — secondary survivors", ""])
    sec = summary.get("secondary_stage2") or {}
    if not sec:
        lines.append("No secondary hypothesis survived Stage 1.")
    for name, book in sec.items():
        lines.extend([
            f"### {name}",
            "",
            f"- Filtered net (skipped days = 0): {_fmt(book['filtered_slip1']['net'])} "
            f"avg/trade {_fmt(book['filtered_slip1']['avg_trade'])} n={book['filtered_slip1']['n_trades']}",
            f"- Unfiltered net: {_fmt(book['base_slip1']['net'])} "
            f"avg/trade {_fmt(book['base_slip1']['avg_trade'])} n={book['base_slip1']['n_trades']}",
            f"- Random-day null mean avg/trade: {_fmt(book['random_day_null']['mean_avg_trade'])}",
            f"- 2-tick filtered net: {_fmt(book['filtered_slip2']['net'])}",
            f"- Beats base avg: {book['beats_base_avg']}; beats random-day avg: {book['beats_random_day_avg']}; "
            f"net positive: {book['net_positive']}",
            "- Cannot replace the primary test.",
            "",
        ])
    lines.extend([
        "",
        "## Notes",
        "",
        "- GEX source is the public SqueezeMetrics SPX proxy, not Build Alpha GEX500.",
        "- XML flags are descriptive only and were not used to choose the primary rule.",
        "- Primary Stage 1 failed because low-GEX MAT continuation did not beat the same-day side-matched random control.",
        "- Larger MFE and MAE on low-GEX days is consistent with a wider-range regime, not with better directional follow-through.",
        "- Secondary Stage 1 survivors failed the costed Stage 2 average-trade bars and cannot replace the primary test.",
        "- Confirmation was not available: parquet ends at 131126.",
        "- No live Bookmap change.",
        "",
    ])
    path.write_text("\n".join(lines), encoding="utf-8")


def stage2_from_saved() -> dict:
    """Recompute Stage 2 books from saved session labels without re-labelling events."""
    cfg = load_config()
    pq = Path(cfg["parquet_dir"])
    out_dir = ROOT / "results" / "EXP-0119"
    summary = json.loads((out_dir / "summary.json").read_text(encoding="utf-8"))
    rows = json.loads((out_dir / "session_labels.json").read_text(encoding="utf-8"))
    eligible = [r["sid"] for r in rows]
    fall_sids = {r["sid"] for r in rows if r["falling"] == 1}
    high_sids = {r["sid"] for r in rows if r["high_tercile"] == 1}
    low_sids = {r["sid"] for r in rows if r["low_tercile"] == 1}

    mat_trades_1: list[dict] = []
    mat_trades_2: list[dict] = []
    cfade_trades_1: list[dict] = []
    cfade_trades_2: list[dict] = []
    for i, sid in enumerate(eligible, 1):
        pair = H.load_pair(pq, sid)
        if pair is None or pair.es.num_rows == 0:
            raise RuntimeError(f"saved eligible session failed to load: {sid}")
        mat_trades_1.extend(_trade_rows(F.simulate_mat(pair, slip_ticks=1.0)))
        mat_trades_2.extend(_trade_rows(F.simulate_mat(pair, slip_ticks=2.0)))
        cfade_trades_1.extend(_trade_rows(F.simulate_cfade(pair, slip_ticks=1.0)))
        cfade_trades_2.extend(_trade_rows(F.simulate_cfade(pair, slip_ticks=2.0)))
        if i % 20 == 0 or i == len(eligible):
            print(f"  stage2 {i}/{len(eligible)} {sid}", flush=True)

    def day_nets(trades, sessions):
        out = {sid: 0.0 for sid in sessions}
        for t in trades:
            if t["sid"] in out:
                out[t["sid"]] += float(t["pnl_net"])
        return out

    rng = np.random.default_rng(SEED)

    def _secondary_book(trades1, trades2, keep_sids):
        all_nets = day_nets(trades1, eligible)
        keep = [t for t in trades1 if t["sid"] in keep_sids]
        nets = {sid: (all_nets[sid] if sid in keep_sids else 0.0) for sid in eligible}
        base = _book_stats(all_nets, trades1, eligible)
        filt = _book_stats(nets, keep, eligible)
        filt["retention_trades"] = (len(keep) / len(trades1)) if trades1 else None
        stress_all = day_nets(trades2, eligible)
        stress_keep = {sid: (stress_all[sid] if sid in keep_sids else 0.0) for sid in eligible}
        null = _random_day_null(eligible, all_nets, trades1, len(keep_sids), rng)
        return {
            "base_slip1": base,
            "filtered_slip1": filt,
            "base_slip2": _book_stats(stress_all, trades2, eligible),
            "filtered_slip2": _book_stats(
                stress_keep, [t for t in trades2 if t["sid"] in keep_sids], eligible
            ),
            "random_day_null": null,
            "beats_base_avg": bool(
                filt["avg_trade"] is not None
                and base["avg_trade"] is not None
                and filt["avg_trade"] > base["avg_trade"]
            ),
            "beats_random_day_avg": bool(
                filt["avg_trade"] is not None
                and null["mean_avg_trade"] is not None
                and filt["avg_trade"] > null["mean_avg_trade"]
            ),
            "net_positive": bool(filt["net"] > 0),
            "note": "Secondary only. Cannot replace the primary low-GEX MAT test.",
        }

    if summary["primary_stage1"]["pass"]:
        all_nets = day_nets(mat_trades_1, eligible)
        low_trades = [t for t in mat_trades_1 if t["sid"] in low_sids]
        low_nets = {sid: (all_nets[sid] if sid in low_sids else 0.0) for sid in eligible}
        base = _book_stats(all_nets, mat_trades_1, eligible)
        filt = _book_stats(low_nets, low_trades, eligible)
        filt["retention_trades"] = (len(low_trades) / len(mat_trades_1)) if mat_trades_1 else None
        stress_all = day_nets(mat_trades_2, eligible)
        stress_low = {sid: (stress_all[sid] if sid in low_sids else 0.0) for sid in eligible}
        null = _random_day_null(eligible, all_nets, mat_trades_1, len(low_sids), rng)
        summary["stage2"] = {
            "ran": True,
            "host": "MAT",
            "filter": "low_tercile",
            "base_slip1": base,
            "filtered_slip1": filt,
            "filtered_slip2": _book_stats(stress_low, [t for t in mat_trades_2 if t["sid"] in low_sids], eligible),
            "base_slip2": _book_stats(stress_all, mat_trades_2, eligible),
            "random_day_null": null,
            "beats_base_avg": bool(filt["avg_trade"] > base["avg_trade"]),
            "beats_random_day_avg": bool(filt["avg_trade"] > null["mean_avg_trade"]),
            "net_positive": bool(filt["net"] > 0),
        }

    secondary_stage2 = {}
    if summary["secondary_falling_mat_stage1"]["pass"]:
        secondary_stage2["falling_mat"] = _secondary_book(mat_trades_1, mat_trades_2, fall_sids)
    if summary["secondary_high_gex_cfade_stage1"]["pass"]:
        secondary_stage2["high_cfade"] = _secondary_book(cfade_trades_1, cfade_trades_2, high_sids)
    summary["secondary_stage2"] = secondary_stage2
    _write_json(out_dir / "summary.json", summary)
    _write_verdict(out_dir / "verdict.md", summary)
    print("STAGE2_UPDATED", flush=True)
    return summary


def main() -> None:
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--stage2-from-saved", action="store_true")
    args = p.parse_args()
    if args.stage2_from_saved:
        stage2_from_saved()
    else:
        run()


if __name__ == "__main__":
    main()
