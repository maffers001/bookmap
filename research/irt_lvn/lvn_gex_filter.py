"""Exploratory: split existing ES LVN outer trades by prior-close SPX GEX.

Uses the GEX definitions already frozen for EXP-0119/0121 (latest close strictly
before the session, 252-close rank, terciles, falling). No thresholds searched.
Not a registered experiment and cannot promote a filter.

    .venv\\Scripts\\python.exe -m research.irt_lvn.lvn_gex_filter
"""
from __future__ import annotations

import csv
from collections import defaultdict

import numpy as np

from research.config import ROOT
from research.features.gex import fetch_gex, session_gex_features

LEDGERS = {
    "Apr-19 Oct": "results/ES_LVN_OUTER_824_20261025/trades_ALL.csv",
    "22 Oct-13 Nov": "results/ES_LVN_OUTER_832_211026_131126_DST/trades_NEW_WINDOW.csv",
    "16 Nov-15 Dec": "results/ES_LVN_OUTER_832_161126_151226/trades_ALL.csv",
}
OUT = ROOT / "results" / "ES_LVN_OUTER_GEX"


def tercile(f: dict) -> str:
    return "low" if f["low_tercile"] else "high" if f["high_tercile"] else "mid"


def stats(rows: list[dict]) -> str:
    if not rows:
        return "n=0"
    p = np.array([float(r["pnl_net"]) for r in rows])
    return (
        f"n={len(p):3d} days={len({r['session_id'] for r in rows}):3d} "
        f"WR={np.mean(p > 0):4.0%} net={p.sum():+7.1f} avg={p.mean():+6.2f}"
    )


def diff_ci(rows: list[dict], keep) -> str:
    """Kept minus dropped average per trade, resampling whole days."""
    days: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        days[r["session_id"]].append(r)
    blocks = list(days.values())
    rng = np.random.default_rng(121)

    def diff(sample) -> float | None:
        a = [float(r["pnl_net"]) for d in sample for r in d if keep(r)]
        b = [float(r["pnl_net"]) for d in sample for r in d if not keep(r)]
        return np.mean(a) - np.mean(b) if a and b else None

    boots = [diff([blocks[i] for i in rng.integers(0, len(blocks), len(blocks))])
             for _ in range(4000)]
    lo, hi = np.percentile([x for x in boots if x is not None], [2.5, 97.5])
    return f"kept minus dropped {diff(blocks):+.2f}/trade (95% {lo:+.2f} to {hi:+.2f})"


def main() -> None:
    series = fetch_gex()
    rows: list[dict] = []
    for period, rel in LEDGERS.items():
        for r in csv.DictReader((ROOT / rel).open(encoding="utf-8")):
            f = session_gex_features(series, r["session_id"])
            if not f["usable"]:
                raise SystemExit(f"{r['session_id']}: GEX {f['reason']}")
            r.update(period=period, gex=f["gex"], gex_date=f["gex_date"],
                     gex_rank=f["rank_252"], tercile=tercile(f),
                     falling=int(f["falling"]))
            rows.append(r)

    filters = {
        "high tercile only": lambda r: r["tercile"] == "high",
        "skip low tercile": lambda r: r["tercile"] != "low",
        "low tercile only": lambda r: r["tercile"] == "low",
        "falling GEX only": lambda r: r["falling"] == 1,
        "rising GEX only": lambda r: r["falling"] == 0,
    }
    groups = {"ALL": rows, **{p: [r for r in rows if r["period"] == p] for p in LEDGERS}}
    lines = ["# ES LVN outer x prior-close SPX GEX (exploratory)", "",
             f"GEX snapshot sha256 {series.sha256}", ""]
    for name, g in groups.items():
        lines += [f"## {name}", "", "```", f"{'no filter':18s} {stats(g)}"]
        for label, keep in filters.items():
            lines.append(f"{label:18s} {stats([r for r in g if keep(r)])}")
        for t in ("low", "mid", "high"):
            lines.append(f"{'bucket ' + t:18s} {stats([r for r in g if r['tercile'] == t])}")
        lines += ["```", ""]
    lines += ["## Uncertainty (all periods)", ""]
    lines += [f"- {label}: {diff_ci(rows, keep)}" for label, keep in filters.items()]

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with (OUT / "trades_with_gex.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()), extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print("\n".join(lines))


if __name__ == "__main__":
    main()
