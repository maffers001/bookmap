"""Whole-hundred trapped-reclaim features (H101 / EXP-0103).

Arithmetic levels ``L = step * round(px / step)`` (default step=100).
For each host trigger: nearest level, most recent print-to-print crossing,
breach past L since that cross, reclaim to the origin side, and causal
1-min trend state. Primary arm A = trapped-reclaim fade; twins B/C/D and
half-hundred placebo are built from the same annotation columns.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pyarrow as pa

from research.features.regime import build_regime_index, trades_to_minute_bars

PTS_PER_TICK = 0.25


@dataclass
class WholeHundredConfig:
    level_step_pts: float = 100.0
    placebo_offset_pts: float = 50.0
    band_pts: float = 5.0
    breach_min_pts: float = 0.0  # inclusive lower bound for pierce (H103: 10)
    breach_max_pts: float = 20.0
    cross_window_sec: float = 120.0  # lookback to find the pierce
    # Keep-gate age-at-trigger window (H103 expected core: 5–30s)
    age_min_sec: float = 0.0
    age_max_sec: float | None = None  # None → use cross_window_sec
    pts_per_tick: float = PTS_PER_TICK
    # Primary trend: 1-min SMA50 with 5-bar slope
    sma_len: int = 50
    sma_slope_bars: int = 5
    eps_pts: float = 1e-9
    # Phase-2 / H102: require SMA50 and SMA100 same-sign (non-zero)
    require_dual_sma: bool = False
    # When False, arm A ignores SMA trend (context filter applied externally)
    require_sma_trend: bool = True
    # Auto-build CD-MA trend via research.features.cd when True
    wire_cd_ma: bool = True


def nearest_level(px: float, step: float = 100.0, offset: float = 0.0) -> float:
    """Nearest arithmetic level. ``offset=50`` → half-hundreds (…50, …150)."""
    if not np.isfinite(px) or step <= 0:
        return float("nan")
    # Round to nearest (px - offset) / step, then shift back.
    return float(step * round((px - offset) / step) + offset)


def _sorted_trades(
    trades: pa.Table, *, pts_per_tick: float
) -> tuple[np.ndarray, np.ndarray]:
    if trades.num_rows == 0:
        return np.asarray([], dtype=np.int64), np.asarray([], dtype=np.float64)
    ts = trades.column("ts_ns").to_numpy().astype(np.int64)
    px = trades.column("price").to_numpy().astype(np.float64) * pts_per_tick
    order = np.argsort(ts, kind="stable")
    return ts[order], px[order]


def _last_px(ts: np.ndarray, px: np.ndarray, stamp_ns: int) -> float:
    if len(ts) == 0:
        return float("nan")
    i = int(np.searchsorted(ts, stamp_ns, side="right") - 1)
    if i < 0:
        return float("nan")
    return float(px[i])


def find_crossing(
    ts: np.ndarray,
    px: np.ndarray,
    stamp_ns: int,
    level: float,
    *,
    window_sec: float,
    require_dir: int | None = None,
) -> tuple[int, int, float]:
    """Most recent print-to-print crossing of ``level`` at/before stamp.

    Returns ``(cross_idx, cross_dir, cross_ts_ns)`` where cross_dir = +1
    (up through L) / −1 (down through L). Missing → ``(-1, 0, nan)``.
    Crossing is defined as consecutive prints straddling L
    (prev < L ≤ curr or prev > L ≥ curr).

    ``require_dir``: if +1/−1, only accept that pierce direction. Use this
    so a reclaim print back through L is not mistaken for the pierce —
    for a short fade after an up-pierce pass ``require_dir=+1``.
    """
    if len(ts) < 2 or not np.isfinite(level):
        return -1, 0, float("nan")
    hi = int(np.searchsorted(ts, stamp_ns, side="right"))
    if hi < 2:
        return -1, 0, float("nan")
    lo_ns = stamp_ns - int(window_sec * 1e9)
    # Walk backwards from last print ≤ stamp looking for a straddle of L.
    for j in range(hi - 1, 0, -1):
        if ts[j] < lo_ns:
            break
        a, b = float(px[j - 1]), float(px[j])
        if a < level <= b:
            if require_dir is None or require_dir > 0:
                return j, 1, float(ts[j])
        if a > level >= b:
            if require_dir is None or require_dir < 0:
                return j, -1, float(ts[j])
    return -1, 0, float("nan")


def breach_since_cross(
    px: np.ndarray,
    cross_idx: int,
    end_idx: int,
    level: float,
    cross_dir: int,
) -> float:
    """Max excursion beyond L from cross through end (inclusive)."""
    if cross_idx < 0 or end_idx < cross_idx or cross_dir == 0:
        return float("nan")
    sl = px[cross_idx : end_idx + 1]
    if len(sl) == 0:
        return float("nan")
    if cross_dir > 0:
        return float(max(0.0, float(np.max(sl)) - level))
    return float(max(0.0, level - float(np.min(sl))))


def _reclaimed(entry_px: float, level: float, cross_dir: int, eps: float) -> int:
    """After an up-pierce, reclaimed means entry ≤ L (short side).
    After a down-pierce, reclaimed means entry ≥ L (long side).
    """
    if not np.isfinite(entry_px) or cross_dir == 0:
        return 0
    if cross_dir > 0:
        return 1 if entry_px <= level + eps else 0
    return 1 if entry_px >= level - eps else 0


def _still_beyond(entry_px: float, level: float, cross_dir: int, eps: float) -> int:
    if not np.isfinite(entry_px) or cross_dir == 0:
        return 0
    if cross_dir > 0:
        return 1 if entry_px > level + eps else 0
    return 1 if entry_px < level - eps else 0


def _build_minute_closes(trades: pa.Table, *, pts_per_tick: float) -> tuple[np.ndarray, np.ndarray]:
    """Completed 1-min bar end_ns and closes (causal)."""
    bars = trades_to_minute_bars(trades, pts_per_tick=pts_per_tick)
    if not bars:
        return np.asarray([], dtype=np.int64), np.asarray([], dtype=np.float64)
    end_ns = np.asarray([b.end_ns for b in bars], dtype=np.int64)
    closes = np.asarray([b.close for b in bars], dtype=np.float64)
    return end_ns, closes


def _sma_at(closes: np.ndarray, i: int, length: int) -> float:
    if i < 0 or length <= 0 or i + 1 < length:
        return float("nan")
    return float(np.mean(closes[i + 1 - length : i + 1]))


def _ema_series(closes: np.ndarray, length: int) -> np.ndarray:
    n = len(closes)
    out = np.full(n, np.nan)
    if n == 0 or length <= 0:
        return out
    alpha = 2.0 / (length + 1.0)
    # Seed with SMA of first ``length`` closes when available.
    if n < length:
        return out
    out[length - 1] = float(np.mean(closes[:length]))
    for i in range(length, n):
        out[i] = alpha * closes[i] + (1.0 - alpha) * out[i - 1]
    return out


def trend_states_at(
    bar_end_ns: np.ndarray,
    closes: np.ndarray,
    stamp_ns: int,
    *,
    trade_ts: np.ndarray | None = None,
    trade_px: np.ndarray | None = None,
    trade_sz: np.ndarray | None = None,
    vwap_from_ns: int | None = None,
    bars_for_regime=None,
) -> dict[str, int]:
    """Causal trend codes at stamp: +1 up / −1 down / 0 unknown.

    Primary ``sma50``: last completed close vs SMA50 and SMA50 slope over
    5 completed bars (both must agree).
    """
    out = {
        "sma20": 0,
        "sma50": 0,
        "sma100": 0,
        "ema20": 0,
        "ema50": 0,
        "net15": 0,
        "net30": 0,
        "net60": 0,
        "cd_ma": 0,
        "vwap_side": 0,
    }
    if len(bar_end_ns) == 0:
        return out
    i = int(np.searchsorted(bar_end_ns, stamp_ns, side="right") - 1)
    if i < 0:
        return out

    def _sma_trend(length: int, slope_bars: int = 5) -> int:
        if i + 1 < length or i < slope_bars:
            return 0
        sma_now = _sma_at(closes, i, length)
        sma_prev = _sma_at(closes, i - slope_bars, length)
        if not (np.isfinite(sma_now) and np.isfinite(sma_prev)):
            return 0
        slope = sma_now - sma_prev
        above = closes[i] > sma_now
        below = closes[i] < sma_now
        if above and slope > 0:
            return 1
        if below and slope < 0:
            return -1
        return 0

    out["sma20"] = _sma_trend(20)
    out["sma50"] = _sma_trend(50)  # primary
    out["sma100"] = _sma_trend(100)

    ema20 = _ema_series(closes, 20)
    ema50 = _ema_series(closes, 50)
    for name, series, length in (("ema20", ema20, 20), ("ema50", ema50, 50)):
        if i < length - 1 or not np.isfinite(series[i]):
            continue
        # Slope over 5 bars when available
        j = i - 5
        slope_ok = j >= length - 1 and np.isfinite(series[j])
        slope = (series[i] - series[j]) if slope_ok else 0.0
        if closes[i] > series[i] and slope > 0:
            out[name] = 1
        elif closes[i] < series[i] and slope < 0:
            out[name] = -1

    # Net of completed minutes (regime-style)
    for win, key in ((15, "net15"), (30, "net30"), (60, "net60")):
        i0 = max(0, i + 1 - win)
        if i0 > i:
            continue
        net = float(closes[i] - closes[i0])
        if abs(net) < 1e-9:
            out[key] = 0
        else:
            out[key] = 1 if net > 0 else -1

    # VWAP side vs last print
    if trade_ts is not None and trade_px is not None and trade_sz is not None and len(trade_ts):
        k = int(np.searchsorted(trade_ts, stamp_ns, side="right"))
        j0 = 0
        if vwap_from_ns is not None:
            j0 = int(np.searchsorted(trade_ts, vwap_from_ns, side="left"))
        if k > j0:
            vv = float(trade_sz[j0:k].sum())
            if vv > 0:
                vwap = float((trade_px[j0:k] * trade_sz[j0:k]).sum() / vv)
                last = float(trade_px[k - 1])
                if last > vwap:
                    out["vwap_side"] = 1
                elif last < vwap:
                    out["vwap_side"] = -1

    # CD-MA trend (optional; filled by annotate when CD series available)
    return out


def _episode_at_level(
    ts: np.ndarray,
    px: np.ndarray,
    stamp_ns: int,
    level: float,
    *,
    cfg: WholeHundredConfig,
    side: int = 0,
) -> dict:
    """Core crossing / breach / reclaim fields for one level at one stamp.

    When ``side`` is set, the pierce direction is the one that traps the
    opposing aggressors for a fade: short (−1) → up-pierce; long (+1) →
    down-pierce. That way a reclaim print back through L is not selected
    as the crossing episode.
    """
    empty = {
        "level": level,
        "dist_signed": float("nan"),
        "dist_abs": float("nan"),
        "cross_dir": 0,
        "cross_age_sec": float("nan"),
        "breach_pts": float("nan"),
        "reclaimed": 0,
        "still_beyond": 0,
        "touched_band": 0,
        "approach_from_below": 0,
        "entry_px": float("nan"),
    }
    entry = _last_px(ts, px, stamp_ns)
    if not np.isfinite(entry) or not np.isfinite(level):
        return empty
    dist_s = entry - level
    out = {
        "level": float(level),
        "dist_signed": float(dist_s),
        "dist_abs": float(abs(dist_s)),
        "cross_dir": 0,
        "cross_age_sec": float("nan"),
        "breach_pts": float("nan"),
        "reclaimed": 0,
        "still_beyond": 0,
        "touched_band": 0,
        "approach_from_below": 0,
        "entry_px": float(entry),
    }
    hi = int(np.searchsorted(ts, stamp_ns, side="right"))
    if hi <= 0:
        return out
    end_idx = hi - 1
    lo_ns = stamp_ns - int(cfg.cross_window_sec * 1e9)
    lo = int(np.searchsorted(ts, lo_ns, side="left"))

    # Band touch in window (any print within ±band of L)
    if hi > lo:
        near = np.abs(px[lo:hi] - level) <= cfg.band_pts + cfg.eps_pts
        out["touched_band"] = 1 if bool(np.any(near)) else 0

    # Pierce dir for fade: short looks for up-pierce; long for down-pierce.
    # If side unknown, fall back to whichever pierce matches reclaim geometry.
    if side < 0:
        require_dir: int | None = 1
    elif side > 0:
        require_dir = -1
    else:
        # Prefer pierce that leaves us reclaimed: entry≤L → up; entry≥L → down
        require_dir = 1 if entry <= level else -1

    cross_idx, cross_dir, cross_ts = find_crossing(
        ts, px, stamp_ns, level,
        window_sec=cfg.cross_window_sec,
        require_dir=require_dir,
    )
    out["cross_dir"] = int(cross_dir)
    if cross_idx >= 0 and cross_dir != 0:
        out["cross_age_sec"] = float((stamp_ns - int(cross_ts)) / 1e9)
        out["breach_pts"] = breach_since_cross(px, cross_idx, end_idx, level, cross_dir)
        out["reclaimed"] = _reclaimed(entry, level, cross_dir, cfg.eps_pts)
        out["still_beyond"] = _still_beyond(entry, level, cross_dir, cfg.eps_pts)
        out["approach_from_below"] = 1 if cross_dir > 0 else 0
    return out


def _arm_flags(
    ep: dict,
    side: int,
    trend: int,
    *,
    cfg: WholeHundredConfig,
    trend_sma100: int = 0,
) -> dict[str, int]:
    """Compute A/B/C/D keep flags for one episode + host side + trend."""
    dist = ep["dist_abs"]
    breach = ep["breach_pts"]
    age = ep["cross_age_sec"]
    cross_dir = int(ep["cross_dir"])
    reclaimed = int(ep["reclaimed"])
    still = int(ep["still_beyond"])
    touched = int(ep["touched_band"])
    entry = ep["entry_px"]
    level = ep["level"]

    in_band = np.isfinite(dist) and dist <= cfg.band_pts + cfg.eps_pts
    age_hi = (
        cfg.cross_window_sec if cfg.age_max_sec is None else float(cfg.age_max_sec)
    )
    age_ok = (
        np.isfinite(age)
        and float(cfg.age_min_sec) - 1e-9 <= age <= age_hi + 1e-9
    )
    pierce = (
        cross_dir != 0
        and np.isfinite(breach)
        and breach >= cfg.breach_min_pts - cfg.eps_pts
        and breach <= cfg.breach_max_pts + cfg.eps_pts
    )
    # Fade side implied by cross: up-pierce → short (−1); down-pierce → long (+1)
    fade_side = -cross_dir if cross_dir != 0 else 0
    side_ok = side != 0 and fade_side != 0 and int(side) == int(fade_side)
    # Trend-aligned fade: short only in downtrend, long only in uptrend.
    # EXP-0106 may replace SMA with an external context filter — then
    # ``require_sma_trend=False`` so geometry-only A is ANDed later.
    if not cfg.require_sma_trend:
        trend_ok = True
    else:
        trend_ok = (
            (side < 0 and trend < 0) or (side > 0 and trend > 0)
        )
        if cfg.require_dual_sma:
            # SMA50 and SMA100 must agree and both be non-zero
            dual = (
                trend != 0
                and trend_sma100 != 0
                and int(np.sign(trend)) == int(np.sign(trend_sma100))
            )
            trend_ok = trend_ok and dual

    a = int(
        pierce
        and age_ok
        and reclaimed == 1
        and in_band
        and side_ok
        and trend_ok
    )
    # B: touched band, never pierced (breach==0 or no cross), back outside approach
    # Approach from below → reject means entry < L (failed to hold above).
    # Approach from above → entry > L.
    b_reject = 0
    if touched and (not pierce) and np.isfinite(entry) and np.isfinite(level):
        # No pierce: either no cross or breach==0
        no_pierce = (cross_dir == 0) or (
            np.isfinite(breach) and breach < cfg.breach_min_pts - cfg.eps_pts
        )
        if no_pierce and age_ok:
            # Require we were in band and are now on the approach-origin side
            # outside or at L. Without a cross, infer approach from path:
            # if min in window was below L and max above L without printing
            # beyond meaningfully — simplify: entry on fade side of L and
            # side matches fade from "touched from below if entry≤L".
            if entry <= level + cfg.eps_pts and side < 0 and trend < 0 and in_band:
                b_reject = 1
            elif entry >= level - cfg.eps_pts and side > 0 and trend > 0 and in_band:
                b_reject = 1
        elif no_pierce and in_band and trend_ok and (
            (side < 0 and entry <= level + cfg.eps_pts)
            or (side > 0 and entry >= level - cfg.eps_pts)
        ):
            # Soft B: in band, trend-aligned, on fade side, no pierce
            b_reject = 1

    c = int(in_band and trend_ok and side != 0)
    d = int(
        pierce
        and age_ok
        and still == 1
        and in_band
        and side_ok  # host side still matches the pierce fade direction
        and trend_ok
    )
    return {"A": a, "B": b_reject, "C": c, "D": d, "fade_side": fade_side}


def annotate_whole_hundred(
    events: pa.Table,
    nq_trades: pa.Table,
    *,
    cfg: WholeHundredConfig | None = None,
    vwap_from_ns: int | None = None,
    cd_ma_trend: np.ndarray | None = None,
) -> pa.Table:
    """Append whole-hundred + arm flags for primary levels and placebo.

    Columns (primary / placebo prefixed ``wh_`` / ``wh50_``):
      level, dist, dist_signed, cross_dir, cross_age_sec, breach_pts,
      reclaimed, still_beyond, touched_band, entry_px,
      trend_sma50 (primary), + other trend codes,
      keep_A / keep_B / keep_C / keep_D,
      and ``wh_primary_keep`` (= keep_A on whole hundreds).

    When ``cd_ma_trend`` is None and ``cfg.wire_cd_ma``, builds the 22-tick
    CD series and looks up ``cd_ma_trend`` at each stamp (fixes the dead
    ``wh_trend_cd_ma`` column from EXP-0103).
    """
    cfg = cfg or WholeHundredConfig()
    if events.num_rows == 0:
        return events

    ts, px = _sorted_trades(nq_trades, pts_per_tick=cfg.pts_per_tick)
    bar_end, closes = _build_minute_closes(nq_trades, pts_per_tick=cfg.pts_per_tick)
    # Trade arrays for VWAP
    if nq_trades.num_rows:
        tsz = nq_trades.column("size").to_numpy().astype(np.float64)
        order = np.argsort(nq_trades.column("ts_ns").to_numpy().astype(np.int64), kind="stable")
        trade_ts = nq_trades.column("ts_ns").to_numpy().astype(np.int64)[order]
        trade_px = nq_trades.column("price").to_numpy().astype(np.float64)[order] * cfg.pts_per_tick
        trade_sz = tsz[order]
    else:
        trade_ts = trade_px = trade_sz = np.asarray([], dtype=np.float64)

    ev_ts = events.column("event_ts_ns").to_numpy().astype(np.int64)
    sides = events.column("side").to_numpy().astype(int)
    n = len(ev_ts)

    # Wire CD-MA when caller did not supply it
    if cd_ma_trend is None and cfg.wire_cd_ma and nq_trades.num_rows:
        try:
            from research.features.cd import build_cd_series, lookup_cd_at_events

            cd = build_cd_series(nq_trades)
            fields = lookup_cd_at_events(cd, ev_ts) if cd.num_rows else {}
            cd_ma_trend = fields.get("cd_ma_trend")
        except Exception:
            cd_ma_trend = None

    def _alloc():
        return {
            "level": np.full(n, np.nan),
            "dist": np.full(n, np.nan),
            "dist_signed": np.full(n, np.nan),
            "cross_dir": np.zeros(n, dtype=np.int8),
            "cross_age_sec": np.full(n, np.nan),
            "breach_pts": np.full(n, np.nan),
            "reclaimed": np.zeros(n, dtype=np.int8),
            "still_beyond": np.zeros(n, dtype=np.int8),
            "touched_band": np.zeros(n, dtype=np.int8),
            "entry_px": np.full(n, np.nan),
            "keep_A": np.zeros(n, dtype=np.int8),
            "keep_B": np.zeros(n, dtype=np.int8),
            "keep_C": np.zeros(n, dtype=np.int8),
            "keep_D": np.zeros(n, dtype=np.int8),
            "fade_side": np.zeros(n, dtype=np.int8),
        }

    prim = _alloc()
    plac = _alloc()
    trend_cols = {
        "trend_sma20": np.zeros(n, dtype=np.int8),
        "trend_sma50": np.zeros(n, dtype=np.int8),
        "trend_sma100": np.zeros(n, dtype=np.int8),
        "trend_ema20": np.zeros(n, dtype=np.int8),
        "trend_ema50": np.zeros(n, dtype=np.int8),
        "trend_net15": np.zeros(n, dtype=np.int8),
        "trend_net30": np.zeros(n, dtype=np.int8),
        "trend_net60": np.zeros(n, dtype=np.int8),
        "trend_cd_ma": np.zeros(n, dtype=np.int8),
        "trend_vwap_side": np.zeros(n, dtype=np.int8),
    }

    for i, stamp in enumerate(ev_ts):
        side = int(sides[i])
        entry = _last_px(ts, px, int(stamp))
        trends = trend_states_at(
            bar_end,
            closes,
            int(stamp),
            trade_ts=trade_ts,
            trade_px=trade_px,
            trade_sz=trade_sz,
            vwap_from_ns=vwap_from_ns,
        )
        if cd_ma_trend is not None and i < len(cd_ma_trend) and np.isfinite(cd_ma_trend[i]):
            trends["cd_ma"] = int(np.sign(cd_ma_trend[i]))
        for k, v in trends.items():
            col = f"trend_{k}" if not k.startswith("trend_") else k
            # map keys
            key = {
                "sma20": "trend_sma20",
                "sma50": "trend_sma50",
                "sma100": "trend_sma100",
                "ema20": "trend_ema20",
                "ema50": "trend_ema50",
                "net15": "trend_net15",
                "net30": "trend_net30",
                "net60": "trend_net60",
                "cd_ma": "trend_cd_ma",
                "vwap_side": "trend_vwap_side",
            }.get(k, col)
            if key in trend_cols:
                trend_cols[key][i] = int(v)

        primary_trend = int(trends.get("sma50", 0))
        sma100_trend = int(trends.get("sma100", 0))

        if np.isfinite(entry):
            L = nearest_level(entry, cfg.level_step_pts, 0.0)
            L50 = nearest_level(entry, cfg.level_step_pts, cfg.placebo_offset_pts)
        else:
            L = L50 = float("nan")

        for store, level in ((prim, L), (plac, L50)):
            ep = _episode_at_level(ts, px, int(stamp), level, cfg=cfg, side=side)
            store["level"][i] = ep["level"]
            store["dist"][i] = ep["dist_abs"]
            store["dist_signed"][i] = ep["dist_signed"]
            store["cross_dir"][i] = ep["cross_dir"]
            store["cross_age_sec"][i] = ep["cross_age_sec"]
            store["breach_pts"][i] = ep["breach_pts"]
            store["reclaimed"][i] = ep["reclaimed"]
            store["still_beyond"][i] = ep["still_beyond"]
            store["touched_band"][i] = ep["touched_band"]
            store["entry_px"][i] = ep["entry_px"]
            flags = _arm_flags(
                ep, side, primary_trend, cfg=cfg, trend_sma100=sma100_trend
            )
            store["keep_A"][i] = flags["A"]
            store["keep_B"][i] = flags["B"]
            store["keep_C"][i] = flags["C"]
            store["keep_D"][i] = flags["D"]
            store["fade_side"][i] = flags["fade_side"]

    out = events
    # Primary columns
    rename = {
        "level": "wh_level",
        "dist": "wh_dist",
        "dist_signed": "wh_dist_signed",
        "cross_dir": "wh_cross_dir",
        "cross_age_sec": "wh_cross_age_sec",
        "breach_pts": "wh_breach_pts",
        "reclaimed": "wh_reclaimed",
        "still_beyond": "wh_still_beyond",
        "touched_band": "wh_touched_band",
        "entry_px": "wh_entry_px",
        "keep_A": "wh_keep_A",
        "keep_B": "wh_keep_B",
        "keep_C": "wh_keep_C",
        "keep_D": "wh_keep_D",
        "fade_side": "wh_fade_side",
    }
    for src, dst in rename.items():
        arr = prim[src]
        typ = pa.float64() if arr.dtype.kind == "f" else pa.int8()
        if dst in out.column_names:
            out = out.drop(dst)
        out = out.append_column(dst, pa.array(arr, type=typ))

    # Placebo columns
    for src, name in rename.items():
        dst = name.replace("wh_", "wh50_", 1)
        arr = plac[src]
        typ = pa.float64() if arr.dtype.kind == "f" else pa.int8()
        if dst in out.column_names:
            out = out.drop(dst)
        out = out.append_column(dst, pa.array(arr, type=typ))

    for name, arr in trend_cols.items():
        dst = f"wh_{name}"
        if dst in out.column_names:
            out = out.drop(dst)
        out = out.append_column(dst, pa.array(arr, type=pa.int8()))

    # Convenience: primary keep = A
    if "wh_primary_keep" in out.column_names:
        out = out.drop("wh_primary_keep")
    out = out.append_column("wh_primary_keep", pa.array(prim["keep_A"], type=pa.int8()))
    return out


def filter_keep(events: pa.Table, col: str) -> pa.Table:
    if events.num_rows == 0 or col not in events.column_names:
        return pa.table({})
    mk = events.column(col).to_numpy().astype(np.int8) == 1
    return events.take(np.where(mk)[0]) if mk.any() else pa.table({})
