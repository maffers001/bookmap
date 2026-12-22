"""
Tick-path policy simulator for EXP-0101.

Baseline race: fixed TP 12.5 / SL 30 / time cap.
Policies P1–P6 are path-dependent state machines from entry (independent of
the discretionary actual exit).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from research.live_mgmt import BASELINE_SL, BASELINE_TP

PTS_PER_TICK = 0.25
SEC = 1_000_000_000


@dataclass
class SimConfig:
    tp_pts: float = BASELINE_TP
    sl_pts: float = BASELINE_SL
    time_cap_sec: float = 300.0
    commission_pts_rt: float = 0.25
    slip_ticks: float = 0.0
    pts_per_tick: float = PTS_PER_TICK


@dataclass
class RaceResult:
    policy: str
    exit_reason: str
    pnl_pts_gross: float
    pnl_pts_net: float
    mfe: float
    mae: float
    time_to_exit_sec: float
    hit_tp: bool
    hit_sl: bool
    tp_used: float
    sl_used: float
    extras: dict = field(default_factory=dict)


def _signed_pnl(side: int, entry: float, exit_px: float) -> float:
    return side * (exit_px - entry)


def _apply_slip(side: int, exit_px: float, reason: str, slip_pts: float) -> float:
    """Adverse slip on stop/scratch; ignore on target for conservatism optional.
    Apply adverse to all exits for sensitivity.
    """
    if slip_pts <= 0:
        return exit_px
    # adverse: long exits lower, short exits higher
    return exit_px - side * slip_pts


def replay_path(
    ts: np.ndarray,
    px_pts: np.ndarray,
    entry_ns: int,
    entry_px: float,
    side: int,
    *,
    tp_pts: float,
    sl_pts: float,
    time_cap_sec: float,
    slip_ticks: float = 0.0,
    commission_pts_rt: float = 0.25,
    pts_per_tick: float = PTS_PER_TICK,
    trail_after_mfe: Optional[float] = None,
    trail_offset: Optional[float] = None,
    dynamic_tp_fn=None,
    dynamic_sl_fn=None,
    early_exit_fn=None,
    policy: str = "baseline",
) -> RaceResult:
    """First-touch race on the trade tape from entry.

    dynamic_tp_fn(state) -> new tp or None
    dynamic_sl_fn(state) -> new sl or None
    early_exit_fn(state) -> (True, reason, exit_px) or (False, None, None)
    state keys: t, px, mfe, mae, elapsed_sec, side, entry_px, tp, sl
    """
    slip_pts = slip_ticks * pts_per_tick
    m = ts >= entry_ns
    if not m.any():
        return RaceResult(
            policy=policy,
            exit_reason="no_path",
            pnl_pts_gross=0.0,
            pnl_pts_net=-commission_pts_rt,
            mfe=0.0,
            mae=0.0,
            time_to_exit_sec=0.0,
            hit_tp=False,
            hit_sl=False,
            tp_used=tp_pts,
            sl_used=sl_pts,
        )
    idxs = np.where(m)[0]
    end_ns = entry_ns + int(time_cap_sec * SEC)
    tp = float(tp_pts)
    sl = float(sl_pts)
    mfe = 0.0
    mae = 0.0
    peak_fav = entry_px

    for i in idxs:
        t = int(ts[i])
        if t > end_ns:
            # time stop at last price before end or entry
            j = i - 1 if i > idxs[0] else i
            px = float(px_pts[j]) if j >= 0 else entry_px
            px = _apply_slip(side, px, "time", slip_pts)
            pnl = _signed_pnl(side, entry_px, px)
            return RaceResult(
                policy=policy,
                exit_reason="time",
                pnl_pts_gross=pnl,
                pnl_pts_net=pnl - commission_pts_rt,
                mfe=mfe,
                mae=mae,
                time_to_exit_sec=time_cap_sec,
                hit_tp=False,
                hit_sl=False,
                tp_used=tp,
                sl_used=sl,
            )
        px = float(px_pts[i])
        fav = side * (px - entry_px)
        adv = -fav
        mfe = max(mfe, fav)
        mae = max(mae, adv)
        if fav >= 0:
            peak_fav = px if side > 0 else (peak_fav if side < 0 and px < peak_fav else px)
            if side > 0:
                peak_fav = max(peak_fav, px)
            else:
                peak_fav = min(peak_fav, px)

        elapsed = (t - entry_ns) / SEC
        state = {
            "t": t,
            "px": px,
            "mfe": mfe,
            "mae": mae,
            "elapsed_sec": elapsed,
            "side": side,
            "entry_px": entry_px,
            "tp": tp,
            "sl": sl,
            "peak_fav_px": peak_fav,
        }
        if dynamic_tp_fn is not None:
            nt = dynamic_tp_fn(state)
            if nt is not None:
                tp = float(nt)
                state["tp"] = tp
        if dynamic_sl_fn is not None:
            ns_ = dynamic_sl_fn(state)
            if ns_ is not None:
                sl = float(ns_)
                state["sl"] = sl
        if trail_after_mfe is not None and trail_offset is not None and mfe >= trail_after_mfe:
            # trail stop to lock in mfe - trail_offset
            trail_sl = max(0.0, mfe - trail_offset)
            # convert to stop distance from entry: adverse allowed = -trail? 
            # stop at entry + side*(mfe - trail_offset) meaning SL distance from entry shrinks
            # When trailing, SL becomes: distance from entry to trail price
            # trail price = entry + side * (mfe - trail_offset)
            # sl_dist = mfe - trail_offset (favourable locked)
            # Actually for a stop: price hits entry - side*sl
            # We want stop at entry + side*(mfe - trail_offset) when mfe-trail_offset > 0 → BE+ 
            # So effective sl distance (adverse from entry) = -(mfe - trail_offset) which is wrong.
            # Better: stop price = peak_fav - side * trail_offset
            stop_px = peak_fav - side * trail_offset
            # Convert to adverse distance from entry
            sl = max(0.0, -side * (stop_px - entry_px))
            state["sl"] = sl

        if early_exit_fn is not None:
            do, reason, exit_px = early_exit_fn(state)
            if do:
                exit_px = _apply_slip(side, float(exit_px), reason, slip_pts)
                pnl = _signed_pnl(side, entry_px, exit_px)
                return RaceResult(
                    policy=policy,
                    exit_reason=reason,
                    pnl_pts_gross=pnl,
                    pnl_pts_net=pnl - commission_pts_rt,
                    mfe=mfe,
                    mae=mae,
                    time_to_exit_sec=elapsed,
                    hit_tp=False,
                    hit_sl=False,
                    tp_used=tp,
                    sl_used=sl,
                )

        # Target / stop checks (adverse first within same print for conservatism)
        stop_px = entry_px - side * sl
        tgt_px = entry_px + side * tp
        hit_sl = (side > 0 and px <= stop_px) or (side < 0 and px >= stop_px)
        hit_tp = (side > 0 and px >= tgt_px) or (side < 0 and px <= tgt_px)
        if hit_sl and hit_tp:
            # same print: adverse first
            exit_px = _apply_slip(side, stop_px, "sl", slip_pts)
            pnl = _signed_pnl(side, entry_px, exit_px)
            return RaceResult(
                policy=policy,
                exit_reason="sl",
                pnl_pts_gross=pnl,
                pnl_pts_net=pnl - commission_pts_rt,
                mfe=mfe,
                mae=mae,
                time_to_exit_sec=elapsed,
                hit_tp=False,
                hit_sl=True,
                tp_used=tp,
                sl_used=sl,
            )
        if hit_sl:
            exit_px = _apply_slip(side, stop_px, "sl", slip_pts)
            pnl = _signed_pnl(side, entry_px, exit_px)
            return RaceResult(
                policy=policy,
                exit_reason="sl",
                pnl_pts_gross=pnl,
                pnl_pts_net=pnl - commission_pts_rt,
                mfe=mfe,
                mae=mae,
                time_to_exit_sec=elapsed,
                hit_tp=False,
                hit_sl=True,
                tp_used=tp,
                sl_used=sl,
            )
        if hit_tp:
            exit_px = _apply_slip(side, tgt_px, "tp", slip_pts)
            pnl = _signed_pnl(side, entry_px, exit_px)
            return RaceResult(
                policy=policy,
                exit_reason="tp",
                pnl_pts_gross=pnl,
                pnl_pts_net=pnl - commission_pts_rt,
                mfe=mfe,
                mae=mae,
                time_to_exit_sec=elapsed,
                hit_tp=True,
                hit_sl=False,
                tp_used=tp,
                sl_used=sl,
            )

    # Path ended before time cap
    px = float(px_pts[idxs[-1]])
    px = _apply_slip(side, px, "eopath", slip_pts)
    pnl = _signed_pnl(side, entry_px, px)
    elapsed = (int(ts[idxs[-1]]) - entry_ns) / SEC
    return RaceResult(
        policy=policy,
        exit_reason="eopath",
        pnl_pts_gross=pnl,
        pnl_pts_net=pnl - commission_pts_rt,
        mfe=mfe,
        mae=mae,
        time_to_exit_sec=elapsed,
        hit_tp=False,
        hit_sl=False,
        tp_used=tp,
        sl_used=sl,
    )


def baseline_race(ts, px_pts, entry_ns, entry_px, side, cfg: SimConfig | None = None) -> RaceResult:
    cfg = cfg or SimConfig()
    return replay_path(
        ts, px_pts, entry_ns, entry_px, side,
        tp_pts=cfg.tp_pts,
        sl_pts=cfg.sl_pts,
        time_cap_sec=cfg.time_cap_sec,
        slip_ticks=cfg.slip_ticks,
        commission_pts_rt=cfg.commission_pts_rt,
        pts_per_tick=cfg.pts_per_tick,
        policy="baseline",
    )


def policy_p1_tp_to_wall(
    ts, px_pts, entry_ns, entry_px, side, *,
    path_dist_pts: float,
    path_consumed: bool = False,
    wall_buffer: float = 0.75,
    cfg: SimConfig | None = None,
) -> RaceResult:
    """TP = wall - buffer when wall 15-35 ahead; if wall inside 12.5, TP in front
    unless wall is being consumed (then keep/extend baseline)."""
    cfg = cfg or SimConfig()
    tp = cfg.tp_pts
    if np.isfinite(path_dist_pts) and path_dist_pts > 0:
        if 15.0 <= path_dist_pts <= 35.0:
            tp = max(cfg.tp_pts, path_dist_pts - wall_buffer)
        elif path_dist_pts < cfg.tp_pts:
            if path_consumed:
                tp = max(cfg.tp_pts, min(25.0, path_dist_pts + 5.0))
            else:
                tp = max(2.0, path_dist_pts - wall_buffer)
    return replay_path(
        ts, px_pts, entry_ns, entry_px, side,
        tp_pts=tp, sl_pts=cfg.sl_pts, time_cap_sec=cfg.time_cap_sec,
        slip_ticks=cfg.slip_ticks, commission_pts_rt=cfg.commission_pts_rt,
        pts_per_tick=cfg.pts_per_tick, policy="P1",
    )


def policy_p2_structural_stop(
    ts, px_pts, entry_ns, entry_px, side, *,
    sup_dist_pts: float,
    buffer_ticks: float = 3.0,
    floor_pts: float = 7.0,
    remain_ratio_at_2s: float = float("nan"),
    traded_through: bool = False,
    cfg: SimConfig | None = None,
) -> RaceResult:
    cfg = cfg or SimConfig()
    slip = cfg.slip_ticks
    buffer_pts = buffer_ticks * cfg.pts_per_tick
    if np.isfinite(sup_dist_pts) and sup_dist_pts > 0:
        sl = float(np.clip(sup_dist_pts + buffer_pts, floor_pts, cfg.sl_pts))
    else:
        sl = cfg.sl_pts

    def early(state):
        # scratch if support collapsed early or traded through
        if traded_through and state["elapsed_sec"] <= 5.0:
            return True, "wall_through", state["px"]
        if (
            np.isfinite(remain_ratio_at_2s)
            and remain_ratio_at_2s < 0.5
            and state["elapsed_sec"] >= 2.0
            and state["elapsed_sec"] <= 5.0
            and state["mfe"] < 4.0
        ):
            return True, "wall_pull", state["px"]
        return False, None, None

    return replay_path(
        ts, px_pts, entry_ns, entry_px, side,
        tp_pts=cfg.tp_pts, sl_pts=sl, time_cap_sec=cfg.time_cap_sec,
        slip_ticks=slip, commission_pts_rt=cfg.commission_pts_rt,
        pts_per_tick=cfg.pts_per_tick, policy="P2",
        early_exit_fn=early,
    )


def policy_p3_momentum_runner(
    ts, px_pts, entry_ns, entry_px, side, *,
    aligned_delta_at_8: float = float("nan"),
    path_clear: bool = True,
    es_confirm: bool = False,
    opposing_absorb: bool = False,
    delta_thresh: float = 50.0,
    extend_tp: float = 25.0,
    cfg: SimConfig | None = None,
) -> RaceResult:
    cfg = cfg or SimConfig()
    armed = {"done": False}

    def dyn_tp(state):
        if armed["done"] or state["mfe"] < 8.0:
            return None
        armed["done"] = True
        if opposing_absorb:
            return max(8.0, state["mfe"])  # tighten to current
        if (
            np.isfinite(aligned_delta_at_8)
            and aligned_delta_at_8 >= delta_thresh
            and path_clear
            and es_confirm
        ):
            return extend_tp
        return None

    def dyn_sl(state):
        if state["mfe"] >= 8.0 and (
            np.isfinite(aligned_delta_at_8)
            and aligned_delta_at_8 >= delta_thresh
            and path_clear
        ):
            return 0.0  # breakeven
        if opposing_absorb and state["mfe"] >= 8.0:
            return max(0.0, state["mfe"] - 2.0)
        return None

    return replay_path(
        ts, px_pts, entry_ns, entry_px, side,
        tp_pts=cfg.tp_pts, sl_pts=cfg.sl_pts, time_cap_sec=cfg.time_cap_sec,
        slip_ticks=cfg.slip_ticks, commission_pts_rt=cfg.commission_pts_rt,
        pts_per_tick=cfg.pts_per_tick, policy="P3",
        dynamic_tp_fn=dyn_tp, dynamic_sl_fn=dyn_sl,
    )


def policy_p4_early_failure(
    ts, px_pts, entry_ns, entry_px, side, *,
    decision_sec: float = 15.0,
    min_progress: float = 2.0,
    against_delta: float = float("nan"),
    cfg: SimConfig | None = None,
) -> RaceResult:
    cfg = cfg or SimConfig()

    def early(state):
        if state["elapsed_sec"] < decision_sec:
            return False, None, None
        if state["elapsed_sec"] > decision_sec + 2.0:
            return False, None, None
        against = (
            np.isfinite(against_delta) and against_delta < 0
        )
        if state["mfe"] < min_progress and (against or state["mae"] >= min_progress):
            return True, "scratch", state["px"]
        return False, None, None

    return replay_path(
        ts, px_pts, entry_ns, entry_px, side,
        tp_pts=cfg.tp_pts, sl_pts=cfg.sl_pts, time_cap_sec=cfg.time_cap_sec,
        slip_ticks=cfg.slip_ticks, commission_pts_rt=cfg.commission_pts_rt,
        pts_per_tick=cfg.pts_per_tick, policy="P4",
        early_exit_fn=early,
    )


def policy_p5_scale_up(
    ts, px_pts, entry_ns, entry_px, side, *,
    mae_5s: float = float("nan"),
    aligned_delta: float = float("nan"),
    support_intact: bool = False,
    mae5_max: float = 2.0,
    delta_min: float = 20.0,
    cfg: SimConfig | None = None,
) -> RaceResult:
    """Sizing overlay: if clean-move signature, simulate 2 lots with shared stop
    risk capped at 1R of baseline. Reported separately.
    """
    cfg = cfg or SimConfig()
    base = baseline_race(ts, px_pts, entry_ns, entry_px, side, cfg)
    clean = (
        np.isfinite(mae_5s)
        and mae_5s <= mae5_max
        and np.isfinite(aligned_delta)
        and aligned_delta >= delta_min
        and support_intact
    )
    if not clean:
        r = baseline_race(ts, px_pts, entry_ns, entry_px, side, cfg)
        r.policy = "P5"
        r.extras = {"scaled": False, "lots": 1}
        return r
    # 2 lots: same exit as baseline, double pnl but risk note in extras
    r = RaceResult(
        policy="P5",
        exit_reason=base.exit_reason,
        pnl_pts_gross=base.pnl_pts_gross * 2.0,
        pnl_pts_net=base.pnl_pts_net * 2.0,
        mfe=base.mfe,
        mae=base.mae,
        time_to_exit_sec=base.time_to_exit_sec,
        hit_tp=base.hit_tp,
        hit_sl=base.hit_sl,
        tp_used=base.tp_used,
        sl_used=base.sl_used,
        extras={"scaled": True, "lots": 2, "risk_note": "2x notional; stop shared"},
    )
    return r


def policy_p6_giveback_trail(
    ts, px_pts, entry_ns, entry_px, side, *,
    arm_mfe: float = 8.0,
    trail_offset: float = 4.0,
    cfg: SimConfig | None = None,
) -> RaceResult:
    cfg = cfg or SimConfig()
    return replay_path(
        ts, px_pts, entry_ns, entry_px, side,
        tp_pts=cfg.tp_pts, sl_pts=cfg.sl_pts, time_cap_sec=cfg.time_cap_sec,
        slip_ticks=cfg.slip_ticks, commission_pts_rt=cfg.commission_pts_rt,
        pts_per_tick=cfg.pts_per_tick, policy="P6",
        trail_after_mfe=arm_mfe, trail_offset=trail_offset,
    )


def label_excursions(
    ts, px_pts, entry_ns, entry_px, side, horizons_sec=(30, 60, 120, 300)
) -> dict:
    out = {}
    for h in horizons_sec:
        end = entry_ns + int(h * SEC)
        m = (ts >= entry_ns) & (ts <= end)
        if not m.any():
            out[f"mfe_{h}"] = float("nan")
            out[f"mae_{h}"] = float("nan")
            continue
        path = px_pts[m]
        if side > 0:
            out[f"mfe_{h}"] = float(np.max(path) - entry_px)
            out[f"mae_{h}"] = float(entry_px - np.min(path))
        else:
            out[f"mfe_{h}"] = float(entry_px - np.min(path))
            out[f"mae_{h}"] = float(np.max(path) - entry_px)
    return out
