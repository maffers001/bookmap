"""Frozen period comparisons for EXP-0122. No tuning or simulated fills."""
from __future__ import annotations

import json

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

PRICE = ("minute", "log_age", "swing", "move5", "move60", "range300")
FLOW = ("buy", "es_buy", "pace", "thin")
MODELS = {
    "price": PRICE,
    "book": PRICE + FLOW,
    "gex": PRICE + ("low",),
    "both": PRICE + FLOW + ("low",),
}
METRICS = ("ret10", "ret60", "ret300", "control", "excess", "mfe", "mae", "run", "timeout")


def interval(values):
    return np.quantile(values, [0.025, 0.975]).tolist()


def daily(rows, key):
    days = {}
    for r in rows:
        days.setdefault(r["sid"], []).append(r[key])
    return np.array([np.mean(v) for v in days.values()])


def bootstrap(days):
    return np.random.default_rng(122).choice(days, (2000, len(days))).mean(axis=1)


def regime_gap(low, other, key):
    # GEX partitions disjoint days: resample independently within each regime.
    rng = np.random.default_rng(122)
    diff = (rng.choice(low, (2000, len(low))).mean(axis=1)
            - rng.choice(other, (2000, len(other))).mean(axis=1))
    return {key: float(low.mean() - other.mean()), "ci": interval(diff)}


def describe(rows):
    if not rows:
        return {"n": 0, "days": 0}
    x = daily(rows, "excess")
    return {
        "n": len(rows), "days": len(x),
        **{k: float(daily(rows, k).mean()) for k in METRICS},
        "excess_ci": interval(bootstrap(x)),
        "ret60_ci": interval(bootstrap(daily(rows, "ret60"))),
        "event_ret60": float(np.mean([r["ret60"] for r in rows])),
    }


def breakdown(rows):
    groups = {"all": rows}
    for name, test in {
        "swing": lambda r: r["swing"],
        "nq60": lambda r: r["buy"] >= 0.60,
        "es60": lambda r: r["es_buy"] >= 0.60,
        "thinning": lambda r: r["thin"] > 0,
        "low": lambda r: r["low"],
    }.items():
        groups[name] = [r for r in rows if test(r)]
        groups["not_" + name] = [r for r in rows if not test(r)]
    for g in ("low", "not_low"):
        for f in ("nq60", "not_nq60"):
            groups[g + "_" + f] = [r for r in groups[g] if (r["buy"] >= 0.60) == (f == "nq60")]
    stats = {name: describe(group) for name, group in groups.items()}
    low, other = (daily(groups[k], "excess") for k in ("low", "not_low"))
    if low.size and other.size:
        stats["low_minus_other"] = regime_gap(low, other, "excess")
    return stats


def score(train, later, fields):
    """Predict with train-only scaling and fixed ridge penalty."""
    x, z = (np.array([[r[k] for k in fields] for r in rows], dtype=float)
            for rows in (train, later))
    y = np.array([r["ret60"] for r in train])
    mu, scale = x.mean(axis=0), x.std(axis=0)
    scale[scale == 0] = 1
    x = (x - mu) / scale
    beta = np.linalg.solve(x.T @ x + 10 * np.eye(len(fields)), x.T @ (y - y.mean()))
    return y.mean() + ((z - mu) / scale) @ beta


def paired_lift(rows, mask_a, mask_b):
    """Event-weighted means, same resampled session counts for both selections."""
    days, idx = np.unique([r["sid"] for r in rows], return_inverse=True)
    y = np.array([r["ret60"] for r in rows])
    weights = np.random.default_rng(122).multinomial(
        len(days), np.full(len(days), 1 / len(days)), size=2000)

    def samples(mask):
        total = weights @ np.bincount(idx, weights=y * mask)
        n = weights @ np.bincount(idx, weights=mask.astype(float))
        return np.divide(total, n, out=np.full(len(n), np.nan), where=n > 0)

    draws = samples(mask_a) - samples(mask_b)
    return {"lift": float(y[mask_a].mean() - y[mask_b].mean()),
            "ci": interval(draws[np.isfinite(draws)]),
            "overlap": int((mask_a & mask_b).sum())}


def ranking(train, later):
    if len(train) < 30 or len(later) < 3:
        return {"decision": "insufficient_events"}
    masks = {"all": np.ones(len(later), dtype=bool)}
    selected = {}
    for model, fields in MODELS.items():
        pred = score(train, later, fields)
        keep = np.zeros(len(later), dtype=bool)
        keep[np.argsort(-pred, kind="stable")[:len(later) // 3]] = True
        masks[model] = keep
        selected[model] = describe([r for r, k in zip(later, keep) if k])
        for r, p, k in zip(later, pred, keep):
            r["score_" + model] = float(p)
            r["top_" + model] = bool(k)
    lifts = {f"{a}_vs_{b}": paired_lift(later, masks[a], masks[b])
             for a, b in (("book", "price"), ("book", "all"), ("gex", "price"), ("both", "book"))}
    enough = all(selected[m]["n"] >= 30 and selected[m]["days"] >= 15 for m in ("book", "price"))
    passed = (enough and selected["book"]["event_ret60"] > 0
              and lifts["book_vs_all"]["lift"] > 0 and lifts["book_vs_price"]["ci"][0] > 0)
    return {"selected": selected, "lifts": lifts,
            "decision": "study_execution" if passed else "no_pass"}


def diagnostics(train, later):
    """Post-hoc checks only. Never change the original selections or decision."""
    checks = {}
    for period, rows in (("train", train), ("later", later)):
        low, other = (daily([r for r in rows if r["low"] == flag], "run")
                      for flag in (True, False))
        if low.size and other.size:
            checks[period + "_run_gap"] = regime_gap(low, other, "difference")
    # One March reference print took 26s. Refit without >2s waits as a sensitivity.
    fast = [r for r in train if r["ref_ns"] - r["ts_ns"] <= 2_000_000_000]
    if len(fast) < len(train):
        rerank = ranking(fast, [r.copy() for r in later])
        checks["excluded_train"] = len(train) - len(fast)
        checks["refit_book_vs_price"] = rerank.get("lifts", {}).get("book_vs_price")
    return checks


def report(out, spec):
    rows = pq.ParquetFile(out / "events.parquet").read().to_pylist()
    result, scored = {}, []
    for seconds in spec["bars_seconds"]:
        raw = [r for r in rows if r["seconds"] == seconds]
        valid = [r for r in raw if all(r[k] is not None and np.isfinite(r[k]) for k in FLOW)]
        train = [r for r in valid if r["date"] < spec["split"]]
        later = [r for r in valid if r["date"] >= spec["split"]]
        rank = ranking(train, later)
        if "selected" in rank:
            scored.extend(later)
        late = breakdown(later)
        gex_support = ("low_minus_other" in late and late["low_minus_other"]["ci"][0] > 0
                       and "lifts" in rank and rank["lifts"]["both_vs_book"]["ci"][0] > 0)
        result[seconds] = {
            "price_census": describe(raw), "missing_flow": len(raw) - len(valid),
            "train": breakdown(train), "later": late, "ranking": rank,
            "gex_supported": gex_support,
            "post_hoc": diagnostics(train, later),
        }
        print(f"{seconds}s bars: {len(raw)} price events, {len(valid)} with flow, "
              f"train {len(train)}, later {len(later)}; ranking {rank['decision']}, GEX {gex_support}")
    (out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False), "utf8")
    if scored:
        pq.write_table(pa.Table.from_pylist(scored), out / "ranked_later.parquet")
