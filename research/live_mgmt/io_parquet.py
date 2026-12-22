"""Safe parquet loaders (avoid hive session_id dict merge issues)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from research.live_mgmt.session_map import session_paths


def read_trades(sid: str, role: str | None = "NQ") -> pa.Table:
    path = session_paths(sid)["trades"]
    if not path.exists() or path.stat().st_size == 0:
        return pa.table({})
    try:
        table = pq.read_table(path, partitioning=None)
    except TypeError:
        table = pq.ParquetFile(path).read()
    except Exception:
        table = pq.ParquetFile(path).read()
    if role and "role" in table.column_names and table.num_rows:
        roles = table.column("role").to_numpy(zero_copy_only=False)
        idx = np.where(roles == role)[0]
        if len(idx) == 0:
            return table.slice(0, 0)
        return table.take(idx)
    return table


def read_depth(sid: str, role: str | None = "NQ") -> pa.Table:
    path = session_paths(sid)["depth"]
    if not path.exists() or path.stat().st_size == 0:
        return pa.table({})
    cols = ["ts_ns", "role", "is_bid", "price_ticks", "size"]
    try:
        table = pq.read_table(path, columns=cols, partitioning=None)
    except Exception:
        try:
            table = pq.ParquetFile(path).read(columns=cols)
        except Exception:
            table = pq.ParquetFile(path).read()
    if role and "role" in table.column_names and table.num_rows:
        roles = table.column("role").to_numpy(zero_copy_only=False)
        idx = np.where(roles == role)[0]
        if len(idx) == 0:
            return table.slice(0, 0)
        return table.take(idx)
    return table


def read_mbo(sid: str, role: str | None = "NQ") -> pa.Table:
    path = session_paths(sid)["mbo"]
    if not path.exists() or path.stat().st_size == 0:
        return pa.table({})
    try:
        table = pq.read_table(path, partitioning=None)
    except Exception:
        table = pq.ParquetFile(path).read()
    if role and "role" in table.column_names and table.num_rows:
        roles = table.column("role").to_numpy(zero_copy_only=False)
        idx = np.where(roles == role)[0]
        if len(idx) == 0:
            return table.slice(0, 0)
        return table.take(idx)
    return table
