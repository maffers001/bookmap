"""ES open-book cluster touch-rate study helpers.

Snapshot age-weighted resting clusters at CME equity open (DST-safe via
``session_clock``), then measure whether price reaches the cluster by a UK
horizon (default 21:00, optionally shifted on US/UK DST mismatch).

Touch modes
  * ``price_reach`` — print within ``pad_pts`` of centre (far-side approach),
    even if the resting size pulled earlier.
  * ``alive_only`` — same pad rule, but only while the cluster is still alive
    (pulled → no further touch credit).

Designed for the interactive notebook
``research/irt_lvn/ES_Open_Cluster_Touch_Rate.ipynb``.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Literal
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from research.config import load_config
from research.correlated.harness import _prefer_single_feed, list_sessions
from research.irt_lvn.events import PTS_PER_TICK
from research.irt_lvn.export_open_clusters import session_clusters
from research.irt_lvn.load_irt import session_id_to_ymd
from research.irt_lvn.open_book import _trade_into
from research.irt_lvn.run_hold_break_of import load_depth_window_with_book
from research.run_experiment import _load_trades
from research.session_clock import cme_open_uk_hhmm, shift_uk_hhmm_for_cme_open

UK = ZoneInfo("Europe/London")

TouchMode = Literal["price_reach", "alive_only"]


@dataclass
class TouchStudyConfig:
    role: str = "ES"
    snap_hhmm: str = "cme"  # CME open via session_clock
    window_end_hhmm: str = "21:00"  # UK wall; see shift_end_with_dst
    shift_end_with_dst: bool = True
    pad_pts: float = 2.0
    book_radius_pts: float = 60.0
    cluster_ticks: int = 6  # 1.5 pt ES bands
    near_mid_exclude_pts: float = 1.0
    bright_size_pct: float = 99.0  # per-tick floor before merge
    large_size_min: int = 20
    top_n_per_side: int = 9999  # effectively all bright clusters; pX filter is post-hoc
    # lifecycle (alive_only)
    alive_frac: float = 0.5
    pull_size_frac: float = 0.25
    pull_trade_frac: float = 0.25
    age_cap_s: float = 7200.0
    # interactive filters (applied after build)
    size_pctiles: tuple[float, ...] = (90.0, 95.0, 99.0)
    bucket_edges: tuple[float, ...] = (0.0, 5.0, 10.0, 15.0, 20.0, 30.0, 40.0, 60.0)
    cumulative_thresholds: tuple[float, ...] = (5.0, 10.0, 15.0, 20.0, 30.0, 40.0, 60.0)
    month_prefixes: tuple[str, ...] = ()  # empty = all
    cache_path: Path | None = None
    force_rebuild: bool = False


def _hhmm_ns(y: int, m: int, d: int, hhmm: str) -> int:
    hh, mm = (int(x) for x in hhmm.split(":")[:2])
    return int(datetime(y, m, d, hh, mm, tzinfo=UK).timestamp() * 1e9)


def _resolve_snap_hhmm(y: int, m: int, d: int, snap_hhmm: str) -> str:
    key = (snap_hhmm or "cme").strip().lower()
    if key in ("cme", "auto", "rth", "dop"):
        return cme_open_uk_hhmm(date(y, m, d))
    return snap_hhmm


def _resolve_end_hhmm(y: int, m: int, d: int, end_hhmm: str, *, shift: bool) -> str:
    if not shift:
        return end_hhmm
    return shift_uk_hhmm_for_cme_open(date(y, m, d), end_hhmm)


def list_study_sessions(
    pq_dir: Path,
    *,
    role: str = "ES",
    month_prefixes: Iterable[str] | None = None,
) -> list[str]:
    months = {m.strip() for m in (month_prefixes or []) if m and m.strip()}
    out: list[str] = []
    for sid in list_sessions(pq_dir):
        try:
            y, m, _d = session_id_to_ymd(sid)
        except Exception:
            continue
        key = f"{y:04d}-{m:02d}"
        if months and key not in months:
            continue
        base = pq_dir / f"session_id={sid}"
        if not (
            (base / "depth.parquet").exists()
            and (base / "mbo.parquet").exists()
            and (base / "trades.parquet").exists()
        ):
            continue
        out.append(sid)
    return out


def _load_trade_path(
    pq_dir: Path, sid: str, role: str, t0: int, t1: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    tr = _prefer_single_feed(_load_trades(pq_dir, sid, role), pq_dir, sid, role)
    if tr.num_rows == 0:
        return (
            np.asarray([], dtype=np.int64),
            np.asarray([], dtype=np.float64),
            np.asarray([], dtype=np.float64),
            np.asarray([], dtype=bool),
        )
    ts = tr.column("ts_ns").to_numpy().astype(np.int64)
    px = tr.column("price").to_numpy().astype(np.float64) * PTS_PER_TICK
    sz = tr.column("size").to_numpy().astype(np.float64)
    if "is_buy_aggressor" in tr.column_names:
        buy = tr.column("is_buy_aggressor").to_numpy().astype(bool)
    elif "is_buy" in tr.column_names:
        buy = tr.column("is_buy").to_numpy().astype(bool)
    else:
        buy = np.zeros(len(ts), dtype=bool)
    o = np.argsort(ts, kind="stable")
    ts, px, sz, buy = ts[o], px[o], sz[o], buy[o]
    m = (ts > t0) & (ts <= t1)
    return ts[m], px[m], sz[m], buy[m]


def _first_pad_touch(
    ts: np.ndarray,
    px: np.ndarray,
    *,
    L: float,
    pad: float,
    approach: int,
) -> int:
    """First print that enters ``|px-L|<=pad`` after having been outside on the far side."""
    if len(ts) == 0:
        return -1
    outside = (px < L - pad) if approach > 0 else (px > L + pad)
    inside = np.abs(px - L) <= pad
    seen_out = False
    for k in range(len(px)):
        if outside[k]:
            seen_out = True
        elif seen_out and inside[k]:
            return int(ts[k])
    return -1


def _pull_ns_for_cluster(
    d_ts: np.ndarray,
    d_bid: np.ndarray,
    d_px: np.ndarray,
    d_sz: np.ndarray,
    t_ts: np.ndarray,
    t_px: np.ndarray,
    t_sz: np.ndarray,
    t_buy: np.ndarray,
    *,
    snap_ns: int,
    end_ns: int,
    is_bid: bool,
    px_lo: int,
    px_hi: int,
    snap_sz: float,
    book0: dict[int, int],
    cfg: TouchStudyConfig,
) -> tuple[str, int]:
    """Return (lifecycle, t_pull_ns). ``t_pull_ns=-1`` if never pulled before end."""
    book = {p: s for p, s in book0.items() if px_lo <= p <= px_hi and s > 0}
    want_buy = not is_bid
    traded_cum = 0.0
    if len(d_ts) == 0:
        return "alive", -1
    for i in range(len(d_ts)):
        t = int(d_ts[i])
        if t < snap_ns:
            continue
        if t > end_ns:
            break
        if bool(d_bid[i]) != is_bid:
            continue
        p = int(d_px[i])
        if p < px_lo or p > px_hi:
            continue
        s = int(d_sz[i])
        if s <= 0:
            book.pop(p, None)
        else:
            book[p] = s
        cur = float(sum(book.values()))
        traded_cum = _trade_into(
            t_ts, t_px, t_sz, t_buy, snap_ns, t,
            px_lo=px_lo, px_hi=px_hi, want_buy_aggr=want_buy,
        )
        if cur < cfg.pull_size_frac * snap_sz and traded_cum < cfg.pull_trade_frac * snap_sz:
            return "pulled", t
        if traded_cum >= cfg.alive_frac * snap_sz and cur < cfg.alive_frac * snap_sz:
            return "consumed", t
    return "alive", -1


def _session_cluster_rows(
    pq_dir: Path, sid: str, cfg: TouchStudyConfig,
) -> list[dict[str, Any]]:
    """Bright age-weighted clusters at open (no pX filter yet)."""
    # session_clusters already folds full depth, ages via MBO, ranks top-N.
    # Pass bright/large/top via kwargs that match export_open_clusters API.
    rows = session_clusters(
        pq_dir,
        sid,
        cfg.role,
        snap_hhmm=cfg.snap_hhmm,
        cluster_pts=cfg.cluster_ticks * PTS_PER_TICK,
        max_width_pts=cfg.cluster_ticks * PTS_PER_TICK,
        bright_size_pct=cfg.bright_size_pct,
        large_size_min=cfg.large_size_min,
        top_n_per_side=cfg.top_n_per_side,
        book_radius_pts=cfg.book_radius_pts,
        near_mid_exclude_pts=cfg.near_mid_exclude_pts,
    )
    return rows


def annotate_session_touches(
    pq_dir: Path,
    sid: str,
    clusters: list[dict[str, Any]],
    cfg: TouchStudyConfig,
) -> list[dict[str, Any]]:
    if not clusters:
        return []
    y, m, d = session_id_to_ymd(sid)
    snap_hhmm = _resolve_snap_hhmm(y, m, d, cfg.snap_hhmm)
    end_hhmm = _resolve_end_hhmm(y, m, d, cfg.window_end_hhmm, shift=cfg.shift_end_with_dst)
    snap_ns = _hhmm_ns(y, m, d, snap_hhmm)
    end_ns = _hhmm_ns(y, m, d, end_hhmm)
    if end_ns <= snap_ns:
        return []

    t_ts, t_px, t_sz, t_buy = _load_trade_path(pq_dir, sid, cfg.role, snap_ns, end_ns)

    # Depth path after snap for lifecycle
    depth_tbl, bids0, asks0 = load_depth_window_with_book(
        pq_dir, sid, cfg.role, (snap_ns, end_ns),
    )
    if depth_tbl.num_rows > 0:
        d_ts = depth_tbl.column("ts_ns").to_numpy().astype(np.int64)
        d_bid = depth_tbl.column("is_bid").to_numpy().astype(bool)
        d_px = depth_tbl.column("price_ticks").to_numpy().astype(np.int64)
        d_sz = depth_tbl.column("size").to_numpy().astype(np.int64)
        o = np.argsort(d_ts, kind="stable")
        d_ts, d_bid, d_px, d_sz = d_ts[o], d_bid[o], d_px[o], d_sz[o]
    else:
        d_ts = np.asarray([], dtype=np.int64)
        d_bid = np.asarray([], dtype=bool)
        d_px = np.asarray([], dtype=np.int64)
        d_sz = np.asarray([], dtype=np.int64)

    # Within-session age-weighted size percentiles (for pX membership)
    aw = np.asarray([float(c["age_weighted_size"]) for c in clusters], dtype=np.float64)
    sz = np.asarray([float(c["size"]) for c in clusters], dtype=np.float64)

    out: list[dict[str, Any]] = []
    for c in clusters:
        is_bid = c["side"] == "BID"
        L = float(c["centre_price"])
        approach = -1 if is_bid else 1
        px_lo = int(round(float(c["price_lo"]) / PTS_PER_TICK))
        px_hi = int(round(float(c["price_hi"]) / PTS_PER_TICK))
        snap_sz = float(c["size"])
        book0 = bids0 if is_bid else asks0

        life, t_pull = _pull_ns_for_cluster(
            d_ts, d_bid, d_px, d_sz, t_ts, t_px, t_sz, t_buy,
            snap_ns=snap_ns, end_ns=end_ns, is_bid=is_bid,
            px_lo=px_lo, px_hi=px_hi, snap_sz=snap_sz, book0=book0, cfg=cfg,
        )

        t_reach = _first_pad_touch(t_ts, t_px, L=L, pad=cfg.pad_pts, approach=approach)

        if t_pull > 0:
            m_alive = t_ts <= t_pull
            t_alive = _first_pad_touch(
                t_ts[m_alive], t_px[m_alive], L=L, pad=cfg.pad_pts, approach=approach,
            )
        else:
            t_alive = t_reach

        aw_sz = float(c["age_weighted_size"])
        raw_sz = float(c["size"])
        aw_pct = float(100.0 * np.mean(aw <= aw_sz)) if len(aw) else 100.0
        sz_pct = float(100.0 * np.mean(sz <= raw_sz)) if len(sz) else 100.0

        out.append({
            "date": c["date"],
            "session_id": sid,
            "market": cfg.role,
            "snap_time_uk": snap_hhmm,
            "end_time_uk": end_hhmm,
            "side": c["side"],
            "role_vs_mid": c["role_vs_mid"],
            "centre_price": L,
            "price_lo": float(c["price_lo"]),
            "price_hi": float(c["price_hi"]),
            "width_pts": float(c["width_pts"]),
            "size": raw_sz,
            "age_weighted_size": aw_sz,
            "aw_pctile_session": round(aw_pct, 2),
            "size_pctile_session": round(sz_pct, 2),
            "dist_mid_pts": float(c["dist_mid_pts"]),
            "mid_price": float(c["mid_price"]),
            "frac_old_15m": float(c.get("frac_old_15m", 0.0)),
            "age_stratum": c.get("age_stratum", ""),
            "n_orders": int(c.get("n_orders", 0)),
            "lifecycle": life,
            "t_pull_ns": float(t_pull),
            "t_touch_price_reach_ns": float(t_reach),
            "t_touch_alive_only_ns": float(t_alive),
            "hit_price_reach": int(t_reach > 0),
            "hit_alive_only": int(t_alive > 0),
            "pulled_before_touch_reach": int(
                t_pull > 0 and (t_reach <= 0 or t_pull < t_reach)
            ),
            "pad_pts": float(cfg.pad_pts),
        })
    return out


def build_event_frame(cfg: TouchStudyConfig | None = None) -> pd.DataFrame:
    cfg = cfg or TouchStudyConfig()
    research_cfg = load_config()
    pq_dir = Path(research_cfg["parquet_dir"])
    cache = cfg.cache_path
    if cache is None:
        cache = Path(research_cfg["results_dir"]) / "es_open_cluster_touch_events.parquet"

    if cache.exists() and not cfg.force_rebuild:
        df = pd.read_parquet(cache)
        # Allow month filter on cached frame
        if cfg.month_prefixes:
            keep = set(cfg.month_prefixes)
            df = df[df["date"].str.slice(0, 7).isin(keep)].copy()
        return df

    sids = list_study_sessions(
        pq_dir, role=cfg.role, month_prefixes=cfg.month_prefixes,
    )
    rows: list[dict[str, Any]] = []
    for i, sid in enumerate(sids, start=1):
        print(f"[{i}/{len(sids)}] {sid}", flush=True)
        try:
            clusters = _session_cluster_rows(pq_dir, sid, cfg)
            rows.extend(annotate_session_touches(pq_dir, sid, clusters, cfg))
        except Exception as e:
            print(f"  FAIL: {e}", flush=True)
            continue

    df = pd.DataFrame(rows)
    cache.parent.mkdir(parents=True, exist_ok=True)
    if len(df):
        df.to_parquet(cache, index=False)
        print(f"Wrote {cache} ({len(df)} rows, {df['session_id'].nunique()} sessions)", flush=True)
    else:
        print("No rows built", flush=True)
    return df


def filter_by_pctile(
    df: pd.DataFrame,
    *,
    min_pctile: float,
    score: Literal["age_weighted", "size"] = "age_weighted",
) -> pd.DataFrame:
    col = "aw_pctile_session" if score == "age_weighted" else "size_pctile_session"
    return df[df[col] >= float(min_pctile)].copy()


def hit_rate_tables(
    df: pd.DataFrame,
    *,
    touch_mode: TouchMode,
    bucket_edges: Iterable[float],
    cumulative_thresholds: Iterable[float],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    hit_col = "hit_price_reach" if touch_mode == "price_reach" else "hit_alive_only"
    edges = list(bucket_edges)
    if len(edges) < 2:
        raise ValueError("bucket_edges needs at least two values")

    work = df.copy()
    labels = [
        f"{edges[i]:g}–{edges[i+1]:g}" for i in range(len(edges) - 1)
    ]
    # open-ended top bin
    work["dist_bucket"] = pd.cut(
        work["dist_mid_pts"],
        bins=list(edges) + [np.inf],
        labels=labels + [f"≥{edges[-1]:g}"],
        right=False,
        include_lowest=True,
    )

    bucket = (
        work.groupby("dist_bucket", observed=False)
        .agg(n=(hit_col, "size"), hits=(hit_col, "sum"))
        .reset_index()
    )
    bucket["hit_rate"] = np.where(bucket["n"] > 0, bucket["hits"] / bucket["n"], np.nan)
    bucket["touch_mode"] = touch_mode

    cum_rows = []
    for thr in cumulative_thresholds:
        sub = work[work["dist_mid_pts"] >= float(thr)]
        n = int(len(sub))
        hits = int(sub[hit_col].sum()) if n else 0
        cum_rows.append({
            "dist_ge_pts": float(thr),
            "n": n,
            "hits": hits,
            "hit_rate": (hits / n) if n else np.nan,
            "touch_mode": touch_mode,
        })
    cumulative = pd.DataFrame(cum_rows)
    return bucket, cumulative


def sweep_pctiles(
    df: pd.DataFrame,
    *,
    pctiles: Iterable[float],
    touch_modes: Iterable[TouchMode] = ("price_reach", "alive_only"),
    bucket_edges: Iterable[float],
    cumulative_thresholds: Iterable[float],
    score: Literal["age_weighted", "size"] = "age_weighted",
) -> tuple[pd.DataFrame, pd.DataFrame]:
    bucket_parts: list[pd.DataFrame] = []
    cum_parts: list[pd.DataFrame] = []
    for p in pctiles:
        sub = filter_by_pctile(df, min_pctile=float(p), score=score)
        for mode in touch_modes:
            b, c = hit_rate_tables(
                sub,
                touch_mode=mode,
                bucket_edges=bucket_edges,
                cumulative_thresholds=cumulative_thresholds,
            )
            b = b.assign(min_pctile=float(p), score=score)
            c = c.assign(min_pctile=float(p), score=score)
            bucket_parts.append(b)
            cum_parts.append(c)
    buckets = pd.concat(bucket_parts, ignore_index=True) if bucket_parts else pd.DataFrame()
    cum = pd.concat(cum_parts, ignore_index=True) if cum_parts else pd.DataFrame()
    return buckets, cum
