"""Build LST features CSV for EXP-0103 Stage-0 completion (Phase 0).

Writes results/EXP-0103/lst_features.csv then can be passed as --lst-features.

  python -m research.whole_hundred.build_lst_features
  python -m research.whole_hundred.build_lst_features --max-sessions 10
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

from research.config import load_config
from research.correlated import cfade_family as F
from research.momentum_slice.holdout import build_features, fade_label, write_csv
from research.momentum_slice.rules import enrich, is_momentum_v1, is_pc_v1
from research.momentum_slice.scan import scan_session
from research.run_cfade_all_months import _sid_chrono_key
from research.whole_hundred.exp_0103_whole_hundred import VIRGIN_SET


def _has_depth(pq: Path, sid: str) -> bool:
    p = pq / f"session_id={sid}" / "depth.parquet"
    return p.exists() and p.stat().st_size > 0


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-sessions", type=int, default=None)
    ap.add_argument(
        "--out",
        type=str,
        default="results/EXP-0103/lst_features.csv",
    )
    args = ap.parse_args()
    cfg = load_config()
    pq = Path(cfg["parquet_dir"])
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    sessions = sorted(
        [s for s in F.clean_sessions(pq) if s not in VIRGIN_SET and _has_depth(pq, s)],
        key=_sid_chrono_key,
    )
    if args.max_sessions:
        sessions = sessions[: args.max_sessions]

    print(f"[LST build] sessions={len(sessions)} → {out}", flush=True)
    all_feat = []
    for i, sid in enumerate(sessions, 1):
        print(f"[{i}/{len(sessions)}] {sid}", flush=True)
        try:
            cands = scan_session(cfg, sid)
            feats, _ = build_features(cfg, sid, cands) if cands else ([], [])
            all_feat += feats
            print(
                f"  cand={len(cands)} feat={len(feats)} "
                f"mom={sum(1 for r in feats if is_momentum_v1(enrich(r)))} "
                f"pc={sum(1 for r in feats if is_pc_v1(enrich(r)))}",
                flush=True,
            )
        except Exception as e:
            print(f"  ERROR {type(e).__name__}: {e}", flush=True)
    if all_feat:
        fade_label(cfg, all_feat)
    write_csv(out, all_feat)
    mom = sum(1 for r in all_feat if is_momentum_v1(enrich(r)))
    pc = sum(1 for r in all_feat if is_pc_v1(enrich(r)))
    print(f"wrote {out} n={len(all_feat)} mom={mom} pc={pc}", flush=True)


if __name__ == "__main__":
    main()
