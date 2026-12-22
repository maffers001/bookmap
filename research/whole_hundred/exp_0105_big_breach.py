"""EXP-0105 / H103 — Big-breach whole-hundred keep-gate on frozen hosts.

Stage 0 counts on discovery (seen excl. virgin holdout). Stage 1/2 only via
``--virgin-batch`` when the batch meets ≥30 primary signals or ≥20 sessions.

Usage:
  python -m research.whole_hundred.exp_0105_big_breach              # Stage 0 only
  python -m research.whole_hundred.exp_0105_big_breach --max-sessions 5
  python -m research.whole_hundred.exp_0105_big_breach --virgin-batch sid1,sid2,...
"""
from __future__ import annotations

import argparse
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
from research.whole_hundred.exp_0103_whole_hundred import VIRGIN, VIRGIN_SET

HORIZONS = [10_000, 60_000, 300_000]
TARGETS = [5.0, 10.0, 20.0]
HOSTS = ("mat_raw", "mat_frozen", "cont0061")
CONT_EXIT = ExhaustParams(
    es_imb_max=-0.4, es_min_vol=0, use_imb=True, use_vol=False,
    nq_min_imbalance=0.55, nq_min_vol=25, nq_min_trades=6,
    max_wait_sec=5.0,
)


def _load_exp() -> dict:
    path = Path(__file__).resolve().parents[1] / "experiments" / "EXP-0105.yaml"
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _load_freeze(results_dir: Path) -> dict:
    p = results_dir / "EXP-0104" / "FREEZE_SPEC.json"
    if p.exists():
        # utf-8-sig tolerates PowerShell/Windows BOM
        return json.loads(p.read_text(encoding="utf-8-sig"))
    # Fallback to YAML primary if EXP-0104 did not freeze
    return {}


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
    if host in ("mat_raw", "mat_frozen"):
        return detect_signals(pair.nq, pair.es, F.mat_sim_cfg())
    if host == "cont0061":
        return H.confirm_bursts(pair)
    return pa.table({})


def _sim(host, sid, pair, ev, *, slip=0.0, exit_fn=None):
    if ev.num_rows == 0:
        ev = pa.table({
            "event_ts_ns": pa.array([], type=pa.int64()),
            "side": pa.array([], type=pa.int8()),
        })
    cols = {"event_ts_ns": ev.column("event_ts_ns"), "side": ev.column("side")}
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
    return simulate_session(
        sid, pair.nq, pair.es, F.frozen_sim_cfg(slip_ticks=slip),
        gate=F.frozen_gate(), bracket_fn=F.frozen_bracket(),
        vwap_from_ns=pair.vwap_from_ns, events=events, exit_fn=exit_fn,
    )


def _make_cfg(exp: dict, freeze: dict) -> WholeHundredConfig:
    p = dict(exp.get("primary") or {})
    ctx = str(freeze.get("context_filter") or p.get("context_filter") or "dual_sma")
    # Dual-SMA uses built-in trend; any other context is applied post-annotate.
    use_dual = ctx == "dual_sma" and bool(
        freeze.get("require_dual_sma", p.get("require_dual_sma", True))
    )
    return WholeHundredConfig(
        breach_min_pts=float(freeze.get("claim_breach_min_pts", p.get("breach_min_pts", 10))),
        breach_max_pts=float(freeze.get("claim_breach_max_pts", p.get("breach_max_pts", 20))),
        band_pts=float(freeze.get("band_pts", p.get("band_pts", 5))),
        cross_window_sec=float(
            freeze.get("cross_window_sec", p.get("cross_window_sec", 300))
        ),
        age_min_sec=float(freeze.get("age_min_sec", p.get("age_min_sec", 5.0))),
        age_max_sec=float(freeze.get("age_max_sec", p.get("age_max_sec", 30.0))),
        require_dual_sma=use_dual,
        require_sma_trend=(ctx == "dual_sma" or ctx == "sma50"),
        level_step_pts=float(freeze.get("level_step_pts", p.get("level_step_pts", 100))),
        wire_cd_ma=True,
    )


