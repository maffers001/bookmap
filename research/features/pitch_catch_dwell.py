"""Pitch-and-Catch with ≥60s unable-to-reclaim dwell + consolidation breakdown.

Frozen H115 / EXP-0117 construction (short; long mirrored):

1. High volume on the approach leg into a local extreme
2. High volume at the peak/trough band
3. Quick dump ≥ dump_min_pts within ≤ dump_max_sec
4. ≥ consolid_min_sec sideways (range ≤ consolid_max_range_pts) on lower volume,
   without reclaiming the pitch
5. Fire on break of the consolidation extreme by break_pts (continuation)

Volume uses a rolling lookback profile: avg_vol_per_tick = total_vol /
(profile_high − profile_low + 1). Peak / approach / consolid gates compare
band or span volume to avg × span × mult/frac.

Parquet ``price`` is tick units; thresholds are chart points scaled by
``pts_per_tick`` (NQ default 0.25).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import Enum, auto

import numpy as np
import pyarrow as pa


@dataclass
class PitchCatchDwellConfig:
    peak_band_pts: float = 2.0
    high_vol_mult: float = 1.5
    approach_leg_pts: float = 20.0
    confirm_pts: float = 5.0
    dump_min_pts: float = 20.0
    dump_max_sec: float = 60.0
    consolid_min_sec: float = 60.0
    consolid_max_range_pts: float = 15.0
    reclaim_pts: float = 1.0
    consolid_vol_frac: float = 0.70
    break_pts: float = 2.0
    lookback_min: float = 30.0
    cooldown_sec: float = 60.0
    pts_per_tick: float = 0.25
    # How far past consolid_min to wait for a breakdown before aborting.
    armed_max_sec: float = 300.0


class _State(Enum):
    SEEKING = auto()
    PITCHED = auto()
    HOLDING = auto()
    ARMED = auto()


@dataclass
class _Episode:
    side: int  # -1 short (peak), +1 long (trough)
    pitch_tick: int
    pitch_ns: int
    peak_vol: float
    approach_vol: float
    avg_at_pitch: float
    peak_ratio: float
    approach_ratio: float
    dump_ns: int = 0
    dump_tick: int = 0
    consolid_hi: int = 0
    consolid_lo: int = 0
    consolid_vol: float = 0.0
    consolid_vol_ratio: float = float("nan")
    hold_sec: float = 0.0


def _pts_to_ticks(pts: float, ppt: float) -> int:
    return max(1, int(round(float(pts) / float(ppt))))


def _trades_arrays(
    trades: pa.Table, pts_per_tick: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (ts_ns, price_ticks, size). Parquet price is already tick units."""
    del pts_per_tick  # kept for API symmetry; price column is ticks
    ts = trades.column("ts_ns").to_numpy().astype(np.int64)
    px = np.round(trades.column("price").to_numpy().astype(np.float64)).astype(np.int64)
    sz = trades.column("size").to_numpy().astype(np.float64)
    order = np.argsort(ts, kind="stable")
    return ts[order], px[order], sz[order]


class _RollingProfile:
    """Causal lookback volume-by-tick profile (legacy PitchAndCatch style)."""

    def __init__(self, lookback_ns: int):
        self.lookback_ns = lookback_ns
        self.prints: deque[tuple[int, int, float]] = deque()
        self.vol_by_tick: dict[int, float] = {}
        self.total = 0.0

    def add(self, ns: int, tick: int, size: float) -> None:
        self.prints.append((ns, tick, size))
        self.vol_by_tick[tick] = self.vol_by_tick.get(tick, 0.0) + size
        self.total += size
        self.prune(ns)

    def prune(self, now_ns: int) -> None:
        cut = now_ns - self.lookback_ns
        while self.prints and self.prints[0][0] < cut:
            _, tick, size = self.prints.popleft()
            v = self.vol_by_tick.get(tick, 0.0) - size
            if v <= 1e-12:
                self.vol_by_tick.pop(tick, None)
            else:
                self.vol_by_tick[tick] = v
            self.total -= size
        if self.total < 0:
            self.total = 0.0

    def avg_vol_per_tick(self) -> float:
        if not self.vol_by_tick or self.total <= 0:
            return 0.0
        lo = min(self.vol_by_tick)
        hi = max(self.vol_by_tick)
        span = max(1, hi - lo + 1)
        return self.total / span

    def volume_in_range(self, lo: int, hi: int) -> float:
        if hi < lo:
            lo, hi = hi, lo
        s = 0.0
        # Profile is typically sparse relative to full range; iterate keys.
        for t, v in self.vol_by_tick.items():
            if lo <= t <= hi:
                s += v
        return s


