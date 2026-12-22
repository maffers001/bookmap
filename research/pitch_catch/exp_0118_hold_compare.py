"""EXP-0118 / H116 — Pitch-and-Catch V2 cps quiet + hold-duration bake-off.

  python -m research.pitch_catch.exp_0118_hold_compare
  python -m research.pitch_catch.exp_0118_hold_compare --sanity-only
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import yaml

from research.config import load_config
from research.correlated.harness import list_sessions, load_pair
from research.features.pitch_catch_dwell_v2 import (
    PitchCatchDwellV2Config,
    pitch_catch_dwell_v2_events,
)
from research.outcomes.label import build_price_path, label_events
from research.run_experiment import _summarize_labeled

UK = ZoneInfo("Europe/London")
ROOT = Path(__file__).resolve().parents[2]
EXP_PATH = ROOT / "research" / "experiments" / "EXP-0118.yaml"
OUT = ROOT / "results" / "EXP-0118"


def _load_exp() -> dict:
    return yaml.safe_load(EXP_PATH.read_text(encoding="utf-8"))


def _cfg_from_exp(exp: dict) -> PitchCatchDwellV2Config:
    p = exp["primary"]
    return PitchCatchDwellV2Config(
        peak_window_ms=int(p["peak_window_ms"]),
        vol_avg_lookback_ms=int(p["vol_avg_lookback_ms"]),
        high_vol_mult=float(p["high_vol_mult"]),
        approach_leg_pts=float(p["approach_leg_pts"]),
        confirm_pts=float(p["confirm_pts"]),
        dump_min_pts=float(p["dump_min_pts"]),
        dump_max_sec=float(p["dump_max_sec"]),
        consolid_min_sec=float(p["consolid_min_sec"]),
        consolid_max_range_pts=float(p["consolid_max_range_pts"]),
        reclaim_pts=float(p["reclaim_pts"]),
        quiet_frac=float(p["quiet_frac"]),
        break_pts=float(p["break_pts"]),
        lookback_min=float(p["lookback_min"]),
        cooldown_sec=float(p["cooldown_sec"]),
        pts_per_tick=float(p["pts_per_tick"]),
        armed_max_sec=float(p["armed_max_sec"]),
    )


def _uk_hhmm(ns: int) -> str:
    return datetime.fromtimestamp(ns / 1e9, tz=UK).strftime("%H:%M:%S")


def _with_session(t: pa.Table, sid: str) -> pa.Table:
    if t.num_rows == 0:
        return t
    return t.append_column("session_id", pa.array([sid] * t.num_rows, type=pa.string()))


def sanity_300426(cfg: PitchCatchDwellV2Config, parquet_dir: Path) -> dict:
    sid = "300426"
    pair = load_pair(parquet_dir, sid)
    OUT.mkdir(parents=True, exist_ok=True)
    lines = [
        "# EXP-0118 sanity — session 300426 (2026-04-30)",
        "",
        "Target: UK **16:30–16:35** annotated pitch-and-catch.",
        "",
        "V2 changes: cluster peak HV, approach cps vs equal-duration "
        "pre-approach, quiet = consolid_cps/dump_cps, consolid clock after "
        "dump bounce.",
        "",
    ]
    if pair is None:
        lines.append("FAIL: could not load pair")
        (OUT / "sanity_300426.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {"ok": False}

    ev = pitch_catch_dwell_v2_events(pair.nq, cfg, require_quiet=True)
    ev_nq = pitch_catch_dwell_v2_events(pair.nq, cfg, require_quiet=False)
    lines.append(f"RTH NQ rows={pair.nq.num_rows}; quiet fires={ev.num_rows}; "
                 f"no-quiet fires={ev_nq.num_rows}.")
    lines.append("")

    def dump_rows(title: str, t: pa.Table) -> None:
        lines.append(f"## {title}")
        lines.append("")
        if t.num_rows == 0:
            lines.append("No fires.")
            lines.append("")
            return
        for i in range(t.num_rows):
            ts = int(t.column("event_ts_ns")[i].as_py())
            dt = datetime.fromtimestamp(ts / 1e9, tz=UK)
            mark = " **← chart window**" if time(16, 28) <= dt.time() <= time(16, 40) else ""
            lines.append(
                f"- fire {_uk_hhmm(ts)} side={int(t.column('side')[i].as_py())} "
                f"pitch≈{int(t.column('pitch_price_ticks')[i].as_py())*cfg.pts_per_tick:.2f} "
                f"@{_uk_hhmm(int(t.column('pitch_ts_ns')[i].as_py()))} "
                f"dump≈{int(t.column('dump_price_ticks')[i].as_py())*cfg.pts_per_tick:.2f} "
                f"hold={float(t.column('hold_sec')[i].as_py()):.1f}s "
                f"peak_r={float(t.column('peak_ratio')[i].as_py()):.2f} "
                f"appr_r={float(t.column('approach_ratio')[i].as_py()):.2f} "
                f"quiet_r={float(t.column('quiet_ratio')[i].as_py()):.2f} "
                f"range={float(t.column('consolid_range_pts')[i].as_py()):.1f}"
                f"{mark}"
            )
        lines.append("")

    dump_rows("Quiet gate ON", ev)
    dump_rows("Quiet gate OFF (diagnostic)", ev_nq)

    hit = False
    for t in (ev, ev_nq):
        for i in range(t.num_rows):
            ts = int(t.column("event_ts_ns")[i].as_py())
            if time(16, 28) <= datetime.fromtimestamp(ts / 1e9, tz=UK).time() <= time(16, 40):
                hit = True
                lines.append("## Chart-window verdict")
                lines.append("")
                lines.append(
                    f"**Fire in window at {_uk_hhmm(ts)}** "
                    f"(hold={float(t.column('hold_sec')[i].as_py()):.1f}s, "
                    f"peak_r={float(t.column('peak_ratio')[i].as_py()):.2f}, "
                    f"quiet_r={float(t.column('quiet_ratio')[i].as_py()):.2f}, "
                    f"pitch≈{int(t.column('pitch_price_ticks')[i].as_py())*cfg.pts_per_tick:.2f})."
                )
                break
        if hit:
            break
    if not hit:
        lines.append("## Chart-window verdict")
        lines.append("")
        lines.append(
            "**No V2 fire inside 16:28–16:40.** See feature walk note if present; "
            "do not retune thresholds from this miss alone."
        )

    (OUT / "sanity_300426.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"ok": True, "chart_window_fire": hit, "n_quiet": int(ev.num_rows),
            "n_no_quiet": int(ev_nq.num_rows)}


def _label(events: pa.Table, path_ts, path_px, horizons, targets, sid: str) -> pa.Table:
    if events.num_rows == 0:
        return pa.table({})
    lab = label_events(events, path_ts, path_px, horizons, targets)
    return _with_session(lab, sid)


def _bucket(hold: float, short_lo: float, short_hi: float, long_lo: float) -> str | None:
    if short_lo <= hold < short_hi:
        return "short"
    if hold >= long_lo:
        return "long"
    return None


def _match_key(ts_ns: int, dump_pts: float, dump_edges: list[float]) -> tuple[int, int]:
    hour = datetime.fromtimestamp(ts_ns / 1e9, tz=UK).hour
    terc = int(np.searchsorted(dump_edges, dump_pts, side="right"))
    terc = min(max(terc, 0), 2)
    return hour, terc


def run_stage1(
    exp: dict,
    cfg: PitchCatchDwellV2Config,
    parquet_dir: Path,
    *,
    mode: str = "discovery",
) -> dict:
    """mode=discovery|virgin. Virgin uses a priori virgin_kill; does not overwrite discovery artefacts."""
    exclude = set(exp.get("exclude_sessions") or [])
    virgin = list(exp.get("virgin_holdout") or [])
    horizons = list(exp["horizons_ms"])
    targets = [float(x) for x in exp["point_targets_nq"]]
    short_lo, short_hi = exp["hold_buckets"]["short"]
    long_lo, _ = exp["hold_buckets"]["long"]

    if mode == "virgin":
        sessions = [
            s for s in virgin
            if (parquet_dir / f"session_id={s}").exists() and s not in exclude
        ]
        tag = "virgin"
        print(f"[EXP-0118] virgin sessions={len(sessions)} {sessions}", flush=True)
    else:
        virgin_set = set(virgin)
        sessions = [s for s in list_sessions(parquet_dir, exclude=exclude) if s not in virgin_set]
        tag = "discovery"
        print(f"[EXP-0118] discovery sessions={len(sessions)}", flush=True)

    parts: list[pa.Table] = []
    for i, sid in enumerate(sessions):
        pair = load_pair(parquet_dir, sid)
        if pair is None:
            continue
        ev = pitch_catch_dwell_v2_events(pair.nq, cfg, require_quiet=True)
        if ev.num_rows == 0:
            continue
        path_ts, path_px = pair.path()
        lab = _label(ev, path_ts, path_px, horizons, targets, sid)
        if lab.num_rows:
            parts.append(lab)
        if (i + 1) % 20 == 0:
            print(f"  … {i+1}/{len(sessions)}", flush=True)

    OUT.mkdir(parents=True, exist_ok=True)
    prefix = "virgin_" if mode == "virgin" else ""

    if not parts:
        payload = {
            "verdict": f"reject / park — {tag} Stage 1 fail (no events)",
            "mode": mode,
            "metrics": {},
        }
        (OUT / f"{prefix}summary.json").write_text(
            json.dumps(payload, indent=2), encoding="utf-8"
        )
        (OUT / f"{prefix}verdict.md").write_text(
            f"# EXP-0118 {tag}\n\nNo events.\n", encoding="utf-8"
        )
        return payload

    all_ev = pa.concat_tables(parts, promote_options="default")
    pq.write_table(all_ev, OUT / f"{prefix}events_all.parquet")

    holds = all_ev.column("hold_sec").to_numpy().astype(float)
    dumps = all_ev.column("dump_pts").to_numpy().astype(float)
    # Virgin matching uses discovery dump tercile edges when available (frozen).
    dump_edges: list[float]
    if mode == "virgin":
        disc_summary = OUT / "summary.json"
        if disc_summary.exists():
            prev = json.loads(disc_summary.read_text(encoding="utf-8"))
            edges = (prev.get("metrics") or {}).get("dump_tercile_edges")
            dump_edges = list(edges) if edges else np.quantile(dumps, [1 / 3, 2 / 3]).tolist()
        else:
            dump_edges = np.quantile(dumps, [1 / 3, 2 / 3]).tolist()
    else:
        dump_edges = np.quantile(dumps, [1 / 3, 2 / 3]).tolist()

    short_idx = []
    long_idx = []
    for i, h in enumerate(holds):
        b = _bucket(float(h), short_lo, short_hi, long_lo)
        if b == "short":
            short_idx.append(i)
        elif b == "long":
            long_idx.append(i)

    short_t = all_ev.take(short_idx) if short_idx else pa.table({})
    long_t = all_ev.take(long_idx) if long_idx else pa.table({})
    if short_t.num_rows:
        pq.write_table(short_t, OUT / f"{prefix}events_hold_30_59.parquet")
    if long_t.num_rows:
        pq.write_table(long_t, OUT / f"{prefix}events_hold_ge60.parquet")

    sum_short = _summarize_labeled(short_t, horizons, targets) if short_t.num_rows else {
        "n_events": 0
    }
    sum_long = _summarize_labeled(long_t, horizons, targets) if long_t.num_rows else {
        "n_events": 0
    }

    matched_long = []
    matched_short = []
    if short_t.num_rows and long_t.num_rows:
        short_keys: dict[tuple[int, int], list[int]] = {}
        for i in range(short_t.num_rows):
            k = _match_key(
                int(short_t.column("event_ts_ns")[i].as_py()),
                float(short_t.column("dump_pts")[i].as_py()),
                dump_edges,
            )
            short_keys.setdefault(k, []).append(i)
        used = set()
        for i in range(long_t.num_rows):
            k = _match_key(
                int(long_t.column("event_ts_ns")[i].as_py()),
                float(long_t.column("dump_pts")[i].as_py()),
                dump_edges,
            )
            cands = [j for j in short_keys.get(k, []) if j not in used]
            if not cands:
                continue
            j = cands[0]
            used.add(j)
            matched_long.append(i)
            matched_short.append(j)

    def mean_col(t: pa.Table, idx: list[int], col: str) -> float | None:
        if not idx or col not in t.column_names:
            return None
        vals = t.take(idx).column(col).to_numpy().astype(float)
        return float(np.mean(vals)) if len(vals) else None

    m_long_60 = mean_col(long_t, matched_long, "ret_pts_60000ms")
    m_short_60 = mean_col(short_t, matched_short, "ret_pts_60000ms")
    m_long_300 = mean_col(long_t, matched_long, "ret_pts_300000ms")
    m_short_300 = mean_col(short_t, matched_short, "ret_pts_300000ms")

    raw_long_60 = sum_long.get("mean_ret_pts_60000ms")
    raw_short_60 = sum_short.get("mean_ret_pts_60000ms")
    raw_long_300 = sum_long.get("mean_ret_pts_300000ms")
    raw_short_300 = sum_short.get("mean_ret_pts_300000ms")

    n_long = int(sum_long.get("n_events") or 0)
    n_short = int(sum_short.get("n_events") or 0)
    if m_long_60 is not None and m_short_60 is not None:
        lift_60 = m_long_60 - m_short_60
        lift_300 = (
            (m_long_300 - m_short_300)
            if m_long_300 is not None and m_short_300 is not None
            else None
        )
        lift_basis = "matched"
        n_matched = len(matched_long)
    else:
        lift_60 = (
            (raw_long_60 - raw_short_60)
            if raw_long_60 is not None and raw_short_60 is not None
            else None
        )
        lift_300 = (
            (raw_long_300 - raw_short_300)
            if raw_long_300 is not None and raw_short_300 is not None
            else None
        )
        lift_basis = "raw"
        n_matched = 0

    if mode == "virgin":
        vk = exp["virgin_kill"]
        long_gt_short_60 = lift_60 is not None and lift_60 > 0
        long_gt_short_300 = lift_300 is not None and lift_300 > 0
        gates = {
            "min_long_n": n_long >= int(vk["min_long_n"]),
            "min_short_n": n_short >= int(vk["min_short_n"]),
            "long_gt_short_60s": bool(long_gt_short_60) if vk.get("require_long_gt_short_60s") else True,
            "long_gt_short_300s": bool(long_gt_short_300) if vk.get("require_long_gt_short_300s") else True,
        }
        passed = all(gates.values())
        if not gates["min_long_n"] or not gates["min_short_n"]:
            verdict = "park / underpowered — virgin n below a priori floors"
        elif passed:
            verdict = "PASS — virgin confirms ≥60s > 30–59s"
        else:
            verdict = "reject / park — virgin Stage 1 fail (direction not confirmed)"
        gate_lines = [
            f"- long n≥{vk['min_long_n']}: {n_long} → {gates['min_long_n']}",
            f"- short n≥{vk['min_short_n']}: {n_short} → {gates['min_short_n']}",
            f"- long>short @60s ({lift_basis}): {lift_60!r} → {gates['long_gt_short_60s']}",
            f"- long>short @300s: {lift_300!r} → {gates['long_gt_short_300s']}",
        ]
    else:
        kill = exp["kill"]
        same_sign_300 = (
            lift_60 is not None
            and lift_300 is not None
            and lift_60 * lift_300 >= 0
        )
        gates = {
            "min_long_n": n_long >= int(kill["min_long_n"]),
            "min_short_n": n_short >= int(kill["min_short_n"]),
            "lift_60_long_vs_short": (
                lift_60 is not None
                and lift_60 >= float(kill["stage1_lift_60s_pts_long_vs_short"])
            ),
            "same_sign_300": bool(same_sign_300),
        }
        passed = all(gates.values())
        verdict = "PASS" if passed else "reject / park — Stage 1 fail"
        gate_lines = [
            f"- long n≥{kill['min_long_n']}: {n_long} → {gates['min_long_n']}",
            f"- short n≥{kill['min_short_n']}: {n_short} → {gates['min_short_n']}",
            f"- @60s lift (long−short) ≥{kill['stage1_lift_60s_pts_long_vs_short']} "
            f"({lift_basis}): {lift_60!r} → {gates['lift_60_long_vs_short']}",
            f"- same-sign @300s: {lift_300!r} → {gates['same_sign_300']}",
        ]

    metrics = {
        "n_all": int(all_ev.num_rows),
        "n_short_30_59": n_short,
        "n_long_ge60": n_long,
        "n_matched_pairs": n_matched,
        "lift_basis": lift_basis,
        "raw_short_mean_60s": raw_short_60,
        "raw_long_mean_60s": raw_long_60,
        "raw_short_mean_300s": raw_short_300,
        "raw_long_mean_300s": raw_long_300,
        "matched_short_mean_60s": m_short_60,
        "matched_long_mean_60s": m_long_60,
        "matched_short_mean_300s": m_short_300,
        "matched_long_mean_300s": m_long_300,
        "lift_60": lift_60,
        "lift_300": lift_300,
        "dump_tercile_edges": dump_edges,
        "mean_quiet_ratio": float(np.mean(all_ev.column("quiet_ratio").to_numpy())),
        "mean_hold_sec": float(np.mean(holds)),
        "sessions": sessions,
    }

    payload = {
        "verdict": verdict,
        "mode": mode,
        "gates": gates,
        "metrics": metrics,
        "summary_short": sum_short,
        "summary_long": sum_long,
        "n_sessions": len(sessions),
    }
    (OUT / f"{prefix}summary.json").write_text(
        json.dumps(payload, indent=2, default=str), encoding="utf-8"
    )

    lines = [
        f"# EXP-0118 / H116 — {tag} hold bake-off",
        "",
        f"**Verdict:** {verdict}",
        "",
        "## Gates",
        "",
        *gate_lines,
        "",
        "## Hold buckets (quiet gate ON)",
        "",
        "| bucket | n | mean@60s | mean@300s | p_hit_10 |",
        "|---|---:|---:|---:|---:|",
        f"| 30–59s | {n_short} | {raw_short_60} | {raw_short_300} | "
        f"{sum_short.get('p_hit_10pts')} |",
        f"| ≥60s | {n_long} | {raw_long_60} | {raw_long_300} | "
        f"{sum_long.get('p_hit_10pts')} |",
        "",
        f"Matched pairs (UK hour × dump-pts tercile): **{n_matched}**. "
        f"Matched @60s long={m_long_60} short={m_short_60}.",
        "",
        f"All quiet fires n={all_ev.num_rows}; mean hold={metrics['mean_hold_sec']:.1f}s; "
        f"mean quiet_ratio={metrics['mean_quiet_ratio']:.2f}.",
        "",
        f"Sessions ({len(sessions)}): {', '.join(sessions)}",
        "",
        "No Stage 2 / no Java from this step unless virgin PASS.",
        "",
    ]
    (OUT / f"{prefix}verdict.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"[EXP-0118] {tag}: {verdict}", flush=True)
    print(json.dumps(metrics, indent=2, default=str), flush=True)
    return payload


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sanity-only", action="store_true")
    ap.add_argument(
        "--virgin",
        action="store_true",
        help="Run frozen V2 once on virgin_holdout only (does not re-run discovery).",
    )
    args = ap.parse_args()
    parquet_dir = Path(load_config()["parquet_dir"])
    exp = _load_exp()
    cfg = _cfg_from_exp(exp)
    if args.virgin:
        run_stage1(exp, cfg, parquet_dir, mode="virgin")
        return
    sanity = sanity_300426(cfg, parquet_dir)
    print(f"[EXP-0118] sanity: {sanity}", flush=True)
    if args.sanity_only:
        return
    run_stage1(exp, cfg, parquet_dir, mode="discovery")


if __name__ == "__main__":
    main()
