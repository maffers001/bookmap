"""EXP-0103 / H101 — Whole-hundred trapped-reclaim filter on frozen hosts.

Usage:
  python -m research.whole_hundred.exp_0103_whole_hundred
  python -m research.whole_hundred.exp_0103_whole_hundred --max-sessions 5
  python -m research.whole_hundred.exp_0103_whole_hundred --lst-features path.csv
  python -m research.whole_hundred.exp_0103_whole_hundred --stage3-only  # after Stage 2 pass
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import yaml

from research.backtest.mat_sim import detect_signals, simulate_session
from research.config import load_config
from research.correlated import cfade_family as F
from research.correlated import harness as H
from research.features.corr_exhaust import ExhaustParams, build_exhaust_exit_fn
from research.features.whole_hundred import (
    WholeHundredConfig,
    annotate_whole_hundred,
    filter_keep,
)
from research.mat_context.report import arm_pack, write_exp_report
from research.run_cfade_all_months import _sid_chrono_key

HORIZONS = [10_000, 60_000, 300_000]
TARGETS = [5.0, 10.0, 20.0]
ANNOTATE_VERSION = "wh-v2"  # v2: CD-MA wired; virgin excluded from discovery
HOSTS_TAPE = ("mat_raw", "mat_frozen", "cont0061", "cfade")
HOSTS_LST = ("lst_mom", "lst_pc")
ALL_HOSTS = HOSTS_TAPE + HOSTS_LST
# Stage 1 event study is stamp-identical for mat_raw/mat_frozen — run once
# on mat_raw and copy; frozen distinction only enters at Stage 2 P&L.
STAGE1_HOSTS = ("mat_raw", "cont0061", "cfade", "lst_mom", "lst_pc")

VIRGIN = [
    "211026", "231026", "261026", "271026", "281026", "291026", "301026",
    "021126", "031126", "041126", "051126", "061126",
    "091126", "101126", "111126", "121126", "131126",
]
VIRGIN_SET = set(VIRGIN)

CONT_EXIT = ExhaustParams(
    es_imb_max=-0.4, es_min_vol=0, use_imb=True, use_vol=False,
    nq_min_imbalance=0.55, nq_min_vol=25, nq_min_trades=6,
    max_wait_sec=5.0,
)


def _load_exp() -> dict:
    path = Path(__file__).resolve().parents[1] / "experiments" / "EXP-0103.yaml"
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _concat(parts: list[pa.Table]) -> pa.Table:
    parts = [p for p in parts if p.num_rows]
    if not parts:
        return pa.table({})
    cols = set(parts[0].column_names)
    for p in parts[1:]:
        cols &= set(p.column_names)
    keep = [c for c in parts[0].column_names if c in cols]
    return pa.concat_tables([p.select(keep) for p in parts], promote_options="default")


def _host_events(host: str, pair: H.Pair) -> pa.Table:
    """Raw host trigger table (event_ts_ns, side) before whole-hundred annotate."""
    if host == "mat_raw" or host == "mat_frozen":
        return detect_signals(pair.nq, pair.es, F.mat_sim_cfg())
    if host == "cfade":
        return F.cfade_events(pair)
    if host == "cont0061":
        return H.confirm_bursts(pair)
    return pa.table({})


def _sim_host(
    host: str,
    sid: str,
    pair: H.Pair,
    ev: pa.Table,
    *,
    slip: float = 0.0,
    exit_fn=None,
):
    if ev.num_rows == 0:
        empty = pa.table({
            "event_ts_ns": pa.array([], type=pa.int64()),
            "side": pa.array([], type=pa.int8()),
        })
        ev = empty
    cols = {"event_ts_ns": ev.column("event_ts_ns"), "side": ev.column("side")}
    # Preserve per-event brackets for LST if present
    for extra in ("tp_pts", "sl_pts"):
        if extra in ev.column_names:
            cols[extra] = ev.column(extra)
    events = pa.table(cols)

    if host == "mat_raw":
        return simulate_session(
            sid, pair.nq, pair.es, F.mat_sim_cfg(slip_ticks=slip),
            gate=None, bracket_fn=F.mat_vol_bracket(),
            vwap_from_ns=pair.vwap_from_ns, events=events,
        )
    if host == "mat_frozen":
        return simulate_session(
            sid, pair.nq, pair.es, F.mat_sim_cfg(slip_ticks=slip),
            gate=F.mat_frozen_gate(), bracket_fn=F.mat_vol_bracket(),
            vwap_from_ns=pair.vwap_from_ns, events=events,
        )
    if host in ("cfade", "cont0061"):
        return simulate_session(
            sid, pair.nq, pair.es, F.frozen_sim_cfg(slip_ticks=slip),
            gate=F.frozen_gate(), bracket_fn=F.frozen_bracket(),
            vwap_from_ns=pair.vwap_from_ns, events=events, exit_fn=exit_fn,
        )
    # LST: per-event tp/sl already on table; mild cooldown
    cfg = F.frozen_sim_cfg(slip_ticks=slip)
    cfg = type(cfg)(**{**cfg.__dict__, "signal_cooldown_sec": 30.0, "time_stop_sec": 60.0})
    return simulate_session(
        sid, pair.nq, pair.es, cfg,
        gate=None, bracket_fn=None,
        vwap_from_ns=pair.vwap_from_ns, events=events,
    )


def _oos_pnls(sims: dict, commission: float = F.COMMISSION) -> np.ndarray:
    out = []
    for sid, s in sims.items():
        if F.is_is(sid):
            continue
        for t in s.trades:
            out.append(t.pnl - commission)
    return np.asarray(out, dtype=np.float64)


def _random_keep_p90(pool: np.ndarray, n_keep: int, *, seed: int, draws: int = 1000) -> float:
    if n_keep <= 0 or len(pool) == 0:
        return float("nan")
    n_keep = min(n_keep, len(pool))
    rng = np.random.default_rng(seed)
    avgs = np.empty(draws)
    for i in range(draws):
        idx = rng.choice(len(pool), size=n_keep, replace=False)
        avgs[i] = float(np.mean(pool[idx]))
    return float(np.quantile(avgs, 0.90))


def _pack(sims: dict) -> dict:
    parts, is_p, oos_p = [], [], []
    for sid, s in sims.items():
        parts.append(s)
        (is_p if F.is_is(sid) else oos_p).append(s)
    return arm_pack(parts, is_p, oos_p)


def _load_lst_features(path: Path) -> dict[str, dict[str, pa.Table]]:
    """Return {lst_mom|lst_pc: {sid: events_table}} from a features CSV."""
    from research.momentum_slice.backtest_v1 import level_sl
    from research.momentum_slice.rules import enrich, is_momentum_v1, is_pc_v1

    with open(path, newline="", encoding="utf-8") as fh:
        rows = [enrich(r) for r in csv.DictReader(fh)]
    mom = [r for r in rows if is_momentum_v1(r)]
    pc = [r for r in rows if is_pc_v1(r)]
    out: dict[str, dict[str, pa.Table]] = {"lst_mom": {}, "lst_pc": {}}

    def _by_sid(evs, *, fade: bool, entry_plus_5s: bool, tp: float):
        by: dict[str, list] = {}
        for r in evs:
            by.setdefault(r["session"], []).append(r)
        tables = {}
        for sid, rs in by.items():
            ts, side, sls, tps = [], [], [], []
            for r in rs:
                t = int(float(r["confirm_ns"]))
                if entry_plus_5s:
                    t += 5_000_000_000
                s = int(float(r["side_int"]))
                if fade:
                    s = -s
                ts.append(t)
                side.append(s)
                sls.append(level_sl(r, 10.0))
                tps.append(tp)
            tables[sid] = pa.table({
                "event_ts_ns": np.asarray(ts, dtype=np.int64),
                "side": np.asarray(side, dtype=np.int8),
                "sl_pts": np.asarray(sls, dtype=np.float64),
                "tp_pts": np.asarray(tps, dtype=np.float64),
            })
        return tables

    out["lst_mom"] = _by_sid(mom, fade=False, entry_plus_5s=False, tp=16.0)
    out["lst_pc"] = _by_sid(pc, fade=True, entry_plus_5s=True, tp=10.0)
    return out


def _dose_response_is(ann: pa.Table, host: str) -> dict:
    """IS-only descriptive buckets (cannot promote)."""
    if ann.num_rows == 0:
        return {}
    sids = ann.column("session_id").to_pylist()
    is_mask = np.array([F.is_is(s) for s in sids], dtype=bool)
    if not is_mask.any():
        return {}
    sub = ann.take(np.where(is_mask)[0])
    dist = sub.column("wh_dist").to_numpy().astype(np.float64)
    breach = sub.column("wh_breach_pts").to_numpy().astype(np.float64)
    age = sub.column("wh_cross_age_sec").to_numpy().astype(np.float64)

    def bucket(arr, edges, prefix):
        counts = {}
        for i, lo in enumerate(edges):
            hi = edges[i + 1] if i + 1 < len(edges) else None
            if hi is None:
                lab = f"{prefix}_gt_{lo}"
                mk = np.isfinite(arr) & (arr > lo)
            else:
                lab = f"{prefix}_{lo}_{hi}"
                mk = np.isfinite(arr) & (arr >= lo) & (arr < hi)
            counts[lab] = int(mk.sum())
        return counts

    return {
        "host": host,
        "n_is": int(sub.num_rows),
        "dist": bucket(dist, [0, 2, 5, 10, 20, 50], "dist"),
        "breach": bucket(breach, [0, 10, 15, 20, 30], "breach"),
        "age": bucket(age, [0, 30, 60, 120, 300], "age"),
        "keep_A_is": int(sub.column("wh_keep_A").to_numpy().sum()),
        "keep_B_is": int(sub.column("wh_keep_B").to_numpy().sum()),
        "keep_C_is": int(sub.column("wh_keep_C").to_numpy().sum()),
        "keep_D_is": int(sub.column("wh_keep_D").to_numpy().sum()),
        "note": "descriptive IS only — cannot promote",
    }


def run(
    *,
    max_sessions: int | None = None,
    lst_features: Path | None = None,
    skip_docs: bool = False,
    stage3_only: bool = False,
) -> dict:
    cfg = load_config()
    exp = _load_exp()
    pq_dir = Path(cfg["parquet_dir"])
    out = Path(cfg["results_dir"]) / "EXP-0103"
    out.mkdir(parents=True, exist_ok=True)
    kill_cfg = dict(exp.get("kill") or {})
    seed = int(exp.get("placebo_seed", 103))
    wh_cfg = WholeHundredConfig(
        band_pts=float(exp["primary"]["band_pts"]),
        breach_max_pts=float(exp["primary"]["breach_max_pts"]),
        cross_window_sec=float(exp["primary"]["cross_window_sec"]),
        level_step_pts=float(exp["primary"]["level_step_pts"]),
    )

    sessions = F.clean_sessions(pq_dir)
    # Discovery excludes designated virgin list (was leaked into EXP-0103's 148).
    chrono = sorted(
        [s for s in sessions if s not in VIRGIN_SET], key=_sid_chrono_key
    )
    virgin_present = sorted([s for s in sessions if s in VIRGIN_SET], key=_sid_chrono_key)
    if max_sessions:
        chrono = chrono[:max_sessions]

    lst_by_host: dict[str, dict[str, pa.Table]] = {"lst_mom": {}, "lst_pc": {}}
    if lst_features and Path(lst_features).exists():
        print(f"[EXP-0103] loading LST features from {lst_features}", flush=True)
        lst_by_host = _load_lst_features(Path(lst_features))
    else:
        print(
            "[EXP-0103] LST hosts skipped (pass --lst-features PATH); "
            "will Stage-0 park lst_mom/lst_pc",
            flush=True,
        )

    print(
        f"[EXP-0103] discovery={len(chrono)} virgin_held_out={len(virgin_present)} "
        f"annotate={ANNOTATE_VERSION}",
        flush=True,
    )

    # --- Annotate all hosts ---
    cache_path = out / "events.parquet"
    cache_marker = out / "annotate_version.txt"
    cache_ok = (
        cache_path.exists()
        and cache_marker.exists()
        and cache_marker.read_text(encoding="utf-8").strip() == ANNOTATE_VERSION
        and not max_sessions
        and not lst_features
    )

    pairs: dict[str, H.Pair] = {}
    host_ann: dict[str, pa.Table] = {h: pa.table({}) for h in ALL_HOSTS}

    if cache_ok:
        print(f"[EXP-0103] loading cached annotate {cache_path}", flush=True)
        ann_all = pq.read_table(cache_path)
        for sid in chrono:
            pair = H.load_pair(pq_dir, sid)
            if pair is not None:
                pairs[sid] = pair
        for h in ALL_HOSTS:
            if "host" not in ann_all.column_names:
                break
            mk = np.array([x == h for x in ann_all.column("host").to_pylist()])
            host_ann[h] = ann_all.take(np.where(mk)[0]) if mk.any() else pa.table({})
    else:
        parts: list[pa.Table] = []
        for i, sid in enumerate(chrono):
            pair = H.load_pair(pq_dir, sid)
            if pair is None:
                continue
            pairs[sid] = pair
            nq_b, es_b = pair.bars(100)
            counts = []
            for host in HOSTS_TAPE:
                raw = _host_events(host, pair)
                if raw.num_rows == 0:
                    counts.append(f"{host}=0")
                    continue
                ann = annotate_whole_hundred(
                    raw, pair.nq, cfg=wh_cfg, vwap_from_ns=pair.vwap_from_ns
                )
                ann = ann.append_column("session_id", pa.array([sid] * ann.num_rows))
                ann = ann.append_column("host", pa.array([host] * ann.num_rows))
                parts.append(ann)
                counts.append(f"{host}={ann.num_rows}/A={int(ann.column('wh_keep_A').to_numpy().sum())}")
            for host in HOSTS_LST:
                raw = lst_by_host.get(host, {}).get(sid)
                if raw is None or raw.num_rows == 0:
                    counts.append(f"{host}=0")
                    continue
                ann = annotate_whole_hundred(
                    raw, pair.nq, cfg=wh_cfg, vwap_from_ns=pair.vwap_from_ns
                )
                ann = ann.append_column("session_id", pa.array([sid] * ann.num_rows))
                ann = ann.append_column("host", pa.array([host] * ann.num_rows))
                parts.append(ann)
                counts.append(f"{host}={ann.num_rows}/A={int(ann.column('wh_keep_A').to_numpy().sum())}")
            print(f"  [{i+1}/{len(chrono)}] {sid}: " + " ".join(counts), flush=True)

        ann_all = _concat(parts)
        if ann_all.num_rows and not max_sessions:
            pq.write_table(ann_all, cache_path, compression="zstd")
            cache_marker.write_text(ANNOTATE_VERSION + "\n", encoding="utf-8")
        for h in ALL_HOSTS:
            if ann_all.num_rows and "host" in ann_all.column_names:
                mk = np.array([x == h for x in ann_all.column("host").to_pylist()])
                host_ann[h] = ann_all.take(np.where(mk)[0]) if mk.any() else pa.table({})

    report: dict = {
        "status": "ok",
        "experiment": "EXP-0103",
        "hypothesis": "H101",
        "annotate_version": ANNOTATE_VERSION,
        "n_sessions": len(pairs),
        "hosts": {},
        "stages": {},
    }
    md = [
        "# EXP-0103 — Whole-hundred trapped-reclaim filter (H101)",
        "",
        "Frozen: `research/experiments/EXP-0103.yaml`. Primary A = pierce→reclaim "
        "within 120s, breach (0,20], dist≤5, SMA50 trend-aligned fade. "
        "Twins B/C/D + half-hundred placebo. Dose-response = IS descriptive only.",
        f"Sessions: **{len(pairs)}** · annotate `{ANNOTATE_VERSION}`",
        "",
    ]

    # ========== Stage 0 ==========
    print("[EXP-0103] Stage 0…", flush=True)
    stage0: dict = {}
    hosts_alive: list[str] = []

    # Truncation check on a few mat_raw A events
    trunc_rows = []
    sample_host = "mat_raw"
    sample = filter_keep(host_ann[sample_host], "wh_keep_A") if host_ann[sample_host].num_rows else pa.table({})
    if sample.num_rows == 0 and host_ann[sample_host].num_rows:
        sample = host_ann[sample_host]
    for i in range(min(3, sample.num_rows)):
        sid = sample.column("session_id")[i].as_py()
        stamp = int(sample.column("event_ts_ns")[i].as_py())
        side = int(sample.column("side")[i].as_py())
        pair = pairs.get(sid)
        if pair is None:
            continue
        ev = pa.table({
            "event_ts_ns": np.asarray([stamp], dtype=np.int64),
            "side": np.asarray([side], dtype=np.int8),
        })
        full = annotate_whole_hundred(ev, pair.nq, cfg=wh_cfg, vwap_from_ns=pair.vwap_from_ns)
        ts = pair.nq.column("ts_ns").to_numpy().astype(np.int64)
        cut = pair.nq.take(np.where(ts <= stamp)[0]) if pair.nq.num_rows else pair.nq
        trunc = annotate_whole_hundred(ev, cut, cfg=wh_cfg, vwap_from_ns=pair.vwap_from_ns)
        ok = True
        diffs = {}
        for col in ("wh_dist", "wh_keep_A", "wh_breach_pts", "wh_cross_dir", "wh_trend_sma50"):
            a, b = full.column(col)[0].as_py(), trunc.column(col)[0].as_py()
            if isinstance(a, float):
                match = (np.isnan(a) and np.isnan(b)) if (isinstance(a, float) and isinstance(b, float)) else a == b
                if isinstance(a, float) and isinstance(b, float) and np.isfinite(a) and np.isfinite(b):
                    match = abs(a - b) < 1e-9
            else:
                match = a == b
            if not match:
                ok = False
                diffs[col] = (a, b)
        trunc_rows.append({"session": sid, "match": ok, "diffs": diffs})
    trunc_ok = bool(trunc_rows) and all(r["match"] for r in trunc_rows)

    min_sig = int(kill_cfg.get("min_primary_signals", 50))
    min_tr = int(kill_cfg.get("min_resim_trades", 20))

    md += ["## Stage 0 — causality + power", "", f"Truncation: **{'PASS' if trunc_ok else 'FAIL'}**", ""]
    md += [
        "| host | n | A | B | C | D | A50 | A trades | power |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]

    for host in ALL_HOSTS:
        ann = host_ann[host]
        n = ann.num_rows
        n_a = int(ann.column("wh_keep_A").to_numpy().sum()) if n else 0
        n_b = int(ann.column("wh_keep_B").to_numpy().sum()) if n else 0
        n_c = int(ann.column("wh_keep_C").to_numpy().sum()) if n else 0
        n_d = int(ann.column("wh_keep_D").to_numpy().sum()) if n else 0
        n_a50 = int(ann.column("wh50_keep_A").to_numpy().sum()) if n and "wh50_keep_A" in ann.column_names else 0

        # Quick re-sim count for A
        n_a_trades = 0
        if n_a and pairs:
            for sid, pair in pairs.items():
                if n == 0:
                    break
                mask = np.array([ann.column("session_id")[j].as_py() == sid for j in range(n)])
                if not mask.any():
                    continue
                sub = ann.take(np.where(mask)[0])
                kept = filter_keep(sub, "wh_keep_A")
                if kept.num_rows == 0:
                    continue
                exit_fn = None
                if host == "cont0061":
                    nq_b, es_b = pair.bars(100)
                    exit_fn = build_exhaust_exit_fn(nq_b, es_b, CONT_EXIT)
                s = _sim_host(host, sid, pair, kept, exit_fn=exit_fn)
                n_a_trades += s.n

        power_ok = trunc_ok and n_a >= min_sig and n_a_trades >= min_tr
        if host in HOSTS_LST and n == 0:
            power_ok = False
            reason = "no LST features"
        elif not trunc_ok:
            reason = "truncation fail"
        elif n_a < min_sig or n_a_trades < min_tr:
            reason = f"underpowered A={n_a} trades={n_a_trades}"
        else:
            reason = "PASS"
            hosts_alive.append(host)

        stage0[host] = {
            "n": n, "n_A": n_a, "n_B": n_b, "n_C": n_c, "n_D": n_d, "n_A50": n_a50,
            "n_A_trades": n_a_trades, "power_ok": power_ok, "reason": reason,
        }
        md.append(
            f"| {host} | {n} | {n_a} | {n_b} | {n_c} | {n_d} | {n_a50} | "
            f"{n_a_trades} | {reason} |"
        )
        print(
            f"  {host}: n={n} A={n_a} B={n_b} C={n_c} D={n_d} A50={n_a50} "
            f"trades={n_a_trades} → {reason}",
            flush=True,
        )

    report["stages"]["0"] = {"truncation": trunc_rows, "truncation_ok": trunc_ok, "hosts": stage0}
    md += ["", f"Hosts advancing: **{hosts_alive or '(none)'}**", ""]

    if not trunc_ok:
        report["verdict"] = "reject / park — Stage 0 causality failed"
        md += ["## Verdict", "", f"**{report['verdict']}**", ""]
        write_exp_report(out, title="EXP-0103", md_lines=md, report=report)
        if not skip_docs:
            _write_docs(report["verdict"])
        return report

    if not hosts_alive:
        report["verdict"] = (
            "reject / park — Stage 0 underpowered on all hosts "
            "(counts are the result; no retune)"
        )
        # Still write dose-response for tape hosts
        dose = {}
        for h in HOSTS_TAPE:
            dose[h] = _dose_response_is(host_ann[h], h)
        report["dose_response_is"] = dose
        md += ["## Verdict", "", f"**{report['verdict']}**", ""]
        write_exp_report(out, title="EXP-0103", md_lines=md, report=report)
        if not skip_docs:
            _write_docs(report["verdict"])
        print(report["verdict"], flush=True)
        return report

    # ========== Stage 1 ==========
    print("[EXP-0103] Stage 1…", flush=True)
    stage1: dict = {}
    hosts_s1: list[str] = []
    lift_60 = float(kill_cfg.get("stage1_lift_60s_pts", 1.0))
    lift_300 = float(kill_cfg.get("stage1_lift_300s_pts", 2.0))

    for host in hosts_alive:
        # mat_frozen stamps == mat_raw at Stage 1; copy result, skip re-label.
        if host == "mat_frozen" and "mat_raw" in stage1:
            stage1[host] = {
                **stage1["mat_raw"],
                "note": "Stage 1 identical to mat_raw (same stamps); P&L differs at Stage 2",
            }
            md += [
                f"### Stage 1 — {host}",
                "",
                "Skipped — identical stamps to `mat_raw` (frozen gate is Stage 2 only).",
                f"**Stage 1 {host}: {'PASS' if stage1['mat_raw']['pass'] else 'FAIL'}** (copied)",
                "",
            ]
            if stage1["mat_raw"]["pass"]:
                hosts_s1.append(host)
            print(f"  {host} Stage1=copied from mat_raw", flush=True)
            continue
        if host not in STAGE1_HOSTS and host != "mat_raw":
            continue

        ann = host_ann[host]
        lab_store = {a: [] for a in ("base", "A", "B", "C", "D", "A50", "null")}
        rng = np.random.default_rng(seed + hash(host) % 10_000)
        for sid, pair in pairs.items():
            mask = np.array(
                [ann.column("session_id")[j].as_py() == sid for j in range(ann.num_rows)]
            )
            if not mask.any():
                continue
            sub = ann.take(np.where(mask)[0])
            sets = {
                "base": sub,
                "A": filter_keep(sub, "wh_keep_A"),
                "B": filter_keep(sub, "wh_keep_B"),
                "C": filter_keep(sub, "wh_keep_C"),
                "D": filter_keep(sub, "wh_keep_D"),
                "A50": filter_keep(sub, "wh50_keep_A"),
            }
            n_null = max(sets["A"].num_rows, 1)
            nul = H.null_events(pair, n_null, seed=seed + hash(sid + host) % 10_000)
            if sets["A"].num_rows and nul.num_rows:
                sides = sets["A"].column("side").to_numpy()
                pick = rng.choice(sides, size=nul.num_rows, replace=True)
                nul = nul.drop("side").append_column("side", pa.array(pick.astype(np.int8)))
            sets["null"] = nul
            for name, tbl in sets.items():
                if tbl.num_rows:
                    lab = H.label_in_points(tbl, pair, HORIZONS, TARGETS)
                    if lab.num_rows:
                        lab_store[name].append(lab)

        summaries = {}
        md += [f"### Stage 1 — {host}", "", "| set | n | hit5 | hit10 | @10s | @60s | @300s | MFE | MAE |",
               "|---|---:|---:|---:|---:|---:|---:|---:|---:|"]
        for name in ("base", "A", "B", "C", "D", "A50", "null"):
            s = H.summarize(lab_store[name], HORIZONS, TARGETS)
            summaries[name] = s
            if s.get("n_events"):
                md.append(
                    f"| {name} | {s['n_events']} | "
                    f"{s.get('p_hit_5pts', float('nan')):.2f} | "
                    f"{s.get('p_hit_10pts', float('nan')):.2f} | "
                    f"{H.fmt(s.get('mean_ret_pts_10000ms'), 2)} | "
                    f"{H.fmt(s.get('mean_ret_pts_60000ms'), 2)} | "
                    f"{H.fmt(s.get('mean_ret_pts_300000ms'), 2)} | "
                    f"{H.fmt(s.get('mean_mfe_pts'), 1)} | "
                    f"{H.fmt(s.get('mean_mae_pts'), 1)} |"
                )
            else:
                md.append(f"| {name} | 0 | – | – | – | – | – | – | – |")

        A, D, C, N, P = summaries["A"], summaries["D"], summaries["C"], summaries["null"], summaries["A50"]
        m60a, m60d = A.get("mean_ret_pts_60000ms"), D.get("mean_ret_pts_60000ms")
        m300a, m300d = A.get("mean_ret_pts_300000ms"), D.get("mean_ret_pts_300000ms")
        m60c, m60n, m60p = C.get("mean_ret_pts_60000ms"), N.get("mean_ret_pts_60000ms"), P.get("mean_ret_pts_60000ms")

        def _fin(x):
            return x is not None and np.isfinite(x)

        checks = {
            "lift_60_vs_D": _fin(m60a) and _fin(m60d) and (m60a - m60d) >= lift_60,
            "lift_300_vs_D": _fin(m300a) and _fin(m300d) and (m300a - m300d) >= lift_300,
            "beat_null_60": _fin(m60a) and _fin(m60n) and m60a > m60n,
            "beat_C_60": _fin(m60a) and _fin(m60c) and m60a > m60c,
            "beat_placebo_60": _fin(m60a) and _fin(m60p) and m60a > m60p,
        }
        # If D empty, lift-vs-D cannot pass (need the twin)
        if not D.get("n_events"):
            checks["lift_60_vs_D"] = False
            checks["lift_300_vs_D"] = False
        if not P.get("n_events"):
            checks["beat_placebo_60"] = False
        if not C.get("n_events"):
            checks["beat_C_60"] = False

        s1_pass = all(checks.values())
        stage1[host] = {"summaries": summaries, "checks": checks, "pass": s1_pass}
        md += ["", f"Checks: {checks}", f"**Stage 1 {host}: {'PASS' if s1_pass else 'FAIL'}**", ""]
        print(f"  {host} Stage1={'PASS' if s1_pass else 'FAIL'} {checks}", flush=True)
        if s1_pass:
            hosts_s1.append(host)

    report["stages"]["1"] = stage1
    dose = {h: _dose_response_is(host_ann[h], h) for h in ALL_HOSTS}
    report["dose_response_is"] = dose

    if not hosts_s1:
        report["verdict"] = (
            "reject / park — Stage 1 event-study fail on all powered hosts "
            "(no Stage 2 P&L, no retune)"
        )
        md += ["## Verdict", "", f"**{report['verdict']}**", ""]
        write_exp_report(out, title="EXP-0103", md_lines=md, report=report)
        if not skip_docs:
            _write_docs(report["verdict"])
        print(report["verdict"], flush=True)
        return report

    # ========== Stage 2 ==========
    print("[EXP-0103] Stage 2…", flush=True)
    stage2: dict = {}
    hosts_s2: list[str] = []
    min_lift = float(kill_cfg.get("min_avg_lift_pts", 1.0))
    draws = int(kill_cfg.get("random_keep_draws", 1000))

    for host in hosts_s1:
        ann = host_ann[host]
        sims = {a: {} for a in ("base", "A", "B", "C", "D", "A50", "null")}
        for sid, pair in pairs.items():
            mask = np.array(
                [ann.column("session_id")[j].as_py() == sid for j in range(ann.num_rows)]
            )
            sub = ann.take(np.where(mask)[0]) if mask.any() else pa.table({})
            exit_fn = None
            if host == "cont0061":
                nq_b, es_b = pair.bars(100)
                exit_fn = build_exhaust_exit_fn(nq_b, es_b, CONT_EXIT)
            sets = {
                "base": sub,
                "A": filter_keep(sub, "wh_keep_A"),
                "B": filter_keep(sub, "wh_keep_B"),
                "C": filter_keep(sub, "wh_keep_C"),
                "D": filter_keep(sub, "wh_keep_D"),
                "A50": filter_keep(sub, "wh50_keep_A"),
            }
            for a, ev in sets.items():
                sims[a][sid] = _sim_host(host, sid, pair, ev, exit_fn=exit_fn)
            nul = H.null_events(pair, max(sub.num_rows, 1), seed=seed + 99 + hash(sid + host) % 10_000)
            sims["null"][sid] = _sim_host(host, sid, pair, nul, exit_fn=exit_fn)

        books = {a: _pack(sims[a]) for a in sims}
        pool = _oos_pnls(sims["base"])
        p90 = _random_keep_p90(
            pool, books["A"]["oos"]["n"], seed=seed + 1 + hash(host) % 1000, draws=draws
        )
        min_oos = int(
            kill_cfg.get("min_oos_trades_mat_cont", 50)
            if host in ("mat_raw", "mat_frozen", "cont0061")
            else kill_cfg.get("min_oos_trades_promote", 30)
        )
        a, b, d = books["A"]["oos"], books["base"]["oos"], books["D"]["oos"]
        avg = a.get("avg")
        kill = {
            "oos_net_pos": a["net"] > 0,
            "beat_base_plus_lift": (
                avg is not None and b.get("avg") is not None and avg >= b["avg"] + min_lift
            ),
            "beat_D": avg is not None and d.get("avg") is not None and avg > d["avg"],
            "beat_placebo_p90": avg is not None and np.isfinite(p90) and avg > p90,
            "n_oos_ge_min": a["n"] >= min_oos,
            "placebo_p90": None if not np.isfinite(p90) else round(p90, 4),
        }

        # Slip-2 sensitivity on A vs base
        sims_slip2_a, sims_slip2_b = {}, {}
        for sid, pair in pairs.items():
            mask = np.array(
                [ann.column("session_id")[j].as_py() == sid for j in range(ann.num_rows)]
            )
            sub = ann.take(np.where(mask)[0]) if mask.any() else pa.table({})
            exit_fn = None
            if host == "cont0061":
                nq_b, es_b = pair.bars(100)
                exit_fn = build_exhaust_exit_fn(nq_b, es_b, CONT_EXIT)
            sims_slip2_a[sid] = _sim_host(
                host, sid, pair, filter_keep(sub, "wh_keep_A"), slip=2.0, exit_fn=exit_fn
            )
            sims_slip2_b[sid] = _sim_host(host, sid, pair, sub, slip=2.0, exit_fn=exit_fn)
        slip2_a = _pack(sims_slip2_a)["oos"]
        slip2_b = _pack(sims_slip2_b)["oos"]
        kill["slip2_avg_gt_base"] = (
            slip2_a.get("avg") is not None
            and slip2_b.get("avg") is not None
            and slip2_a["avg"] > slip2_b["avg"]
        )
        kill["pass"] = all(
            kill[k] for k in (
                "oos_net_pos", "beat_base_plus_lift", "beat_D",
                "beat_placebo_p90", "n_oos_ge_min", "slip2_avg_gt_base",
            )
        )

        # Side split on A trades
        side_split = {"short_down": {"n": 0, "net": 0.0}, "long_up": {"n": 0, "net": 0.0}}
        for sid, s in sims["A"].items():
            for t in s.trades:
                key = "short_down" if t.side < 0 else "long_up"
                side_split[key]["n"] += 1
                side_split[key]["net"] += t.pnl - F.COMMISSION

        md += [
            f"### Stage 2 — {host}",
            "",
            "| book | n | WR | net | avg | IS net | OOS net | OOS avg |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for a_name in ("base", "A", "B", "C", "D", "A50", "null"):
            v = books[a_name]
            aa, oo = v["all"], v["oos"]
            md.append(
                f"| {a_name} | {aa['n']} | {aa.get('wr')} | {aa['net']:+.1f} | {aa.get('avg')} | "
                f"{v['is']['net']:+.1f} | {oo['net']:+.1f} | {oo.get('avg')} |"
            )
        md += [
            "",
            f"Kill: {kill}",
            f"Side split A: {side_split}",
            f"Slip-2 OOS A avg={slip2_a.get('avg')} base avg={slip2_b.get('avg')}",
            f"**Stage 2 {host}: {'PASS' if kill['pass'] else 'FAIL'}**",
            "",
        ]
        stage2[host] = {
            "books": books, "kill": kill, "pass": kill["pass"],
            "side_split": side_split,
            "slip2": {"A": slip2_a, "base": slip2_b},
        }
        print(f"  {host} Stage2={'PASS' if kill['pass'] else 'FAIL'}", flush=True)
        if kill["pass"]:
            hosts_s2.append(host)

    report["stages"]["2"] = stage2

    if not hosts_s2:
        report["verdict"] = "reject / park — Stage 2 P&L fail (no retune)"
        md += ["## Verdict", "", f"**{report['verdict']}**", ""]
        write_exp_report(out, title="EXP-0103", md_lines=md, report=report)
        if not skip_docs:
            _write_docs(report["verdict"])
        print(report["verdict"], flush=True)
        return report

    # ========== Stage 3 — locked virgin ==========
    print("[EXP-0103] Stage 3 virgin…", flush=True)
    virgin_sids = [s for s in VIRGIN if s in set(F.clean_sessions(pq_dir))]
    stage3: dict = {}
    virgin_pass = []
    md += ["## Stage 3 — locked virgin (21 Oct–13 Nov)", "", f"Sessions: {len(virgin_sids)}", ""]

    for host in hosts_s2:
        nets = []
        n_trades = 0
        for sid in virgin_sids:
            pair = H.load_pair(pq_dir, sid)
            if pair is None:
                continue
            if host in HOSTS_LST:
                raw = lst_by_host.get(host, {}).get(sid)
                if raw is None:
                    continue
            else:
                raw = _host_events(host, pair)
            if raw is None or raw.num_rows == 0:
                continue
            ann = annotate_whole_hundred(raw, pair.nq, cfg=wh_cfg, vwap_from_ns=pair.vwap_from_ns)
            kept = filter_keep(ann, "wh_keep_A")
            exit_fn = None
            if host == "cont0061":
                nq_b, es_b = pair.bars(100)
                exit_fn = build_exhaust_exit_fn(nq_b, es_b, CONT_EXIT)
            s = _sim_host(host, sid, pair, kept, exit_fn=exit_fn)
            n_trades += s.n
            nets.append(s.net)
        net = float(sum(nets))
        avg = (net / n_trades) if n_trades else None
        ok = n_trades >= 10 and net > 0 and avg is not None and avg > 0
        stage3[host] = {"n": n_trades, "net": round(net, 2), "avg": None if avg is None else round(avg, 3), "pass": ok}
        md.append(f"- **{host}**: n={n_trades} net={net:+.1f} avg={avg} → {'PASS' if ok else 'FAIL'}")
        if ok:
            virgin_pass.append(host)

    report["stages"]["3"] = stage3
    if virgin_pass:
        report["verdict"] = (
            f"PASS research — candidate keep-gate on {virgin_pass}; "
            "needs Java parity plan; virgin months only for ship"
        )
    else:
        report["verdict"] = "reject / park — Stage 3 virgin fail (no retune)"

    md += ["", "## Verdict", "", f"**{report['verdict']}**", ""]
    write_exp_report(out, title="EXP-0103", md_lines=md, report=report)
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    if not skip_docs:
        _write_docs(report["verdict"])
    print(report["verdict"], flush=True)
    return report


def _write_docs(verdict: str) -> None:
    hyp_path = Path("docs/HYPOTHESES.md")
    text = hyp_path.read_text(encoding="utf-8")
    pending = "**Result:** pending — registered 2026-11-19."
    needle = "## H101 — Whole-hundred trapped-reclaim filter on frozen hosts\n"
    idx = text.find(needle)
    if idx >= 0:
        ridx = text.find(pending, idx)
        if ridx >= 0:
            text = (
                text[:ridx]
                + f"**Result (EXP-0103): {verdict}.** See `results/EXP-0103/`."
                + text[ridx + len(pending) :]
            )
            hyp_path.write_text(text, encoding="utf-8")

    log = Path("docs/EXPERIMENT_LOG.md")
    lt = log.read_text(encoding="utf-8")
    old = (
        "| EXP-0103 | H101 Whole-hundred trapped-reclaim filter | registered — pending run | "
        "clean 113d + locked virgin 17d | A reclaim primary; twins B/C/D + half-hundred placebo; "
        "hosts MAT raw/frozen, cont0061, CFADE, LST Mom/PC; see notes |"
    )
    new = (
        f"| EXP-0103 | H101 Whole-hundred trapped-reclaim filter | "
        f"ran — **{verdict.split('—')[0].strip()}** | "
        f"clean 113d + locked virgin 17d | {verdict}; see notes |"
    )
    if old in lt:
        lt = lt.replace(old, new, 1)
    note_h = "### 2026-11-19 — EXP-0103 whole-hundred trapped-reclaim (H101)"
    note = (
        f"\n{note_h}\n\n"
        f"- Verdict: **{verdict}**\n"
        f"- Results: `results/EXP-0103/`.\n"
        f"- Runner: `python -m research.whole_hundred.exp_0103_whole_hundred`.\n"
    )
    # Insert after the registration note if present
    reg = "### 2026-11-19 — EXP-0103 whole-hundred trapped-reclaim registered (H101)"
    if note_h not in lt:
        idx = lt.find(reg)
        if idx >= 0:
            nxt = lt.find("\n### ", idx + 5)
            if nxt > 0:
                lt = lt[:nxt] + note + lt[nxt:]
            else:
                lt = lt + note
        else:
            lt = lt + note
    log.write_text(lt, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-sessions", type=int, default=None)
    ap.add_argument("--lst-features", type=str, default=None,
                    help="CSV of LST features (optional; else LST hosts park)")
    ap.add_argument("--skip-docs", action="store_true")
    ap.add_argument("--stage3-only", action="store_true",
                    help="unused placeholder; Stage 3 runs after Stage 2 pass")
    args = ap.parse_args()
    run(
        max_sessions=args.max_sessions,
        lst_features=Path(args.lst_features) if args.lst_features else None,
        skip_docs=args.skip_docs,
        stage3_only=args.stage3_only,
    )


if __name__ == "__main__":
    main()
