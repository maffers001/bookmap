"""EXP-0104 / H102 — Standalone whole-hundred claim→trap episode study.

Discovery only (seen sessions excluding virgin holdout). Freezes ONE
tradable definition for EXP-0105. No ship.

Usage:
  python -m research.whole_hundred.exp_0104_episodes
  python -m research.whole_hundred.exp_0104_episodes --max-sessions 5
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
from research.correlated import cfade_family as F
from research.correlated import harness as H
from research.features.whole_hundred_episodes import (
    EpisodeConfig,
    annotate_confluence,
    detect_episodes,
    episodes_to_events,
)
from research.irt_lvn.load_irt import default_irt_paths, load_irt_csv
from research.irt_lvn.study_es_intraday_lvn_large import _session_irt
from research.mat_context.report import write_exp_report
from research.run_cfade_all_months import _sid_chrono_key

HORIZONS = [10_000, 60_000, 300_000]
TARGETS = [5.0, 10.0, 20.0]


def _load_exp() -> dict:
    path = Path(__file__).resolve().parents[1] / "experiments" / "EXP-0104.yaml"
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


def _irt_levels_asof(bars, stamp_ns: int) -> list[float]:
    if bars is None or len(bars.ts_ns) == 0:
        return []
    from research.irt_lvn.events import _asof_idx

    i = _asof_idx(bars.ts_ns, int(stamp_ns))
    if i < 0:
        return []
    out = []
    for arr in (bars.lvn2, bars.lvn3, bars.hvn1, bars.hvn2, bars.hvn3, bars.dop, bars.dvpoc):
        v = float(arr[i]) if i < len(arr) else 0.0
        if v != 0.0:
            out.append(v)
    return out


def _filter_flag(ev: pa.Table, col: str) -> pa.Table:
    if ev.num_rows == 0 or col not in ev.column_names:
        return pa.table({})
    mk = ev.column(col).to_numpy().astype(np.int8) == 1
    return ev.take(np.where(mk)[0]) if mk.any() else pa.table({})


def run(*, max_sessions: int | None = None, skip_docs: bool = False) -> dict:
    cfg = load_config()
    exp = _load_exp()
    pq_dir = Path(cfg["parquet_dir"])
    out = Path(cfg["results_dir"]) / "EXP-0104"
    out.mkdir(parents=True, exist_ok=True)
    kill_cfg = dict(exp.get("kill") or {})
    seed = int(exp.get("placebo_seed", 104))
    virgin = set(exp.get("virgin_holdout") or [])
    primary = dict(exp.get("primary") or {})
    ep_cfg = EpisodeConfig(
        approach_min_pts=float(primary.get("approach_min_pts", 20)),
        claim_breach_min_pts=float(primary.get("claim_breach_min_pts", 10)),
        claim_breach_max_pts=float(primary.get("claim_breach_max_pts", 20)),
        band_pts=float(primary.get("band_pts", 5)),
        require_dual_sma=bool(primary.get("require_dual_sma", True)),
        level_step_pts=float(primary.get("level_step_pts", 100)),
    )
    entry_modes = list(exp.get("entry_modes_compare") or ["reclaim"])
    freeze_cfg = dict(exp.get("freeze_criteria") or {})

    sessions = [s for s in F.clean_sessions(pq_dir) if s not in virgin]
    chrono = sorted(sessions, key=_sid_chrono_key)
    if max_sessions:
        chrono = chrono[:max_sessions]

    print(f"[EXP-0104] discovery sessions={len(chrono)} (virgin held out)", flush=True)

    irt_paths = default_irt_paths(ROOT)
    irt_nq = load_irt_csv(irt_paths["NQ"])

    # Collect episodes per session
    mode_tables: dict[str, list[pa.Table]] = {m: [] for m in entry_modes}
    mode_tables["still_beyond"] = []
    mode_tables["placebo_reclaim"] = []
    pairs: dict[str, H.Pair] = {}
    n_eps_total = 0
    n_primary_reclaim = 0

    for i, sid in enumerate(chrono):
        pair = H.load_pair(pq_dir, sid)
        if pair is None:
            continue
        pairs[sid] = pair
        eps = detect_episodes(pair.nq, cfg=ep_cfg, placebo=False)
        eps50 = detect_episodes(pair.nq, cfg=ep_cfg, placebo=True)
        n_eps_total += len(eps)

        nq_bars, _ = _session_irt(irt_nq, sid, pq_dir, "NQ")

        for mode in entry_modes:
            ev = episodes_to_events(
                eps, pair.nq, cfg=ep_cfg, entry_mode=mode, vwap_from_ns=pair.vwap_from_ns
            )
            if ev.num_rows:
                # Confluence vs as-of IRT at stamp
                levels_per = []
                conf = np.zeros(ev.num_rows, dtype=np.int8)
                stamps = ev.column("event_ts_ns").to_numpy()
                Ls = ev.column("wh_level").to_numpy()
                for j in range(ev.num_rows):
                    lv = _irt_levels_asof(nq_bars, int(stamps[j]))
                    if lv and abs(min(lv, key=lambda x: abs(x - Ls[j])) - Ls[j]) <= 5.0:
                        conf[j] = 1
                if "wh_irt_confluence" in ev.column_names:
                    ev = ev.drop("wh_irt_confluence")
                ev = ev.append_column("wh_irt_confluence", pa.array(conf, type=pa.int8()))
                ev = ev.append_column("session_id", pa.array([sid] * ev.num_rows))
                mode_tables[mode].append(ev)
                if mode == "reclaim":
                    n_primary_reclaim += int(ev.column("wh_keep_primary").to_numpy().sum())

        # Still-beyond twin
        sb = episodes_to_events(
            eps, pair.nq, cfg=ep_cfg, entry_mode="still_beyond_peak",
            vwap_from_ns=pair.vwap_from_ns,
        )
        if sb.num_rows:
            sb = sb.append_column("session_id", pa.array([sid] * sb.num_rows))
            mode_tables["still_beyond"].append(sb)

        # Placebo half-hundred reclaim
        pl = episodes_to_events(
            eps50, pair.nq, cfg=ep_cfg, entry_mode="reclaim",
            vwap_from_ns=pair.vwap_from_ns,
        )
        if pl.num_rows:
            pl = pl.append_column("session_id", pa.array([sid] * pl.num_rows))
            mode_tables["placebo_reclaim"].append(pl)

        print(
            f"  [{i+1}/{len(chrono)}] {sid}: eps={len(eps)} eps50={len(eps50)} "
            f"reclaim_primary≈{n_primary_reclaim}",
            flush=True,
        )

    ann = {k: _concat(v) for k, v in mode_tables.items()}
    if ann.get("reclaim") is not None and ann["reclaim"].num_rows:
        pq.write_table(ann["reclaim"], out / "events_reclaim.parquet", compression="zstd")

    report: dict = {
        "status": "ok", "experiment": "EXP-0104", "hypothesis": "H102",
        "n_sessions": len(pairs), "n_episodes": n_eps_total,
        "stages": {}, "freeze": {},
    }
    md = [
        "# EXP-0104 — Standalone whole-hundred claim→trap (H102)",
        "",
        "Discovery only. Primary claim breach **[10, 20]** pts, dual-SMA trend, "
        "reclaim entry. Virgin holdout excluded.",
        f"Sessions: **{len(pairs)}** · raw episodes: **{n_eps_total}**",
        "",
    ]

    # Stage 0 power (informational — never retune; always continue to freeze path)
    min_ep = int(kill_cfg.get("min_primary_episodes", 50))
    n_prim = 0
    if ann["reclaim"].num_rows:
        n_prim = int(ann["reclaim"].column("wh_keep_primary").to_numpy().sum())
    # Also count breach 10–20 reclaim without dual-SMA (power audit)
    n_breach_reclaim = 0
    if ann["reclaim"].num_rows and "wh_breach_band" in ann["reclaim"].column_names:
        bb = ann["reclaim"].column("wh_breach_band").to_numpy()
        n_breach_reclaim = int((bb == "breach_10_20").sum())
    power_ok = n_prim >= min_ep
    report["stages"]["0"] = {
        "n_episodes": n_eps_total,
        "n_primary_reclaim": n_prim,
        "n_breach_10_20_reclaim": n_breach_reclaim,
        "power_ok": power_ok,
        "eps_per_session": n_eps_total / max(len(pairs), 1),
        "primary_per_session": n_prim / max(len(pairs), 1),
    }
    md += [
        "## Stage 0 — power",
        "",
        f"Raw episodes: **{n_eps_total}** "
        f"({n_eps_total / max(len(pairs), 1):.2f}/session)",
        f"Breach 10–20 reclaim (any trend): **{n_breach_reclaim}**",
        f"Primary keep (reclaim, breach 10–20, dual-SMA, in-band): **{n_prim}** "
        f"({n_prim / max(len(pairs), 1):.3f}/session)",
        f"Power: **{'PASS' if power_ok else 'FAIL / underpowered'}** (min {min_ep})",
        "",
        "Underpowered discovery still freezes the a-priori definition for "
        "EXP-0105 virgin accumulation — no retune of breach band.",
        "",
    ]

    # Stage 1 — compare entry modes + twins (descriptive even if underpowered)
    print("[EXP-0104] Stage 1…", flush=True)
    lift_60 = float(kill_cfg.get("stage1_lift_60s_pts", 1.0))
    lift_300 = float(kill_cfg.get("stage1_lift_300s_pts", 2.0))

    def _label_set(tbl: pa.Table, flag: str | None = None) -> list[pa.Table]:
        parts = []
        if tbl.num_rows == 0:
            return parts
        use = _filter_flag(tbl, flag) if flag else tbl
        if use.num_rows == 0:
            return parts
        for sid, pair in pairs.items():
            mask = np.array([use.column("session_id")[j].as_py() == sid for j in range(use.num_rows)])
            if not mask.any():
                continue
            sub = use.take(np.where(mask)[0])
            lab = H.label_in_points(sub, pair, HORIZONS, TARGETS)
            if lab.num_rows:
                parts.append(lab)
        return parts

    summaries: dict = {}
    md += [
        "## Stage 1 — entry modes + twins",
        "",
        "| set | n | hit5 | hit10 | @10s | @60s | @300s | MFE | MAE |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    # Primary keeps per entry mode
    for mode in entry_modes:
        s = H.summarize(_label_set(ann[mode], "wh_keep_primary"), HORIZONS, TARGETS)
        summaries[f"primary_{mode}"] = s
        _row(md, f"primary_{mode}", s)
    # Twins on reclaim table
    for name, flag in (("touch", "wh_keep_touch"), ("all_reclaim", None)):
        s = H.summarize(_label_set(ann["reclaim"], flag), HORIZONS, TARGETS)
        summaries[name] = s
        _row(md, name, s)
    s = H.summarize(_label_set(ann["still_beyond"], "wh_keep_still"), HORIZONS, TARGETS)
    summaries["still_beyond"] = s
    _row(md, "still_beyond", s)
    s = H.summarize(_label_set(ann["placebo_reclaim"], "wh_keep_primary"), HORIZONS, TARGETS)
    summaries["placebo"] = s
    _row(md, "placebo", s)
    # Null
    null_parts = []
    rng = np.random.default_rng(seed)
    n_prim_for_null = n_prim if n_prim else 1
    for sid, pair in pairs.items():
        n = max(n_prim_for_null // max(len(pairs), 1), 1)
        nul = H.null_events(pair, n, seed=seed + hash(sid) % 10_000)
        if nul.num_rows:
            # Assign fade sides randomly ±1
            sides = rng.choice([-1, 1], size=nul.num_rows)
            nul = nul.drop("side").append_column("side", pa.array(sides.astype(np.int8)))
            lab = H.label_in_points(nul, pair, HORIZONS, TARGETS)
            if lab.num_rows:
                null_parts.append(lab)
    summaries["null"] = H.summarize(null_parts, HORIZONS, TARGETS)
    _row(md, "null", summaries["null"])

    # Descriptive strata on reclaim primary
    md += ["", "### Descriptive strata (reclaim primary)", ""]
    prim_tbl = _filter_flag(ann["reclaim"], "wh_keep_primary")
    if prim_tbl.num_rows:
        dist = prim_tbl.column("wh_dist").to_numpy()
        for lo, hi in ((0, 2), (2, 5.01)):
            mk = (dist >= lo) & (dist < hi)
            if not mk.any():
                continue
            sub = prim_tbl.take(np.where(mk)[0])
            s = H.summarize(_label_set(sub, None), HORIZONS, TARGETS)
            summaries[f"dist_{lo}_{hi}"] = s
            _row(md, f"dist_{lo}_{hi}", s)
        if "wh_irt_confluence" in prim_tbl.column_names:
            for flag, lab in ((1, "confluence"), (0, "no_confluence")):
                mk = prim_tbl.column("wh_irt_confluence").to_numpy() == flag
                if not mk.any():
                    continue
                sub = prim_tbl.take(np.where(mk)[0])
                s = H.summarize(_label_set(sub, None), HORIZONS, TARGETS)
                summaries[lab] = s
                _row(md, lab, s)
        if "wh_is_first_touch" in prim_tbl.column_names:
            for flag, lab in ((1, "first_touch"), (0, "repeat_touch")):
                mk = prim_tbl.column("wh_is_first_touch").to_numpy() == flag
                if not mk.any():
                    continue
                sub = prim_tbl.take(np.where(mk)[0])
                s = H.summarize(_label_set(sub, None), HORIZONS, TARGETS)
                summaries[lab] = s
                _row(md, lab, s)

    # Freeze selection
    still = summaries["still_beyond"]
    placebo = summaries["placebo"]

    def _fin(x):
        return x is not None and np.isfinite(x)

    def _beats(a, b, key):
        return _fin(a.get(key)) and _fin(b.get(key)) and a[key] > b[key]

    winners = []
    for mode in entry_modes:
        a = summaries[f"primary_{mode}"]
        ok = True
        if freeze_cfg.get("require_beat_still_60", True):
            ok = ok and _beats(a, still, "mean_ret_pts_60000ms")
        if freeze_cfg.get("require_beat_still_300", True):
            ok = ok and _beats(a, still, "mean_ret_pts_300000ms")
        if freeze_cfg.get("require_beat_placebo_60", True):
            ok = ok and _beats(a, placebo, "mean_ret_pts_60000ms")
        if freeze_cfg.get("require_beat_placebo_300", True):
            ok = ok and _beats(a, placebo, "mean_ret_pts_300000ms")
        min_n = int(freeze_cfg.get("min_primary_n", 50))
        ok = ok and a.get("n_events", 0) >= min_n
        # Also require lift vs still
        if ok and _fin(a.get("mean_ret_pts_60000ms")) and _fin(still.get("mean_ret_pts_60000ms")):
            ok = ok and (a["mean_ret_pts_60000ms"] - still["mean_ret_pts_60000ms"]) >= lift_60
        if ok and _fin(a.get("mean_ret_pts_300000ms")) and _fin(still.get("mean_ret_pts_300000ms")):
            ok = ok and (a["mean_ret_pts_300000ms"] - still["mean_ret_pts_300000ms"]) >= lift_300
        if ok:
            winners.append(mode)

    # Tie → reclaim (simplest). If empirical freeze fails / underpowered,
    # still freeze the a-priori expected core for EXP-0105 virgin wait.
    frozen_mode = None
    freeze_basis = "empirical"
    if "reclaim" in winners:
        frozen_mode = "reclaim"
    elif winners:
        frozen_mode = winners[0]
    else:
        frozen_mode = str(primary.get("entry_mode", "reclaim"))
        freeze_basis = (
            "a_priori_underpowered" if not power_ok else "a_priori_no_winner"
        )

    freeze_spec = {
        "claim_breach_min_pts": ep_cfg.claim_breach_min_pts,
        "claim_breach_max_pts": ep_cfg.claim_breach_max_pts,
        "band_pts": ep_cfg.band_pts,
        "require_dual_sma": ep_cfg.require_dual_sma,
        "approach_min_pts": ep_cfg.approach_min_pts,
        "entry_mode": frozen_mode,
        "age_min_sec": float(freeze_cfg.get("age_min_sec", 5.0)),
        "age_max_sec": float(freeze_cfg.get("age_max_sec", 30.0)),
        "cross_window_sec": float(freeze_cfg.get("cross_window_sec", 300.0)),
        "level_step_pts": ep_cfg.level_step_pts,
        "freeze_basis": freeze_basis,
        "n_primary_discovery": n_prim,
        "power_ok": power_ok,
    }

    report["stages"]["1"] = {"summaries": summaries, "winners": winners}
    report["freeze"] = {
        "entry_mode": frozen_mode,
        "winners": winners,
        "basis": freeze_basis,
        "spec": freeze_spec,
    }
    md += [
        "",
        f"Freeze candidates (beat still+placebo @60/@300, n≥{freeze_cfg.get('min_primary_n', 50)}): "
        f"**{winners or '(none)'}**",
        f"Frozen entry_mode: **{frozen_mode}** (basis=`{freeze_basis}`)",
        "",
    ]

    freeze_path = out / "FREEZE_SPEC.json"
    freeze_path.write_text(json.dumps(freeze_spec, indent=2), encoding="utf-8")

    if freeze_basis == "empirical":
        report["verdict"] = (
            f"PASS discovery — freeze entry_mode={frozen_mode} for EXP-0105; "
            "no ship; virgin validation only"
        )
    elif not power_ok:
        report["verdict"] = (
            f"park / underpowered discovery — a-priori freeze "
            f"entry_mode={frozen_mode} written for EXP-0105 virgin "
            f"accumulation (n_primary={n_prim}<{min_ep}; no retune)"
        )
    else:
        report["verdict"] = (
            f"park — no entry_mode cleared empirical freeze bars; "
            f"a-priori freeze entry_mode={frozen_mode} written for "
            "EXP-0105 virgin wait (no retune of breach band)"
        )

    md += ["## Verdict", "", f"**{report['verdict']}**", ""]
    write_exp_report(out, title="EXP-0104", md_lines=md, report=report)
    if not skip_docs:
        _write_docs(report["verdict"], frozen=frozen_mode)
    print(report["verdict"], flush=True)
    return report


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


def _write_docs(verdict: str, frozen: str | None) -> None:
    hyp_path = Path("docs/HYPOTHESES.md")
    text = hyp_path.read_text(encoding="utf-8")
    if "## H102 —" not in text:
        block = (
            "\n## H102 — Standalone whole-hundred claim→trap (big breach 10–20)\n\n"
            "Follow-up to H101/EXP-0103. Standalone NQ episodes: approach ≥20 pts "
            "into arithmetic hundred L, claim breach in [10, 20] pts, reclaim to "
            "origin side. Primary trend = SMA50 ∧ SMA100. Discovery freeze for "
            "EXP-0105 host filter; no ship from this EXP.\n\n"
            "**Test:** EXP-0104 (`research/experiments/EXP-0104.yaml`,\n"
            "`research/features/whole_hundred_episodes.py`,\n"
            "`research/whole_hundred/exp_0104_episodes.py`).\n"
            f"**Result (EXP-0104): {verdict}.**"
            + (f" Frozen entry_mode=`{frozen}`." if frozen else "")
            + " See `results/EXP-0104/`.\n\n---\n"
        )
        # Insert before Unregistered
        needle = "## Unregistered candidates"
        idx = text.find(needle)
        if idx >= 0:
            text = text[:idx] + block + text[idx:]
        else:
            text = text + block
        hyp_path.write_text(text, encoding="utf-8")
    else:
        pending = "**Result:** pending"
        # update if pending exists under H102
        idx = text.find("## H102 —")
        if idx >= 0:
            ridx = text.find("**Result:", idx)
            end = text.find("\n## ", idx + 5)
            if ridx < 0 or (end > 0 and ridx > end):
                # insert result before next section
                pass
            else:
                # replace existing result line
                line_end = text.find("\n", ridx)
                text = (
                    text[:ridx]
                    + f"**Result (EXP-0104): {verdict}.**"
                    + (f" Frozen entry_mode=`{frozen}`." if frozen else "")
                    + " See `results/EXP-0104/`."
                    + text[line_end:]
                )
                hyp_path.write_text(text, encoding="utf-8")

    log = Path("docs/EXPERIMENT_LOG.md")
    lt = log.read_text(encoding="utf-8")
    row = (
        f"| EXP-0104 | H102 Standalone WH claim→trap (breach 10–20) | "
        f"ran — **{verdict.split('—')[0].strip()}** | "
        f"clean discovery excl. virgin holdout | {verdict}; see notes |"
    )
    if "| EXP-0104 |" not in lt:
        # insert after EXP-0103 row
        anchor = "| EXP-0103 |"
        aidx = lt.find(anchor)
        if aidx >= 0:
            nl = lt.find("\n", aidx)
            lt = lt[: nl + 1] + row + "\n" + lt[nl + 1 :]
        else:
            lt = lt + "\n" + row + "\n"
    note_h = "### 2026-11-19 — EXP-0104 standalone WH claim→trap (H102)"
    note = (
        f"\n{note_h}\n\n"
        f"- Verdict: **{verdict}**\n"
        f"- Frozen entry_mode: `{frozen}`\n"
        f"- Results: `results/EXP-0104/`.\n"
        f"- Runner: `python -m research.whole_hundred.exp_0104_episodes`.\n"
    )
    if note_h not in lt:
        reg = "### 2026-11-19 — EXP-0103 whole-hundred trapped-reclaim (H101)"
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
    ap.add_argument("--skip-docs", action="store_true")
    args = ap.parse_args()
    run(max_sessions=args.max_sessions, skip_docs=args.skip_docs)


if __name__ == "__main__":
    main()
