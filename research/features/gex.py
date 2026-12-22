"""Causal prior-close SPX GEX for session-level regime labels (H117 / EXP-0119).

Source is the public SqueezeMetrics DIX/GEX CSV. That series is an SPX
index-option GEX proxy, not Build Alpha GEX/GEX500 and not single-stock GEX500.

Join rule: for session calendar day D, use the latest valid GEX close whose
date is strictly before D. Ranks and flags are computed on the full daily
GEX calendar, then read at that prior close. Same-day GEX is never used.
"""
from __future__ import annotations

import csv
import hashlib
import json
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np

from research.features.vix import sid_to_date

DIX_URL = "https://squeezemetrics.com/monitor/static/DIX.csv"
DEFAULT_CACHE = Path(__file__).resolve().parents[2] / "data" / "external" / "dix_gex.csv"
DEFAULT_META = Path(__file__).resolve().parents[2] / "data" / "external" / "dix_gex.meta.json"

LOOKBACK = 252
LOW_TERCILE_MAX = 1.0 / 3.0
HIGH_TERCILE_MIN = 2.0 / 3.0
STALE_CALENDAR_DAYS = 5

XML_FLAGS = (
    "GEX_90_percentile",
    "GEX_10_percentile",
    "GEX_Above_Max_Prior2",
    "GEX_Below_Min_Prior2",
    "Zscore_GEX_above",
    "Zscore_GEX_below",
    "GEX_NewHigh_20",
    "GEX_NewLow_20",
)


@dataclass(frozen=True)
class GexPoint:
    date: date
    gex: float


@dataclass
class GexSeries:
    dates: list[date]
    values: np.ndarray
    source_url: str
    cache_path: str
    sha256: str
    retrieved_utc: str
    n_rows: int
    n_valid: int


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _parse_gex_csv(raw: str) -> list[GexPoint]:
    rows = list(csv.DictReader(raw.splitlines()))
    if not rows:
        raise ValueError("GEX CSV has no rows")
    fields = {k.lower(): k for k in rows[0].keys()}
    if "date" not in fields or "gex" not in fields:
        raise ValueError(f"GEX CSV missing date/gex columns: {list(rows[0].keys())}")
    out: list[GexPoint] = []
    seen: set[date] = set()
    for row in rows:
        ds = (row.get(fields["date"]) or "").strip()
        vs = (row.get(fields["gex"]) or "").strip()
        if not ds or not vs:
            continue
        try:
            d = date.fromisoformat(ds)
            v = float(vs)
        except ValueError:
            continue
        if not np.isfinite(v):
            continue
        if d in seen:
            raise ValueError(f"duplicate GEX date {d.isoformat()}")
        seen.add(d)
        out.append(GexPoint(d, v))
    out.sort(key=lambda p: p.date)
    if [p.date for p in out] != sorted(seen):
        raise ValueError("GEX dates are not strictly increasing after parse")
    return out


