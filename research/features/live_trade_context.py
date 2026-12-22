"""Causal orderflow context around a live trade entry (EXP-0101 / H92).

Reuses book_corridor geometry and stack-survival ideas. All features at a
stamp use only data with ts <= stamp (truncation-safe).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np
import pyarrow as pa

from research.features.book_corridor import BookCorridorConfig, corridor_at
from research.features.dop_zone import snapshots_at

PTS_PER_TICK = 0.25
SEC = 1_000_000_000
NAN = float("nan")

PRE_OFFSETS_SEC = (-60.0, -30.0, -10.0, -2.0, 0.0)
POST_OFFSETS_SEC = (2.0, 5.0, 10.0)
TOUCH_LEVELS_PTS = (4.0, 8.0, -5.0, -10.0)


@dataclass
class LiveTradeContextConfig:
    corridor: BookCorridorConfig | None = None
    pts_per_tick: float = PTS_PER_TICK
    flow_windows_sec: tuple[float, ...] = (10.0, 60.0)
    vol_window_sec: float = 60.0
    wall_pct_lookback_sec: float = 1800.0  # trailing 30 min for relative size


def _sort_trades(trades: pa.Table) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    if trades.num_rows == 0:
        z = np.array([], dtype=np.int64)
        zf = np.array([], dtype=np.float64)
        zb = np.array([], dtype=bool)
        return z, zf, zf, zb
    ts = trades.column("ts_ns").to_numpy().astype(np.int64)
    px = trades.column("price").to_numpy().astype(np.float64)
    sz = trades.column("size").to_numpy().astype(np.float64)
    buy = trades.column("is_buy_aggressor").to_numpy().astype(bool)
    if len(ts) and np.any(ts[1:] < ts[:-1]):
        o = np.argsort(ts, kind="stable")
        ts, px, sz, buy = ts[o], px[o], sz[o], buy[o]
    return ts, px, sz, buy


def _px_to_ticks(px: np.ndarray, pts_per_tick: float = PTS_PER_TICK) -> np.ndarray:
    """Parquet price → tick units. Detect points vs ticks by magnitude."""
    if len(px) == 0:
        return px.astype(np.int64)
    med = float(np.median(px))
    if med > 100_000:
        return np.round(px).astype(np.int64)
    # chart points → ticks
    return np.round(px / pts_per_tick).astype(np.int64)


def _px_to_pts(px: np.ndarray, pts_per_tick: float = PTS_PER_TICK) -> np.ndarray:
    if len(px) == 0:
        return px.astype(np.float64)
    med = float(np.median(px))
    if med > 100_000:
        return px * pts_per_tick
    return px.astype(np.float64)


def window_delta(
    ts: np.ndarray,
    sz: np.ndarray,
    buy: np.ndarray,
    t0: int,
    lookback_sec: float,
) -> dict:
    """Aligned aggressor delta in [t0-lookback, t0]."""
    lo = t0 - int(lookback_sec * SEC)
    m = (ts >= lo) & (ts <= t0)
    if not m.any():
        return {"delta": NAN, "buy_vol": NAN, "sell_vol": NAN, "n": 0}
    b = float(sz[m & buy].sum()) if (m & buy).any() else 0.0
    s = float(sz[m & ~buy].sum()) if (m & ~buy).any() else 0.0
    return {"delta": b - s, "buy_vol": b, "sell_vol": s, "n": int(m.sum())}


def effort_result(
    ts: np.ndarray,
    px_pts: np.ndarray,
    sz: np.ndarray,
    buy: np.ndarray,
    t0: int,
    side: int,
    lookback_sec: float,
) -> dict:
    """Trend-side volume / favourable price progress over lookback (causal)."""
    lo = t0 - int(lookback_sec * SEC)
    m = (ts >= lo) & (ts <= t0)
    empty = {"effort": NAN, "progress_pts": NAN, "effort_result": NAN}
    if not m.any() or side == 0:
        return empty
    idxs = np.where(m)[0]
    p0, p1 = float(px_pts[idxs[0]]), float(px_pts[idxs[-1]])
    progress = (p1 - p0) * (1.0 if side > 0 else -1.0)
    if side > 0:
        effort = float(sz[m & buy].sum()) if (m & buy).any() else 0.0
    else:
        effort = float(sz[m & ~buy].sum()) if (m & ~buy).any() else 0.0
    er = effort / max(progress, 0.25) if progress > 0 else (effort / 0.25 if effort > 0 else NAN)
    return {"effort": effort, "progress_pts": progress, "effort_result": float(er)}


def realised_vol_pts(
    ts: np.ndarray, px_pts: np.ndarray, t0: int, window_sec: float
) -> float:
    lo = t0 - int(window_sec * SEC)
    m = (ts >= lo) & (ts <= t0)
    if m.sum() < 5:
        return NAN
    p = px_pts[m]
    # subsample to ~1s buckets
    t = ts[m]
    buckets = {}
    for i in range(len(t)):
        b = int(t[i] // SEC)
        buckets[b] = float(p[i])
    vals = np.array(list(buckets.values()), dtype=np.float64)
    if len(vals) < 3:
        return NAN
    rets = np.diff(vals)
    return float(np.std(rets))


def first_touch_ns(
    ts: np.ndarray,
    px_pts: np.ndarray,
    entry_ns: int,
    entry_px: float,
    side: int,
    level_pts: float,
) -> Optional[int]:
    """First time price reaches entry +/- level_pts in trade direction (or against if negative)."""
    if side == 0 or len(ts) == 0:
        return None
    m = ts >= entry_ns
    if not m.any():
        return None
    target = entry_px + side * level_pts
    for i in np.where(m)[0]:
        px = float(px_pts[i])
        if level_pts >= 0:
            hit = (side > 0 and px >= target) or (side < 0 and px <= target)
        else:
            # adverse
            adv = entry_px + side * level_pts  # level_pts negative
            hit = (side > 0 and px <= adv) or (side < 0 and px >= adv)
        if hit:
            return int(ts[i])
    return None


def mbo_wall_composition(
    mbo: pa.Table,
    *,
    stamp_ns: int,
    lo_ticks: int,
    hi_ticks: int,
    is_bid: bool,
) -> dict:
    """Largest single resting order share in [lo,hi] at stamp (causal replay)."""
    empty = {
        "mbo_ready": 0,
        "mbo_band_size": NAN,
        "mbo_max_order_size": NAN,
        "mbo_max_share": NAN,
        "mbo_n_orders": 0,
    }
    if mbo is None or mbo.num_rows == 0 or lo_ticks > hi_ticks and lo_ticks != 0:
        return empty
    if lo_ticks > hi_ticks:
        lo_ticks, hi_ticks = hi_ticks, lo_ticks
    ts = mbo.column("ts_ns").to_numpy().astype(np.int64)
    op = np.array(mbo.column("op").to_pylist())
    oid = np.array(mbo.column("order_id").to_pylist())
    bid = mbo.column("is_bid").to_numpy().astype(bool)
    px = mbo.column("price_ticks").to_numpy().astype(np.int64)
    sz = mbo.column("size").to_numpy().astype(np.int64)
    if len(ts) and np.any(ts[1:] < ts[:-1]):
        o = np.argsort(ts, kind="stable")
        ts, op, oid, bid, px, sz = ts[o], op[o], oid[o], bid[o], px[o], sz[o]
    # Replay orders on the side of interest
    book: dict[str, tuple[int, int]] = {}  # order_id -> (price_ticks, size)
    for i in range(len(ts)):
        if int(ts[i]) > stamp_ns:
            break
        if bool(bid[i]) != bool(is_bid):
            continue
        ope = str(op[i]).upper()
        oid_s = str(oid[i])
        if ope in ("ADD", "A", "REPLACE", "R", "MODIFY", "M"):
            if int(sz[i]) <= 0:
                book.pop(oid_s, None)
            else:
                book[oid_s] = (int(px[i]), int(sz[i]))
        elif ope in ("CANCEL", "C", "DELETE", "D", "EXEC", "E", "PARTIAL"):
            # EXEC/PARTIAL may reduce size; if size provided use it, else drop
            if ope in ("EXEC", "E", "PARTIAL") and int(sz[i]) > 0 and oid_s in book:
                old_px, old_sz = book[oid_s]
                new_sz = max(0, old_sz - int(sz[i]))
                if new_sz <= 0:
                    book.pop(oid_s, None)
                else:
                    book[oid_s] = (old_px, new_sz)
            else:
                book.pop(oid_s, None)
    sizes = [s for p, s in book.values() if lo_ticks <= p <= hi_ticks and s > 0]
    if not sizes:
        return empty
    total = float(sum(sizes))
    mx = float(max(sizes))
    return {
        "mbo_ready": 1,
        "mbo_band_size": total,
        "mbo_max_order_size": mx,
        "mbo_max_share": mx / total if total > 0 else NAN,
        "mbo_n_orders": int(len(sizes)),
    }


def context_at_stamp(
    *,
    depth: pa.Table,
    trades: pa.Table,
    mbo: pa.Table | None,
    entry_ns: int,
    entry_px_pts: float,
    side: int,
    stamp_ns: int,
    snaps: dict | None = None,
    cfg: LiveTradeContextConfig | None = None,
    es_trades: pa.Table | None = None,
) -> dict:
    """Causal feature vector at stamp_ns for a live trade."""
    cfg = cfg or LiveTradeContextConfig()
    bc_cfg = cfg.corridor or BookCorridorConfig()
    out: dict = {
        "stamp_ns": int(stamp_ns),
        "stamp_offset_sec": float((stamp_ns - entry_ns) / SEC),
        "bc_ready": 0,
        "es_ready": 0,
    }
    ts, px_raw, sz, buy = _sort_trades(trades)
    px_pts = _px_to_pts(px_raw, cfg.pts_per_tick)
    entry_ticks = int(round(entry_px_pts / cfg.pts_per_tick))

    if snaps is None and depth is not None and depth.num_rows:
        snaps = snapshots_at(depth, [stamp_ns])
    snap = snaps.get(stamp_ns) if snaps else None
    if snap is not None:
        bids, asks = snap
        st = corridor_at(
            bids, asks, entry_ticks=entry_ticks, side=side, cfg=bc_cfg
        )
        out.update(st)
        # MBO composition on support band
        if mbo is not None and mbo.num_rows and np.isfinite(st.get("bc_sup_lo_pts", NAN)):
            slo = int(round(st["bc_sup_lo_pts"] / cfg.pts_per_tick))
            shi = int(round(st["bc_sup_hi_pts"] / cfg.pts_per_tick))
            is_bid = side > 0
            out.update(
                mbo_wall_composition(
                    mbo, stamp_ns=stamp_ns, lo_ticks=slo, hi_ticks=shi, is_bid=is_bid
                )
            )
        if mbo is not None and mbo.num_rows and np.isfinite(st.get("bc_path_lo_pts", NAN)):
            plo = int(round(st["bc_path_lo_pts"] / cfg.pts_per_tick))
            phi = int(round(st["bc_path_hi_pts"] / cfg.pts_per_tick))
            path = mbo_wall_composition(
                mbo,
                stamp_ns=stamp_ns,
                lo_ticks=plo,
                hi_ticks=phi,
                is_bid=(side < 0),
            )
            out["path_mbo_max_share"] = path["mbo_max_share"]
            out["path_mbo_band_size"] = path["mbo_band_size"]

    for w in cfg.flow_windows_sec:
        d = window_delta(ts, sz, buy, stamp_ns, w)
        aligned = d["delta"] * (1.0 if side > 0 else -1.0) if np.isfinite(d["delta"]) else NAN
        out[f"delta_{int(w)}s"] = d["delta"]
        out[f"aligned_delta_{int(w)}s"] = aligned
        er = effort_result(ts, px_pts, sz, buy, stamp_ns, side, w)
        out[f"effort_result_{int(w)}s"] = er["effort_result"]
        out[f"progress_{int(w)}s"] = er["progress_pts"]

    out["rvol_1m"] = realised_vol_pts(ts, px_pts, stamp_ns, cfg.vol_window_sec)

    # ES aligned delta if available
    if es_trades is not None and es_trades.num_rows:
        ets, _, esz, ebuy = _sort_trades(es_trades)
        for w in cfg.flow_windows_sec:
            d = window_delta(ets, esz, ebuy, stamp_ns, w)
            aligned = d["delta"] * (1.0 if side > 0 else -1.0) if np.isfinite(d["delta"]) else NAN
            out[f"es_aligned_delta_{int(w)}s"] = aligned
        out["es_ready"] = 1

    # Favourable / adverse excursion since entry at this stamp
    m = (ts >= entry_ns) & (ts <= stamp_ns)
    if m.any():
        path = px_pts[m]
        if side > 0:
            out["mfe_so_far"] = float(np.max(path) - entry_px_pts)
            out["mae_so_far"] = float(entry_px_pts - np.min(path))
        else:
            out["mfe_so_far"] = float(entry_px_pts - np.min(path))
            out["mae_so_far"] = float(np.max(path) - entry_px_pts)
    else:
        out["mfe_so_far"] = NAN
        out["mae_so_far"] = NAN
    return out


def extract_trade_features(
    *,
    depth: pa.Table,
    trades: pa.Table,
    mbo: pa.Table | None,
    entry_ns: int,
    entry_px_pts: float,
    side: int,
    cfg: LiveTradeContextConfig | None = None,
    es_trades: pa.Table | None = None,
) -> tuple[dict, list[dict]]:
    """Entry-row features + checkpoint rows for one trade."""
    cfg = cfg or LiveTradeContextConfig()
    # Collect all stamp times
    stamps = [entry_ns + int(o * SEC) for o in PRE_OFFSETS_SEC]
    stamps += [entry_ns + int(o * SEC) for o in POST_OFFSETS_SEC]
    ts, px_raw, _, _ = _sort_trades(trades)
    px_pts = _px_to_pts(px_raw, cfg.pts_per_tick)
    for lvl in TOUCH_LEVELS_PTS:
        tns = first_touch_ns(ts, px_pts, entry_ns, entry_px_pts, side, lvl)
        if tns is not None:
            stamps.append(tns)
    snaps = snapshots_at(depth, stamps) if depth is not None and depth.num_rows else {}

    entry_feat = context_at_stamp(
        depth=depth,
        trades=trades,
        mbo=mbo,
        entry_ns=entry_ns,
        entry_px_pts=entry_px_pts,
        side=side,
        stamp_ns=entry_ns,
        snaps=snaps,
        cfg=cfg,
        es_trades=es_trades,
    )
    # Pre-entry persistence: support share present at -10s and 0s
    pre = context_at_stamp(
        depth=depth,
        trades=trades,
        mbo=mbo,
        entry_ns=entry_ns,
        entry_px_pts=entry_px_pts,
        side=side,
        stamp_ns=entry_ns - 10 * SEC,
        snaps=snaps,
        cfg=cfg,
        es_trades=es_trades,
    )
    entry_feat["sup_persist_10s"] = (
        1.0
        if (
            np.isfinite(entry_feat.get("bc_sup_share", NAN))
            and np.isfinite(pre.get("bc_sup_share", NAN))
            and entry_feat.get("bc_sup_share", 0) >= 0.5
            and pre.get("bc_sup_share", 0) >= 0.5
        )
        else 0.0
    )

    checkpoints: list[dict] = []
    for off in PRE_OFFSETS_SEC + POST_OFFSETS_SEC:
        st = entry_ns + int(off * SEC)
        feat = context_at_stamp(
            depth=depth,
            trades=trades,
            mbo=mbo,
            entry_ns=entry_ns,
            entry_px_pts=entry_px_pts,
            side=side,
            stamp_ns=st,
            snaps=snaps,
            cfg=cfg,
            es_trades=es_trades,
        )
        feat["checkpoint"] = f"t{int(off):+d}s"
        # survival vs entry support size
        e_sz = entry_feat.get("bc_sup_size", NAN)
        c_sz = feat.get("bc_sup_size", NAN)
        if np.isfinite(e_sz) and e_sz > 0 and np.isfinite(c_sz):
            feat["sup_remain_ratio"] = float(c_sz / e_sz)
        else:
            feat["sup_remain_ratio"] = NAN
        e_psz = entry_feat.get("bc_path_size", NAN)
        c_psz = feat.get("bc_path_size", NAN)
        if np.isfinite(e_psz) and e_psz > 0 and np.isfinite(c_psz):
            feat["path_remain_ratio"] = float(c_psz / e_psz)
        else:
            feat["path_remain_ratio"] = NAN
        checkpoints.append(feat)

    for lvl in TOUCH_LEVELS_PTS:
        tns = first_touch_ns(ts, px_pts, entry_ns, entry_px_pts, side, lvl)
        if tns is None:
            continue
        feat = context_at_stamp(
            depth=depth,
            trades=trades,
            mbo=mbo,
            entry_ns=entry_ns,
            entry_px_pts=entry_px_pts,
            side=side,
            stamp_ns=tns,
            snaps=snaps,
            cfg=cfg,
            es_trades=es_trades,
        )
        feat["checkpoint"] = f"touch_{lvl:+.0f}"
        checkpoints.append(feat)

    return entry_feat, checkpoints