def _apply_context_filter(
    ann: pa.Table,
    pair: H.Pair,
    *,
    context_filter: str,
    nq_bars=None,
    es_bars=None,
) -> pa.Table:
    """AND wh_keep_A with the frozen context filter (EXP-0106 handoff)."""
    if ann.num_rows == 0 or context_filter in ("", "dual_sma", "none"):
        return ann
    if context_filter == "sma50":
        # Already enforced via require_sma_trend + require_dual_sma=False
        return ann

    side = ann.column("side").to_numpy().astype(np.int8)
    keep_a = ann.column("wh_keep_A").to_numpy().astype(np.int8)

    if context_filter == "vpoc_dop":
        from research.features.mat_vpoc_dop_align import annotate_vpoc_dop_align

        if nq_bars is None or es_bars is None:
            return ann
        ann = annotate_vpoc_dop_align(ann, pair.nq, pair.es, nq_bars, es_bars)
        ctx = ann.column("vpoc_dop_align").to_numpy().astype(np.int8)
        new_a = ((keep_a == 1) & (ctx == 1)).astype(np.int8)
    else:
        col_map = {
            "vwap_side": "wh_trend_vwap_side",
            "cd_ma": "wh_trend_cd_ma",
            "net30": "wh_trend_net30",
        }
        col = col_map.get(context_filter)
        if col is None or col not in ann.column_names:
            return ann
        trend = ann.column(col).to_numpy().astype(np.int8)
        align = ((side < 0) & (trend < 0)) | ((side > 0) & (trend > 0))
        new_a = ((keep_a == 1) & align).astype(np.int8)

    if "wh_keep_A" in ann.column_names:
        ann = ann.drop("wh_keep_A")
    return ann.append_column("wh_keep_A", pa.array(new_a, type=pa.int8()))