def pitch_catch_dwell_events(
    trades: pa.Table,
    cfg: PitchCatchDwellConfig | None = None,
    *,
    emit_dump_only: bool = True,
    require_consolid_vol: bool = True,
) -> pa.Table:
    """Detect continuation fires.

    Parameters
    ----------
    emit_dump_only:
        If True, also emit twin-B events stamped at dump completion.
    require_consolid_vol:
        If True (arm A), consolid path must be ≤ consolid_vol_frac × expected.
        If False (arm C), skip that gate.
    """
    cfg = cfg or PitchCatchDwellConfig()
    if trades.num_rows == 0:
        return pa.table({})

    ppt = float(cfg.pts_per_tick)
    peak_band = _pts_to_ticks(cfg.peak_band_pts, ppt)
    approach_leg = _pts_to_ticks(cfg.approach_leg_pts, ppt)
    confirm = _pts_to_ticks(cfg.confirm_pts, ppt)
    dump_min = _pts_to_ticks(cfg.dump_min_pts, ppt)
    reclaim = _pts_to_ticks(cfg.reclaim_pts, ppt)
    consolid_max = _pts_to_ticks(cfg.consolid_max_range_pts, ppt)
    break_ticks = _pts_to_ticks(cfg.break_pts, ppt)
    dump_max_ns = int(cfg.dump_max_sec * 1_000_000_000)
    consolid_min_ns = int(cfg.consolid_min_sec * 1_000_000_000)
    armed_max_ns = int(cfg.armed_max_sec * 1_000_000_000)
    cooldown_ns = int(cfg.cooldown_sec * 1_000_000_000)
    lookback_ns = int(cfg.lookback_min * 60 * 1_000_000_000)

    ts, px, sz = _trades_arrays(trades, ppt)
    n = len(ts)
    if n == 0:
        return pa.table({})

    prof = _RollingProfile(lookback_ns)

    state = _State.SEEKING
    ep: _Episode | None = None
    run_hi = -10**18
    run_lo = 10**18
    run_hi_ns = 0
    run_lo_ns = 0
    last_fire_ns = -10**18

    rows: list[dict] = []

    def reset_extremes(tick: int, ns: int) -> None:
        nonlocal run_hi, run_lo, run_hi_ns, run_lo_ns
        run_hi = tick
        run_lo = tick
        run_hi_ns = ns
        run_lo_ns = ns

    def cancel() -> None:
        nonlocal state, ep
        state = _State.SEEKING
        ep = None

    def try_pitch(side: int, extreme: int, extreme_ns: int, now_ns: int) -> bool:
        nonlocal state, ep
        if now_ns - last_fire_ns < cooldown_ns:
            return False
        avg = prof.avg_vol_per_tick()
        if avg <= 0:
            return False
        half = max(0, peak_band // 2)
        peak_vol = prof.volume_in_range(extreme - half, extreme + half)
        peak_expected = avg * max(1, peak_band)
        if peak_vol < peak_expected * cfg.high_vol_mult:
            return False
        # Approach leg: last approach_leg ticks into the extreme (from inside).
        if side < 0:
            # Up into peak: [extreme - approach_leg, extreme]
            alo, ahi = extreme - approach_leg, extreme
        else:
            alo, ahi = extreme, extreme + approach_leg
        approach_vol = prof.volume_in_range(alo, ahi)
        approach_expected = avg * max(1, approach_leg + 1)
        if approach_vol < approach_expected * cfg.high_vol_mult:
            return False
        ep = _Episode(
            side=side,
            pitch_tick=extreme,
            pitch_ns=extreme_ns,
            peak_vol=peak_vol,
            approach_vol=approach_vol,
            avg_at_pitch=avg,
            peak_ratio=peak_vol / peak_expected,
            approach_ratio=approach_vol / approach_expected,
        )
        state = _State.PITCHED
        return True

    def emit(
        *,
        event_ts: int,
        side: int,
        arm: str,
        episode: _Episode,
        entry_tick: int,
        consolid_vol_ok: bool,
    ) -> None:
        rows.append(
            {
                "event_ts_ns": int(event_ts),
                "side": int(side),
                "event_type": f"pc_dwell_{arm}",
                "arm": arm,
                "pitch_ts_ns": int(episode.pitch_ns),
                "pitch_price_ticks": int(episode.pitch_tick),
                "dump_ts_ns": int(episode.dump_ns),
                "dump_price_ticks": int(episode.dump_tick),
                "consolid_hi_ticks": int(episode.consolid_hi),
                "consolid_lo_ticks": int(episode.consolid_lo),
                "entry_price_ticks": int(entry_tick),
                "peak_vol": float(episode.peak_vol),
                "approach_vol": float(episode.approach_vol),
                "avg_vol_per_tick": float(episode.avg_at_pitch),
                "peak_ratio": float(episode.peak_ratio),
                "approach_ratio": float(episode.approach_ratio),
                "consolid_vol": float(episode.consolid_vol),
                "consolid_vol_ratio": float(episode.consolid_vol_ratio),
                "consolid_vol_ok": 1.0 if consolid_vol_ok else 0.0,
                "hold_sec": float(episode.hold_sec),
                "dump_pts": float(abs(episode.pitch_tick - episode.dump_tick) * ppt),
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
        prof.add(t0, p0, s0)

        if p0 >= run_hi:
            run_hi = p0
            run_hi_ns = t0
        if p0 <= run_lo:
            run_lo = p0
            run_lo_ns = t0

        if state == _State.SEEKING:
            if run_hi - p0 >= confirm:
                if try_pitch(-1, run_hi, run_hi_ns, t0):
                    continue
                # Failed HV gates — drop that high and keep seeking.
                run_hi = p0
                run_hi_ns = t0
            elif p0 - run_lo >= confirm:
                if try_pitch(1, run_lo, run_lo_ns, t0):
                    continue
                run_lo = p0
                run_lo_ns = t0
            continue

        assert ep is not None

        if state == _State.PITCHED:
            # New extreme beyond pitch → restart seek from here.
            if ep.side < 0 and p0 > ep.pitch_tick:
                cancel()
                reset_extremes(p0, t0)
                continue
            if ep.side > 0 and p0 < ep.pitch_tick:
                cancel()
                reset_extremes(p0, t0)
                continue
            age = t0 - ep.pitch_ns
            if age > dump_max_ns:
                cancel()
                reset_extremes(p0, t0)
                continue
            # Reclaim cancel once we have left the pitch a bit.
            left = (
                (ep.pitch_tick - p0) >= 3
                if ep.side < 0
                else (p0 - ep.pitch_tick) >= 3
            )
            if left:
                if ep.side < 0 and p0 >= ep.pitch_tick - reclaim:
                    cancel()
                    reset_extremes(p0, t0)
                    continue
                if ep.side > 0 and p0 <= ep.pitch_tick + reclaim:
                    cancel()
                    reset_extremes(p0, t0)
                    continue
            dump = (
                ep.pitch_tick - p0 if ep.side < 0 else p0 - ep.pitch_tick
            )
            if dump >= dump_min:
                ep.dump_ns = t0
                ep.dump_tick = p0
                ep.consolid_hi = p0
                ep.consolid_lo = p0
                ep.consolid_vol = 0.0
                if emit_dump_only:
                    emit(
                        event_ts=t0,
                        side=ep.side,
                        arm="B",
                        episode=ep,
                        entry_tick=p0,
                        consolid_vol_ok=False,
                    )
                    last_fire_ns = t0  # cooldown from dump-only as well
                state = _State.HOLDING
            continue

        if state == _State.HOLDING:
            # Reclaim of pitch invalidates.
            if ep.side < 0 and p0 >= ep.pitch_tick - reclaim:
                cancel()
                reset_extremes(p0, t0)
                continue
            if ep.side > 0 and p0 <= ep.pitch_tick + reclaim:
                cancel()
                reset_extremes(p0, t0)
                continue
            ep.consolid_hi = max(ep.consolid_hi, p0)
            ep.consolid_lo = min(ep.consolid_lo, p0)
            if ep.consolid_hi - ep.consolid_lo > consolid_max:
                cancel()
                reset_extremes(p0, t0)
                continue
            # Legacy PC path ratio: lookback vol on consolid ticks / (avg × span).
            span = max(1, ep.consolid_hi - ep.consolid_lo)
            avg = prof.avg_vol_per_tick()
            ep.consolid_vol = prof.volume_in_range(ep.consolid_lo, ep.consolid_hi)
            expected = avg * span if avg > 0 else 0.0
            ep.consolid_vol_ratio = (
                ep.consolid_vol / expected if expected > 0 else float("nan")
            )
            held = t0 - ep.dump_ns
            ep.hold_sec = held / 1e9
            if held < consolid_min_ns:
                continue
            vol_ok = (
                expected > 0
                and ep.consolid_vol_ratio <= cfg.consolid_vol_frac
            )
            if require_consolid_vol and not vol_ok:
                if held > consolid_min_ns + armed_max_ns:
                    cancel()
                    reset_extremes(p0, t0)
                continue
            # Freeze consolid box at arm; breakdown is vs this box.
            state = _State.ARMED
            continue

        if state == _State.ARMED:
            if ep.side < 0 and p0 >= ep.pitch_tick - reclaim:
                cancel()
                reset_extremes(p0, t0)
                continue
            if ep.side > 0 and p0 <= ep.pitch_tick + reclaim:
                cancel()
                reset_extremes(p0, t0)
                continue
            held = t0 - ep.dump_ns
            ep.hold_sec = held / 1e9
            if held > consolid_min_ns + armed_max_ns:
                cancel()
                reset_extremes(p0, t0)
                continue
            # Invalidate if price expands the frozen box beyond max range
            # without breaking (e.g. grind higher toward pitch on a short).
            box_hi = max(ep.consolid_hi, p0)
            box_lo = min(ep.consolid_lo, p0)
            broken = (
                p0 <= ep.consolid_lo - break_ticks
                if ep.side < 0
                else p0 >= ep.consolid_hi + break_ticks
            )
            if box_hi - box_lo > consolid_max and not broken:
                cancel()
                reset_extremes(p0, t0)
                continue
            span = max(1, ep.consolid_hi - ep.consolid_lo)
            avg = prof.avg_vol_per_tick()
            ep.consolid_vol = prof.volume_in_range(ep.consolid_lo, ep.consolid_hi)
            expected = avg * span if avg > 0 else 0.0
            ep.consolid_vol_ratio = (
                ep.consolid_vol / expected if expected > 0 else float("nan")
            )
            vol_ok = expected > 0 and ep.consolid_vol_ratio <= cfg.consolid_vol_frac
            if not broken:
                continue
            if require_consolid_vol and not vol_ok:
                continue
            arm = "A" if require_consolid_vol else "C"
            emit(
                event_ts=t0,
                side=ep.side,
                arm=arm,
                episode=ep,
                entry_tick=p0,
                consolid_vol_ok=vol_ok,
            )
            last_fire_ns = t0
            cancel()
            reset_extremes(p0, t0)

    if not rows:
        return pa.table({})

    cols: dict = {}
    keys = list(rows[0].keys())
    for k in keys:
        vals = [r[k] for r in rows]
        if k in ("arm", "event_type"):
            cols[k] = vals
        elif k.endswith("_ns") or k.endswith("_ticks") or k == "side":
            cols[k] = np.asarray(vals, dtype=np.int64)
        else:
            cols[k] = np.asarray(vals, dtype=np.float64)
    return pa.table(cols)


def pitch_catch_dwell_arms(
    trades: pa.Table, cfg: PitchCatchDwellConfig | None = None
) -> dict[str, pa.Table]:
    """Run once emitting A (vol gate), C (no vol gate), and B (dump-only).

    A and C share the same state machine; we run twice for clarity / freeze
    fidelity (C must not secretly require the vol gate).
    """
    cfg = cfg or PitchCatchDwellConfig()
    # Primary A: consolid vol required; also emit B dump-only from this pass.
    a_and_b = pitch_catch_dwell_events(
        trades, cfg, emit_dump_only=True, require_consolid_vol=True
    )
    c_only = pitch_catch_dwell_events(
        trades, cfg, emit_dump_only=False, require_consolid_vol=False
    )
    if a_and_b.num_rows == 0:
        a = pa.table({})
        b = pa.table({})
    else:
        arms = a_and_b.column("arm").to_pylist()
        a_idx = [i for i, a_ in enumerate(arms) if a_ == "A"]
        b_idx = [i for i, a_ in enumerate(arms) if a_ == "B"]
        a = a_and_b.take(a_idx) if a_idx else pa.table({})
        b = a_and_b.take(b_idx) if b_idx else pa.table({})
    c = c_only
    if c.num_rows and "arm" in c.column_names:
        arms = c.column("arm").to_pylist()
        c_idx = [i for i, a_ in enumerate(arms) if a_ == "C"]
        c = c.take(c_idx) if c_idx else pa.table({})
    return {"A": a, "B": b, "C": c}
