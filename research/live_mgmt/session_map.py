"""Map trade calendar dates to Bookmap parquet session_id (DDMMYY)."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Optional

import pandas as pd

from research.live_mgmt.paths import parquet_dir


def date_to_sid(d: date | datetime | pd.Timestamp | str) -> str:
    """Calendar date → session_id DDMMYY."""
    if isinstance(d, str):
        ts = pd.Timestamp(d)
    else:
        ts = pd.Timestamp(d)
    return f"{ts.day:02d}{ts.month:02d}{ts.year % 100:02d}"


def sid_to_date(sid: str) -> date:
    if len(sid) != 6 or not sid.isdigit():
        raise ValueError(f"invalid session_id: {sid}")
    return date(2000 + int(sid[4:6]), int(sid[2:4]), int(sid[0:2]))


def list_sessions(pq_root: Optional[Path] = None) -> list[str]:
    root = pq_root or parquet_dir()
    if not root.exists():
        return []
    out = []
    for p in root.iterdir():
        if p.is_dir() and p.name.startswith("session_id="):
            sid = p.name.replace("session_id=", "")
            if len(sid) == 6 and sid.isdigit():
                out.append(sid)
    return sorted(out, key=sid_to_date)


def session_paths(sid: str, pq_root: Optional[Path] = None) -> dict[str, Path]:
    root = (pq_root or parquet_dir()) / f"session_id={sid}"
    return {
        "base": root,
        "trades": root / "trades.parquet",
        "depth": root / "depth.parquet",
        "mbo": root / "mbo.parquet",
        "meta": root / "meta.json",
    }


def coverage_flags(sid: str, pq_root: Optional[Path] = None) -> dict:
    paths = session_paths(sid, pq_root)
    flags = {"session_id": sid, "exists": paths["base"].exists()}
    for kind in ("trades", "depth", "mbo"):
        p = paths[kind]
        ok = p.exists() and p.stat().st_size > 0
        flags[f"has_{kind}"] = ok
        flags[f"{kind}_bytes"] = int(p.stat().st_size) if p.exists() else 0
    return flags