def fetch_gex(
    *,
    cache_path: Path | None = None,
    meta_path: Path | None = None,
    force: bool = False,
    url: str = DIX_URL,
) -> GexSeries:
    """Load the public DIX/GEX CSV and cache a snapshot with checksum."""
    path = Path(cache_path or DEFAULT_CACHE)
    meta = Path(meta_path or DEFAULT_META)
    path.parent.mkdir(parents=True, exist_ok=True)
    retrieved = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    if path.exists() and not force:
        raw_b = path.read_bytes()
        if meta.exists():
            saved = json.loads(meta.read_text(encoding="utf-8"))
            retrieved = str(saved.get("retrieved_utc") or retrieved)
            url = str(saved.get("source_url") or url)
    else:
        with urllib.request.urlopen(url, timeout=60) as resp:
            raw_b = resp.read()
        path.write_bytes(raw_b)
        retrieved = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    digest = _sha256_bytes(raw_b)
    raw = raw_b.decode("utf-8-sig")
    points = _parse_gex_csv(raw)
    series = GexSeries(
        dates=[p.date for p in points],
        values=np.asarray([p.gex for p in points], dtype=np.float64),
        source_url=url,
        cache_path=str(path),
        sha256=digest,
        retrieved_utc=retrieved,
        n_rows=raw.count("\n"),
        n_valid=len(points),
    )
    meta.write_text(
        json.dumps(
            {
                "source_url": series.source_url,
                "cache_path": series.cache_path,
                "sha256": series.sha256,
                "retrieved_utc": series.retrieved_utc,
                "n_valid": series.n_valid,
                "first_date": series.dates[0].isoformat() if series.dates else None,
                "last_date": series.dates[-1].isoformat() if series.dates else None,
                "note": "SPX GEX proxy from public SqueezeMetrics DIX.csv; not Build Alpha parity",
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return series


def inclusive_rank(window: np.ndarray, current: float) -> float:
    """Share of the lookback window that is <= current, including current."""
    if window.size == 0 or not np.isfinite(current):
        return float("nan")
    return float(np.sum(window <= current) / window.size)


def sample_zscore(window: np.ndarray, current: float) -> float:
    if window.size < 2 or not np.isfinite(current):
        return float("nan")
    mu = float(np.mean(window))
    sd = float(np.std(window, ddof=1))
    if not np.isfinite(sd) or sd <= 0:
        return float("nan")
    return float((current - mu) / sd)


def features_at_index(values: np.ndarray, i: int, *, lookback: int = LOOKBACK) -> dict[str, float]:
    """Features known at the close of values[i], using only values[: i + 1]."""
    out = {
        "gex": float(values[i]) if 0 <= i < len(values) else float("nan"),
        "rank_252": float("nan"),
        "z_252": float("nan"),
        "prev_gex": float("nan"),
        "falling": 0.0,
        "low_tercile": 0.0,
        "high_tercile": 0.0,
        "ready": 0.0,
    }
    for name in XML_FLAGS:
        out[name] = 0.0
    if i < 0 or i >= len(values):
        return out
    cur = float(values[i])
    if i >= 1:
        out["prev_gex"] = float(values[i - 1])
        out["falling"] = 1.0 if cur < float(values[i - 1]) else 0.0
    if i + 1 < lookback:
        return out
    window = values[i - lookback + 1 : i + 1]
    if window.size != lookback or not np.all(np.isfinite(window)):
        return out
    rank = inclusive_rank(window, cur)
    z = sample_zscore(window, cur)
    out["rank_252"] = rank
    out["z_252"] = z
    out["ready"] = 1.0
    out["low_tercile"] = 1.0 if np.isfinite(rank) and rank <= LOW_TERCILE_MAX else 0.0
    out["high_tercile"] = 1.0 if np.isfinite(rank) and rank >= HIGH_TERCILE_MIN else 0.0
    out["GEX_90_percentile"] = 1.0 if np.isfinite(rank) and rank > 0.90 else 0.0
    out["GEX_10_percentile"] = 1.0 if np.isfinite(rank) and rank < 0.10 else 0.0
    if np.isfinite(z) and z > 2.0:
        out["Zscore_GEX_above"] = 1.0
    if np.isfinite(z) and z <= -2.0:
        out["Zscore_GEX_below"] = 1.0
    if i >= 2:
        prior2 = values[i - 2 : i]
        out["GEX_Above_Max_Prior2"] = 1.0 if cur > float(np.max(prior2)) else 0.0
        out["GEX_Below_Min_Prior2"] = 1.0 if cur <= float(np.min(prior2)) else 0.0
    if i + 1 >= 20:
        last20 = values[i - 19 : i + 1]
        out["GEX_NewHigh_20"] = 1.0 if cur >= float(np.max(last20)) else 0.0
        out["GEX_NewLow_20"] = 1.0 if cur <= float(np.min(last20)) else 0.0
    return out


def prior_index(dates: list[date], session_day: date, *, extra_lag: int = 0) -> int:
    """Index of the latest GEX date strictly before session_day, then extra lag."""
    import bisect

    i = bisect.bisect_left(dates, session_day) - 1
    i -= int(extra_lag)
    return i


def session_gex_features(
    series: GexSeries,
    sid: str,
    *,
    extra_lag: int = 0,
    stale_days: int = STALE_CALENDAR_DAYS,
) -> dict[str, float | str | int | None]:
    """Causal session label. Missing, unready, or stale inputs are marked unusable."""
    d = sid_to_date(sid)
    i = prior_index(series.dates, d, extra_lag=extra_lag)
    base: dict[str, float | str | int | None] = {
        "sid": sid,
        "session_date": d.isoformat(),
        "extra_lag": int(extra_lag),
        "usable": 0,
        "reason": "no_prior_gex",
        "gex_date": None,
        "lag_calendar_days": None,
    }
    if i < 0:
        return base
    gex_date = series.dates[i]
    lag = (d - gex_date).days
    feat = features_at_index(series.values, i)
    base.update(feat)
    base["gex_date"] = gex_date.isoformat()
    base["lag_calendar_days"] = int(lag)
    if lag > stale_days:
        base["reason"] = "stale"
        return base
    if feat["ready"] != 1.0:
        base["reason"] = "warmup"
        return base
    base["usable"] = 1
    base["reason"] = "ok"
    return base


def session_table(
    series: GexSeries,
    sessions: list[str],
    *,
    extra_lag: int = 0,
) -> list[dict[str, float | str | int | None]]:
    return [session_gex_features(series, sid, extra_lag=extra_lag) for sid in sessions]