def run(
    *,
    max_sessions: int | None = None,
    virgin_batch: list[str] | None = None,
    skip_docs: bool = False,
) -> dict:
    cfg = load_config()
    exp = _load_exp()
    pq_dir = Path(cfg["parquet_dir"])
    out = Path(cfg["results_dir"]) / "EXP-0105"
    out.mkdir(parents=True, exist_ok=True)
    freeze = _load_freeze(Path(cfg["results_dir"]))
    wh_cfg = _make_cfg(exp, freeze)
    ctx_filter = str(
        (freeze or {}).get("context_filter")
        or (exp.get("primary") or {}).get("context_filter")
        or "dual_sma"
    )
    kill_cfg = dict(exp.get("kill") or {})
    virgin_gate = dict(exp.get("virgin_gate") or {})
    seed = int(exp.get("placebo_seed", 105))

    irt_nq = irt_es = None
    if ctx_filter == "vpoc_dop":
        from research.config import ROOT
        from research.irt_lvn.load_irt import default_irt_paths, load_irt_csv

        irt_paths = default_irt_paths(ROOT)
        irt_nq = load_irt_csv(irt_paths["NQ"])
        irt_es = load_irt_csv(irt_paths["ES"])

    report: dict = {
        "status": "ok", "experiment": "EXP-0105", "hypothesis": "H103",
        "freeze": freeze or None, "stages": {},
    }
    md = [
        "# EXP-0105 — Big-breach WH keep-gate (H103)",
        "",
        f"Freeze source: `{freeze or 'YAML primary fallback (EXP-0104 did not freeze)'}`",
        f"Config: breach ({wh_cfg.breach_min_pts}, {wh_cfg.breach_max_pts}], "
        f"context={ctx_filter}, dual_sma={wh_cfg.require_dual_sma}, "
        f"band={wh_cfg.band_pts}, window={wh_cfg.cross_window_sec}s",
        "",
    ]

    def _annotate_host(raw: pa.Table, pair: H.Pair, sid: str) -> pa.Table:
        ann = annotate_whole_hundred(
            raw, pair.nq, cfg=wh_cfg, vwap_from_ns=pair.vwap_from_ns
        )
        if ctx_filter == "vpoc_dop":
            from research.irt_lvn.study_es_intraday_lvn_large import _session_irt

            nq_b, _ = _session_irt(irt_nq, sid, pq_dir, "NQ")
            es_b, _ = _session_irt(irt_es, sid, pq_dir, "ES")
            ann = _apply_context_filter(
                ann, pair, context_filter=ctx_filter, nq_bars=nq_b, es_bars=es_b
            )
        else:
            ann = _apply_context_filter(ann, pair, context_filter=ctx_filter)
        return ann

    if virgin_batch is None:
        # ---- Stage 0 on discovery ----
        sessions = [s for s in F.clean_sessions(pq_dir) if s not in VIRGIN_SET]
        chrono = sorted(sessions, key=_sid_chrono_key)
        if max_sessions:
            chrono = chrono[:max_sessions]
        print(
            f"[EXP-0105] Stage 0 discovery sessions={len(chrono)} "
            f"context={ctx_filter}",
            flush=True,
        )

        host_counts: dict = {}
        parts = []
        for i, sid in enumerate(chrono):
            pair = H.load_pair(pq_dir, sid)
            if pair is None:
                continue
            counts = []
            for host in HOSTS:
                raw = _host_events(host, pair)
                if raw.num_rows == 0:
                    counts.append(f"{host}=0")
                    continue
                ann = _annotate_host(raw, pair, sid)
                ann = ann.append_column("session_id", pa.array([sid] * ann.num_rows))
                ann = ann.append_column("host", pa.array([host] * ann.num_rows))
                parts.append(ann)
                n_a = int(ann.column("wh_keep_A").to_numpy().sum())
                host_counts.setdefault(host, {"n": 0, "A": 0, "B": 0, "trades": 0})
                host_counts[host]["n"] += ann.num_rows
                host_counts[host]["A"] += n_a
                host_counts[host]["B"] += int(ann.column("wh_keep_B").to_numpy().sum())
                if n_a:
                    exit_fn = None
                    if host == "cont0061":
                        nq_b, es_b = pair.bars(100)
                        exit_fn = build_exhaust_exit_fn(nq_b, es_b, CONT_EXIT)
                    s = _sim(host, sid, pair, filter_keep(ann, "wh_keep_A"), exit_fn=exit_fn)
                    host_counts[host]["trades"] += s.n
                counts.append(f"{host}={ann.num_rows}/A={n_a}")
            print(f"  [{i+1}/{len(chrono)}] {sid}: " + " ".join(counts), flush=True)

        if parts:
            pq.write_table(_concat(parts), out / "events_discovery.parquet", compression="zstd")

        md += [
            "## Stage 0 — discovery counts (no Stage 1/2 on seen data)",
            "",
            "| host | n | A (big-breach) | B (touch) | A trades |",
            "|---|---:|---:|---:|---:|",
        ]
        for host in HOSTS:
            c = host_counts.get(host, {"n": 0, "A": 0, "B": 0, "trades": 0})
            md.append(
                f"| {host} | {c['n']} | {c['A']} | {c['B']} | {c['trades']} |"
            )
            print(
                f"  {host}: n={c['n']} A={c['A']} B={c['B']} trades={c['trades']}",
                flush=True,
            )

        # Virgin readiness status
        available = [s for s in VIRGIN if (pq_dir / f"session_id={s}").exists()]
        # "Next" virgin = sessions after the holdout list chronologically
        all_clean = sorted(F.clean_sessions(pq_dir), key=_sid_chrono_key)
        holdout_max = max((_sid_chrono_key(s) for s in VIRGIN), default="")
        next_virgin = [s for s in all_clean if _sid_chrono_key(s) > holdout_max]
        vg = virgin_gate
        md += [
            "",
            "## Virgin gate status",
            "",
            f"Holdout list size: {len(VIRGIN)} (already seen — not valid for EXP-0105).",
            f"Sessions after holdout available now: **{len(next_virgin)}** {next_virgin[:10]}...",
            f"Gate: ≥{vg.get('min_primary_signals', 30)} primary signals "
            f"**or** ≥{vg.get('min_sessions', 20)} sessions (whichever later).",
            "",
            "When ready: "
            "`python -m research.whole_hundred.exp_0105_big_breach "
            "--virgin-batch sid1,sid2,...`",
            "",
        ]
        report["stages"]["0"] = {
            "hosts": host_counts,
            "next_virgin_available": next_virgin,
            "virgin_gate": vg,
        }
        if not freeze:
            report["verdict"] = (
                "registered / waiting — EXP-0104 did not freeze a definition; "
                "Stage 0 counts logged with YAML primary fallback; "
                "do not run virgin Stage 1/2 until EXP-0104 freezes or "
                "a new freeze is registered"
            )
        else:
            report["verdict"] = (
                "registered / waiting — Stage 0 discovery counts logged; "
                "accumulate next virgin batch to gate then run --virgin-batch once"
            )
        md += ["## Verdict", "", f"**{report['verdict']}**", ""]
        write_exp_report(out, title="EXP-0105", md_lines=md, report=report)
        # Lockbox marker
        (out / "VIRGIN_LOCKBOX.md").write_text(
            "\n".join([
                "# EXP-0105 virgin lockbox",
                "",
                "Do not peek Stage 1/2 on seen discovery sessions.",
                f"Freeze: `{json.dumps(freeze)}`",
                f"Gate: {vg}",
                f"Next virgin candidates currently on disk: {next_virgin}",
                "",
            ]),
            encoding="utf-8",
        )
        if not skip_docs:
            _write_docs(report["verdict"])
        print(report["verdict"], flush=True)
        return report

    # ---- Virgin batch Stage 1/2 ----
    batch = sorted(set(virgin_batch), key=_sid_chrono_key)
    # Virgin batch must not intersect the burned holdout and must be
    # chronologically after the last holdout sid (next unseen batch).
    holdout_max = max((_sid_chrono_key(s) for s in VIRGIN), default="")
    bad = [s for s in batch if s in VIRGIN_SET or _sid_chrono_key(s) <= holdout_max]
    if bad:
        report["verdict"] = (
            f"reject — virgin batch contains burned/holdout sids: {bad}"
        )
        write_exp_report(out, title="EXP-0105", md_lines=md + [report["verdict"]], report=report)
        print(report["verdict"], flush=True)
        return report

    print(f"[EXP-0105] virgin batch n={len(batch)} {batch}", flush=True)
    # Annotate + count primary
    host_ann: dict[str, pa.Table] = {h: pa.table({}) for h in HOSTS}
    pairs = {}
    parts_by_host: dict[str, list] = {h: [] for h in HOSTS}
    for sid in batch:
        pair = H.load_pair(pq_dir, sid)
        if pair is None:
            continue
        pairs[sid] = pair
        for host in HOSTS:
            raw = _host_events(host, pair)
            if raw.num_rows == 0:
                continue
            ann = _annotate_host(raw, pair, sid)
            ann = ann.append_column("session_id", pa.array([sid] * ann.num_rows))
            parts_by_host[host].append(ann)
    for h in HOSTS:
        host_ann[h] = _concat(parts_by_host[h])

    n_a = {
        h: int(host_ann[h].column("wh_keep_A").to_numpy().sum()) if host_ann[h].num_rows else 0
        for h in HOSTS
    }
    total_a = sum(n_a.values())
    min_sig = int(virgin_gate.get("min_primary_signals", 30))
    min_sess = int(virgin_gate.get("min_sessions", 20))
    gate_ok = len(batch) >= min_sess and total_a >= min_sig
    # "whichever later" — need both thresholds eventually; if sessions met but
    # signals short → underpowered keep accumulating
    if len(batch) >= min_sess and total_a < min_sig:
        report["verdict"] = (
            f"underpowered — keep accumulating "
            f"(sessions={len(batch)}≥{min_sess} but primary A={total_a}<{min_sig})"
        )
        report["stages"]["virgin_gate"] = {"n_sessions": len(batch), "n_A": n_a, "pass": False}
        write_exp_report(out, title="EXP-0105", md_lines=md + [report["verdict"]], report=report)
        if not skip_docs:
            _write_docs(report["verdict"])
        print(report["verdict"], flush=True)
        return report
    if not gate_ok:
        report["verdict"] = (
            f"underpowered — keep accumulating "
            f"(sessions={len(batch)}/{min_sess}, A={total_a}/{min_sig})"
        )
        write_exp_report(out, title="EXP-0105", md_lines=md + [report["verdict"]], report=report)
        print(report["verdict"], flush=True)
        return report

    # Full Stage 1/2 on virgin — same kill bars as EXP-0103
    print("[EXP-0105] virgin Stage 1/2…", flush=True)
    stage1 = {}
    hosts_s1 = []
    lift_60 = float(kill_cfg.get("stage1_lift_60s_pts", 1.0))
    lift_300 = float(kill_cfg.get("stage1_lift_300s_pts", 2.0))
    for host in HOSTS:
        ann = host_ann[host]
        lab_store = {a: [] for a in ("base", "A", "B", "D", "A50", "null")}
        rng = np.random.default_rng(seed + hash(host) % 1000)
        for sid, pair in pairs.items():
            if ann.num_rows == 0:
                continue
            mask = np.array([ann.column("session_id")[j].as_py() == sid for j in range(ann.num_rows)])
            if not mask.any():
                continue
            sub = ann.take(np.where(mask)[0])
            sets = {
                "base": sub,
                "A": filter_keep(sub, "wh_keep_A"),
                "B": filter_keep(sub, "wh_keep_B"),
                "D": filter_keep(sub, "wh_keep_D"),
                "A50": filter_keep(sub, "wh50_keep_A"),
            }
            nul = H.null_events(pair, max(sets["A"].num_rows, 1), seed=seed + hash(sid) % 10000)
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
        summaries = {k: H.summarize(v, HORIZONS, TARGETS) for k, v in lab_store.items()}
        A, D, N, P = summaries["A"], summaries["D"], summaries["null"], summaries["A50"]

        def _fin(x):
            return x is not None and np.isfinite(x)

        m60a, m60d = A.get("mean_ret_pts_60000ms"), D.get("mean_ret_pts_60000ms")
        m300a, m300d = A.get("mean_ret_pts_300000ms"), D.get("mean_ret_pts_300000ms")
        checks = {
            "lift_60_vs_D": _fin(m60a) and _fin(m60d) and (m60a - m60d) >= lift_60,
            "lift_300_vs_D": _fin(m300a) and _fin(m300d) and (m300a - m300d) >= lift_300,
            "beat_null_60": _fin(m60a) and _fin(N.get("mean_ret_pts_60000ms")) and m60a > N["mean_ret_pts_60000ms"],
            "beat_placebo_60": _fin(m60a) and _fin(P.get("mean_ret_pts_60000ms")) and m60a > P["mean_ret_pts_60000ms"],
        }
        s1_pass = all(checks.values())
        stage1[host] = {"summaries": summaries, "checks": checks, "pass": s1_pass}
        print(f"  {host} Stage1={'PASS' if s1_pass else 'FAIL'} {checks}", flush=True)
        if s1_pass:
            hosts_s1.append(host)

    report["stages"]["1"] = stage1
    if not hosts_s1:
        report["verdict"] = "reject / park — virgin Stage 1 fail (no retune)"
        write_exp_report(out, title="EXP-0105", md_lines=md + [report["verdict"]], report=report)
        if not skip_docs:
            _write_docs(report["verdict"])
        print(report["verdict"], flush=True)
        return report

    # Stage 2 P&L
    stage2 = {}
    hosts_s2 = []
    min_lift = float(kill_cfg.get("min_avg_lift_pts", 1.0))
    for host in hosts_s1:
        ann = host_ann[host]
        sims = {a: {} for a in ("base", "A", "B", "D", "null")}
        for sid, pair in pairs.items():
            mask = np.array([ann.column("session_id")[j].as_py() == sid for j in range(ann.num_rows)]) if ann.num_rows else np.array([])
            sub = ann.take(np.where(mask)[0]) if len(mask) and mask.any() else pa.table({})
            exit_fn = None
            if host == "cont0061":
                nq_b, es_b = pair.bars(100)
                exit_fn = build_exhaust_exit_fn(nq_b, es_b, CONT_EXIT)
            for a, col in (("base", None), ("A", "wh_keep_A"), ("B", "wh_keep_B"), ("D", "wh_keep_D")):
                ev = filter_keep(sub, col) if col else sub
                sims[a][sid] = _sim(host, sid, pair, ev, exit_fn=exit_fn)
            nul = H.null_events(pair, max(sub.num_rows, 1), seed=seed + 99)
            sims["null"][sid] = _sim(host, sid, pair, nul, exit_fn=exit_fn)
        books = {a: arm_pack(list(sims[a].values()), list(sims[a].values()), list(sims[a].values())) for a in sims}
        # For virgin, entire batch is the "OOS"
        a_avg = books["A"]["all"].get("avg")
        b_avg = books["base"]["all"].get("avg")
        d_avg = books["D"]["all"].get("avg")
        kill = {
            "net_pos": books["A"]["all"]["net"] > 0,
            "beat_base_plus_lift": a_avg is not None and b_avg is not None and a_avg >= b_avg + min_lift,
            "beat_D": a_avg is not None and d_avg is not None and a_avg > d_avg,
            "n_ge_min": books["A"]["all"]["n"] >= int(kill_cfg.get("min_oos_trades_promote", 30)),
        }
        kill["pass"] = all(kill.values())
        stage2[host] = {"books": books, "kill": kill, "pass": kill["pass"]}
        print(f"  {host} Stage2={'PASS' if kill['pass'] else 'FAIL'} {kill}", flush=True)
        if kill["pass"]:
            hosts_s2.append(host)

    report["stages"]["2"] = stage2
    if hosts_s2:
        report["verdict"] = (
            f"PASS research — candidate keep-gate on {hosts_s2}; "
            "needs Java parity plan (Phase 3); no live default change"
        )
    else:
        report["verdict"] = "reject / park — virgin Stage 2 P&L fail (no retune)"
    write_exp_report(out, title="EXP-0105", md_lines=md + [f"**{report['verdict']}**"], report=report)
    if not skip_docs:
        _write_docs(report["verdict"])
    print(report["verdict"], flush=True)
    return report


