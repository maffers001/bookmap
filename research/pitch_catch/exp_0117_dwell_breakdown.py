"""EXP-0117 / H115 — Pitch-and-Catch dwell + consolidation breakdown.

Stage 1 event study only. Discovery sessions exclude virgin_holdout.

  python -m research.pitch_catch.exp_0117_dwell_breakdown
  python -m research.pitch_catch.exp_0117_dwell_breakdown --sanity-only
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pyarrow as pa
import yaml

from research.config import load_config
from research.correlated.harness import list_sessions, load_pair
from research.features.pitch_catch_dwell import (
    PitchCatchDwellConfig,
    pitch_catch_dwell_arms,
)
from research.outcomes.label import build_price_path, label_events
from research.run_experiment import _mean, _random_null_events, _summarize_labeled

UK = ZoneInfo("Europe/London")
ROOT = Path(__file__).resolve().parents[2]
EXP_PATH = ROOT / "research" / "experiments" / "EXP-0117.yaml"
OUT = ROOT / "results" / "EXP-0117"


def _load_exp() -> dict:
    return yaml.safe_load(EXP_PATH.read_text(encoding="utf-8"))


def _cfg_from_exp(exp: dict) -> PitchCatchDwellConfig:
    p = exp["primary"]
    return PitchCatchDwellConfig(
        peak_band_pts=float(p["peak_band_pts"]),
        high_vol_mult=float(p["high_vol_mult"]),
        approach_leg_pts=float(p["approach_leg_pts"]),
        confirm_pts=float(p["confirm_pts"]),
        dump_min_pts=float(p["dump_min_pts"]),
        dump_max_sec=float(p["dump_max_sec"]),
        consolid_min_sec=float(p["consolid_min_sec"]),
        consolid_max_range_pts=float(p["consolid_max_range_pts"]),
        reclaim_pts=float(p["reclaim_pts"]),
        consolid_vol_frac=float(p["consolid_vol_frac"]),
        break_pts=float(p["break_pts"]),
        lookback_min=float(p["lookback_min"]),
        cooldown_sec=float(p["cooldown_sec"]),
        pts_per_tick=float(p["pts_per_tick"]),
    )


def _with_session(t: pa.Table, sid: str) -> pa.Table:
    if t.num_rows == 0:
        return t
    return t.append_column("session_id", pa.array([sid] * t.num_rows, type=pa.string()))


def _uk_hhmm(ns: int) -> str:
    dt = datetime.fromtimestamp(ns / 1e9, tz=UK)
    return dt.strftime("%H:%M:%S")


def sanity_300426(exp: dict, cfg: PitchCatchDwellConfig, parquet_dir: Path) -> dict:
    """Reproduce the annotated 16:30–16:35 window on session 300426."""
    sid = "300426"
    pair = load_pair(parquet_dir, sid)
    OUT.mkdir(parents=True, exist_ok=True)
    lines = [
        "# EXP-0117 sanity — session 300426 (2026-04-30)",
        "",
        "Target chart window: UK **16:30–16:35** (annotated pitch-and-catch).",
        "",
    ]
    if pair is None:
        note = "FAIL: could not load NQ pair for 300426"
        lines.append(note)
        (OUT / "sanity_300426.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {"ok": False, "error": note}

    arms = pitch_catch_dwell_arms(pair.nq, cfg)
    # Also scan a wider fixed UK clock window covering the example.
    pair_wide = load_pair(
        parquet_dir, sid, start=time(16, 20), end=time(16, 45)
    )
    arms_wide = (
        pitch_catch_dwell_arms(pair_wide.nq, cfg) if pair_wide is not None else arms
    )

    def _fmt_arm(name: str, t: pa.Table) -> list[str]:
        out = [f"## Arm {name}", "", f"n={t.num_rows}", ""]
        if t.num_rows == 0:
            out.append("No fires.")
            out.append("")
            return out
        for i in range(t.num_rows):
            ts = int(t.column("event_ts_ns")[i].as_py())
            side = int(t.column("side")[i].as_py())
            pitch_ts = int(t.column("pitch_ts_ns")[i].as_py())
            dump_ts = int(t.column("dump_ts_ns")[i].as_py())
            hold = float(t.column("hold_sec")[i].as_py())
            peak_r = float(t.column("peak_ratio")[i].as_py())
            appr_r = float(t.column("approach_ratio")[i].as_py())
            cvr = float(t.column("consolid_vol_ratio")[i].as_py())
            pitch_px = int(t.column("pitch_price_ticks")[i].as_py()) * cfg.pts_per_tick
            entry_px = int(t.column("entry_price_ticks")[i].as_py()) * cfg.pts_per_tick
            in_window = time(16, 28) <= datetime.fromtimestamp(ts / 1e9, tz=UK).time() <= time(
                16, 40
            )
            mark = " **← chart window**" if in_window else ""
            out.append(
                f"- fire {_uk_hhmm(ts)} side={side} entry≈{entry_px:.2f} "
                f"pitch≈{pitch_px:.2f} @{_uk_hhmm(pitch_ts)} "
                f"dump@{_uk_hhmm(dump_ts)} hold={hold:.1f}s "
                f"peak_r={peak_r:.2f} appr_r={appr_r:.2f} consolid_vol_r={cvr:.2f}"
                f"{mark}"
            )
        out.append("")
        return out

    lines.append(
        f"RTH research window bounds ns={pair.bounds}; "
        f"NQ rows={pair.nq.num_rows}."
    )
    lines.append("")
    lines.append("### CME-anchored RTH window")
    lines.append("")
    for name in ("A", "B", "C"):
        lines.extend(_fmt_arm(name, arms[name]))

    if pair_wide is not None:
        lines.append("### Forced UK 16:20–16:45 clip (example coverage)")
        lines.append("")
        for name in ("A", "B", "C"):
            lines.extend(_fmt_arm(name, arms_wide[name]))

    # Gate checklist vs chart narrative for any A fire near the window.
    a = arms_wide["A"] if pair_wide is not None else arms["A"]
    hit = False
    if a.num_rows:
        for i in range(a.num_rows):
            ts = int(a.column("event_ts_ns")[i].as_py())
            dt = datetime.fromtimestamp(ts / 1e9, tz=UK)
            if time(16, 28) <= dt.time() <= time(16, 40):
                hit = True
                lines.append("## Chart-window verdict")
                lines.append("")
                lines.append(
                    f"**PASS gate chain fired arm A at {_uk_hhmm(ts)}** "
                    f"(hold={float(a.column('hold_sec')[i].as_py()):.1f}s, "
                    f"peak_r={float(a.column('peak_ratio')[i].as_py()):.2f}, "
                    f"consolid_vol_r={float(a.column('consolid_vol_ratio')[i].as_py()):.2f})."
                )
                break
    if not hit:
        lines.append("## Chart-window verdict")
        lines.append("")
        lines.append(
            "**No arm-A fire inside 16:28–16:40 UK.** Dump-only (B) or dwell "
            "without vol (C) may still appear — see lists above. Likely gate "
            "miss: HV approach/peak mult, consolid vol frac, range width, or "
            "breakdown offset vs the annotated path."
        )

    (OUT / "sanity_300426.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "ok": True,
        "chart_window_arm_a": hit,
        "n_A_rth": int(arms["A"].num_rows),
        "n_B_rth": int(arms["B"].num_rows),
        "n_C_rth": int(arms["C"].num_rows),
    }


def _label_arm(
    events: pa.Table,
    path_ts: np.ndarray,
    path_px: np.ndarray,
    horizons: list[int],
    targets: list[float],
    sid: str,
) -> pa.Table:
    if events.num_rows == 0:
        return pa.table({})
    # label_events needs event_ts_ns + side only as required; extras pass through.
    keep = ["event_ts_ns", "side"] + [
        c
        for c in events.column_names
        if c not in ("event_ts_ns", "side")
    ]
    ev = events.select([c for c in keep if c in events.column_names])
    lab = label_events(ev, path_ts, path_px, horizons, targets)
    return _with_session(lab, sid)


def run_stage1(exp: dict, cfg: PitchCatchDwellConfig, parquet_dir: Path) -> dict:
    exclude = set(exp.get("exclude_sessions") or [])
    virgin = set(exp.get("virgin_holdout") or [])
    horizons = list(exp["horizons_ms"])
    targets = [float(x) for x in exp["point_targets_nq"]]
    seed = int(exp.get("placebo_seed", 117))

    sessions = [
        s
        for s in list_sessions(parquet_dir, exclude=exclude)
        if s not in virgin
    ]
    print(
        f"[EXP-0117] discovery sessions={len(sessions)} "
        f"(excl={sorted(exclude)} virgin={len(virgin)})",
        flush=True,
    )

    parts: dict[str, list[pa.Table]] = {"A": [], "B": [], "C": [], "null": []}
    for i, sid in enumerate(sessions):
        pair = load_pair(parquet_dir, sid)
        if pair is None:
            continue
        arms = pitch_catch_dwell_arms(pair.nq, cfg)
        path_ts, path_px = pair.path()
        for name in ("A", "B", "C"):
            lab = _label_arm(arms[name], path_ts, path_px, horizons, targets, sid)
            if lab.num_rows:
                parts[name].append(lab)
        # Time-matched null: match primary count this session (min 1 if any A).
        n_null = max(int(arms["A"].num_rows), 1) if arms["A"].num_rows else 0
        if n_null:
            null_ev = _random_null_events(pair.nq, n_null, seed=seed + i)
            lab_n = _label_arm(null_ev, path_ts, path_px, horizons, targets, sid)
            if lab_n.num_rows:
                parts["null"].append(lab_n)
        if (i + 1) % 20 == 0:
            print(f"  … {i+1}/{len(sessions)}", flush=True)

    labeled: dict[str, pa.Table] = {}
    summaries: dict[str, dict] = {}
    for name, plist in parts.items():
        if plist:
            tab = pa.concat_tables(plist, promote_options="default")
        else:
            tab = pa.table({})
        labeled[name] = tab
        if tab.num_rows:
            summaries[name] = _summarize_labeled(tab, horizons, targets)
        else:
            summaries[name] = {"status": "empty", "n_events": 0}

    def mean_ret(arm: str, h_ms: int) -> float | None:
        s = summaries.get(arm) or {}
        return s.get(f"mean_ret_pts_{h_ms}ms")

    a_n = int((summaries.get("A") or {}).get("n_events") or 0)
    a60 = mean_ret("A", 60_000)
    b60 = mean_ret("B", 60_000)
    n60 = mean_ret("null", 60_000)
    a300 = mean_ret("A", 300_000)
    b300 = mean_ret("B", 300_000)
    n300 = mean_ret("null", 300_000)

    kill = exp["kill"]
    lift_vs_b = (
        (a60 - b60) if a60 is not None and b60 is not None else None
    )
    lift_vs_null = (
        (a60 - n60) if a60 is not None and n60 is not None else None
    )
    same_sign_300 = None
    if a300 is not None and b300 is not None and n300 is not None:
        # Same sign as the 60s lifts vs both comparators (or zero-tolerant).
        same_sign_300 = (
            (a300 - b300) * (lift_vs_b or 0) >= 0
            and (a300 - n300) * (lift_vs_null or 0) >= 0
        )

    gates = {
        "min_primary_n": a_n >= int(kill["min_primary_n"]),
        "lift_60_vs_B": (
            lift_vs_b is not None
            and lift_vs_b >= float(kill["stage1_lift_60s_pts_vs_B"])
        ),
        "lift_60_vs_null": (
            lift_vs_null is not None
            and lift_vs_null >= float(kill["stage1_lift_60s_pts_vs_null"])
        ),
        "same_sign_300": bool(same_sign_300) if same_sign_300 is not None else False,
    }
    passed = all(gates.values())
    verdict = "PASS" if passed else "reject / park — Stage 1 fail"

    OUT.mkdir(parents=True, exist_ok=True)
    payload = {
        "verdict": verdict,
        "gates": gates,
        "metrics": {
            "A_n": a_n,
            "B_n": int((summaries.get("B") or {}).get("n_events") or 0),
            "C_n": int((summaries.get("C") or {}).get("n_events") or 0),
            "null_n": int((summaries.get("null") or {}).get("n_events") or 0),
            "A_mean_60s": a60,
            "B_mean_60s": b60,
            "null_mean_60s": n60,
            "A_mean_300s": a300,
            "B_mean_300s": b300,
            "null_mean_300s": n300,
            "lift_60_vs_B": lift_vs_b,
            "lift_60_vs_null": lift_vs_null,
        },
        "summaries": summaries,
        "n_discovery_sessions": len(sessions),
    }
    (OUT / "summary.json").write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    # Persist event tables as parquet for audit.
    for name, tab in labeled.items():
        if tab.num_rows:
            path = OUT / f"events_{name}.parquet"
            import pyarrow.parquet as pq

            pq.write_table(tab, path)

    lines = [
        "# EXP-0117 / H115 — Pitch-and-Catch dwell + breakdown",
        "",
        f"**Verdict:** {verdict}",
        "",
        "## Gates",
        "",
        f"- primary n≥{kill['min_primary_n']}: {a_n} → {gates['min_primary_n']}",
        f"- @60s lift vs B ≥{kill['stage1_lift_60s_pts_vs_B']}: "
        f"{lift_vs_b!r} → {gates['lift_60_vs_B']}",
        f"- @60s lift vs null ≥{kill['stage1_lift_60s_pts_vs_null']}: "
        f"{lift_vs_null!r} → {gates['lift_60_vs_null']}",
        f"- same-sign @300s vs B and null: {same_sign_300!r} → {gates['same_sign_300']}",
        "",
        "## Means (chart pts, continuation side)",
        "",
        f"| arm | n | mean@60s | mean@300s | p_hit_10 |",
        f"|---|---:|---:|---:|---:|",
    ]
    for name in ("A", "B", "C", "null"):
        s = summaries.get(name) or {}
        lines.append(
            f"| {name} | {s.get('n_events', 0)} | "
            f"{s.get('mean_ret_pts_60000ms')} | "
            f"{s.get('mean_ret_pts_300000ms')} | "
            f"{s.get('p_hit_10pts')} |"
        )
    lines += [
        "",
        f"Discovery sessions: {len(sessions)}. Virgin holdout held out "
        f"({len(virgin)} ids). No Stage 2 / no Java from this EXP.",
        "",
        "Artifacts: `summary.json`, `events_*.parquet`, `sanity_300426.md`.",
        "",
    ]
    (OUT / "verdict.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"[EXP-0117] {verdict}", flush=True)
    print(json.dumps(payload["metrics"], indent=2), flush=True)
    return payload


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sanity-only", action="store_true")
    args = ap.parse_args()
    cfg_all = load_config()
    parquet_dir = Path(cfg_all["parquet_dir"])
    exp = _load_exp()
    cfg = _cfg_from_exp(exp)

    sanity = sanity_300426(exp, cfg, parquet_dir)
    print(f"[EXP-0117] sanity: {sanity}", flush=True)
    if args.sanity_only:
        return
    run_stage1(exp, cfg, parquet_dir)


if __name__ == "__main__":
    main()
