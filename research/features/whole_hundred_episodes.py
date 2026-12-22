"""Standalone whole-hundred approach episodes (H102 / EXP-0104).

Scan NQ prints for claim → trap/reclaim episodes at arithmetic hundreds,
independent of any host trigger. Primary claim geometry: breach in [10, 20]
pts (looks like acceptance), then first print back on the origin side.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pyarrow as pa

from research.features.whole_hundred import (
    WholeHundredConfig,
    _build_minute_closes,
    _last_px,
    _sorted_trades,
    nearest_level,
    trend_states_at,
)

PTS_PER_TICK = 0.25


@dataclass
class EpisodeConfig:
    level_step_pts: float = 100.0
    placebo_offset_pts: float = 50.0
    band_pts: float = 5.0
    approach_min_pts: float = 20.0
    # Primary claim breach band
    claim_breach_min_pts: float = 10.0
    claim_breach_max_pts: float = 20.0
    # Neighbour breach bands (descriptive)
    neighbour_breach_bands: tuple[tuple[float, float], ...] = (
        (2.0, 5.0),
        (5.0, 10.0),
        (20.0, 30.0),
    )
    cooldown_sec: float = 60.0  # min gap between episodes on same L
    pts_per_tick: float = PTS_PER_TICK
    eps_pts: float = 1e-9
    require_dual_sma: bool = True
    wire_cd_ma: bool = True
    # Max look-forward after breach peak to find reclaim (else still-beyond)
    reclaim_max_sec: float = 300.0


@dataclass
class Episode:
    level: float
    claim_dir: int  # +1 up-claim / −1 down-claim
    approach_start_ts_ns: int
    cross_ts_ns: int
    peak_ts_ns: int
    peak_px: float
    breach_pts: float
    reclaim_ts_ns: int  # 0 if never reclaimed in window
    reclaim_px: float
    approach_pts: float
    is_first_touch: int
    is_placebo: int


def _breach_band_label(breach: float, cfg: EpisodeConfig) -> str:
    if not np.isfinite(breach):
        return "breach_na"
    if (
        cfg.claim_breach_min_pts - cfg.eps_pts
        <= breach
        <= cfg.claim_breach_max_pts + cfg.eps_pts
    ):
        return "breach_10_20"
    for lo, hi in cfg.neighbour_breach_bands:
        if lo < breach <= hi + cfg.eps_pts:
            return f"breach_{int(lo)}_{int(hi)}"
    if breach <= 2.0 + cfg.eps_pts:
        return "breach_0_2"
    return "breach_other"


def detect_episodes(
    trades: pa.Table,
    *,
    cfg: EpisodeConfig | None = None,
    placebo: bool = False,
) -> list[Episode]:
    """Detect claim→reclaim episodes on whole hundreds (or half-hundreds)."""
    cfg = cfg or EpisodeConfig()
    offset = cfg.placebo_offset_pts if placebo else 0.0
    ts, px = _sorted_trades(trades, pts_per_tick=cfg.pts_per_tick)
    if len(ts) < 10:
        return []

    episodes: list[Episode] = []
    touched_levels: set[float] = set()
    last_ep_ts: dict[float, int] = {}
    i = 1
    n = len(ts)
    while i < n:
        # Walk looking for a print that crosses a level
        a, b = float(px[i - 1]), float(px[i])
        # Candidate levels near either print
        candidates = {
            nearest_level(a, cfg.level_step_pts, offset),
            nearest_level(b, cfg.level_step_pts, offset),
        }
        found = None
        for L in candidates:
            if not np.isfinite(L):
                continue
            up = a < L <= b
            dn = a > L >= b
            if not (up or dn):
                continue
            claim_dir = 1 if up else -1
            # Cooldown per level
            prev = last_ep_ts.get(L, -10**18)
            if int(ts[i]) - prev < int(cfg.cooldown_sec * 1e9):
                continue
            # Approach: look back for path of ≥ approach_min_pts into L
            # Origin side = below L for up-claim, above for down-claim
            j0 = i - 1
            look_back_ns = int(ts[i]) - int(600 * 1e9)  # 10 min max approach
            while j0 > 0 and ts[j0] >= look_back_ns:
                if claim_dir > 0 and px[j0] <= L - cfg.approach_min_pts:
                    break
                if claim_dir < 0 and px[j0] >= L + cfg.approach_min_pts:
                    break
                j0 -= 1
            if claim_dir > 0:
                approach_ok = px[j0] <= L - cfg.approach_min_pts + cfg.eps_pts
                approach_pts = float(L - px[j0]) if approach_ok else 0.0
            else:
                approach_ok = px[j0] >= L + cfg.approach_min_pts - cfg.eps_pts
                approach_pts = float(px[j0] - L) if approach_ok else 0.0
            if not approach_ok:
                continue

            # Track breach peak after cross
            peak_i = i
            peak_px = float(px[i])
            reclaim_i = -1
            reclaim_deadline = int(ts[i]) + int(cfg.reclaim_max_sec * 1e9)
            k = i + 1
            while k < n and int(ts[k]) <= reclaim_deadline:
                cur = float(px[k])
                if claim_dir > 0:
                    if cur > peak_px:
                        peak_px = cur
                        peak_i = k
                    if cur <= L + cfg.eps_pts:
                        reclaim_i = k
                        break
                else:
                    if cur < peak_px:
                        peak_px = cur
                        peak_i = k
                    if cur >= L - cfg.eps_pts:
                        reclaim_i = k
                        break
                k += 1

            breach = (
                float(peak_px - L) if claim_dir > 0 else float(L - peak_px)
            )
            breach = max(0.0, breach)
            is_first = 0 if L in touched_levels else 1
            touched_levels.add(L)
            last_ep_ts[L] = int(ts[i])
            found = Episode(
                level=float(L),
                claim_dir=claim_dir,
                approach_start_ts_ns=int(ts[j0]),
                cross_ts_ns=int(ts[i]),
                peak_ts_ns=int(ts[peak_i]),
                peak_px=float(peak_px),
                breach_pts=float(breach),
                reclaim_ts_ns=int(ts[reclaim_i]) if reclaim_i >= 0 else 0,
                reclaim_px=float(px[reclaim_i]) if reclaim_i >= 0 else float("nan"),
                approach_pts=float(approach_pts),
                is_first_touch=is_first,
                is_placebo=1 if placebo else 0,
            )
            # Advance past peak (or reclaim) to avoid double-counting
            i = max(peak_i, reclaim_i if reclaim_i >= 0 else peak_i) + 1
            episodes.append(found)
            break
        if found is None:
            i += 1
    return episodes


def episodes_to_events(
    episodes: list[Episode],
    trades: pa.Table,
    *,
    cfg: EpisodeConfig | None = None,
    entry_mode: str = "reclaim",
    vwap_from_ns: int | None = None,
) -> pa.Table:
    """Convert episodes to labelled event table with trend / keep flags.

    ``entry_mode``: reclaim | reclaim_plus_5s | reclaim_plus_10s | still_beyond_peak
    Side = fade of claim (−claim_dir).
    """
    cfg = cfg or EpisodeConfig()
    if not episodes:
        return pa.table({})

    ts, px = _sorted_trades(trades, pts_per_tick=cfg.pts_per_tick)
    bar_end, closes = _build_minute_closes(trades, pts_per_tick=cfg.pts_per_tick)
    if trades.num_rows:
        order = np.argsort(trades.column("ts_ns").to_numpy().astype(np.int64), kind="stable")
        trade_ts = trades.column("ts_ns").to_numpy().astype(np.int64)[order]
        trade_px = trades.column("price").to_numpy().astype(np.float64)[order] * cfg.pts_per_tick
        trade_sz = trades.column("size").to_numpy().astype(np.float64)[order]
    else:
        trade_ts = trade_px = trade_sz = np.asarray([], dtype=np.float64)

    # Optional CD
    cd_lookup = None
    if cfg.wire_cd_ma and trades.num_rows:
        try:
            from research.features.cd import build_cd_series, lookup_cd_at_events

            cd = build_cd_series(trades)
            cd_lookup = cd
        except Exception:
            cd_lookup = None

    rows: list[dict] = []
    for ep in episodes:
        fade_side = -ep.claim_dir
        if entry_mode == "still_beyond_peak":
            stamp = ep.peak_ts_ns
            if ep.reclaim_ts_ns and ep.reclaim_ts_ns <= ep.peak_ts_ns:
                continue
        elif entry_mode == "reclaim":
            if ep.reclaim_ts_ns <= 0:
                continue
            stamp = ep.reclaim_ts_ns
        elif entry_mode == "reclaim_plus_5s":
            if ep.reclaim_ts_ns <= 0:
                continue
            stamp = ep.reclaim_ts_ns + int(5e9)
        elif entry_mode == "reclaim_plus_10s":
            if ep.reclaim_ts_ns <= 0:
                continue
            stamp = ep.reclaim_ts_ns + int(10e9)
        else:
            raise ValueError(f"unknown entry_mode {entry_mode}")

        entry_px = _last_px(ts, px, stamp)
        if not np.isfinite(entry_px):
            continue
        # For delayed reclaim entries, require still on origin side
        if entry_mode.startswith("reclaim"):
            if ep.claim_dir > 0 and entry_px > ep.level + cfg.eps_pts:
                continue  # reclaimed then lost again
            if ep.claim_dir < 0 and entry_px < ep.level - cfg.eps_pts:
                continue

        dist = abs(entry_px - ep.level)
        trends = trend_states_at(
            bar_end, closes, stamp,
            trade_ts=trade_ts, trade_px=trade_px, trade_sz=trade_sz,
            vwap_from_ns=vwap_from_ns,
        )
        if cd_lookup is not None:
            from research.features.cd import lookup_cd_at_events

            fields = lookup_cd_at_events(cd_lookup, np.asarray([stamp], dtype=np.int64))
            ct = fields.get("cd_ma_trend")
            if ct is not None and len(ct) and np.isfinite(ct[0]):
                trends["cd_ma"] = int(np.sign(ct[0]))

        sma50 = int(trends.get("sma50", 0))
        sma100 = int(trends.get("sma100", 0))
        trend_ok = (fade_side < 0 and sma50 < 0) or (fade_side > 0 and sma50 > 0)
        if cfg.require_dual_sma:
            dual = sma50 != 0 and sma100 != 0 and int(np.sign(sma50)) == int(np.sign(sma100))
            trend_ok = trend_ok and dual

        is_primary_breach = (
            cfg.claim_breach_min_pts - cfg.eps_pts
            <= ep.breach_pts
            <= cfg.claim_breach_max_pts + cfg.eps_pts
        )
        is_touch_reject = ep.breach_pts <= cfg.eps_pts  # never pierced meaningfully
        still_beyond = entry_mode == "still_beyond_peak"

        # Primary keep: claim breach 10-20, reclaimed entry, trend aligned, in band
        keep_primary = int(
            is_primary_breach
            and (not still_beyond)
            and ep.reclaim_ts_ns > 0
            and trend_ok
            and dist <= cfg.band_pts + cfg.eps_pts
        )
        keep_touch = int(
            is_touch_reject
            and (not still_beyond)
            and trend_ok
            and dist <= cfg.band_pts + cfg.eps_pts
        )
        keep_still = int(
            still_beyond
            and is_primary_breach
            and trend_ok
            and dist <= cfg.band_pts + cfg.eps_pts
        )

        age_sec = (
            (stamp - ep.cross_ts_ns) / 1e9 if ep.cross_ts_ns else float("nan")
        )
        rows.append({
            "event_ts_ns": int(stamp),
            "side": int(fade_side),
            "wh_level": float(ep.level),
            "wh_dist": float(dist),
            "wh_entry_px": float(entry_px),
            "wh_breach_pts": float(ep.breach_pts),
            "wh_cross_ts_ns": int(ep.cross_ts_ns),
            "wh_peak_ts_ns": int(ep.peak_ts_ns),
            "wh_reclaim_ts_ns": int(ep.reclaim_ts_ns),
            "wh_cross_age_sec": float(age_sec),
            "wh_approach_pts": float(ep.approach_pts),
            "wh_claim_dir": int(ep.claim_dir),
            "wh_is_first_touch": int(ep.is_first_touch),
            "wh_is_placebo": int(ep.is_placebo),
            "wh_breach_band": _breach_band_label(ep.breach_pts, cfg),
            "wh_entry_mode": entry_mode,
            "wh_trend_sma50": sma50,
            "wh_trend_sma100": sma100,
            "wh_trend_cd_ma": int(trends.get("cd_ma", 0)),
            "wh_trend_vwap_side": int(trends.get("vwap_side", 0)),
            "wh_trend_net30": int(trends.get("net30", 0)),
            "wh_keep_primary": keep_primary,
            "wh_keep_touch": keep_touch,
            "wh_keep_still": keep_still,
            "wh_dual_sma_ok": int(
                sma50 != 0 and sma100 != 0 and int(np.sign(sma50)) == int(np.sign(sma100))
            ),
        })

    if not rows:
        return pa.table({})
    cols: dict = {}
    for k in rows[0]:
        vals = [r[k] for r in rows]
        if isinstance(vals[0], str):
            cols[k] = pa.array(vals, type=pa.string())
        elif isinstance(vals[0], float):
            cols[k] = pa.array(vals, type=pa.float64())
        elif k in ("event_ts_ns", "wh_cross_ts_ns", "wh_peak_ts_ns", "wh_reclaim_ts_ns"):
            cols[k] = pa.array(vals, type=pa.int64())
        else:
            cols[k] = pa.array(np.asarray(vals, dtype=np.int8), type=pa.int8())
    return pa.table(cols)


def annotate_confluence(
    events: pa.Table,
    *,
    irt_levels: list[float],
    band_pts: float = 5.0,
) -> pa.Table:
    """Flag episodes whose L is within band of any as-of IRT level."""
    if events.num_rows == 0:
        return events
    levels = events.column("wh_level").to_numpy().astype(np.float64)
    conf = np.zeros(len(levels), dtype=np.int8)
    if irt_levels:
        arr = np.asarray(irt_levels, dtype=np.float64)
        arr = arr[np.isfinite(arr) & (arr != 0.0)]
        for i, L in enumerate(levels):
            if not np.isfinite(L) or len(arr) == 0:
                continue
            if float(np.min(np.abs(arr - L))) <= band_pts:
                conf[i] = 1
    if "wh_irt_confluence" in events.column_names:
        events = events.drop("wh_irt_confluence")
    return events.append_column("wh_irt_confluence", pa.array(conf, type=pa.int8()))