def _write_docs(verdict: str) -> None:
    hyp = Path("docs/HYPOTHESES.md")
    text = hyp.read_text(encoding="utf-8")
    if "## H103 —" not in text:
        block = (
            "\n## H103 — Big-breach whole-hundred keep-gate on frozen hosts\n\n"
            "Apply EXP-0104 frozen claim→trap (breach 10–20, dual-SMA, reclaim) "
            "as keep-gate on mat_raw / mat_frozen / cont0061. Twin = touch-reject. "
            "CFADE excluded a priori. Stage 0 on discovery; Stage 1/2 once on "
            "next virgin batch (≥30 signals or ≥20 sessions).\n\n"
            "**Test:** EXP-0105 (`research/experiments/EXP-0105.yaml`,\n"
            "`research/whole_hundred/exp_0105_big_breach.py`).\n"
            f"**Result (EXP-0105): {verdict}.** See `results/EXP-0105/`.\n\n---\n"
        )
        needle = "## Unregistered candidates"
        idx = text.find(needle)
        text = text[:idx] + block + text[idx:] if idx >= 0 else text + block
        hyp.write_text(text, encoding="utf-8")
    else:
        idx = text.find("## H103 —")
        ridx = text.find("**Result", idx) if idx >= 0 else -1
        if ridx >= 0:
            line_end = text.find("\n", ridx)
            text = (
                text[:ridx]
                + f"**Result (EXP-0105): {verdict}.** See `results/EXP-0105/`."
                + text[line_end:]
            )
            hyp.write_text(text, encoding="utf-8")

    log = Path("docs/EXPERIMENT_LOG.md")
    lt = log.read_text(encoding="utf-8")
    if "| EXP-0105 |" not in lt:
        row = (
            f"| EXP-0105 | H103 Big-breach WH keep-gate | "
            f"ran — **{verdict.split('—')[0].strip()}** | "
            f"discovery Stage 0; virgin gated | {verdict}; see notes |\n"
        )
        for anchor in ("| EXP-0104 |", "| EXP-0103 |"):
            aidx = lt.find(anchor)
            if aidx >= 0:
                nl = lt.find("\n", aidx)
                lt = lt[: nl + 1] + row + lt[nl + 1 :]
                break
    note_h = "### 2026-11-19 — EXP-0105 big-breach WH keep-gate (H103)"
    if note_h not in lt:
        lt += (
            f"\n{note_h}\n\n"
            f"- Verdict: **{verdict}**\n"
            f"- Results: `results/EXP-0105/`.\n"
            f"- Runner: `python -m research.whole_hundred.exp_0105_big_breach`.\n"
        )
    log.write_text(lt, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-sessions", type=int, default=None)
    ap.add_argument("--virgin-batch", type=str, default=None,
                    help="Comma-separated session ids for virgin Stage 1/2")
    ap.add_argument("--skip-docs", action="store_true")
    args = ap.parse_args()
    batch = [s.strip() for s in args.virgin_batch.split(",") if s.strip()] if args.virgin_batch else None
    run(max_sessions=args.max_sessions, virgin_batch=batch, skip_docs=args.skip_docs)


if __name__ == "__main__":
    main()
