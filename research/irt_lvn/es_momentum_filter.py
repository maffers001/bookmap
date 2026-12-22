"""Causal ES momentum-alignment feature for NQ trades/triggers.

At trigger time ``t`` (ns):
  ret_Xm   ES last print at/before t  minus  last print at/before t - X min  (points)
  vol1     std (ddof=1) of ES 1-minute returns over the 30 min ending at t (points)
  score5   ret_5m / (vol1 * sqrt(5))                    (NaN if undefined: warmup)
  align    push_dir * score5, push_dir = +1 if the NQ push is up, -1 if down
  state    confirming (align >= +0.5) | diverging (align <= -0.5) | neutral | warmup

Thresholds are frozen here before any outcome is read. Only prints with
``ts <= t`` are ever used; ``--check`` verifies that by truncation invariance and
a brute-force hand recompute.

    .venv\\Scripts\\python.exe -m research.irt_lvn.es_momentum_filter --check
"""
from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np

from research.config import ROOT, load_config
from research.correlated.harness import _prefer_single_feed
from research.irt_lvn.events import PTS_PER_TICK
from research.irt_lvn.study_nq_intraday_round_cluster import NS, _load_events, _session_times
from research.run_experiment import _load_trades

CONFIRM = 0.5
DIVERGE = -0.5
VOL_LOOKBACK_MIN = 30
MIN_VOL_OBS = 20
RET_WINDOWS_MIN = (1, 5, 15)


def load_es_tape(pq_dir: Path, sid: str):
    tr = _prefer_single_feed(_load_trades(pq_dir, sid, "ES"), pq_dir, sid, "ES")
    if tr.num_rows == 0:
        return None
    ts = tr.column("ts_ns").to_numpy().astype(np.int64)
    px = tr.column("price").to_numpy().astype(np.float64) * PTS_PER_TICK
    o = np.argsort(ts, kind="stable")
    return ts[o], px[o]


def _last_before(ts: np.ndarray, px: np.ndarray, t_ns: int) -> float:
    i = int(np.searchsorted(ts, t_ns, side="right")) - 1
    return float(px[i]) if i >= 0 else float("nan")


def es_features(ts: np.ndarray, px: np.ndarray, t_ns: int) -> dict[str, float]:
    """Causal ES features at ``t_ns`` (uses only prints with ts <= t_ns)."""
    p_now = _last_before(ts, px, t_ns)
    out: dict[str, float] = {"es_px": p_now}
    for m in RET_WINDOWS_MIN:
        p0 = _last_before(ts, px, t_ns - m * 60 * NS)
        out[f"es_ret_{m}m"] = p_now - p0 if np.isfinite(p_now) and np.isfinite(p0) else float("nan")
    grid = np.array([t_ns - k * 60 * NS for k in range(VOL_LOOKBACK_MIN, -1, -1)], dtype=np.int64)
    idx = np.searchsorted(ts, grid, side="right") - 1
    valid = idx >= 0
    prices = np.where(valid, px[np.clip(idx, 0, len(px) - 1)], np.nan)
    rets = np.diff(prices)
    rets = rets[np.isfinite(rets)]
    if len(rets) >= MIN_VOL_OBS and rets.std(ddof=1) > 0:
        vol1 = float(rets.std(ddof=1))
    else:
        vol1 = float("nan")
    out["es_vol1"] = vol1
    r5 = out["es_ret_5m"]
    out["es_score5"] = r5 / (vol1 * np.sqrt(5.0)) if np.isfinite(r5) and np.isfinite(vol1) else float("nan")
    return out


def alignment_state(score5: float, push_dir: int) -> tuple[float, str]:
    if not np.isfinite(score5):
        return float("nan"), "warmup"
    a = push_dir * score5
    if a >= CONFIRM:
        return float(a), "confirming"
    if a <= DIVERGE:
        return float(a), "diverging"
    return float(a), "neutral"


def annotate(rows: list[dict], pq_dir: Path, *, ts_key: str, dir_key: str, suffix: str = "") -> None:
    """Add es_* columns in place. ``rows`` need session_id, ``ts_key`` (ns) and ``dir_key`` (+1/-1)."""
    by_sid: dict[str, list[dict]] = {}
    for r in rows:
        by_sid.setdefault(r["session_id"], []).append(r)
    for sid, rs in by_sid.items():
        tape = load_es_tape(pq_dir, sid)
        for r in rs:
            if tape is None:
                f = {"es_score5": float("nan")}
            else:
                f = es_features(tape[0], tape[1], int(r[ts_key]))
            for k, v in f.items():
                r[f"{k}{suffix}"] = v
            a, st = alignment_state(f["es_score5"], int(r[dir_key]))
            r[f"es_align{suffix}"] = a
            r[f"es_state{suffix}"] = st


