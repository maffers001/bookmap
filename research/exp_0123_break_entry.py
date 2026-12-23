"""EXP-0123: confirmed NQ highs, pre-break supply, and +2s bid support."""
from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from pathlib import Path

import duckdb
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import yaml

from research.config import ROOT, load_config
from research.correlated.harness import load_pair
from research.exp_0122_breakouts import tape
from research.features.high_breaks import (
    BAR_SECONDS,
    DELAY_NS,
    HOLD_NS,
    LOOKBACK,
    PTS_PER_TICK,
    QUOTE_MAX_AGE_NS,
    SEC,
    approach_features,
    bar_highs,
    crossings,
    last_print_at_or_before,
    path_outcome,
    reference,
    tercile,
    tercile_cuts,
    time_bin,
)
from research.features.vix import sid_to_date

SPEC = yaml.safe_load((Path(__file__).parent / "experiments" / "EXP-0123.yaml").read_text("utf8"))
OUT = ROOT / "results" / "EXP-0123"
WARMUP_NS = int(SPEC["depth_warmup_min"]) * 60 * SEC
SUPPLY_NS = 30 * SEC


def discovery():
    def frozen(key, checksum):
        raw = (ROOT / SPEC[key]).read_bytes()
        if hashlib.sha256(raw).hexdigest() != SPEC[checksum]:
            raise ValueError(f"EXP-0119 {key} changed")
        return json.loads(raw)

    labels = {row["sid"]: row for row in frozen("labels", "labels_sha256")}
    for sid in frozen("sample", "manifest_sha256")["discovery"]:
        row = labels[sid]
        day = sid_to_date(sid).isoformat()
        if not (row["session_date"] == day <= "2026-11-13"):
            raise ValueError(f"{sid}: outside discovery")
        yield row


def load_depth(db, path: Path, alias: str, start: int, end: int):
    if not path.is_file():
        return None
    data = db.execute(
        """
        SELECT ts_ns, is_bid, price_ticks, size
        FROM read_parquet(?, file_row_number=true)
        WHERE alias=? AND ts_ns>=? AND ts_ns<=?
        ORDER BY ts_ns, file_row_number
        """,
        [str(path), alias, int(start), int(end)],
    ).fetchnumpy()
    if len(data["ts_ns"]) == 0:
        return None
    return data


def replay_best_bids(ts, is_bid, px, sz, decisions, max_age_ns=QUOTE_MAX_AGE_NS):
    """One forward pass. Each decision sees only updates at or before that time."""
    bids: dict[int, int] = {}
    last_ts = None
    i = 0
    n = len(ts)
    out = []
    for decision in decisions:
        while i < n and int(ts[i]) <= decision:
            last_ts = int(ts[i])
            if bool(is_bid[i]):
                price, size = int(px[i]), int(sz[i])
                if size <= 0:
                    bids.pop(price, None)
                else:
                    bids[price] = size
            i += 1
        if last_ts is None or decision - last_ts > max_age_ns or not bids:
            out.append(None)
        else:
            out.append((max(bids), last_ts))
    return out


def best_bid_asof(ts, is_bid, px, sz, decision, max_age_ns=QUOTE_MAX_AGE_NS):
    """Best bid after every update at or before the decision. Later updates are ignored."""
    return replay_best_bids(ts, is_bid, px, sz, [decision], max_age_ns)[0]


def supply_from_updates(ts, px, sz, level, start, end):
    """Ask changes strictly inside [start, end). The first size at a price is only a baseline."""
    if ts is None or len(ts) == 0:
        return None
    a = int(np.searchsorted(ts, start, side="left"))
    b = int(np.searchsorted(ts, end, side="left"))
    if b <= a:
        return None
    last: dict[int, int] = {}
    added = withdrawn = reloads = 0
    saw_drop = False
    for price, size in zip(px[a:b], sz[a:b]):
        price, size = int(price), int(size)
        if price < level or price > level + 8:
            continue
        if price not in last:
            last[price] = size
            continue
        delta = size - last[price]
        last[price] = size
        if delta > 0:
            added += delta
            if price == level and saw_drop:
                reloads += 1
        elif delta < 0:
            withdrawn += -delta
            if price == level:
                saw_drop = True
    return {"ask_add": added, "ask_withdraw": withdrawn, "reloads": reloads}


