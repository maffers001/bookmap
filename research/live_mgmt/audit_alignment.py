"""
Stage 0 alignment / coverage audit for EXP-0101.

Maps each trade to a parquet session, matches fill price to a Bookmap print,
checks known DST trades, and samples book sanity at the entry stamp.

Usage:
  python -m research.live_mgmt.audit_alignment
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from research.features.dop_zone import snapshots_at
from research.live_mgmt.paths import (
    RESULTS_DIR,
    alignment_parquet,
    ensure_dirs,
    trades_parquet,
)
from research.live_mgmt.session_map import coverage_flags, date_to_sid, parquet_dir, session_paths

UK = ZoneInfo("Europe/London")
PTS_PER_TICK = 0.25
PRICE_TOL_PTS = 0.5  # ±2 ticks
TIME_TOL_SEC = 5.0
DST_TRADE_SEQS = {83, 84, 85, 86, 87}  # source_trade_id from original 102 corpus


def _entry_ns_candidates(entry_ts: pd.Timestamp) -> list[tuple[str, int]]:
    """Build candidate epoch-ns interpretations for a fill timestamp.

    Fills are labelled as London wall clock (after DST patch). Bookmap ts_ns
    is UTC epoch ns. We try: treat naive as London, and treat naive as UTC
    (diagnostic only).
    """
    ts = pd.Timestamp(entry_ts)
    if ts.tzinfo is not None:
        utc = ts.tz_convert("UTC")
        return [("aware_utc", int(utc.value))]
    out = []
    try:
        loc = ts.tz_localize(UK, ambiguous="infer", nonexistent="shift_forward")
        out.append(("naive_as_london", int(loc.tz_convert("UTC").value)))
    except Exception:
        loc = ts.tz_localize(UK, ambiguous=True, nonexistent="shift_forward")
        out.append(("naive_as_london", int(loc.tz_convert("UTC").value)))
    try:
        as_utc = ts.tz_localize("UTC")
        out.append(("naive_as_utc", int(as_utc.value)))
    except Exception:
        pass
    return out


def _load_nq_trades(sid: str):
    from research.live_mgmt.io_parquet import read_trades

    tbl = read_trades(sid, role="NQ")
    if tbl.num_rows == 0:
        # fallback: any symbol starting with NQ
        tbl = read_trades(sid, role=None)
        if tbl.num_rows == 0:
            return None
        if "symbol" in tbl.column_names:
            sym = tbl.column("symbol").to_pylist()
            mask = np.array([str(s).upper().startswith("NQ") for s in sym], dtype=bool)
            if mask.any():
                tbl = tbl.take(np.where(mask)[0])
            else:
                return None
    ts = tbl.column("ts_ns").to_numpy().astype(np.int64)
    px_raw = tbl.column("price").to_numpy().astype(np.float64)
    o = np.argsort(ts, kind="stable")
    return ts[o], px_raw[o]


def _price_to_pts(px_raw: np.ndarray, entry_px: float) -> np.ndarray:
    """Convert parquet price to chart points to match fill price scale."""
    if len(px_raw) == 0:
        return px_raw
    # If prices look like ticks (~100k+ for NQ), scale; if already points (~20k-30k), keep
    med = float(np.median(px_raw))
    if med > 100_000:
        return px_raw * PTS_PER_TICK
    # Some extracts store integer ticks already near entry*4
    if abs(med - entry_px) > 500 and abs(med * PTS_PER_TICK - entry_px) < abs(med - entry_px):
        return px_raw * PTS_PER_TICK
    return px_raw


def match_fill(
    ts: np.ndarray,
    px_pts: np.ndarray,
    entry_ns: int,
    entry_px: float,
    time_tol_sec: float = TIME_TOL_SEC,
    price_tol: float = PRICE_TOL_PTS,
) -> dict:
    if len(ts) == 0:
        return {"matched": False, "reason": "empty_tape"}
    lo = entry_ns - int(time_tol_sec * 1e9)
    hi = entry_ns + int(time_tol_sec * 1e9)
    w = (ts >= lo) & (ts <= hi)
    if not w.any():
        # nearest print diagnostic
        j = int(np.argmin(np.abs(ts.astype(np.int64) - entry_ns)))
        return {
            "matched": False,
            "reason": "no_print_in_time_window",
            "nearest_dt_sec": float((int(ts[j]) - entry_ns) / 1e9),
            "nearest_px": float(px_pts[j]),
            "px_err": float(abs(px_pts[j] - entry_px)),
        }
    cand_ts = ts[w]
    cand_px = px_pts[w]
    err = np.abs(cand_px - entry_px)
    ok = err <= price_tol
    if not ok.any():
        j = int(np.argmin(err))
        return {
            "matched": False,
            "reason": "price_mismatch",
            "nearest_dt_sec": float((int(cand_ts[j]) - entry_ns) / 1e9),
            "nearest_px": float(cand_px[j]),
            "px_err": float(err[j]),
        }
    # prefer smallest |dt| among price matches
    idxs = np.where(ok)[0]
    best = idxs[int(np.argmin(np.abs(cand_ts[idxs].astype(np.int64) - entry_ns)))]
    return {
        "matched": True,
        "reason": "ok",
        "match_ts_ns": int(cand_ts[best]),
        "match_px": float(cand_px[best]),
        "px_err": float(abs(cand_px[best] - entry_px)),
        "dt_sec": float((int(cand_ts[best]) - entry_ns) / 1e9),
    }


def book_sanity_at(sid: str, stamp_ns: int) -> dict:
    from research.live_mgmt.io_parquet import read_depth

    out = {"book_checked": False, "uncrossed": None, "bbo_ok": None}
    try:
        depth = read_depth(sid, role="NQ")
        if depth.num_rows == 0:
            out["reason"] = "no_depth"
            return out
        snaps = snapshots_at(depth, [stamp_ns])
        snap = snaps.get(stamp_ns)
        if snap is None:
            out["reason"] = "no_snap"
            return out
        bids, asks = snap
        out["book_checked"] = True
        if not bids or not asks:
            out["uncrossed"] = False
            out["reason"] = "empty_side"
            return out
        best_bid = max(bids.keys())
        best_ask = min(asks.keys())
        out["best_bid_ticks"] = int(best_bid)
        out["best_ask_ticks"] = int(best_ask)
        out["uncrossed"] = bool(best_bid < best_ask)
        out["bbo_ok"] = out["uncrossed"]
        out["reason"] = "ok" if out["uncrossed"] else "crossed"
    except Exception as e:
        out["reason"] = f"error:{type(e).__name__}"
    return out


def audit_trades(
    trades_path: Path | None = None,
    *,
    check_book: bool = True,
    max_book_checks: int = 40,
) -> pd.DataFrame:
    ensure_dirs()
    path = trades_path or trades_parquet()
    df = pq.read_table(path).to_pandas()
    df["entry_ts"] = pd.to_datetime(df["entry_ts"])
    rows = []
    book_checked = 0
    for _, tr in df.iterrows():
        sid = date_to_sid(tr["entry_date"])
        cov = coverage_flags(sid)
        row = {
            "trade_seq": int(tr["trade_seq"]),
            "source_trade_id": int(tr["source_trade_id"])
            if pd.notna(tr.get("source_trade_id"))
            else None,
            "split": tr["split"],
            "entry_date": tr["entry_date"],
            "session_id": sid,
            "side": int(tr["side"]) if pd.notna(tr["side"]) else 0,
            "entry_px": float(tr["entry_px"]),
            "symbol": tr["symbol"],
            **{k: cov[k] for k in ("exists", "has_trades", "has_depth", "has_mbo")},
            "aligned": False,
            "exclude_reason": "",
            "tz_mode": "",
            "match_ts_ns": None,
            "dst_check": int(tr.get("source_trade_id") in DST_TRADE_SEQS)
            if pd.notna(tr.get("source_trade_id"))
            else 0,
        }
        if not cov["exists"] or not cov["has_trades"]:
            row["exclude_reason"] = "missing_session_or_trades"
            rows.append(row)
            continue
        tape = _load_nq_trades(sid)
        if tape is None:
            row["exclude_reason"] = "nq_tape_empty"
            rows.append(row)
            continue
        ts, px_raw = tape
        px_pts = _price_to_pts(px_raw, float(tr["entry_px"]))
        best = None
        for mode, entry_ns in _entry_ns_candidates(tr["entry_ts"]):
            m = match_fill(ts, px_pts, entry_ns, float(tr["entry_px"]))
            m["tz_mode"] = mode
            m["entry_ns"] = entry_ns
            if m.get("matched"):
                best = m
                break
            if best is None or (m.get("px_err", 1e9) < best.get("px_err", 1e9)):
                best = m
        assert best is not None
        row["tz_mode"] = best.get("tz_mode", "")
        row["entry_ns"] = best.get("entry_ns")
        row["px_err"] = best.get("px_err")
        row["dt_sec"] = best.get("dt_sec") or best.get("nearest_dt_sec")
        if best.get("matched"):
            row["aligned"] = True
            row["match_ts_ns"] = best.get("match_ts_ns")
            row["exclude_reason"] = ""
            if check_book and book_checked < max_book_checks and cov["has_depth"]:
                bs = book_sanity_at(sid, int(best["match_ts_ns"]))
                row.update({f"book_{k}": v for k, v in bs.items()})
                book_checked += 1
        else:
            row["exclude_reason"] = best.get("reason", "unmatched")
        rows.append(row)
    return pd.DataFrame(rows)


def _fmt_table(df: pd.DataFrame) -> str:
    try:
        return df.to_markdown(index=False)
    except Exception:
        return "```\n" + df.to_string(index=False) + "\n```"


def write_stage0_report(align: pd.DataFrame) -> Path:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / "stage0_alignment.md"
    n = len(align)
    n_ok = int(align["aligned"].sum())
    by_split = (
        align.groupby("split")
        .agg(n=("trade_seq", "count"), aligned=("aligned", "sum"))
        .reset_index()
    )
    reasons = (
        align.loc[~align["aligned"], "exclude_reason"].value_counts().to_dict()
        if (~align["aligned"]).any()
        else {}
    )
    dst = align[align["dst_check"] == 1]
    dst_ok = int(dst["aligned"].sum()) if len(dst) else 0
    oos = align[align["split"] == "OOS"]
    oos_ok = int(oos["aligned"].sum()) if len(oos) else 0
    park = []
    # Park criteria relative to first 102 corpus (IS+OOS through Oct 30)
    first102 = align[align["entry_date"] <= "2026-10-30"]
    n102 = len(first102)
    ok102 = int(first102["aligned"].sum())
    if ok102 < 80:
        park.append(f"aligned {ok102}/{n102} of Oct corpus < 80")
    if oos_ok < 30:
        park.append(f"OOS aligned {oos_ok} < 30")
    lines = [
        "# EXP-0101 Stage 0 — Alignment / Coverage",
        "",
        f"Generated: {datetime.now(timezone.utc).isoformat()}",
        "",
        f"- Total trades in snapshot: **{n}**",
        f"- Aligned: **{n_ok}** ({100.0 * n_ok / max(n, 1):.1f}%)",
        f"- Oct corpus (entry ≤ 2026-10-30): aligned **{ok102}/{n102}**",
        f"- OOS aligned: **{oos_ok}/{len(oos)}**",
        f"- DST check trades (source IDs 83–87): aligned **{dst_ok}/{len(dst)}**",
        "",
        "## By split",
        "",
        _fmt_table(by_split),
        "",
        "## Exclude reasons",
        "",
        "```",
        json.dumps(reasons, indent=2),
        "```",
        "",
        "## Park decision",
        "",
    ]
    if park:
        lines.append("**PARK / STOP:** " + "; ".join(park))
    else:
        lines.append("**CONTINUE** — coverage clears Stage 0 kill bars.")
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def run() -> dict:
    align = audit_trades()
    ensure_dirs()
    pq.write_table(
        __import__("pyarrow").Table.from_pandas(align, preserve_index=False),
        alignment_parquet(),
        compression="zstd",
    )
    report = write_stage0_report(align)
    summary = {
        "n": len(align),
        "aligned": int(align["aligned"].sum()),
        "report": str(report),
        "alignment_parquet": str(alignment_parquet()),
        "by_split": align.groupby("split")["aligned"]
        .agg(["count", "sum"])
        .to_dict(),
    }
    print(json.dumps(summary, indent=2, default=str))
    return summary


def main(argv=None) -> int:
    argparse.ArgumentParser(description="EXP-0101 Stage 0 alignment").parse_args(argv)
    run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