# ------------------------------------------------------------------------ checks
def _brute_features(ts: np.ndarray, px: np.ndarray, t_ns: int) -> dict[str, float]:
    """Independent slow implementation: python loops over raw prints."""
    def last(t):
        best = float("nan")
        for a, b in zip(ts, px):
            if a <= t:
                best = float(b)
            else:
                break
        return best

    now = last(t_ns)
    grid = [last(t_ns - k * 60 * NS) for k in range(VOL_LOOKBACK_MIN, -1, -1)]
    rets = [grid[i + 1] - grid[i] for i in range(len(grid) - 1) if np.isfinite(grid[i]) and np.isfinite(grid[i + 1])]
    vol = float(np.std(rets, ddof=1)) if len(rets) >= MIN_VOL_OBS else float("nan")
    r5 = now - last(t_ns - 5 * 60 * NS)
    sc = r5 / (vol * np.sqrt(5.0)) if np.isfinite(vol) and vol > 0 else float("nan")
    return {"es_ret_5m": r5, "es_vol1": vol if vol > 0 else float("nan"), "es_score5": sc}


def run_checks(events_dir: Path, out_md: Path | None) -> bool:
    pq_dir = Path(load_config()["parquet_dir"])
    evs = [e for e in _load_events(events_dir / "events.csv") if e["group"] == "A"]
    by_sid: dict[str, list[dict]] = {}
    for e in evs:
        by_sid.setdefault(e["session_id"], []).append(e)
    sids = [s for s in sorted(by_sid) if len(by_sid[s]) >= 5][:3]
    lines = ["# ES momentum filter — causality checks", ""]
    ok_all = True

    lines += ["## Truncation invariance (features at t from full tape == from tape cut at t)", ""]
    for sid in sids:
        tape = load_es_tape(pq_dir, sid)
        ts, px = tape
        bad = 0
        n = 0
        for e in by_sid[sid][:40]:
            t = int(e["birth_ns"]) + 300 * NS
            full = es_features(ts, px, t)
            k = int(np.searchsorted(ts, t, side="right"))
            cut = es_features(ts[:k], px[:k], t)
            for key in full:
                a, b = full[key], cut[key]
                if not ((np.isnan(a) and np.isnan(b)) or abs(a - b) < 1e-12):
                    bad += 1
            n += 1
        ok = bad == 0
        ok_all &= ok
        lines.append(f"- {sid}: {n} trigger times, mismatches={bad} -> {'PASS' if ok else 'FAIL'}")

    lines += ["", "## Hand-check vs brute-force recompute from raw ES prints (3 events)", ""]
    picked = 0
    for sid in sids:
        tape = load_es_tape(pq_dir, sid)
        ts, px = tape
        for e in by_sid[sid][:1]:
            t = int(e["birth_ns"]) + 300 * NS
            v = es_features(ts, px, t)
            h = _brute_features(ts, px, t)
            diffs = {k: (v[k], h[k]) for k in h
                     if not ((np.isnan(v[k]) and np.isnan(h[k])) or abs(v[k] - h[k]) < 1e-9)}
            ok = not diffs
            ok_all &= ok
            picked += 1
            lines.append(
                f"- {sid} t={t}: ret5={v['es_ret_5m']:+.2f} vol1={v['es_vol1']:.3f} score5={v['es_score5']:+.2f} "
                f"(brute ret5={h['es_ret_5m']:+.2f} score5={h['es_score5']:+.2f}) -> {'PASS' if ok else 'FAIL ' + str(diffs)}"
            )
    lines += ["", f"**Overall: {'PASS' if ok_all and picked >= 3 else 'FAIL'}**", ""]
    text = "\n".join(lines)
    print(text)
    if out_md is not None:
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(text + "\n", encoding="utf-8")
    return bool(ok_all and picked >= 3)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--events", default=str(ROOT / "results" / "NQ_INTRADAY_ROUND100"))
    ap.add_argument("--out", default=str(ROOT / "results" / "NQ_INTRADAY_ROUND100_BREAKOUT" / "es_filter_checks.md"))
    a = ap.parse_args()
    if a.check:
        raise SystemExit(0 if run_checks(Path(a.events), Path(a.out)) else 1)
    ap.print_help()


if __name__ == "__main__":
    main()