def buy_at_high(ts, px, sz, buy, level, start, end):
    a = int(np.searchsorted(ts, start, side="left"))
    b = int(np.searchsorted(ts, end, side="left"))
    if b <= a:
        return 0.0
    mask = buy[a:b] & (px[a:b] == level)
    return float(sz[a:b][mask].sum())


def mbo_reloads(db, path: Path, alias: str, level: int, start: int, end: int):
    if not path.is_file() or path.stat().st_size == 0:
        return None
    rows = db.execute(
        """
        SELECT ts_ns, op, size FROM read_parquet(?, file_row_number=true)
        WHERE alias=? AND NOT is_bid AND price_ticks=? AND ts_ns>=? AND ts_ns<?
        ORDER BY ts_ns, file_row_number
        """,
        [str(path), alias, int(level), int(start), int(end)],
    ).fetchall()
    if not rows:
        return 0
    seen_cancel = False
    reloads = 0
    for _, op, size in rows:
        if op == "cancel":
            seen_cancel = True
        elif op in ("send", "replace") and int(size) > 0 and seen_cancel:
            reloads += 1
    return reloads


def _interval(values):
    return [float(x) for x in np.quantile(values, [0.025, 0.975])]


def matched_lift(rows, flag, seed=123, key="run"):
    """Paired day lift inside strata that contain both groups."""
    groups = defaultdict(lambda: {True: [], False: []})
    for row in rows:
        if row.get(flag) is None or row.get(key) is None or row.get("stratum") is None:
            continue
        groups[row["stratum"]][bool(row[flag])].append(row)
    kept = []
    for members in groups.values():
        if members[True] and members[False]:
            kept.extend(members[True])
            kept.extend(members[False])
    by_day = defaultdict(lambda: {True: [], False: []})
    for row in kept:
        by_day[row["sid"]][bool(row[flag])].append(float(row[key]))
    diffs = []
    treat = []
    control = []
    for day in by_day.values():
        if day[True] and day[False]:
            diffs.append(float(np.mean(day[True]) - np.mean(day[False])))
            treat.append(float(np.mean(day[True])))
            control.append(float(np.mean(day[False])))
    if not diffs:
        return {"paired_days": 0, "n_matched": len(kept), "lift": None, "ci": None,
                "treat": None, "control": None}
    arr = np.asarray(diffs)
    rng = np.random.default_rng(seed)
    draws = rng.choice(arr, (int(SPEC["bootstrap_days"]), len(arr))).mean(axis=1)
    return {
        "paired_days": len(arr),
        "n_matched": len(kept),
        "n_treat": int(sum(bool(r[flag]) for r in kept)),
        "n_control": int(sum(not bool(r[flag]) for r in kept)),
        "lift": float(arr.mean()),
        "ci": _interval(draws),
        "treat": float(np.mean(treat)),
        "control": float(np.mean(control)),
    }


def assign_strata(rows, cuts, extra=None):
    for row in rows:
        parts = [time_bin(row["minute"]), tercile(row["move60"], cuts["move60"]),
                 tercile(row["range300"], cuts["range300"])]
        if extra:
            parts.append(tercile(row[extra], cuts[extra]))
        row["stratum"] = None if any(p is None for p in parts) else tuple(parts)


def period_cuts(rows, keys):
    return {key: tercile_cuts(np.array([r[key] for r in rows], dtype=float)) for key in keys}


def _delay_describe(rows):
    mapped = [{
        **r,
        "run": r["delay_run"],
        "stop_imm": r["delay_stop"],
        "timeout_imm": r["delay_timeout"],
        "ret60_imm": r["delay_ret60"],
        "resolved_run": r["delay_resolved"],
    } for r in rows]
    return describe(mapped)


def describe(rows, key="run"):
    if not rows:
        return {"n": 0, "days": 0}
    by = defaultdict(list)
    for row in rows:
        by[row["sid"]].append(row)
    def day_mean(field):
        vals = []
        for group in by.values():
            xs = [r[field] for r in group if r.get(field) is not None]
            if xs:
                vals.append(float(np.mean(xs)))
        return float(np.mean(vals)) if vals else None
    return {
        "n": len(rows),
        "days": len(by),
        "run": day_mean(key),
        "stop": day_mean("stop_imm") if key == "run" else day_mean("stop"),
        "timeout": day_mean("timeout_imm") if key == "run" else day_mean("timeout"),
        "ret60": day_mean("ret60_imm") if key == "run" else day_mean("ret60"),
        "resolved_run": day_mean("resolved_imm") if key == "run" else day_mean("resolved_run"),
    }


