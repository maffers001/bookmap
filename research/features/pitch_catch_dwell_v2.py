"""Pitch-and-Catch V2 (H116 / EXP-0118).

Revisions vs EXP-0117:
- Peak HV = 250ms cluster vol ≥ mult × rolling avg cluster (not profile density)
- Approach HV = approach contracts/sec ≥ mult × equal-duration pre-approach cps
- Quiet = consolid_cps / dump_cps ≤ quiet_frac (sideways slower than the dump)
- Consolid clock starts after the dump impulse *completes* (bounce ≥ confirm
  from dump extreme), so the sideways range is not inflated by the dump itself
- Min hold default 30s so fires can be bucketed 30–59s vs ≥60s

Entry remains consolidation-extreme breakdown (continuation).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum, auto

import numpy as np
import pyarrow as pa


@dataclass
class PitchCatchDwellV2Config:
    peak_band_pts: float = 2.0  # unused for cluster peak; kept for diagnostics
    peak_window_ms: int = 250
    vol_avg_lookback_ms: int = 60_000
    high_vol_mult: float = 1.5
    approach_leg_pts: float = 20.0
    confirm_pts: float = 5.0
    dump_min_pts: float = 20.0
    dump_max_sec: float = 60.0
    consolid_min_sec: float = 30.0  # floor; buckets split at 60s in the study
    consolid_max_range_pts: float = 15.0
    reclaim_pts: float = 1.0
    quiet_frac: float = 0.70  # consolid_cps / approach_cps
    break_pts: float = 2.0
    lookback_min: float = 30.0  # baseline cps lookback
    cooldown_sec: float = 60.0
    pts_per_tick: float = 0.25
    armed_max_sec: float = 300.0


class _State(Enum):
    SEEKING = auto()
    PITCHED = auto()
    DUMPING = auto()  # dump ≥ min, waiting for bounce to start consolid
    HOLDING = auto()
    ARMED = auto()


@dataclass
class _Episode:
    side: int
    pitch_tick: int
    pitch_ns: int
    peak_vol: float
    approach_vol: float
    approach_sec: float
    approach_cps: float
    baseline_cps: float
    peak_ratio: float
    approach_ratio: float
    dump_ns: int = 0
    dump_tick: int = 0
    dump_extreme_tick: int = 0
    dump_extreme_ns: int = 0
    dump_vol: float = 0.0
    dump_cps: float = float("nan")
    consolid_start_ns: int = 0
    consolid_hi: int = 0
    consolid_lo: int = 0
    consolid_vol: float = 0.0
    consolid_cps: float = float("nan")
    quiet_ratio: float = float("nan")
    hold_sec: float = 0.0


def _pts_to_ticks(pts: float, ppt: float) -> int:
    return max(1, int(round(float(pts) / float(ppt))))


def _trades_arrays(trades: pa.Table) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    ts = trades.column("ts_ns").to_numpy().astype(np.int64)
    px = np.round(trades.column("price").to_numpy().astype(np.float64)).astype(np.int64)
    sz = trades.column("size").to_numpy().astype(np.float64)
    order = np.argsort(ts, kind="stable")
    return ts[order], px[order], sz[order]


def _prefix_sum(sz: np.ndarray) -> np.ndarray:
    return np.concatenate([[0.0], np.cumsum(sz)])


def _cluster_vol(ts: np.ndarray, pref: np.ndarray, t0: int, window_ms: int) -> float:
    w = int(window_ms * 1_000_000)
    lo = int(np.searchsorted(ts, t0 - w // 2, side="left"))
    hi = int(np.searchsorted(ts, t0 + w // 2, side="right"))
    return float(pref[hi] - pref[lo])


def _precompute_avg_cluster(
    ts: np.ndarray, pref: np.ndarray, *, window_ms: int, lookback_ms: int
) -> np.ndarray:
    n = len(ts)
    out = np.zeros(n, dtype=np.float64)
    step = int(window_ms * 1_000_000)
    lb = int(lookback_ms * 1_000_000)
    q: deque[tuple[int, float]] = deque()
    running = 0.0
    next_center = int(ts[0]) + step // 2 if n else 0
    for i in range(n):
        t = int(ts[i])
        while next_center <= t:
            v = _cluster_vol(ts, pref, next_center, window_ms)
            q.append((next_center, v))
            running += v
            next_center += step
        cut = t - lb
        while q and q[0][0] < cut:
            running -= q[0][1]
            q.popleft()
        out[i] = running / len(q) if q else 0.0
    return out


def pitch_catch_dwell_v2_events(
    trades: pa.Table,
    cfg: PitchCatchDwellV2Config | None = None,
    *,
    require_quiet: bool = True,
) -> pa.Table:
    """Emit breakdown fires (and diagnostic fields). No dump-only twin here."""
    cfg = cfg or PitchCatchDwellV2Config()
    if trades.num_rows == 0:
        return pa.table({})

    ppt = float(cfg.pts_per_tick)
    approach_leg = _pts_to_ticks(cfg.approach_leg_pts, ppt)
    confirm = _pts_to_ticks(cfg.confirm_pts, ppt)
    dump_min = _pts_to_ticks(cfg.dump_min_pts, ppt)
    reclaim = _pts_to_ticks(cfg.reclaim_pts, ppt)
    consolid_max = _pts_to_ticks(cfg.consolid_max_range_pts, ppt)
    break_ticks = _pts_to_ticks(cfg.break_pts, ppt)
    dump_max_ns = int(cfg.dump_max_sec * 1e9)
    consolid_min_ns = int(cfg.consolid_min_sec * 1e9)
    armed_max_ns = int(cfg.armed_max_sec * 1e9)
    cooldown_ns = int(cfg.cooldown_sec * 1e9)
    lookback_ns = int(cfg.lookback_min * 60 * 1e9)

    ts, px, sz = _trades_arrays(trades)
    n = len(ts)
    if n == 0:
        return pa.table({})
    pref = _prefix_sum(sz)
    avg_cluster = _precompute_avg_cluster(
        ts,
        pref,
        window_ms=cfg.peak_window_ms,
        lookback_ms=cfg.vol_avg_lookback_ms,
    )

    # Rolling tape for baseline cps + approach window volumes.
    prints: deque[tuple[int, int, float]] = deque()
    rolling_vol = 0.0

    def add_print(ns: int, tick: int, size: float) -> None:
        nonlocal rolling_vol
        prints.append((ns, tick, size))
        rolling_vol += size
        cut = ns - lookback_ns
        while prints and prints[0][0] < cut:
            _, _, s = prints.popleft()
            rolling_vol -= s
        if rolling_vol < 0:
            rolling_vol = 0.0

    def baseline_cps(now_ns: int) -> float:
        if not prints:
            return 0.0
        dur = max(1e-6, (now_ns - prints[0][0]) / 1e9)
        return rolling_vol / dur

    def approach_stats(
        side: int, extreme: int, extreme_ns: int
    ) -> tuple[float, float, float, float, float]:
        """Approach cps vs equal-duration pre-approach cps (chart: loud up-move).

        Returns (approach_vol, approach_sec, approach_cps, pre_cps, approach_ratio).
        """
        if side < 0:
            alo, ahi = extreme - approach_leg, extreme
        else:
            alo, ahi = extreme, extreme + approach_leg
        vol = 0.0
        first_ns = None
        for ns, tick, size in prints:
            if ns > extreme_ns:
                break
            if alo <= tick <= ahi:
                vol += size
                if first_ns is None:
                    first_ns = ns
        if first_ns is None or extreme_ns <= first_ns:
            return 0.0, 0.0, 0.0, 0.0, 0.0
        dur = (extreme_ns - first_ns) / 1e9
        if dur <= 0:
            return vol, 0.0, 0.0, 0.0, 0.0
        cps = vol / dur
        # Equal-duration window immediately before approach start.
        pre_lo = first_ns - int(dur * 1e9)
        pre_vol = 0.0
        for ns, _tick, size in prints:
            if ns >= first_ns:
                break
            if ns >= pre_lo:
                pre_vol += size
        pre_cps = pre_vol / dur if dur > 0 else 0.0
        ratio = cps / pre_cps if pre_cps > 0 else (999.0 if cps > 0 else 0.0)
        return vol, dur, cps, pre_cps, ratio

    state = _State.SEEKING
    ep: _Episode | None = None
    run_hi = -10**18
    run_lo = 10**18
    run_hi_ns = 0
    run_lo_ns = 0
    run_hi_idx = 0
    run_lo_idx = 0
    last_fire_ns = -10**18
    rows: list[dict] = []

    def reset_extremes(tick: int, ns: int, idx: int) -> None:
        nonlocal run_hi, run_lo, run_hi_ns, run_lo_ns, run_hi_idx, run_lo_idx
        run_hi = run_lo = tick
        run_hi_ns = run_lo_ns = ns
        run_hi_idx = run_lo_idx = idx

    def cancel() -> None:
        nonlocal state, ep
        state = _State.SEEKING
        ep = None

    def try_pitch(side: int, extreme: int, extreme_ns: int, idx: int, now_ns: int) -> bool:
        nonlocal state, ep
        if now_ns - last_fire_ns < cooldown_ns:
            return False
        peak_vol = _cluster_vol(ts, pref, extreme_ns, cfg.peak_window_ms)
        avg = float(avg_cluster[idx])
        if avg <= 0 or peak_vol < avg * cfg.high_vol_mult:
            return False
        ap_vol, ap_sec, ap_cps, pre_cps, ap_ratio = approach_stats(
            side, extreme, extreme_ns
        )
        # Require loud approach vs the equal-duration window before it.
        if ap_cps <= 0 or pre_cps <= 0 or ap_ratio < cfg.high_vol_mult:
            return False
        ep = _Episode(
            side=side,
            pitch_tick=extreme,
            pitch_ns=extreme_ns,
            peak_vol=peak_vol,
            approach_vol=ap_vol,
            approach_sec=ap_sec,
            approach_cps=ap_cps,
            baseline_cps=pre_cps,
            peak_ratio=peak_vol / avg,
            approach_ratio=ap_ratio,
        )
        state = _State.PITCHED
        return True

    def quiet_ok(episode: _Episode) -> bool:
        if episode.hold_sec <= 0:
            return False
        episode.consolid_cps = episode.consolid_vol / episode.hold_sec
        dump_sec = (episode.dump_extreme_ns - episode.pitch_ns) / 1e9
        if dump_sec <= 0 or episode.dump_vol <= 0:
            return False
        episode.dump_cps = episode.dump_vol / dump_sec
        episode.quiet_ratio = episode.consolid_cps / episode.dump_cps
        return episode.quiet_ratio <= cfg.quiet_frac

    def emit(event_ts: int, entry_tick: int, episode: _Episode) -> None:
        rows.append(
            {
                "event_ts_ns": int(event_ts),
                "side": int(episode.side),
                "event_type": "pc_dwell_v2",
                "pitch_ts_ns": int(episode.pitch_ns),
                "pitch_price_ticks": int(episode.pitch_tick),
                "dump_ts_ns": int(episode.dump_ns),
                "dump_price_ticks": int(episode.dump_extreme_tick),
                "consolid_start_ns": int(episode.consolid_start_ns),
                "consolid_hi_ticks": int(episode.consolid_hi),
                "consolid_lo_ticks": int(episode.consolid_lo),
                "entry_price_ticks": int(entry_tick),
                "peak_vol": float(episode.peak_vol),
                "peak_ratio": float(episode.peak_ratio),
                "approach_vol": float(episode.approach_vol),
                "approach_sec": float(episode.approach_sec),
                "approach_cps": float(episode.approach_cps),
                "baseline_cps": float(episode.baseline_cps),
                "approach_ratio": float(episode.approach_ratio),
                "consolid_vol": float(episode.consolid_vol),
                "consolid_cps": float(episode.consolid_cps),
                "dump_vol": float(episode.dump_vol),
                "dump_cps": float(episode.dump_cps),
                "quiet_ratio": float(episode.quiet_ratio),
                "hold_sec": float(episode.hold_sec),
                "dump_pts": float(abs(episode.pitch_tick - episode.dump_extreme_tick) * ppt),
                "dump_sec": float((episode.dump_extreme_ns - episode.pitch_ns) / 1e9),
                "consolid_range_pts": float(
                    abs(episode.consolid_hi - episode.consolid_lo) * ppt
                ),
            }
        )

    for i in range(n):
        t0 = int(ts[i])
        p0 = int(px[i])
        s0 = float(sz[i])
        if s0 <= 0:
            continue
        add_print(t0, p0, s0)

        if p0 >= run_hi:
            run_hi, run_hi_ns, run_hi_idx = p0, t0, i
        if p0 <= run_lo:
            run_lo, run_lo_ns, run_lo_idx = p0, t0, i

        if state == _State.SEEKING:
            if run_hi - p0 >= confirm:
                if try_pitch(-1, run_hi, run_hi_ns, run_hi_idx, t0):
                    continue
                run_hi, run_hi_ns, run_hi_idx = p0, t0, i
            elif p0 - run_lo >= confirm:
                if try_pitch(1, run_lo, run_lo_ns, run_lo_idx, t0):
                    continue
                run_lo, run_lo_ns, run_lo_idx = p0, t0, i
            continue

        assert ep is not None

        if state == _State.PITCHED:
            ep.dump_vol += s0  # entire post-pitch tape until consolid
            if (ep.side < 0 and p0 > ep.pitch_tick) or (ep.side > 0 and p0 < ep.pitch_tick):
                cancel()
                reset_extremes(p0, t0, i)
                continue
            if t0 - ep.pitch_ns > dump_max_ns:
                cancel()
                reset_extremes(p0, t0, i)
                continue
            left = (ep.pitch_tick - p0) >= 3 if ep.side < 0 else (p0 - ep.pitch_tick) >= 3
            if left:
                if ep.side < 0 and p0 >= ep.pitch_tick - reclaim:
                    cancel()
                    reset_extremes(p0, t0, i)
                    continue
                if ep.side > 0 and p0 <= ep.pitch_tick + reclaim:
                    cancel()
                    reset_extremes(p0, t0, i)
                    continue
            dump = ep.pitch_tick - p0 if ep.side < 0 else p0 - ep.pitch_tick
            if dump >= dump_min:
                ep.dump_ns = t0
                ep.dump_tick = p0
                ep.dump_extreme_tick = p0
                ep.dump_extreme_ns = t0
                state = _State.DUMPING
            continue

        if state == _State.DUMPING:
            # Still in dump impulse: track extreme until bounce ≥ confirm.
            if (ep.side < 0 and p0 >= ep.pitch_tick - reclaim) or (
                ep.side > 0 and p0 <= ep.pitch_tick + reclaim
            ):
                cancel()
                reset_extremes(p0, t0, i)
                continue
            if t0 - ep.pitch_ns > dump_max_ns + consolid_min_ns:
                # Allow a bit past dump_max while seeking bounce, else die.
                cancel()
                reset_extremes(p0, t0, i)
                continue
            ep.dump_vol += s0
            if ep.side < 0:
                if p0 < ep.dump_extreme_tick:
                    ep.dump_extreme_tick = p0
                    ep.dump_extreme_ns = t0
                bounce = p0 - ep.dump_extreme_tick
            else:
                if p0 > ep.dump_extreme_tick:
                    ep.dump_extreme_tick = p0
                    ep.dump_extreme_ns = t0
                bounce = ep.dump_extreme_tick - p0
            if bounce >= confirm:
                ep.consolid_start_ns = t0
                ep.consolid_hi = p0
                ep.consolid_lo = p0
                ep.consolid_vol = 0.0  # bounce print counted in dump; consolid from next
                state = _State.HOLDING
            continue

        if state in (_State.HOLDING, _State.ARMED):
            if (ep.side < 0 and p0 >= ep.pitch_tick - reclaim) or (
                ep.side > 0 and p0 <= ep.pitch_tick + reclaim
            ):
                cancel()
                reset_extremes(p0, t0, i)
                continue

            if state == _State.HOLDING:
                ep.consolid_hi = max(ep.consolid_hi, p0)
                ep.consolid_lo = min(ep.consolid_lo, p0)
                ep.consolid_vol += s0
                if ep.consolid_hi - ep.consolid_lo > consolid_max:
                    cancel()
                    reset_extremes(p0, t0, i)
                    continue
                held = t0 - ep.consolid_start_ns
                ep.hold_sec = held / 1e9
                if held < consolid_min_ns:
                    continue
                if require_quiet and not quiet_ok(ep):
                    if held > consolid_min_ns + armed_max_ns:
                        cancel()
                        reset_extremes(p0, t0, i)
                    continue
                quiet_ok(ep)  # refresh metrics; may already be True when required
                state = _State.ARMED
                continue

            # ARMED: frozen box from arm moment (consolid_hi/lo already set).
            ep.consolid_vol += s0
            held = t0 - ep.consolid_start_ns
            ep.hold_sec = held / 1e9
            if held > consolid_min_ns + armed_max_ns:
                cancel()
                reset_extremes(p0, t0, i)
                continue
            broken = (
                p0 <= ep.consolid_lo - break_ticks
                if ep.side < 0
                else p0 >= ep.consolid_hi + break_ticks
            )
            box_hi = max(ep.consolid_hi, p0)
            box_lo = min(ep.consolid_lo, p0)
            if box_hi - box_lo > consolid_max and not broken:
                cancel()
                reset_extremes(p0, t0, i)
                continue
            if not broken:
                continue
            q_ok = quiet_ok(ep)
            if require_quiet and not q_ok:
                continue
            emit(t0, p0, ep)
            last_fire_ns = t0
            cancel()
            reset_extremes(p0, t0, i)

    if not rows:
        return pa.table({})

    cols: dict = {}
    for k in rows[0]:
        vals = [r[k] for r in rows]
        if k == "event_type":
            cols[k] = vals
        elif k.endswith("_ns") or k.endswith("_ticks") or k == "side":
            cols[k] = np.asarray(vals, dtype=np.int64)
        else:
            cols[k] = np.asarray(vals, dtype=np.float64)
    return pa.table(cols)
