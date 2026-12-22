"""CME equity RTH → UK wall-clock session windows.

Research primary window = Chicago **08:30–11:00** (150 min), expressed in
``Europe/London`` local time.

When US and UK DST are aligned that is UK **14:30–17:00**. During the
spring/fall weeks when only one side has switched, CME open is UK **13:30**
(and the 150 min window ends **16:00**).

Always prefer this helper over hard-coded ``time(14, 30)`` for RTH gates /
VWAP anchors / DOP snaps tied to the US cash open.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, time, timezone
from zoneinfo import ZoneInfo

UK = ZoneInfo("Europe/London")
CHI = ZoneInfo("America/Chicago")

# CME equity-index futures cash open (ES/NQ).
CME_EQUITY_OPEN_CHI = time(8, 30)
# Research default: open through +2h30 (historical UK 14:30–17:00 when aligned).
DEFAULT_WINDOW_MIN = 150


def cme_open_chicago(d: date) -> datetime:
    """Chicago 08:30 on calendar day ``d`` (timezone-aware)."""
    return datetime(d.year, d.month, d.day, 8, 30, tzinfo=CHI)


def uk_window_for_date(
    d: date, *, window_min: int = DEFAULT_WINDOW_MIN
) -> tuple[datetime, datetime]:
    """UK-local start/end datetimes for the CME-anchored research window."""
    open_chi = cme_open_chicago(d)
    start = open_chi.astimezone(UK)
    end = (open_chi + timedelta(minutes=int(window_min))).astimezone(UK)
    return start, end


def uk_window_hhmm(
    d: date, *, window_min: int = DEFAULT_WINDOW_MIN
) -> tuple[str, str]:
    """``('13:30','16:00')`` or ``('14:30','17:00')`` etc."""
    s, e = uk_window_for_date(d, window_min=window_min)
    return s.strftime("%H:%M"), e.strftime("%H:%M")


def uk_bounds_ns(
    mid_ns: int,
    *,
    window_min: int = DEFAULT_WINDOW_MIN,
    start: time | None = None,
    end: time | None = None,
) -> tuple[int, int]:
    """Nanosecond ``[start, end]`` for the UK calendar day of ``mid_ns``.

    Default: CME-anchored window (DST-safe). If both ``start`` and ``end`` are
    given, they are treated as explicit UK clock times (legacy override).
    """
    d = datetime.fromtimestamp(mid_ns / 1e9, tz=timezone.utc).astimezone(UK).date()
    if start is not None and end is not None:
        s = datetime.combine(d, start, tzinfo=UK)
        e = datetime.combine(d, end, tzinfo=UK)
        return int(s.timestamp() * 1e9), int(e.timestamp() * 1e9)
    s, e = uk_window_for_date(d, window_min=window_min)
    return int(s.timestamp() * 1e9), int(e.timestamp() * 1e9)


def is_dst_mismatch(d: date) -> bool:
    """True when Chicago open is not 14:30 UK (US/UK DST disagree)."""
    hh, _ = uk_window_hhmm(d)
    return hh != "14:30"


def cme_open_uk_hhmm(d: date) -> str:
    """UK wall HH:MM for CME equity open (``13:30`` or ``14:30``)."""
    return uk_window_hhmm(d)[0]


def shift_uk_hhmm_for_cme_open(
    d: date, hhmm: str, *, aligned_open: str = "14:30"
) -> str:
    """Map a legacy aligned-UK clock onto today's CME open.

    Times written assuming open = ``aligned_open`` (usually 14:30) are shifted
    by the same delta as CME open on ``d``. On mismatch days ``17:00`` →
    ``16:00`` and ``21:00`` → ``20:00``.
    """
    open_hhmm = cme_open_uk_hhmm(d)
    if open_hhmm == aligned_open:
        return hhmm
    a_h, a_m = (int(x) for x in aligned_open.split(":")[:2])
    o_h, o_m = (int(x) for x in open_hhmm.split(":")[:2])
    h_h, h_m = (int(x) for x in hhmm.split(":")[:2])
    delta_min = (o_h * 60 + o_m) - (a_h * 60 + a_m)
    tot = (h_h * 60 + h_m + delta_min) % (24 * 60)
    return f"{tot // 60:02d}:{tot % 60:02d}"
