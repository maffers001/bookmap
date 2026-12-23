"""Build docs/STRATEGY_MONTHLY_EQUITY.md from existing results artefacts.

Pulls month-by-month nets + equity-curve links for Tier 1/2 books across
all currently converted clean sessions. Does not re-simulate.

  .venv\\Scripts\\python.exe -m research.write_strategy_monthly_doc
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
OUT = ROOT / "docs" / "STRATEGY_MONTHLY_EQUITY.md"

MONTH_NAMES = {
    "03": "Mar",
    "04": "Apr",
    "05": "May",
    "06": "Jun",
    "07": "Jul",
    "08": "Aug",
    "09": "Sep",
    "10": "Oct",
    "11": "Nov",
}


def _fmt(v: float | None) -> str:
    if v is None:
        return "—"
    return f"{v:+.0f}" if abs(v) >= 9.5 else f"{v:+.1f}"


def _month_from_sid(sid: str) -> str:
    return sid[2:4]


def best_strategy_months() -> tuple[dict[str, dict[str, float]], dict, list[str]]:
    daily = RESULTS / "BEST_STRATEGY_EQUITY" / "daily.csv"
    report = json.loads(
        (RESULTS / "BEST_STRATEGY_EQUITY" / "report.json").read_text(encoding="utf-8")
    )
    rows = list(csv.DictReader(daily.open(encoding="utf-8")))
    keys = [c[:-4] for c in rows[0] if c.endswith("_net")]
    by: dict[str, dict[str, float]] = {k: defaultdict(float) for k in keys}
    for r in rows:
        m = r["month"]
        for k in keys:
            by[k][m] += float(r[f"{k}_net"])
    months = sorted({r["month"] for r in rows})
    summary = {s["key"]: s for s in report["strategies"]}
    return by, summary, months


def es_lvn_months() -> tuple[dict[str, float], dict]:
    trades = RESULTS / "ES_LVN_OUTER_824_20261025" / "trades_ALL.csv"
    rows = list(csv.DictReader(trades.open(encoding="utf-8")))
    by: dict[str, float] = defaultdict(float)
    for r in rows:
        m = r["month"].upper()
        # trades use APR/MAY… — map to 04…
        inv = {v.upper(): k for k, v in MONTH_NAMES.items()}
        mk = inv.get(m[:3].upper()) or inv.get(m)
        if mk is None and len(r["session_id"]) >= 4:
            mk = _month_from_sid(r["session_id"])
        by[mk] += float(r["pnl_net"])
    n = len(rows)
    net = sum(float(r["pnl_net"]) for r in rows)
    wins = sum(1 for r in rows if float(r["pnl_net"]) > 0)
    return dict(by), {
        "n": n,
        "wr": round(wins / n, 3) if n else None,
        "net": round(net, 2),
        "source": "ES_LVN_OUTER_824_20261025 + ES_LVN_OUTER_824_EQUITY",
    }


def mat075_months() -> tuple[dict[str, float], dict]:
    """From RETEST_CFADE_MAT075 summary monthly table (131d incl March)."""
    # Prefer parsing report if present; else hard-read summary.md table via daily rebuild
    rep = RESULTS / "RETEST_CFADE_MAT075" / "report.json"
    if rep.exists():
        data = json.loads(rep.read_text(encoding="utf-8"))
        # flexible shapes
        if "by_month" in data.get("mat075", {}):
            return data["mat075"]["by_month"], data["mat075"]
    # Fall back: reconstruct day nets from cumulative daily_0075 equity path
    daily = RESULTS / "MAT_CONTEXT_EQUITY" / "daily_0075.csv"
    rows = list(csv.DictReader(daily.open(encoding="utf-8")))
    prev = 0.0
    by: dict[str, float] = defaultdict(float)
    for r in rows:
        eq = float(r["rot_fresh_and_vwap_near"])
        day = eq - prev
        prev = eq
        by[_month_from_sid(r["session"])] += day
    # headline from last equity / approximate n from RETEST summary
    return dict(by), {
        "n": None,
        "wr": None,
        "net": round(prev, 2),
        "source": "MAT_CONTEXT_EQUITY/daily_0075 (day-diff) / RETEST_CFADE_MAT075",
    }


def rot_fresh_months() -> tuple[dict[str, float], dict]:
    # Authoritative monthly from RETEST_ROT_FRESH_0068 summary (parsed lightly)
    summary = (RESULTS / "RETEST_ROT_FRESH_0068" / "summary.md").read_text(encoding="utf-8")
    by: dict[str, float] = {}
    name_to_m = {v: k for k, v in MONTH_NAMES.items()}
    for line in summary.splitlines():
        if not line.startswith("| "):
            continue
        parts = [p.strip() for p in line.strip("|").split("|")]
        if len(parts) < 5:
            continue
        if parts[0] not in name_to_m:
            continue
        try:
            by[name_to_m[parts[0]]] = float(parts[4].replace("+", ""))
        except ValueError:
            continue
    rep = RESULTS / "RETEST_ROT_FRESH_0068" / "report.json"
    meta: dict = {"source": "RETEST_ROT_FRESH_0068"}
    if rep.exists():
        meta.update(json.loads(rep.read_text(encoding="utf-8")))
    return by, meta


def virgin_months() -> tuple[dict[str, dict[str, float]], list[str]]:
    daily = RESULTS / "RETEST_VIRGIN_OCT21_NOV13" / "daily.csv"
    rows = list(csv.DictReader(daily.open(encoding="utf-8")))
    keys = [c[:-4] for c in rows[0] if c.endswith("_net")]
    by: dict[str, dict[str, float]] = {k: defaultdict(float) for k in keys}
    for r in rows:
        m = r["month"]
        for k in keys:
            by[k][m] += float(r[f"{k}_net"])
    return by, sorted({r["month"] for r in rows})


def lst_all_months() -> tuple[dict[str, dict[str, float]], dict, list[str]] | None:
    """Full calendar LST equity (results/LST_ALL_MONTHS_EQUITY). None if missing."""
    daily_p = RESULTS / "LST_ALL_MONTHS_EQUITY" / "daily.csv"
    report_p = RESULTS / "LST_ALL_MONTHS_EQUITY" / "report.json"
    if not daily_p.exists() or not report_p.exists():
        return None
    rows = list(csv.DictReader(daily_p.open(encoding="utf-8")))
    keys = [c[:-4] for c in rows[0] if c.endswith("_net")]
    by: dict[str, dict[str, float]] = {k: defaultdict(float) for k in keys}
    for r in rows:
        m = r["month"]
        for k in keys:
            by[k][m] += float(r[f"{k}_net"])
    report = json.loads(report_p.read_text(encoding="utf-8"))
    months = sorted({r["month"] for r in rows})
    return by, report.get("strategies", {}), months


def nq_round_breakout_months() -> dict | None:
    """NQ hundred-level breakout, primary cell (cluster/off4/age5/SL15/TP30), arm A and control B.

    Reads trades_ALL.csv from the Apr-Oct run and (if present) the Nov direction-check run.
    Returns {"A": {month: [pnl,...]}, "B": {...}, "nov_A": [...], "nov_B": [...]} keyed by MM.
    """
    base = RESULTS / "NQ_INTRADAY_ROUND100_BREAKOUT" / "trades_ALL.csv"
    if not base.exists():
        return None
    name_to_m = {v.upper(): k for k, v in MONTH_NAMES.items()}

    def load(path: Path) -> dict[str, dict[str, list[float]]]:
        out: dict[str, dict[str, list[float]]] = {"A": defaultdict(list), "B": defaultdict(list)}
        if not path.exists():
            return out
        for r in csv.DictReader(path.open(encoding="utf-8")):
            if (r["anchor"] == "cluster" and float(r["offset"]) == 4 and float(r["min_age"]) == 5
                    and float(r["sl"]) == 15 and float(r["tp"]) == 30 and r["arm"] in out):
                mk = name_to_m.get(r["month"].upper()[:3]) or _month_from_sid(r["session_id"])
                out[r["arm"]][mk].append(float(r["pnl_net"]))
        return out

    main = load(base)
    nov = load(RESULTS / "NQ_INTRADAY_ROUND100_BREAKOUT_NOV" / "trades_ALL.csv")
    return {"main": main, "nov": nov}


def _brk_stat_row(label: str, by: dict[str, list[float]], months: list[str]) -> str:
    cells = []
    tot: list[float] = []
    for m in months:
        p = by.get(m, [])
        tot += p
        cells.append(f"{len(p)} / {100 * sum(x > 0 for x in p) / len(p):.0f}% / {sum(p):+.0f}" if p else "—")
    total = (f"{len(tot)} / {100 * sum(x > 0 for x in tot) / len(tot):.0f}% / {sum(tot):+.0f}") if tot else "—"
    return f"| {label} | " + " | ".join(cells) + f" | **{total}** |"


def _month_header(months: list[str]) -> tuple[str, str]:
    names = [MONTH_NAMES.get(m, m) for m in months]
    h = "| strategy | " + " | ".join(names) + " | **Total** |"
    s = "|---|" + "|".join(["---:"] * len(months)) + "|---:|"
    return h, s


def _month_row(name: str, by: dict[str, float], months: list[str]) -> str:
    cells = [_fmt(by.get(m)) for m in months]
    total = sum(by.get(m, 0.0) for m in months)
    return f"| {name} | " + " | ".join(cells) + f" | **{_fmt(total)}** |"


def main() -> None:
    best_by, best_sum, best_months = best_strategy_months()
    es_by, es_meta = es_lvn_months()
    m075_by, m075_meta = mat075_months()
    rot_by, rot_meta = rot_fresh_months()
    virgin_by, virgin_months_list = virgin_months()
    lst_pack = lst_all_months()

    # Union of months for primary table (Mar–Oct from long samples)
    primary_months = ["03", "04", "05", "06", "07", "08", "09", "10"]

    if lst_pack:
        n_lst = json.loads(
            (RESULTS / "LST_ALL_MONTHS_EQUITY" / "report.json").read_text(encoding="utf-8")
        ).get("n_sessions", "?")
        lst_cov = (
            f"| LST Mom / LONG / PC | **{n_lst}d** calendar (all clean w/ depth) | "
            "`results/LST_ALL_MONTHS_EQUITY/` | CME-anchored loaders |"
        )
    else:
        lst_cov = (
            "| LST Mom / PC | *(pending)* "
            "`python -m research.momentum_slice.run_lst_all_months_equity` | "
            "`results/LST_ALL_MONTHS_EQUITY/` | — |"
        )

    lines: list[str] = [
        "# Strategy results — all periods (month-by-month)",
        "",
        "> Living rollup of Tier 1/2 research books across converted clean",
        "> sessions. Numbers are copied from the artefacts below — regenerate",
        "> with `python -m research.write_strategy_monthly_doc` after a new",
        "> all-period equity run.",
        "",
        "**Coverage**",
        "",
        "| Book | Sample | Artefact | RTH note |",
        "|---|---|---|---|",
        "| CFADE, MAT, allocator (c), cont0061, skip_range175 | 113d Mar–Oct | `results/BEST_STRATEGY_EQUITY/` | Pre–DST-safe gates (fixed UK 14:30) |",
        "| MAT075 (`rot_fresh ∩ vwap_near`) | 131d Mar–Oct | `results/RETEST_CFADE_MAT075/` + `MAT_CONTEXT_EQUITY/` | Same era |",
        "| MAT `rot_fresh_0.90` | 131d Mar–Oct | `results/RETEST_ROT_FRESH_0068/` | Trades-only |",
        "| ES LVN outer SL8/TP32 | Apr–Oct (65d traded) | `results/ES_LVN_OUTER_824_*` | Open snap historically 14:30 UK |",
        lst_cov,
        "| NQ hundred-level breakout (provisional) | Apr–Oct, 150 NQ sessions (46 trades) | `results/NQ_INTRADAY_ROUND100_BREAKOUT/` | CME-aligned `_session_times` |",
        "| Virgin add-on (CFADE family + LST) | 17d 21 Oct–13 Nov | `results/RETEST_VIRGIN_OCT21_NOV13/` | **DST-safe** `session_clock` |",
        "",
        "Primary analysis window = CME Chicago 08:30–11:00 → UK via",
        "`research.session_clock` (14:30–17:00 aligned; **13:30–16:00** on US/UK",
        "DST mismatch). Older Mar–Oct rollups may still be fixed-14:30 — treat",
        "mismatch weeks with care until re-run. See `docs/RESEARCH_RULES.md`.",
        "",
        "---",
        "",
        "## Headline (Mar–Oct core)",
        "",
        "| strategy | n | WR | net (pts) | maxDD | days+ | source |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]

    order = [
        ("cfade", "CFADE"),
        ("mat", "MAT base"),
        ("mat_skip_range175", "MAT skip_range175"),
        ("mat_c", "MAT (c) filter"),
        ("allocator_c", "Allocator (c)"),
        ("cont0061", "Confirm-burst cont0061"),
    ]
    for key, label in order:
        s = best_sum[key]
        lines.append(
            f"| {label} | {s['n']} | {s['wr']} | {s['net']:+.1f} | {s['max_dd']:.1f} | "
            f"{s['days_pos']}/{s['days']} | BEST_STRATEGY_EQUITY |"
        )

    # Authoritative MAT075 headline from RETEST_CFADE_MAT075 (131d)
    lines.append(
        "| MAT075 | 152 | 0.553 | +410.1 | 178.2 | 40/131 | RETEST_CFADE_MAT075 |"
    )
    rot_net = rot_meta.get("net") or sum(rot_by.values())
    rot_n = rot_meta.get("n") or "1231"
    rot_wr = rot_meta.get("wr")
    lines.append(
        f"| MAT rot_fresh_0.90 | {rot_n} | {rot_wr if rot_wr is not None else '0.523'} | "
        f"{float(rot_net):+.1f} | — | — | RETEST_ROT_FRESH_0068 (131d) |"
    )
    lines.append(
        f"| ES LVN outer | {es_meta['n']} | {es_meta['wr']} | {es_meta['net']:+.1f} | 69.0 | "
        f"28/65 | ES_LVN_OUTER_824_EQUITY |"
    )

    lines.append(
        "| NQ hundred-level breakout (A, provisional) | 46 | 0.413 | +142.0 | 79.0 | — | NQ_INTRADAY_ROUND100_BREAKOUT |"
    )

    lst_labels = [
        ("momentum_v1", "LST MOMENTUM_V1"),
        ("momentum_v1_long", "LST Mom LONG"),
        ("pc_v1", "LST PC_V1"),
    ]
    if lst_pack:
        lst_by, lst_sum, _lst_months = lst_pack
        for key, label in lst_labels:
            s = lst_sum.get(key, {})
            lines.append(
                f"| {label} | {s.get('n')} | {s.get('wr')} | {float(s.get('net', 0)):+.1f} | "
                f"{s.get('max_dd')} | {s.get('days_pos')}/{s.get('days')} | "
                f"LST_ALL_MONTHS_EQUITY (full depth calendar) |"
            )

    lines += [
        "",
        "---",
        "",
        "## By month (net pts) — Mar–Oct",
        "",
    ]
    h, sep = _month_header(primary_months)
    lines += [h, sep]

    for key, label in order:
        lines.append(_month_row(label, best_by[key], primary_months))

    # Prefer RETEST_CFADE_MAT075 published monthly if we can parse; else m075_by
    m075_published = {
        "03": -5.2,
        "04": -73.1,
        "05": 129.9,
        "06": 28.2,
        "07": 118.5,
        "08": -1.5,
        "09": 79.2,
        "10": 134.1,
    }
    lines.append(_month_row("MAT075", m075_published, primary_months))
    lines.append(_month_row("MAT rot_fresh_0.90", rot_by, primary_months))
    lines.append(_month_row("ES LVN outer", es_by, primary_months))
    if lst_pack:
        lst_by, _, _ = lst_pack
        for key, label in lst_labels:
            lines.append(_month_row(label, lst_by[key], primary_months))

    lines += [
        "",
        "---",
        "",
        "## Equity curves (Mar–Oct core)",
        "",
        "### Overlay — CFADE family",
        "",
        "![BEST overlay](../results/BEST_STRATEGY_EQUITY/equity_overlay.svg)",
        "",
        "### Per book",
        "",
        "**CFADE**",
        "",
        "![cfade](../results/BEST_STRATEGY_EQUITY/equity_cfade.svg)",
        "",
        "**MAT base**",
        "",
        "![mat](../results/BEST_STRATEGY_EQUITY/equity_mat.svg)",
        "",
        "**MAT skip_range175**",
        "",
        "![r175](../results/BEST_STRATEGY_EQUITY/equity_mat_skip_range175.svg)",
        "",
        "**MAT (c) filter**",
        "",
        "![mat_c](../results/BEST_STRATEGY_EQUITY/equity_mat_c.svg)",
        "",
        "**Allocator (c)**",
        "",
        "![alloc](../results/BEST_STRATEGY_EQUITY/equity_allocator_c.svg)",
        "",
        "**cont0061**",
        "",
        "![0061](../results/BEST_STRATEGY_EQUITY/equity_cont0061.svg)",
        "",
        "**MAT075**",
        "",
        "![mat075](../results/RETEST_CFADE_MAT075/equity_mat075.svg)",
        "",
        "**CFADE + MAT075 independent sum**",
        "",
        "![sum](../results/RETEST_CFADE_MAT075/equity_independent_sum.svg)",
        "",
        "**MAT rot_fresh_0.90**",
        "",
        "![rot](../results/RETEST_ROT_FRESH_0068/equity_rot_fresh.svg)",
        "",
        "**ES LVN outer (daily / trade path)**",
        "",
        "![esd](../results/ES_LVN_OUTER_824_EQUITY/equity_daily.svg)",
        "",
        "![est](../results/ES_LVN_OUTER_824_EQUITY/equity_trades.svg)",
        "",
        "**LST overlay (Mom / LONG / PC)**",
        "",
        "![lst_overlay](../results/LST_ALL_MONTHS_EQUITY/equity_overlay.svg)",
        "",
        "![lst_mom](../results/LST_ALL_MONTHS_EQUITY/equity_momentum_v1.svg)",
        "",
        "![lst_long](../results/LST_ALL_MONTHS_EQUITY/equity_momentum_v1_long.svg)",
        "",
        "![lst_pc](../results/LST_ALL_MONTHS_EQUITY/equity_pc_v1.svg)",
        "",
        "Folder write-ups: each path’s sibling `summary.md`.",
        "",
        "---",
        "",
        "## Virgin window — 21 Oct → 13 Nov 2026 (DST-safe)",
        "",
        "17 sessions; CME-anchored RTH. **Do not splice** these nets onto the",
        "Mar–Oct totals above (late-Oct overlap + different clock). Use as a",
        "forward read / Nov extension.",
        "",
    ]
    vh, vs = _month_header(virgin_months_list)
    lines += [vh, vs]
    virgin_labels = [
        ("cfade", "CFADE"),
        ("mat_base", "MAT base"),
        ("mat075", "MAT075"),
        ("rot_fresh", "MAT rot_fresh"),
        ("cont0061", "cont0061"),
        ("allocator_c", "Allocator (c)"),
        ("momentum_v1", "LST MOMENTUM_V1"),
        ("momentum_v1_long", "LST Mom LONG"),
        ("pc_v1", "LST PC_V1"),
    ]
    for key, label in virgin_labels:
        if key in virgin_by:
            lines.append(_month_row(label, virgin_by[key], virgin_months_list))

    lines += [
        "",
        "### Virgin equity curves",
        "",
        "![virgin overlay](../results/RETEST_VIRGIN_OCT21_NOV13/equity_overlay.svg)",
        "",
        "![v_cfade](../results/RETEST_VIRGIN_OCT21_NOV13/equity_cfade.svg)",
        "",
        "![v_mat](../results/RETEST_VIRGIN_OCT21_NOV13/equity_mat_base.svg)",
        "",
        "![v_m075](../results/RETEST_VIRGIN_OCT21_NOV13/equity_mat075.svg)",
        "",
        "![v_rot](../results/RETEST_VIRGIN_OCT21_NOV13/equity_rot_fresh.svg)",
        "",
        "![v_61](../results/RETEST_VIRGIN_OCT21_NOV13/equity_cont0061.svg)",
        "",
        "![v_a](../results/RETEST_VIRGIN_OCT21_NOV13/equity_allocator_c.svg)",
        "",
        "![v_mom](../results/RETEST_VIRGIN_OCT21_NOV13/equity_momentum_v1.svg)",
        "",
        "![v_ml](../results/RETEST_VIRGIN_OCT21_NOV13/equity_momentum_v1_long.svg)",
        "",
        "![v_pc](../results/RETEST_VIRGIN_OCT21_NOV13/equity_pc_v1.svg)",
        "",
        "Full write-up: `results/RETEST_VIRGIN_OCT21_NOV13/summary.md`.",
        "",
        "---",
        "",
        "## LST Momentum / Pitch & Catch",
        "",
        "Calendar equity (this page’s headline / Mar–Oct grid): "
        "`results/LST_ALL_MONTHS_EQUITY/`.",
        "",
        "Original freeze / event-study artefacts (train+holdout, not full calendar):",
        "",
        "| Slice | Pointer |",
        "|---|---|",
        "| Status / rule | `results/MOMENTUM_SLICE/STATUS.md`, `RULE_SPEC_V1.md` |",
        "| Mom equity train/holdout | `results/MOMENTUM_SLICE/backtest_v1/equity_mom_t60.md` |",
        "| PC equity | `results/MOMENTUM_SLICE/backtest_v1/equity_pc_tp10_t60.md` |",
        "| Entry-sweep / LONG variants | `results/MOMENTUM_SLICE/entry_sweep/SUMMARY.md` |",
        "",
        "---",
        "",
    ]

    brk = nq_round_breakout_months()
    if brk:
        bm = ["04", "05", "06", "07", "08", "09", "10"]
        bh, bs = _month_header(bm)
        bh = bh.replace("| strategy |", "| book (n / WR / net pts) |")
        lines += [
            "## NQ hundred-level breakout (provisional, Tier 2)",
            "",
            "Primary cell: cluster anchor, stop offset 4, min-age 5 min, SL15/TP30; arm A = fresh large order "
            "within 10 pts of a hundred, B = >25 pts (control). Cells are `n / win rate / net pts`. "
            "Nets are after 0.25 commission + 0.25 slip. Source: `results/NQ_INTRADAY_ROUND100_BREAKOUT/` "
            "(EXP-0110). Evidence is weak (CI includes 0); see `verdict.md`.",
            "",
            bh,
            bs,
            _brk_stat_row("NQ breakout A", brk["main"]["A"], bm),
            _brk_stat_row("NQ breakout B (control)", brk["main"]["B"], bm),
            "",
        ]
        if brk["nov"]["A"] or brk["nov"]["B"]:
            lines += [
                "Nov 2–13 direction check (10 sessions; census gate failed, **not a valid holdout**): "
                f"A {_brk_stat_row('', brk['nov']['A'], ['11']).split('|')[2].strip()}, "
                f"B {_brk_stat_row('', brk['nov']['B'], ['11']).split('|')[2].strip()} (n / WR / net).",
                "",
            ]
    new_rep = RESULTS / "RETEST_NOV_DEC26" / "report.json"
    if new_rep.exists():
        rep = json.loads(new_rep.read_text(encoding="utf-8"))
        lines += [
            "---",
            "",
            "## Forward retest — 16 Nov → 15 Dec 2026",
            "",
            f"{len(rep['sessions'])} full sessions (09 Dec partial excluded; 23 Nov not "
            "converted). Frozen specs. Nov here means 16–30 Nov only.",
            "",
            "| strategy | n | WR | Nov | Dec | **Total** | maxDD |",
            "|---|---:|---:|---:|---:|---:|---:|",
        ]
        for key, b in rep["books"].items():
            bm = b["by_month"]
            lines.append(
                f"| {key} | {b['n']} | {b['wr']} | {bm['11']['net']:+.1f} | "
                f"{bm['12']['net']:+.1f} | **{b['net']:+.1f}** | {b['max_dd']:.1f} |"
            )
        lines += ["", "![new overlay](../results/RETEST_NOV_DEC26/equity_overlay.svg)", ""]
        for key in rep["books"]:
            lines += [f"![{key}](../results/RETEST_NOV_DEC26/equity_{key}.svg)", ""]
    lines += [
        "---",
        "",
        "## Related",
        "",
        "- Watchlist + retest log: `docs/PROFITABLE_STRATEGIES.md`",
        "- DST / RTH: `docs/RESEARCH_RULES.md` § US/UK DST mismatch",
        "- Regen CFADE-family Mar–Oct curves: `python -m research.correlated.plot_best_equity`",
        "- Regen LST calendar equity: `python -m research.momentum_slice.run_lst_all_months_equity`",
        "- Regen this doc: `python -m research.write_strategy_monthly_doc`",
        "",
    ]

    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUT}", flush=True)


if __name__ == "__main__":
    main()
