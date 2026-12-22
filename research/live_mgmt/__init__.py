"""Live PA-05 orderflow trade-management research (EXP-0101 / H92)."""

from __future__ import annotations

__all__ = [
    "ACCOUNT",
    "BASELINE_TP",
    "BASELINE_SL",
    "IS_END",
    "OOS_END",
]

ACCOUNT = "PA-APEX-184786-05"
BASELINE_TP = 12.5
BASELINE_SL = 30.0
# Inclusive day boundaries on entry date (Europe/London calendar day of fill)
IS_END = "2026-10-13"  # IS: entry_date <= IS_END
OOS_START = "2026-10-15"
OOS_END = "2026-10-30"  # OOS: OOS_START <= entry_date <= OOS_END
FORWARD_START = "2026-11-01"