def extract_session(db, folder, label):
    sid = label["sid"]
    pair = load_pair(folder, sid)
    if pair is None:
        raise ValueError(f"{sid}: missing tape")
    alias = pair.nq["alias"][0].as_py()
    ts, px, sz, buy = tape(pair.nq)
    start, end = pair.bounds
    _, highs = bar_highs(ts, px, start, end)
    depth = load_depth(db, folder / f"session_id={sid}" / "depth.parquet", alias,
                       start - WARMUP_NS, end)
    mbo_path = folder / f"session_id={sid}" / "mbo.parquet"
    pending = list(crossings(ts, px, start, end, BAR_SECONDS, LOOKBACK))
    quotes = [None] * len(pending)
    if depth is not None and pending:
        quotes = replay_best_bids(
            depth["ts_ns"], depth["is_bid"], depth["price_ticks"], depth["size"],
            [event["ts_ns"] + HOLD_NS for event in pending],
        )
    rows = []
    census = {"sid": sid, "raw": 0, "gap_or_incomplete": 0, "legacy_swing": 0, "swing": 0, "changed": 0}
    for event, quote in zip(pending, quotes):
        census["raw"] += 1
        census["legacy_swing"] += int(event["legacy_swing"])
        census["swing"] += int(event["swing"])
        census["changed"] += int(event["legacy_swing"] != event["swing"])
        imm = reference(ts, event["ts_ns"], end, int(ts[-1]))
        if imm is None:
            census["gap_or_incomplete"] += 1
            continue
        feat = approach_features(ts, px, highs, event, start)
        if feat is None or feat["move60"] is None:
            census["gap_or_incomplete"] += 1
            continue
        imm_out = path_outcome(ts, px, imm[0])
        t = event["ts_ns"]
        level = event["level_ticks"]
        supply = None
        if depth is not None:
            ask = ~depth["is_bid"].astype(bool)
            supply = supply_from_updates(
                depth["ts_ns"][ask], depth["price_ticks"][ask], depth["size"][ask],
                level, t - SUPPLY_NS, t,
            )
        decision = t + HOLD_NS
        delayed = None
        support = None
        progress = None
        last = last_print_at_or_before(ts, px, decision)
        held = last is not None and last[1] > level
        if held and quote is not None:
            support = quote[0] >= level
            progress = float((last[1] - level) * PTS_PER_TICK)
            delayed_ref = reference(ts, decision, end, int(ts[-1]))
            if delayed_ref is not None:
                delayed = path_outcome(ts, px, delayed_ref[0])
        rows.append({
            "sid": sid,
            "date": label["session_date"],
            "ts_ns": t,
            "level_ticks": level,
            "age": event["age"],
            "pivot": event["pivot"],
            "swing": event["swing"],
            "legacy_swing": event["legacy_swing"],
            "buy_high": buy_at_high(ts, px, sz, buy, level, t - SUPPLY_NS, t),
            "ask_add": None if supply is None else supply["ask_add"],
            "ask_withdraw": None if supply is None else supply["ask_withdraw"],
            "reloads": None if supply is None else supply["reloads"],
            "mbo_reloads": mbo_reloads(db, mbo_path, alias, level, t - SUPPLY_NS, t),
            "held": held,
            "support": support,
            "progress": progress,
            "quote_bid": None if quote is None else int(quote[0]),
            "run": float(imm_out["run"]),
            "stop_imm": float(imm_out["stop"]),
            "timeout_imm": float(imm_out["timeout"]),
            "ret60_imm": imm_out["ret60"],
            "ret300_imm": imm_out["ret300"],
            "mfe_imm": imm_out["mfe"],
            "mae_imm": imm_out["mae"],
            "resolved_imm": imm_out["resolved_run"],
            "delay_run": None if delayed is None else float(delayed["run"]),
            "delay_stop": None if delayed is None else float(delayed["stop"]),
            "delay_timeout": None if delayed is None else float(delayed["timeout"]),
            "delay_ret60": None if delayed is None else delayed["ret60"],
            "delay_resolved": None if delayed is None else delayed["resolved_run"],
            **feat,
        })
    return rows, census


