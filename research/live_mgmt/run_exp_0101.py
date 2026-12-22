"""
Orchestrate EXP-0101 stages.

Usage:
  python -m research.live_mgmt.run_exp_0101 --stage 0
  python -m research.live_mgmt.run_exp_0101 --stage all
  python -m research.live_mgmt.run_exp_0101 --stage 5 --freeze-policy P1
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import yaml

from research.live_mgmt.paths import RESULTS_DIR, ensure_dirs


def stage0():
    from research.live_mgmt.audit_alignment import run as audit_run

    return audit_run()


def stage3(max_trades=None):
    from research.live_mgmt.extract_features import run as extract_run

    return extract_run(max_trades=max_trades)


def stage4(slip=1.0):
    from research.live_mgmt.run_policies import run as pol_run

    return pol_run(slip_ticks=slip)


def stage5(freeze_policy: str | None = None, run_oos: bool = False, include_forward: bool = False):
    from research.live_mgmt import analyse as A

    ensure_dirs()
    df = A.load_policy_results(include_forward=False)
    board = A.is_leaderboard(df)
    board_path = RESULTS_DIR / "is_leaderboard.csv"
    board.to_csv(board_path, index=False)
    print(board.to_string(index=False))

    oos_eval = None
    if freeze_policy:
        A.freeze_policy(freeze_policy)
        print(f"Frozen policy: {freeze_policy}")
    if run_oos:
        # Read frozen from yaml
        exp_path = Path(__file__).resolve().parents[1] / "experiments" / "EXP-0101.yaml"
        with open(exp_path, encoding="utf-8") as f:
            exp = yaml.safe_load(f)
        frozen = exp.get("frozen") or {}
        pol = freeze_policy or frozen.get("policy")
        if not pol:
            raise SystemExit("No frozen policy — pass --freeze-policy or freeze first")
        oos_eval = A.evaluate_oos(df, pol)
        (RESULTS_DIR / "oos_eval.json").write_text(
            json.dumps(oos_eval, indent=2, default=str), encoding="utf-8"
        )
        print(json.dumps(oos_eval["checks"], indent=2))
        print("OOS passed:", oos_eval["passed"])
        if oos_eval["passed"] and include_forward:
            dff = A.load_policy_results(include_forward=True)
            fwd = A.compare_to_baseline(dff, pol, "FORWARD")
            (RESULTS_DIR / "forward_eval.json").write_text(
                json.dumps(fwd, indent=2, default=str), encoding="utf-8"
            )
            print("FORWARD (post-pass only):", json.dumps(fwd, default=str))
    summary = A.write_summary(board, oos_eval)
    return {"board": str(board_path), "summary": str(summary), "oos": oos_eval}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="EXP-0101 runner")
    p.add_argument(
        "--stage",
        default="all",
        help="0|3|4|5|all (1=import already done; 2=alignment is stage0)",
    )
    p.add_argument("--max-trades", type=int, default=None)
    p.add_argument("--slip-ticks", type=float, default=1.0)
    p.add_argument("--freeze-policy", default=None)
    p.add_argument("--run-oos", action="store_true")
    p.add_argument("--include-forward", action="store_true")
    args = p.parse_args(argv)

    ensure_dirs()
    stage = args.stage.lower()
    if stage in ("0", "all"):
        print("=== Stage 0 alignment ===")
        stage0()
    if stage in ("3", "all"):
        print("=== Stage 3 features ===")
        stage3(max_trades=args.max_trades)
    if stage in ("4", "all"):
        print("=== Stage 4 policies ===")
        stage4(slip=args.slip_ticks)
    if stage in ("5", "all"):
        print("=== Stage 5 IS / OOS ===")
        # On --stage all: analyse IS only; freeze+OOS requires explicit flags
        stage5(
            freeze_policy=args.freeze_policy,
            run_oos=args.run_oos,
            include_forward=args.include_forward,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
