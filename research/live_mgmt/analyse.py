"""
IS analysis, freeze helper, OOS evaluation for EXP-0101.

Does NOT read FORWARD outcomes until explicitly requested after a freeze.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
import yaml

from research.live_mgmt.paths import RESULTS_DIR, ensure_dirs, policy_results_parquet

EXP_YAML = Path(__file__).resolve().parents[1] / "experiments" / "EXP-0101.yaml"


def load_policy_results(include_forward: bool = False) -> pd.DataFrame:
    df = pd.read_parquet(policy_results_parquet())
    if not include_forward:
        df = df[df["split"] != "FORWARD"].copy()
    return df


def summarise_policy(df: pd.DataFrame, policy: str, split: str) -> dict:
    sub = df[(df["policy"] == policy) & (df["split"] == split)]
    if sub.empty:
        return {"policy": policy, "split": split, "n": 0}
    # Day-clustered: mean of daily means for expectancy CI-ish
    daily = sub.groupby("entry_date")["pnl_pts_net"].mean()
    return {
        "policy": policy,
        "split": split,
        "n": int(len(sub)),
        "n_days": int(sub["entry_date"].nunique()),
        "avg_net": float(sub["pnl_pts_net"].mean()),
        "avg_gross": float(sub["pnl_pts_gross"].mean()),
        "median_net": float(sub["pnl_pts_net"].median()),
        "total_net": float(sub["pnl_pts_net"].sum()),
        "tp_rate": float(sub["hit_tp"].mean()),
        "sl_rate": float(sub["hit_sl"].mean()),
        "avg_mfe": float(sub["mfe"].mean()),
        "avg_mae": float(sub["mae"].mean()),
        "max_loss": float(sub["pnl_pts_net"].min()),
        "avg_r": float(
            (sub["pnl_pts_net"] / sub["sl_used"].replace(0, np.nan)).mean()
        ),
        "daily_avg_mean": float(daily.mean()) if len(daily) else float("nan"),
        "daily_avg_std": float(daily.std()) if len(daily) else float("nan"),
        "best_day_share": float(
            sub.groupby("entry_date")["pnl_pts_net"].sum().max()
            / max(abs(sub["pnl_pts_net"].sum()), 1e-9)
        )
        if len(sub)
        else float("nan"),
    }


def compare_to_baseline(df: pd.DataFrame, policy: str, split: str) -> dict:
    base = summarise_policy(df, "baseline", split)
    pol = summarise_policy(df, policy, split)
    if base["n"] == 0 or pol["n"] == 0:
        return {"policy": policy, "split": split, "lift_avg_net": float("nan")}
    return {
        **pol,
        "baseline_avg_net": base["avg_net"],
        "lift_avg_net": pol["avg_net"] - base["avg_net"],
        "baseline_max_loss": base["max_loss"],
        "max_loss_worse": pol["max_loss"] < base["max_loss"] - 1e-9,
    }


def is_leaderboard(df: pd.DataFrame) -> pd.DataFrame:
    policies = ["P1", "P2", "P3", "P4", "P6"]  # P5 sizing overlay separate
    rows = [compare_to_baseline(df, p, "IS") for p in policies]
    rows.append(summarise_policy(df, "baseline", "IS"))
    rows.append(compare_to_baseline(df, "P5", "IS"))
    return pd.DataFrame(rows).sort_values("lift_avg_net", ascending=False, na_position="last")


def oos_halves(df: pd.DataFrame, policy: str) -> dict:
    sub = df[(df["policy"] == policy) & (df["split"] == "OOS")].copy()
    if sub.empty:
        return {"n": 0}
    dates = sorted(sub["entry_date"].unique())
    mid = len(dates) // 2
    h1, h2 = set(dates[:mid]), set(dates[mid:])
    base = df[(df["policy"] == "baseline") & (df["split"] == "OOS")]
    def lift(days):
        p = sub[sub["entry_date"].isin(days)]["pnl_pts_net"].mean()
        b = base[base["entry_date"].isin(days)]["pnl_pts_net"].mean()
        return float(p - b)
    return {
        "n": len(sub),
        "half1_dates": list(h1),
        "half2_dates": list(h2),
        "lift_half1": lift(h1),
        "lift_half2": lift(h2),
        "both_positive": lift(h1) > 0 and lift(h2) > 0,
    }


def evaluate_oos(df: pd.DataFrame, policy: str, min_lift: float = 1.0) -> dict:
    """Single OOS evaluation against pre-registered promotion bar."""
    is_cmp = compare_to_baseline(df, policy, "IS")
    oos_cmp = compare_to_baseline(df, policy, "OOS")
    halves = oos_halves(df, policy)
    same_sign = (
        np.sign(is_cmp.get("lift_avg_net", 0)) == np.sign(oos_cmp.get("lift_avg_net", 0))
        and abs(is_cmp.get("lift_avg_net", 0)) > 0
    )
    day_share = abs(oos_cmp.get("best_day_share", 1.0))
    passed = (
        oos_cmp.get("n", 0) >= 30
        and oos_cmp.get("lift_avg_net", -999) >= min_lift
        and same_sign
        and not oos_cmp.get("max_loss_worse", True)
        and halves.get("both_positive", False)
        and day_share <= 0.40
    )
    return {
        "policy": policy,
        "passed": bool(passed),
        "is": is_cmp,
        "oos": oos_cmp,
        "halves": halves,
        "same_sign": bool(same_sign),
        "best_day_share": float(day_share),
        "checks": {
            "lift_ge_1": oos_cmp.get("lift_avg_net", -999) >= min_lift,
            "same_sign": bool(same_sign),
            "max_loss_ok": not oos_cmp.get("max_loss_worse", True),
            "both_halves": halves.get("both_positive", False),
            "day_share_ok": day_share <= 0.40,
            "n_oos_ok": oos_cmp.get("n", 0) >= 30,
        },
    }


def freeze_policy(policy: str, params: Optional[dict] = None) -> Path:
    with open(EXP_YAML, encoding="utf-8") as f:
        exp = yaml.safe_load(f)
    exp["frozen"] = {
        "policy": policy,
        "params": params or {},
        "frozen_utc": datetime.now(timezone.utc).isoformat(),
    }
    EXP_YAML.write_text(yaml.dump(exp, sort_keys=False), encoding="utf-8")
    return EXP_YAML


def write_summary(board: pd.DataFrame, oos_eval: Optional[dict] = None) -> Path:
    ensure_dirs()
    path = RESULTS_DIR / "summary.md"
    lines = [
        "# EXP-0101 / H92 — Live PA-05 Dynamic Trade Management",
        "",
        f"Generated: {datetime.now(timezone.utc).isoformat()}",
        "",
        "## IS leaderboard (vs baseline 12.5/30, 1-tick slip)",
        "",
        board.to_markdown(index=False)
        if hasattr(board, "to_markdown")
        else board.to_string(index=False),
        "",
    ]
    if oos_eval is not None:
        lines += [
            "## OOS evaluation (single run)",
            "",
            f"- Policy: **{oos_eval['policy']}**",
            f"- Passed: **{oos_eval['passed']}**",
            "",
            "```json",
            json.dumps(oos_eval, indent=2, default=str),
            "```",
            "",
        ]
        if not oos_eval["passed"]:
            lines.append(
                "Shadow-mode spec **not** written (OOS promotion bar failed)."
            )
    else:
        lines.append("_OOS not run — freeze a policy first._")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def pick_is_candidate(board: pd.DataFrame) -> Optional[str]:
    """Best IS lift among P1–P4,P6 with n>0; None if no positive lift."""
    cand = board[board["policy"].isin(["P1", "P2", "P3", "P4", "P6"])].copy()
    cand = cand[cand["n"] > 0]
    if cand.empty:
        return None
    best = cand.iloc[0]
    if not np.isfinite(best.get("lift_avg_net", np.nan)) or best["lift_avg_net"] <= 0:
        return None
    return str(best["policy"])