def extract():
    folder = Path(load_config()["parquet_dir"])
    rows, census = [], []
    with duckdb.connect(config={"threads": 4}) as db:
        for n, label in enumerate(discovery(), 1):
            group, counts = extract_session(db, folder, label)
            rows.extend(group)
            census.append(counts)
            if n == 1 or n % 10 == 0 or n == 148:
                print(f"{n}/148 sessions, {len(rows)} immediate events", flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(rows), OUT / "events.parquet")
    (OUT / "census.json").write_text(json.dumps(census, indent=2), "utf8")
    return rows, census


def _period(rows, later):
    if later:
        return [r for r in rows if r["date"] >= SPEC["split"]]
    return [r for r in rows if r["date"] < SPEC["split"]]


def report(rows):
    train = _period(rows, False)
    later = _period(rows, True)
    cuts = period_cuts(train, ("move60", "range300"))
    assign_strata(rows, cuts)
    price = {}
    for name, group in (("train", train), ("later", later)):
        price[name] = {
            "all": describe(group),
            "swing": describe([r for r in group if r["swing"]]),
            "other": describe([r for r in group if not r["swing"]]),
            "matched": matched_lift(group, "swing", seed=int(SPEC["seed"])),
            "matched_resolved": matched_lift(
                [{**r, "resolved_run": r["resolved_imm"]} for r in group],
                "swing", seed=int(SPEC["seed"]), key="resolved_run",
            ),
        }
    delayed_train = [r for r in train if r["swing"] and r["held"] and r["support"] is not None
                     and r["delay_run"] is not None and r["progress"] is not None]
    delay_cuts = period_cuts(delayed_train, ("move60", "range300", "progress")) if len(delayed_train) >= 3 else None
    delayed = [r for r in rows if r["swing"] and r["held"] and r["support"] is not None
               and r["delay_run"] is not None and r["progress"] is not None]
    if delay_cuts:
        assign_strata(delayed, delay_cuts, extra="progress")
    book = {}
    for name, later_flag in (("train", False), ("later", True)):
        group = _period(delayed, later_flag)
        scored = [{**r, "run": r["delay_run"], "resolved_run": r["delay_resolved"]} for r in group]
        book[name] = {
            "eligible": len(group),
            "supported": _delay_describe([r for r in group if r["support"]]),
            "unsupported": _delay_describe([r for r in group if not r["support"]]),
            "matched": matched_lift(scored, "support", seed=int(SPEC["seed"])) if delay_cuts else None,
            "matched_resolved": matched_lift(scored, "support", seed=int(SPEC["seed"]), key="resolved_run")
            if delay_cuts else None,
            "immediate_same_events": describe(group),
        }
    # Secondary supply splits use the March-July median, recorded but not used to nominate.
    known = [r for r in train if r["swing"] and r["reloads"] is not None]
    secondary = {}
    if known:
        for field, pred in (
            ("reloads", lambda r: r["reloads"] > 0),
            ("buy_high", lambda r, cut=float(np.median([x["buy_high"] for x in known])): r["buy_high"] > cut),
        ):
            tagged = []
            for row in later:
                if not row["swing"] or row.get(field) is None:
                    continue
                tagged.append({**row, "flag": pred(row)})
            secondary[field] = matched_lift(tagged, "flag", seed=int(SPEC["seed"]))
    later_book = book["later"]["matched"] or {}
    resolved = book["later"]["matched_resolved"] or {}
    nominate = bool(
        later_book.get("lift") is not None
        and later_book["lift"] >= 0.05
        and later_book["ci"][0] > 0
        and (resolved.get("lift") or 0) > 0
        and later_book["paired_days"] >= int(SPEC["power"]["required_paired_days"])
    )
    summary = {
        "cuts": cuts,
        "delay_cuts": delay_cuts,
        "n": len(rows),
        "changed_swing_labels": int(sum(r["legacy_swing"] != r["swing"] for r in rows)),
        "price": price,
        "book": book,
        "secondary": secondary,
        "decision": "nominate" if nominate else "underpowered_or_no_pass",
        "required_paired_days": SPEC["power"]["required_paired_days"],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.json").write_text(json.dumps(summary, indent=2), "utf8")
    print(json.dumps({
        "n": summary["n"],
        "changed": summary["changed_swing_labels"],
        "later_price": price["later"]["matched"],
        "later_book": book["later"]["matched"],
        "decision": summary["decision"],
    }, indent=2))
    return summary


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report-only", action="store_true")
    args = parser.parse_args()
    if args.report_only:
        rows = pq.ParquetFile(OUT / "events.parquet").read().to_pylist()
    else:
        rows, _ = extract()
    report(rows)
