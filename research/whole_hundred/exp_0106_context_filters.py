"""EXP-0106 / H104 — context-filter bake-off on EXP-0104 reclaim episodes.

Replaces dual-SMA as the bullish/bearish keep gate for big-breach reclaim.
Primary candidate: ES+NQ both above/below as-of dVPOC+DOP (H91).

Usage:
  python -m research.whole_hundred.exp_0106_context_filters
  python -m research.whole_hundred.exp_0106_context_filters --skip-docs
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import yaml

from research.config import ROOT, load_config
from research.correlated import harness as H
from research.features.mat_vpoc_dop_align import (
    VpocDopAlignConfig,
    annotate_vpoc_dop_align,
)
from research.irt_lvn.load_irt import default_irt_paths, load_irt_csv
from research.irt_lvn.study_es_intraday_lvn_large import _session_irt
from research.mat_context.report import write_exp_report
from research.run_cfade_all_months import _sid_chrono_key

HORIZONS = [10_000, 60_000, 300_000]
TARGETS = [5.0, 10.0, 20.0]

# Keep-flag column names
CAND_FLAGS = {
    "vpoc_dop": "ctx_vpoc_dop",
    "vwap_side": "ctx_vwap_side",
    "cd_ma": "ctx_cd_ma",
    "net30": "ctx_net30",
    "sma50": "ctx_sma50",
    "dual_sma": "ctx_dual_sma",
}
ANTI_FLAG = "ctx_vpoc_dop_anti"
NOCONTEXT_FLAG = "ctx_nocontext"  # breach_10_20 reclaim, no trend filter


def _load_exp() -> dict:
    path = Path(__file__).resolve().parents[1] / "experiments" / "EXP-0106.yaml"
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _filter_flag(ev: pa.Table, col: str) -> pa.Table:
    if ev.num_rows == 0 or col not in ev.column_names:
        return pa.table({})
    mk = ev.column(col).to_numpy().astype(np.int8) == 1
    return ev.take(np.where(mk)[0]) if mk.any() else pa.table({})


def _align(side: np.ndarray, trend: np.ndarray) -> np.ndarray:
    return (
        ((side < 0) & (trend < 0)) | ((side > 0) & (trend > 0))
    ).astype(np.int8)


def _append_i8(ev: pa.Table, name: str, arr: np.ndarray) -> pa.Table:
    if name in ev.column_names:
        ev = ev.drop(name)
    return ev.append_column(name, pa.array(arr.astype(np.int8), type=pa.int8()))


def _add_context_flags(ev: pa.Table) -> pa.Table:
    """Add bake-off keep flags. Requires vpoc_dop_align columns if present."""
    n = ev.num_rows
    if n == 0:
        return ev
    side = ev.column("side").to_numpy().astype(np.int8)
    band = ev.column("wh_breach_band").to_numpy()
    primary_band = (band == "breach_10_20").astype(np.int8)

    # Universe: primary breach band (reclaim table already reclaim-stamped)
    ev = _append_i8(ev, NOCONTEXT_FLAG, primary_band)

    # Tape competitors (already on EXP-0104 events)
    for name, col in (
        ("vwap_side", "wh_trend_vwap_side"),
        ("cd_ma", "wh_trend_cd_ma"),
        ("net30", "wh_trend_net30"),
        ("sma50", "wh_trend_sma50"),
    ):
        trend = (
            ev.column(col).to_numpy().astype(np.int8)
            if col in ev.column_names
            else np.zeros(n, dtype=np.int8)
        )
        flag = (primary_band == 1) & (_align(side, trend) == 1)
        ev = _append_i8(ev, CAND_FLAGS[name], flag.astype(np.int8))

    # Dual-SMA baseline = existing wh_keep_primary on reclaim
    dual = (
        ev.column("wh_keep_primary").to_numpy().astype(np.int8)
        if "wh_keep_primary" in ev.column_names
        else np.zeros(n, dtype=np.int8)
    )
    # Restrict dual to primary band for fair compare
    ev = _append_i8(ev, CAND_FLAGS["dual_sma"], ((dual == 1) & (primary_band == 1)).astype(np.int8))

    # VPOC/DOP (added by annotate_vpoc_dop_align)
    if "vpoc_dop_align" in ev.column_names:
        al = ev.column("vpoc_dop_align").to_numpy().astype(np.int8)
        anti = ev.column("vpoc_dop_anti").to_numpy().astype(np.int8)
        ev = _append_i8(
            ev, CAND_FLAGS["vpoc_dop"], ((al == 1) & (primary_band == 1)).astype(np.int8)
        )
        ev = _append_i8(
            ev, ANTI_FLAG, ((anti == 1) & (primary_band == 1)).astype(np.int8)
        )
    else:
        ev = _append_i8(ev, CAND_FLAGS["vpoc_dop"], np.zeros(n, dtype=np.int8))
        ev = _append_i8(ev, ANTI_FLAG, np.zeros(n, dtype=np.int8))
    return ev


def _row(md: list[str], name: str, s: dict) -> None:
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


def run(*, skip_docs: bool = False) -> dict:
    cfg = load_config()
    exp = _load_exp()
    pq_dir = Path(cfg["parquet_dir"])
    out = Path(cfg["results_dir"]) / "EXP-0106"
    out.mkdir(parents=True, exist_ok=True)
    freeze_cfg = dict(exp.get("freeze_criteria") or {})
    kill_cfg = dict(exp.get("kill") or {})
    seed = int(exp.get("placebo_seed", 106))
    candidates = list((exp.get("candidates") or {}).get("all") or list(CAND_FLAGS))
    primary_name = str((exp.get("candidates") or {}).get("primary") or "vpoc_dop")

    src = Path(exp.get("source_events") or "results/EXP-0104/events_reclaim.parquet")
    if not src.is_absolute():
        src = Path(cfg.get("repo_root") or ROOT) / src
    if not src.exists():
        # fallback relative to cwd
        src = Path("results/EXP-0104/events_reclaim.parquet")
    if not src.exists():
        raise FileNotFoundError(f"EXP-0104 reclaim events missing: {src}")

    raw = pq.read_table(src)
    print(f"[EXP-0106] loaded {src} rows={raw.num_rows}", flush=True)
    if "session_id" not in raw.column_names:
        raise RuntimeError("events_reclaim.parquet missing session_id")

    irt_paths = default_irt_paths(ROOT)
    irt_nq = load_irt_csv(irt_paths["NQ"])
    irt_es = load_irt_csv(irt_paths["ES"])
    hv_cfg = VpocDopAlignConfig(inclusive=True)

    # Annotate VPOC/DOP per session
    sids = sorted(set(raw.column("session_id").to_pylist()), key=_sid_chrono_key)
    parts: list[pa.Table] = []
    pairs: dict[str, H.Pair] = {}
    for i, sid in enumerate(sids):
        mask = np.array(
            [raw.column("session_id")[j].as_py() == sid for j in range(raw.num_rows)]
        )
        if not mask.any():
            continue
        sub = raw.take(np.where(mask)[0])
        pair = H.load_pair(pq_dir, sid)
        if pair is None:
            parts.append(_add_context_flags(sub))
            continue
        pairs[sid] = pair
        nq_b, _ = _session_irt(irt_nq, sid, pq_dir, "NQ")
        es_b, _ = _session_irt(irt_es, sid, pq_dir, "ES")
        if nq_b is None or es_b is None:
            ann = sub
        else:
            # Drop prior vpoc cols if re-run
            drop = [
                c for c in sub.column_names
                if c.startswith("nq_") or c.startswith("es_")
                or c.startswith("both_") or c.startswith("vpoc_dop")
            ]
            base = sub.drop(drop) if drop else sub
            ann = annotate_vpoc_dop_align(
                base, pair.nq, pair.es, nq_b, es_b, cfg=hv_cfg
            )
        ann = _add_context_flags(ann)
        parts.append(ann)
        n_prim = int(ann.column(CAND_FLAGS["vpoc_dop"]).to_numpy().sum()) if ann.num_rows else 0
        if (i + 1) % 20 == 0 or i == 0:
            print(
                f"  [{i+1}/{len(sids)}] {sid}: rows={ann.num_rows} vpoc_dop={n_prim}",
                flush=True,
            )

    if not parts:
        raise RuntimeError("no sessions annotated")
    # Concat preserving columns
    cols = set(parts[0].column_names)
    for p in parts[1:]:
        cols &= set(p.column_names)
    keep = [c for c in parts[0].column_names if c in cols]
    ev = pa.concat_tables([p.select(keep) for p in parts], promote_options="default")
    pq.write_table(ev, out / "events_context.parquet", compression="zstd")

    n_band = int(ev.column(NOCONTEXT_FLAG).to_numpy().sum()) if ev.num_rows else 0
    counts = {
        name: int(ev.column(CAND_FLAGS[name]).to_numpy().sum())
        if CAND_FLAGS[name] in ev.column_names else 0
        for name in candidates
    }
    n_anti = int(ev.column(ANTI_FLAG).to_numpy().sum()) if ANTI_FLAG in ev.column_names else 0

    report: dict = {
        "status": "ok",
        "experiment": "EXP-0106",
        "hypothesis": "H104",
        "n_events_reclaim": ev.num_rows,
        "n_breach_10_20": n_band,
        "stages": {},
        "freeze": {},
    }
    md = [
        "# EXP-0106 — WH big-breach context-filter bake-off (H104)",
        "",
        "Discovery only. Universe = EXP-0104 reclaim episodes with "
        "**breach_10_20**. Primary candidate = ES+NQ dVPOC+DOP align (H91).",
        f"Reclaim rows: **{ev.num_rows}** · breach_10_20: **{n_band}**",
        "",
        "## Stage 0 — power (keep counts)",
        "",
        "| candidate | n |",
        "|---|---:|",
        f"| nocontext (breach_10_20) | {n_band} |",
        f"| vpoc_dop anti | {n_anti} |",
    ]
    for name in candidates:
        md.append(f"| {name} | {counts.get(name, 0)} |")
    md.append("")

    min_ep = int(kill_cfg.get("min_primary_episodes", 10))
    # Power = at least one non-dual candidate clears min_ep
    power_ok = any(
        counts.get(n, 0) >= min_ep for n in candidates if n != "dual_sma"
    )
    report["stages"]["0"] = {
        "n_breach_10_20": n_band,
        "counts": counts,
        "n_anti": n_anti,
        "power_ok": power_ok,
        "min_primary_episodes": min_ep,
    }
    md += [
        f"Power (≥{min_ep} on any non-dual candidate): "
        f"**{'PASS' if power_ok else 'FAIL / underpowered'}**",
        "",
        "## Stage 1 — path outcomes",
        "",
        "| set | n | hit5 | hit10 | @10s | @60s | @300s | MFE | MAE |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    print("[EXP-0106] Stage 1 labelling…", flush=True)

    def _label_set(tbl: pa.Table) -> list[pa.Table]:
        parts_l: list[pa.Table] = []
        if tbl.num_rows == 0:
            return parts_l
        for sid, pair in pairs.items():
            mask = np.array(
                [tbl.column("session_id")[j].as_py() == sid for j in range(tbl.num_rows)]
            )
            if not mask.any():
                continue
            sub = tbl.take(np.where(mask)[0])
            lab = H.label_in_points(sub, pair, HORIZONS, TARGETS)
            if lab.num_rows:
                parts_l.append(lab)
        return parts_l

    summaries: dict = {}
    # No-context + anti + each candidate
    for name, flag in [("nocontext", NOCONTEXT_FLAG), ("vpoc_dop_anti", ANTI_FLAG)]:
        s = H.summarize(_label_set(_filter_flag(ev, flag)), HORIZONS, TARGETS)
        summaries[name] = s
        _row(md, name, s)
    for name in candidates:
        flag = CAND_FLAGS[name]
        s = H.summarize(_label_set(_filter_flag(ev, flag)), HORIZONS, TARGETS)
        summaries[name] = s
        _row(md, name, s)

    # Null
    null_parts = []
    rng = np.random.default_rng(seed)
    n_for_null = max(n_band, 1)
    for sid, pair in pairs.items():
        n = max(n_for_null // max(len(pairs), 1), 1)
        nul = H.null_events(pair, n, seed=seed + hash(sid) % 10_000)
        if nul.num_rows:
            sides = rng.choice([-1, 1], size=nul.num_rows)
            nul = nul.drop("side").append_column(
                "side", pa.array(sides.astype(np.int8))
            )
            lab = H.label_in_points(nul, pair, HORIZONS, TARGETS)
            if lab.num_rows:
                null_parts.append(lab)
    summaries["null"] = H.summarize(null_parts, HORIZONS, TARGETS)
    _row(md, "null", summaries["null"])

    # Neighbour breach bands × vpoc_dop (descriptive)
    md += ["", "### Descriptive: neighbour breach × vpoc_dop", ""]
    neighbours = list(
        (exp.get("universe") or {}).get("breach_band_neighbours")
        or ["breach_5_10", "breach_20_30"]
    )
    if "vpoc_dop_align" in ev.column_names:
        band = ev.column("wh_breach_band").to_numpy()
        al = ev.column("vpoc_dop_align").to_numpy().astype(np.int8)
        for nb in neighbours:
            mk = (band == nb) & (al == 1)
            if not mk.any():
                summaries[f"vpoc×{nb}"] = {"n_events": 0}
                _row(md, f"vpoc×{nb}", summaries[f"vpoc×{nb}"])
                continue
            sub = ev.take(np.where(mk)[0])
            s = H.summarize(_label_set(sub), HORIZONS, TARGETS)
            summaries[f"vpoc×{nb}"] = s
            _row(md, f"vpoc×{nb}", s)

    # Freeze selection
    def _fin(x):
        return x is not None and np.isfinite(x)

    def _beats(a, b, key):
        return _fin(a.get(key)) and _fin(b.get(key)) and a[key] > b[key]

    nocon = summaries["nocontext"]
    anti = summaries["vpoc_dop_anti"]
    null_s = summaries["null"]
    lift_60 = float(freeze_cfg.get("stage1_lift_60s_pts", 1.0))
    lift_300 = float(freeze_cfg.get("stage1_lift_300s_pts", 2.0))
    min_n = int(freeze_cfg.get("min_primary_n", 10))

    winners: list[str] = []
    for name in candidates:
        a = summaries[name]
        ok = a.get("n_events", 0) >= min_n
        if freeze_cfg.get("require_beat_nocontext_60", True):
            ok = ok and _beats(a, nocon, "mean_ret_pts_60000ms")
        if freeze_cfg.get("require_beat_nocontext_300", True):
            ok = ok and _beats(a, nocon, "mean_ret_pts_300000ms")
        if freeze_cfg.get("require_beat_null_60", True):
            ok = ok and _beats(a, null_s, "mean_ret_pts_60000ms")
        if name == "vpoc_dop" and freeze_cfg.get("require_beat_anti_if_vpoc", True):
            ok = ok and _beats(a, anti, "mean_ret_pts_60000ms")
            ok = ok and _beats(a, anti, "mean_ret_pts_300000ms")
        # Lift vs nocontext
        if ok and _fin(a.get("mean_ret_pts_60000ms")) and _fin(nocon.get("mean_ret_pts_60000ms")):
            ok = ok and (
                a["mean_ret_pts_60000ms"] - nocon["mean_ret_pts_60000ms"]
            ) >= lift_60
        if ok and _fin(a.get("mean_ret_pts_300000ms")) and _fin(
            nocon.get("mean_ret_pts_300000ms")
        ):
            ok = ok and (
                a["mean_ret_pts_300000ms"] - nocon["mean_ret_pts_300000ms"]
            ) >= lift_300
        if ok:
            winners.append(name)

    frozen = None
    freeze_basis = "none"
    if primary_name in winners:
        frozen = primary_name
        freeze_basis = "empirical_primary"
    elif winners:
        # Prefer non-dual; stable order from candidates list
        frozen = winners[0]
        freeze_basis = "empirical_competitor"
    elif power_ok:
        # Soft freeze: best @60s among candidates with n≥min_n (descriptive handoff note)
        ranked = []
        for name in candidates:
            a = summaries[name]
            if a.get("n_events", 0) >= min_n and _fin(a.get("mean_ret_pts_60000ms")):
                ranked.append((a["mean_ret_pts_60000ms"], name))
        ranked.sort(reverse=True)
        if ranked:
            frozen = ranked[0][1]
            freeze_basis = "soft_best_60s_under_bars"
    else:
        freeze_basis = "no_freeze_underpowered"

    freeze_spec = None
    if frozen:
        freeze_spec = {
            "source_exp": "EXP-0106",
            "hypothesis": "H104",
            "claim_breach_min_pts": 10.0,
            "claim_breach_max_pts": 20.0,
            "band_pts": 5.0,
            "approach_min_pts": 20.0,
            "entry_mode": "reclaim",
            "age_min_sec": 5.0,
            "age_max_sec": 30.0,
            "cross_window_sec": 300.0,
            "level_step_pts": 100.0,
            "require_dual_sma": frozen == "dual_sma",
            "context_filter": frozen,
            "freeze_basis": freeze_basis,
            "n_context_discovery": counts.get(frozen, 0),
            "summaries_ref": {
                "n": summaries[frozen].get("n_events"),
                "mean_ret_pts_60000ms": summaries[frozen].get("mean_ret_pts_60000ms"),
                "mean_ret_pts_300000ms": summaries[frozen].get("mean_ret_pts_300000ms"),
            },
        }
        (out / "FREEZE_SPEC.json").write_text(
            json.dumps(freeze_spec, indent=2), encoding="utf-8"
        )
        # Handoff to EXP-0105 only on empirical PASS (not soft descriptive)
        if freeze_basis.startswith("empirical"):
            handoff = Path(cfg["results_dir"]) / "EXP-0104" / "FREEZE_SPEC.json"
            handoff.write_text(json.dumps(freeze_spec, indent=2), encoding="utf-8")
            box = Path(cfg["results_dir"]) / "EXP-0105" / "VIRGIN_LOCKBOX.md"
            if box.parent.exists():
                note = (
                    f"\n## EXP-0106 handoff\n\n"
                    f"Context filter frozen: `{frozen}` (basis=`{freeze_basis}`).\n"
                    f"Updated `results/EXP-0104/FREEZE_SPEC.json` — re-run EXP-0105 "
                    f"Stage 0 counts with `context_filter={frozen}`.\n"
                )
                prev = box.read_text(encoding="utf-8") if box.exists() else ""
                if "## EXP-0106 handoff" not in prev:
                    box.write_text(prev + note, encoding="utf-8")
        elif freeze_basis.startswith("soft"):
            # Keep soft candidate in EXP-0106 only; do not overwrite H103 freeze.
            (out / "SOFT_FREEZE_NOTE.md").write_text(
                "\n".join([
                    "# Soft freeze — not promoted to EXP-0105",
                    "",
                    f"Candidate `{frozen}` was best @60s with n≥min but did not "
                    "clear full freeze bars (lift vs nocontext / anti / null).",
                    "H103 FREEZE_SPEC left unchanged (a-priori dual-SMA / prior).",
                    "",
                ]),
                encoding="utf-8",
            )

    report["stages"]["1"] = {"summaries": summaries, "winners": winners}
    report["freeze"] = {
        "context_filter": frozen,
        "basis": freeze_basis,
        "winners": winners,
        "spec": freeze_spec,
    }
    md += [
        "",
        f"Freeze winners (full bars): **{winners or '(none)'}**",
        f"Frozen context_filter: **{frozen or 'NONE'}** (basis=`{freeze_basis}`)",
        "",
    ]

    if freeze_basis.startswith("empirical"):
        report["verdict"] = (
            f"PASS discovery — freeze context_filter={frozen} for EXP-0105; "
            "no ship; virgin validation only"
        )
    elif freeze_basis.startswith("soft"):
        report["verdict"] = (
            f"park / soft-freeze context_filter={frozen} "
            f"(best @60s with n≥{min_n}; did not clear full lift bars) — "
            "descriptive handoff only; do not treat as empirical PASS"
        )
    elif not power_ok:
        report["verdict"] = (
            "reject / park — Stage 0 underpowered on all non-dual candidates "
            "(no retune of breach band)"
        )
    else:
        report["verdict"] = (
            "reject / park — no candidate cleared freeze bars "
            "(discovery; no retune)"
        )

    md += ["## Verdict", "", f"**{report['verdict']}**", ""]
    write_exp_report(out, title="EXP-0106", md_lines=md, report=report)
    if not skip_docs:
        _write_docs(report["verdict"], frozen=frozen, basis=freeze_basis)
    print(report["verdict"], flush=True)
    return report


def _write_docs(verdict: str, *, frozen: str | None, basis: str) -> None:
    hyp_path = Path("docs/HYPOTHESES.md")
    text = hyp_path.read_text(encoding="utf-8")
    if "## H104 —" not in text:
        block = (
            "\n## H104 — WH big-breach context-filter bake-off (replace dual-SMA)\n\n"
            "Follow-up to H102/EXP-0104: dual-SMA zeroed primary keeps. Bake off "
            "ES+NQ dVPOC+DOP align (H91) vs VWAP-side / CD-MA / net30 / SMA50-only "
            "on breach-10–20 reclaim episodes. Freeze one context filter for "
            "EXP-0105 handoff; no ship from this EXP.\n\n"
            "**Test:** EXP-0106 (`research/experiments/EXP-0106.yaml`,\n"
            "`research/whole_hundred/exp_0106_context_filters.py`).\n"
            f"**Result (EXP-0106): {verdict}.**"
            + (f" Frozen context_filter=`{frozen}` (basis=`{basis}`)." if frozen else "")
            + " See `results/EXP-0106/`.\n\n---\n"
        )
        needle = "## Unregistered candidates"
        idx = text.find(needle)
        text = text[:idx] + block + text[idx:] if idx >= 0 else text + block
        hyp_path.write_text(text, encoding="utf-8")
    else:
        idx = text.find("## H104 —")
        ridx = text.find("**Result", idx) if idx >= 0 else -1
        if ridx >= 0:
            line_end = text.find("\n", ridx)
            text = (
                text[:ridx]
                + f"**Result (EXP-0106): {verdict}.**"
                + (
                    f" Frozen context_filter=`{frozen}` (basis=`{basis}`)."
                    if frozen
                    else ""
                )
                + " See `results/EXP-0106/`."
                + text[line_end:]
            )
            hyp_path.write_text(text, encoding="utf-8")

    log = Path("docs/EXPERIMENT_LOG.md")
    lt = log.read_text(encoding="utf-8")
    if "| EXP-0106 |" not in lt:
        row = (
            f"| EXP-0106 | H104 WH context-filter bake-off | "
            f"ran — **{verdict.split('—')[0].strip()}** | "
            f"EXP-0104 reclaim discovery | {verdict}; see notes |\n"
        )
        for anchor in ("| EXP-0105 |", "| EXP-0104 |"):
            aidx = lt.find(anchor)
            if aidx >= 0:
                nl = lt.find("\n", aidx)
                lt = lt[: nl + 1] + row + lt[nl + 1 :]
                break
    note_h = "### 2026-11-19 — EXP-0106 WH context-filter bake-off (H104)"
    if note_h not in lt:
        lt += (
            f"\n{note_h}\n\n"
            f"- Verdict: **{verdict}**\n"
            f"- Frozen context_filter: `{frozen}` (basis=`{basis}`)\n"
            f"- Results: `results/EXP-0106/`.\n"
            f"- Runner: `python -m research.whole_hundred.exp_0106_context_filters`.\n"
        )
    log.write_text(lt, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-docs", action="store_true")
    args = ap.parse_args()
    run(skip_docs=args.skip_docs)


if __name__ == "__main__":
    main()
