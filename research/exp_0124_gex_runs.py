"""EXP-0124: fresh-session eligibility for the low-GEX breakout run test.

Outcomes stay sealed until both GEX regimes have the frozen day count.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import yaml

from research.config import ROOT, load_config
from research.features.gex import fetch_gex, session_gex_features
from research.features.vix import sid_to_date

SPEC = yaml.safe_load((Path(__file__).parent / "experiments" / "EXP-0124.yaml").read_text("utf8"))
OUT = ROOT / "results" / "EXP-0124"
CUTOFF = date(2026, 11, 13)


def fresh_sessions(parquet_dir: Path) -> list[str]:
    found = []
    for path in parquet_dir.glob("session_id=*"):
        sid = path.name.split("=", 1)[1]
        if len(sid) != 6 or not sid.isdigit() or sid in SPEC["not_fresh"]:
            continue
        if sid_to_date(sid) <= CUTOFF:
            continue
        trades = path / "trades.parquet"
        depth = path / "depth.parquet"
        if trades.is_file() and depth.is_file() and trades.stat().st_size and depth.stat().st_size:
            found.append(sid)
    return sorted(found, key=sid_to_date)


def coverage():
    cache = ROOT / SPEC["gex"]["source"]
    digest = hashlib.sha256(cache.read_bytes()).hexdigest()
    if digest != SPEC["gex"]["expected_sha256"]:
        raise ValueError("GEX cache hash differs from the frozen EXP-0124 snapshot")
    series = fetch_gex(cache_path=cache, force=False)
    sessions = fresh_sessions(Path(load_config()["parquet_dir"]))
    labels = []
    for sid in sessions:
        row = session_gex_features(series, sid)
        labels.append({
            "sid": sid,
            "session_date": row["session_date"],
            "gex_date": row["gex_date"],
            "usable": int(row["usable"]),
            "reason": row["reason"],
            "low": bool(row["usable"] and row["low_tercile"] == 1.0),
        })
    usable = [r for r in labels if r["usable"]]
    low_days = sum(r["low"] for r in usable)
    other_days = len(usable) - low_days
    need = int(SPEC["power"]["required_days_per_regime"])
    ready = low_days >= need and other_days >= need
    summary = {
        "fresh_sessions": len(sessions),
        "usable_labels": len(usable),
        "low_days": low_days,
        "other_days": other_days,
        "required_days_per_regime": need,
        "outcomes_read": False,
        "decision": "run_once" if ready else "wait_for_data",
        "gex_sha256": digest,
        "labels": labels,
    }
    if ready:
        raise RuntimeError("fresh sample reached the frozen day count; run the sealed outcome test")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "coverage.json").write_text(json.dumps(summary, indent=2), "utf8")
    print(json.dumps({k: summary[k] for k in summary if k != "labels"}, indent=2))
    return summary


if __name__ == "__main__":
    coverage()
