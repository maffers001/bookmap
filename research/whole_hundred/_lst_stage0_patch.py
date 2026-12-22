"""One-shot LST Stage 0 patch for EXP-0103 (semi-virgin; cannot rescue H101)."""
from __future__ import annotations

import json
from pathlib import Path

import pyarrow as pa

from research.config import load_config
from research.correlated import cfade_family as F
from research.correlated import harness as H
from research.features.whole_hundred import (
    WholeHundredConfig,
    annotate_whole_hundred,
    filter_keep,
)
from research.run_cfade_all_months import _sid_chrono_key
from research.whole_hundred.exp_0103_whole_hundred import (
    VIRGIN_SET,
    _load_exp,
    _load_lst_features,
    _sim_host,
)


def main() -> None:
    cfg = load_config()
    exp = _load_exp()
    pq = Path(cfg["parquet_dir"])
    out = Path(cfg["results_dir"]) / "EXP-0103"
    lst = _load_lst_features(out / "lst_features.csv")
    wh = WholeHundredConfig(
        band_pts=float(exp["primary"]["band_pts"]),
        breach_max_pts=float(exp["primary"]["breach_max_pts"]),
        cross_window_sec=float(exp["primary"]["cross_window_sec"]),
        wire_cd_ma=True,
    )
    sessions = [s for s in F.clean_sessions(pq) if s not in VIRGIN_SET]
    chrono = sorted(sessions, key=_sid_chrono_key)
    kill = dict(exp.get("kill") or {})
    min_sig = int(kill.get("min_primary_signals", 50))
    min_tr = int(kill.get("min_resim_trades", 20))
    results: dict = {}
    for host in ("lst_mom", "lst_pc"):
        parts: list[pa.Table] = []
        n_trades = 0
        for sid in chrono:
            raw = lst.get(host, {}).get(sid)
            if raw is None or raw.num_rows == 0:
                continue
            pair = H.load_pair(pq, sid)
            if pair is None:
                continue
            ann = annotate_whole_hundred(
                raw, pair.nq, cfg=wh, vwap_from_ns=pair.vwap_from_ns
            )
            ann = ann.append_column("session_id", pa.array([sid] * ann.num_rows))
            parts.append(ann)
            kept = filter_keep(ann, "wh_keep_A")
            if kept.num_rows:
                n_trades += _sim_host(host, sid, pair, kept).n
        if parts:
            cols = set(parts[0].column_names)
            for p in parts[1:]:
                cols &= set(p.column_names)
            keep = [c for c in parts[0].column_names if c in cols]
            ann = pa.concat_tables(
                [p.select(keep) for p in parts], promote_options="default"
            )
        else:
            ann = pa.table({})
        n = ann.num_rows
        n_a = int(ann.column("wh_keep_A").to_numpy().sum()) if n else 0
        n_b = int(ann.column("wh_keep_B").to_numpy().sum()) if n else 0
        n_c = int(ann.column("wh_keep_C").to_numpy().sum()) if n else 0
        n_d = int(ann.column("wh_keep_D").to_numpy().sum()) if n else 0
        n_a50 = (
            int(ann.column("wh50_keep_A").to_numpy().sum())
            if n and "wh50_keep_A" in ann.column_names
            else 0
        )
        power = n_a >= min_sig and n_trades >= min_tr
        if n == 0:
            reason = "no LST features"
        elif power:
            reason = "PASS"
        else:
            reason = f"underpowered A={n_a} trades={n_trades}"
        results[host] = {
            "n": n,
            "n_A": n_a,
            "n_B": n_b,
            "n_C": n_c,
            "n_D": n_d,
            "n_A50": n_a50,
            "n_A_trades": n_trades,
            "power_ok": power,
            "reason": reason,
            "semi_virgin_note": (
                "LST calendar features; Stage 0 only; cannot rescue H101"
            ),
        }
        print(host, results[host], flush=True)

    rep_path = out / "report.json"
    rep = json.loads(rep_path.read_text(encoding="utf-8"))
    hosts = rep.setdefault("stages", {}).setdefault("0", {}).setdefault("hosts", {})
    hosts.update(results)
    rep["lst_stage0"] = {
        "source": str(out / "lst_features.csv"),
        "hosts": results,
        "note": "semi-virgin LST Stage 0; cannot rescue H101",
    }
    rep_path.write_text(json.dumps(rep, indent=2), encoding="utf-8")

    rows = [
        "",
        "## LST Stage 0 follow-up (semi-virgin)",
        "",
        "| host | n | A | B | C | D | A50 | A trades | power |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for h, r in results.items():
        rows.append(
            f"| {h} | {r['n']} | {r['n_A']} | {r['n_B']} | {r['n_C']} | "
            f"{r['n_D']} | {r['n_A50']} | {r['n_A_trades']} | {r['reason']} |"
        )
    rows += ["", "Cannot rescue H101. Discovery verdict unchanged.", ""]
    sm = out / "summary.md"
    prev = sm.read_text(encoding="utf-8") if sm.exists() else ""
    if "## LST Stage 0 follow-up" not in prev:
        sm.write_text(prev + "\n".join(rows), encoding="utf-8")
    print("updated EXP-0103 LST Stage 0", flush=True)


if __name__ == "__main__":
    main()
