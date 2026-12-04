"""Deadline words -> dates, computed by script from the meeting date. Never taken from the model."""
from __future__ import annotations

import calendar
import datetime as dt
import re

DEADLINE_CUE = re.compile(
    r"\b(by|due|before|until|till|no later than|deadline|eod|eow|end of (the )?(day|week|month))\b", re.I)
MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
MONTHS["sept"] = 9
WEEKDAYS = {d.lower(): i for i, d in enumerate(calendar.day_name)}
WEEKDAYS.update({d.lower(): i for i, d in enumerate(calendar.day_abbr)})
MON_RE = "|".join(sorted(MONTHS, key=len, reverse=True))
WD_RE = "|".join(sorted(WEEKDAYS, key=len, reverse=True))


def has_deadline_cue(text: str) -> bool:
    return bool(DEADLINE_CUE.search(text or ""))


def _roll_year(month: int, day: int, ref: dt.date, year: int | None) -> dt.date | None:
    try:
        if year:
            return dt.date(year, month, day)
        d = dt.date(ref.year, month, day)
        return d if d >= ref else dt.date(ref.year + 1, month, day)
    except ValueError:
        return None


def _explicit(text: str, ref: dt.date) -> dt.date | None:
    t = text.lower()
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        try:
            return dt.date(int(m[1]), int(m[2]), int(m[3]))
        except ValueError:
            return None
    m = re.search(rf"\b({MON_RE})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b", t)
    if m:
        return _roll_year(MONTHS[m[1]], int(m[2]), ref, int(m[3]) if m[3] else None)
    m = re.search(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({MON_RE})\b(?:,?\s+(\d{{4}}))?", t)
    if m:
        return _roll_year(MONTHS[m[2]], int(m[1]), ref, int(m[3]) if m[3] else None)
    m = re.search(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b", t)   # US month/day
    if m:
        y = int(m[3]) if m[3] else None
        if y and y < 100:
            y += 2000
        return _roll_year(int(m[1]), int(m[2]), ref, y)
    return None


def _relative(text: str, ref: dt.date) -> dt.date | None:
    t = text.lower()
    if re.search(r"\b(today|eod|end of (the )?day|tonight)\b", t):
        return ref
    if re.search(r"\btomorrow\b", t):
        return ref + dt.timedelta(days=1)
    if re.search(r"\b(eow|end of (the )?week)\b", t):
        return ref + dt.timedelta(days=(4 - ref.weekday()) % 7)
    if re.search(r"\bend of (the )?month\b", t):
        return dt.date(ref.year, ref.month, calendar.monthrange(ref.year, ref.month)[1])
    m = re.search(rf"\b(next\s+)?({WD_RE})\b", t)
    if m:
        wd = WEEKDAYS[m[2]]
        if m[1]:   # "next Friday" = that weekday in the following Monday-start week
            return ref + dt.timedelta(days=7 - ref.weekday() + wd)
        return ref + dt.timedelta(days=(wd - ref.weekday()) % 7 or 7)   # the next one after the meeting
    return None


def resolve_due(quote: str, meeting_date: str) -> tuple[str | None, list[str]]:
    """Return (ISO date or None, notes). Explicit dates beat weekday words; disagreements are noted."""
    ref = dt.date.fromisoformat(meeting_date)
    notes = []
    exp = _explicit(quote, ref)
    rel = _relative(quote, ref)
    if exp and rel and exp != rel:
        wd = re.search(rf"\b({WD_RE})\b", quote.lower())
        if wd and WEEKDAYS[wd[1]] != exp.weekday():
            notes.append(f"notes say {wd[1].title()}, but {exp.isoformat()} is a {calendar.day_name[exp.weekday()]}"
                         f"; using the earlier date")
            return min(exp, rel).isoformat(), notes
    d = exp or rel
    if d is None:
        notes.append(f"deadline words without a date: {quote!r}")
        return None, notes
    return d.isoformat(), notes
