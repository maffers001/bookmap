"""
Import PA-05 live trades, tag IS/OOS/FORWARD, write parquet + lockbox manifest.

Usage:
  python -m research.live_mgmt.import_trades
  python -m research.live_mgmt.import_trades --live C:/Work/Mat/trade-processor/data/raw/live_trades.xlsx
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from research.live_mgmt import (
    ACCOUNT,
    FORWARD_START,
    IS_END,
    OOS_END,
    OOS_START,
)
from research.live_mgmt.paths import (
    DEFAULT_LIVE_CSV,
    DEFAULT_LIVE_XLSX,
    ensure_dirs,
    manifest_json,
    trades_parquet,
)

REQUIRED_COLS = [
    "Trade ID",
    "Account",
    "Buy/Sell",
    "Qty",
    "Symbol",
    "Entry Timestamp",
    "Entry Price",
    "Exit Timestamp",
    "Exit Price",
    "Duration in seconds",
    "Points",
]


def _parse_ts(series: pd.Series) -> pd.Series:
    parsed = pd.to_datetime(series, errors="coerce", dayfirst=True)
    if parsed.isna().mean() > 0.5:
        parsed = pd.to_datetime(series, errors="coerce", dayfirst=False)
    return parsed


def load_live_trades(path: Path) -> pd.DataFrame:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Live trades not found: {path}")
    if path.suffix.lower() in {".xlsx", ".xls"}:
        df = pd.read_excel(path, engine="openpyxl")
        df["Entry Timestamp"] = pd.to_datetime(df["Entry Timestamp"], errors="coerce")
        df["Exit Timestamp"] = pd.to_datetime(df["Exit Timestamp"], errors="coerce")
    else:
        df = pd.read_csv(path)
        df["Entry Timestamp"] = _parse_ts(df["Entry Timestamp"])
        df["Exit Timestamp"] = _parse_ts(df["Exit Timestamp"])
    for col in REQUIRED_COLS:
        if col not in df.columns:
            raise ValueError(f"Missing column: {col}")
    df["Account"] = df["Account"].astype(str).str.strip()
    df = df[df["Account"].str.upper() == ACCOUNT.upper()].copy()
    df = df.sort_values(["Entry Timestamp", "Trade ID"], kind="mergesort").reset_index(
        drop=True
    )
    # Stable sequential id for this snapshot (1..N chronologically)
    df["trade_seq"] = range(1, len(df) + 1)
    df["entry_date"] = df["Entry Timestamp"].dt.strftime("%Y-%m-%d")
    df["split"] = df["entry_date"].map(_split_tag)
    df["side"] = df["Buy/Sell"].astype(str).str.strip().str.upper().map(
        {"BUY": 1, "B": 1, "SELL": -1, "S": -1}
    )
    return df


def _split_tag(entry_date: str) -> str:
    if not isinstance(entry_date, str) or entry_date == "NaT":
        return "UNKNOWN"
    if entry_date <= IS_END:
        return "IS"
    if OOS_START <= entry_date <= OOS_END:
        return "OOS"
    if entry_date >= FORWARD_START:
        return "FORWARD"
    # Gap days between IS_END and OOS_START (e.g. 14 Oct) — treat as IS-adjacent
    # but tag UNKNOWN so they are not used in OOS evaluation.
    return "GAP"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def lockbox_forward(df: pd.DataFrame) -> dict:
    """Hash FORWARD rows without summarising outcomes."""
    fwd = df[df["split"] == "FORWARD"].copy()
    if fwd.empty:
        payload = b""
    else:
        # Stable canonical CSV of identifiers + timestamps + prices only
        cols = [
            "trade_seq",
            "Entry Timestamp",
            "Exit Timestamp",
            "Entry Price",
            "Exit Price",
            "Buy/Sell",
            "Symbol",
            "Qty",
        ]
        canon = fwd[cols].copy()
        canon["Entry Timestamp"] = canon["Entry Timestamp"].astype(str)
        canon["Exit Timestamp"] = canon["Exit Timestamp"].astype(str)
        payload = canon.to_csv(index=False).encode("utf-8")
    return {
        "n_forward": int(len(fwd)),
        "sha256": _sha256_bytes(payload),
        "entry_date_min": None
        if fwd.empty
        else str(fwd["entry_date"].min()),
        "entry_date_max": None
        if fwd.empty
        else str(fwd["entry_date"].max()),
        "note": "Outcomes deliberately omitted from lockbox receipt",
    }


def write_trades(df: pd.DataFrame, out: Optional[Path] = None) -> Path:
    ensure_dirs()
    out = out or trades_parquet()
    # Normalise column names for parquet
    work = df.copy()
    rename = {
        "Trade ID": "source_trade_id",
        "Buy/Sell": "buy_sell",
        "Entry Timestamp": "entry_ts",
        "Entry Price": "entry_px",
        "Exit Timestamp": "exit_ts",
        "Exit Price": "exit_px",
        "Duration in seconds": "duration_sec",
        "Points": "points",
        "Total Points": "total_points",
        "Symbol": "symbol",
        "Account": "account",
        "Qty": "qty",
    }
    work = work.rename(columns={k: v for k, v in rename.items() if k in work.columns})
    keep = [
        "trade_seq",
        "source_trade_id",
        "account",
        "buy_sell",
        "side",
        "qty",
        "symbol",
        "entry_ts",
        "entry_px",
        "exit_ts",
        "exit_px",
        "duration_sec",
        "points",
        "entry_date",
        "split",
    ]
    for c in keep:
        if c not in work.columns:
            work[c] = pd.NA
    table = pa.Table.from_pandas(work[keep], preserve_index=False)
    pq.write_table(table, out, compression="zstd")
    return out


def write_manifest(df: pd.DataFrame, source_path: Path) -> Path:
    ensure_dirs()
    counts = df["split"].value_counts().to_dict()
    lock = lockbox_forward(df)
    # For IS/OOS (not forward), report basic counts only — no P&L summary of FORWARD
    is_mask = df["split"] == "IS"
    oos_mask = df["split"] == "OOS"
    man = {
        "created_utc": datetime.utcnow().isoformat() + "Z",
        "source_path": str(source_path),
        "account": ACCOUNT,
        "n_total": int(len(df)),
        "split_counts": {k: int(v) for k, v in counts.items()},
        "is": {
            "n": int(is_mask.sum()),
            "entry_date_min": None
            if not is_mask.any()
            else str(df.loc[is_mask, "entry_date"].min()),
            "entry_date_max": None
            if not is_mask.any()
            else str(df.loc[is_mask, "entry_date"].max()),
            "trade_seq_min": None
            if not is_mask.any()
            else int(df.loc[is_mask, "trade_seq"].min()),
            "trade_seq_max": None
            if not is_mask.any()
            else int(df.loc[is_mask, "trade_seq"].max()),
        },
        "oos": {
            "n": int(oos_mask.sum()),
            "entry_date_min": None
            if not oos_mask.any()
            else str(df.loc[oos_mask, "entry_date"].min()),
            "entry_date_max": None
            if not oos_mask.any()
            else str(df.loc[oos_mask, "entry_date"].max()),
            "trade_seq_min": None
            if not oos_mask.any()
            else int(df.loc[oos_mask, "trade_seq"].min()),
            "trade_seq_max": None
            if not oos_mask.any()
            else int(df.loc[oos_mask, "trade_seq"].max()),
        },
        "forward_lockbox": lock,
        "split_rules": {
            "IS": f"entry_date <= {IS_END}",
            "OOS": f"{OOS_START} <= entry_date <= {OOS_END}",
            "FORWARD": f"entry_date >= {FORWARD_START}",
        },
    }
    path = manifest_json()
    path.write_text(json.dumps(man, indent=2), encoding="utf-8")
    return path


def reconcile_vs_processed(
    df: pd.DataFrame, processed_csv: Path = DEFAULT_LIVE_CSV
) -> dict:
    """Compare overlapping rows to the prior 102-trade processed snapshot."""
    if not processed_csv.exists():
        return {"ok": False, "reason": "processed csv missing", "path": str(processed_csv)}
    prev = pd.read_csv(processed_csv, parse_dates=["Entry Timestamp", "Exit Timestamp"])
    prev = prev[prev["Account"].astype(str).str.strip().str.upper() == ACCOUNT.upper()]
    # Match on floored minute + prices
    def key(row):
        return (
            str(row.get("Buy/Sell", row.get("buy_sell", ""))),
            str(pd.Timestamp(row["Entry Timestamp" if "Entry Timestamp" in row else "entry_ts"]).floor("min")),
            round(float(row["Entry Price" if "Entry Price" in row else "entry_px"]), 4),
            round(float(row["Exit Price" if "Exit Price" in row else "exit_px"]), 4),
        )

    prev_keys = {key(r) for _, r in prev.iterrows()}
    # Only reconcile trades with entry_date <= OOS_END (the prior corpus)
    prior = df[df["entry_date"] <= OOS_END]
    matched = 0
    for _, r in prior.iterrows():
        k = (
            str(r["buy_sell"] if "buy_sell" in r.index else r.get("Buy/Sell")),
            str(pd.Timestamp(r["entry_ts"] if "entry_ts" in r.index else r["Entry Timestamp"]).floor("min")),
            round(float(r["entry_px"] if "entry_px" in r.index else r["Entry Price"]), 4),
            round(float(r["exit_px"] if "exit_px" in r.index else r["Exit Price"]), 4),
        )
        if k in prev_keys:
            matched += 1
    return {
        "ok": matched >= min(90, len(prev)),
        "prev_n": int(len(prev)),
        "prior_slice_n": int(len(prior)),
        "matched": int(matched),
    }


def run(live_path: Path) -> dict:
    df = load_live_trades(live_path)
    out = write_trades(df)
    man_path = write_manifest(df, live_path)
    recon = reconcile_vs_processed(df)
    summary = {
        "trades_parquet": str(out),
        "manifest": str(man_path),
        "n_total": len(df),
        "split_counts": df["split"].value_counts().to_dict(),
        "reconcile": recon,
    }
    print(json.dumps(summary, indent=2, default=str))
    return summary


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Import PA-05 live trades for EXP-0101")
    p.add_argument(
        "--live",
        default=str(DEFAULT_LIVE_XLSX if DEFAULT_LIVE_XLSX.exists() else DEFAULT_LIVE_CSV),
        help="Path to live_trades.xlsx or processed csv",
    )
    args = p.parse_args(argv)
    run(Path(args.live))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
