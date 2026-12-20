"""Core parser. Standard library only; no eval, no guessing.

Design notes
------------
* A hand-written tokeniser + recursive-descent style matching is used
  instead of ``datetime.strptime`` guessing: every accepted shape is an
  explicit regex, and anything else fails loudly with a reason.
* Local times are validated by round-tripping through UTC. That is how
  DST gaps (nonexistent wall times) and overlaps (ambiguous wall times)
  are detected for any IANA zone, without hard-coding transition dates.
* All returned datetimes are timezone-aware. Naive results are a bug.
"""
from __future__ import annotations

import calendar
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

_ZONE_BY_LOWER = {z.lower(): z for z in available_timezones()}

MAX_INPUT_CHARS = 10_000
MAX_OCCURRENCES = 1_000
MAX_DURATION = timedelta(days=36525)  # ~100 years; beyond this is hostile

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7,
    "july": 7, "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12,
    "december": 12,
}
WEEKDAYS = {
    "mon": 0, "monday": 0, "tue": 1, "tues": 1, "tuesday": 1,
    "wed": 2, "wednesday": 2, "thu": 3, "thur": 3, "thurs": 3,
    "thursday": 3, "fri": 4, "friday": 4, "sat": 5, "saturday": 5,
    "sun": 6, "sunday": 6,
}
_UNIT_SECONDS = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
    "d": 86400, "day": 86400, "days": 86400,
    "w": 604800, "week": 604800, "weeks": 604800,
}


class ParseError(ValueError):
    """Raised for every rejected input. The message says why."""


# --------------------------------------------------------------------------
# validation helpers
# --------------------------------------------------------------------------

def _check_text(text):
    if not isinstance(text, str):
        raise ParseError(f"expected text, got {type(text).__name__}")
    if len(text) > MAX_INPUT_CHARS:
        raise ParseError(
            f"input too long ({len(text)} chars, limit {MAX_INPUT_CHARS})")
    if "\x00" in text:
        raise ParseError("input contains a NUL byte")
    stripped = " ".join(text.split())
    if not stripped:
        raise ParseError("empty input")
    return stripped


def _zone(name):
    if name in ("UTC", "GMT", "Z", "utc", "gmt", "z"):
        return timezone.utc
    name = _ZONE_BY_LOWER.get(name.lower(), name)
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        raise ParseError(
            f"unknown timezone {name!r}; use an IANA name such as "
            f"'Asia/Jakarta' or an offset such as '+07:00' "
            f"(abbreviations like EST/PST are ambiguous and rejected)")


def _offset_tz(sign, hh, mm):
    hh, mm = int(hh), int(mm or 0)
    if mm > 59:
        raise ParseError(f"offset minutes out of range: {mm}")
    total = hh * 60 + mm
    limit = 14 * 60 if sign == "+" else 12 * 60
    if total > limit:
        raise ParseError(
            f"UTC offset {sign}{hh:02d}:{mm:02d} is outside the real "
            f"range -12:00..+14:00")
    delta = timedelta(minutes=total)
    return timezone(delta if sign == "+" else -delta)


def _make_date(y, m, d, original):
    y, m, d = int(y), int(m), int(d)
    if not 1 <= y <= 9999:
        raise ParseError(f"year out of range in {original!r}")
    if not 1 <= m <= 12:
        raise ParseError(f"month {m} out of range in {original!r}")
    last = calendar.monthrange(y, m)[1]
    if not 1 <= d <= last:
        raise ParseError(
            f"day {d} does not exist in {y:04d}-{m:02d} "
            f"(that month has {last} days)")
    return date(y, m, d)


def _make_time(h, mi, s, frac, ampm, original):
    h, mi, s = int(h), int(mi or 0), int(s or 0)
    if ampm:
        if not 1 <= h <= 12:
            raise ParseError(f"hour {h} invalid with {ampm} in {original!r}")
        if ampm.lower() == "am":
            h = 0 if h == 12 else h
        else:
            h = 12 if h == 12 else h + 12
    if h == 24 and mi == 0 and s == 0 and not frac:
        raise ParseError("24:00 is rejected; write 00:00 of the next day")
    if h > 23:
        raise ParseError(f"hour {h} out of range in {original!r}")
    if mi > 59:
        raise ParseError(f"minute {mi} out of range in {original!r}")
    if s == 60:
        raise ParseError("leap seconds (second=60) are not supported")
    if s > 59:
        raise ParseError(f"second {s} out of range in {original!r}")
    micros = int((frac or "0").ljust(6, "0")[:6]) if frac else 0
    return time(h, mi, s, micros)


def _attach(d, t, tz, fold, original):
    """Attach tz to a wall time, detecting DST gaps and overlaps."""
    naive = datetime.combine(d, t)
    candidates = []
    for f in (0, 1):
        aware = naive.replace(tzinfo=tz, fold=f)
        back = aware.astimezone(timezone.utc).astimezone(tz)
        if back.replace(tzinfo=None) == naive:
            candidates.append(aware)
    if not candidates:
        raise ParseError(
            f"{naive.isoformat()} does not exist in {tz} "
            f"(it falls in a daylight-saving spring-forward gap) "
            f"in {original!r}")
    offsets = {c.utcoffset() for c in candidates}
    if len(offsets) > 1:
        if fold is None:
            raise ParseError(
                f"{naive.isoformat()} is ambiguous in {tz} (it occurs "
                f"twice at a daylight-saving fall-back); pass fold=0 for "
                f"the earlier occurrence or fold=1 for the later one")
        if fold not in (0, 1):
            raise ParseError("fold must be 0 or 1")
        return naive.replace(tzinfo=tz, fold=fold)
    return candidates[0]


# --------------------------------------------------------------------------
# single datetime
# --------------------------------------------------------------------------

_TZ_SUFFIX = r"(?:\s*(?P<tz>Z|UTC|GMT|[+-]\d{2}(?::?\d{2})?|[A-Za-z]+(?:/[A-Za-z_+-]+)+))?"
_TIME = (r"(?:[T ](?P<h>\d{1,2}):(?P<mi>\d{2})"
         r"(?::(?P<s>\d{2})(?:\.(?P<frac>\d{1,9}))?)?"
         r"\s*(?P<ampm>am|pm)?(?-i:(?![a-z])))?")
_ISO = re.compile(
    r"^(?P<y>\d{4})-(?P<mo>\d{2})-(?P<d>\d{2})" + _TIME + _TZ_SUFFIX + r"$",
    re.IGNORECASE)
_NAMED1 = re.compile(  # 20 Dec 2026 [15:00] [tz]
    r"^(?P<d>\d{1,2})\s+(?P<mon>[A-Za-z]+)\s+(?P<y>\d{4})"
    + _TIME + _TZ_SUFFIX + r"$", re.IGNORECASE)
_NAMED2 = re.compile(  # Dec 20, 2026 [15:00] [tz]
    r"^(?P<mon>[A-Za-z]+)\s+(?P<d>\d{1,2}),?\s+(?P<y>\d{4})"
    + _TIME + _TZ_SUFFIX + r"$", re.IGNORECASE)
_SLASH = re.compile(
    r"^(?P<a>\d{1,2})/(?P<b>\d{1,2})/(?P<y>\d{4})"
    + _TIME + _TZ_SUFFIX + r"$", re.IGNORECASE)
_TIME_ONLY = re.compile(
    r"^(?P<h>\d{1,2}):(?P<mi>\d{2})(?::(?P<s>\d{2})"
    r"(?:\.(?P<frac>\d{1,9}))?)?\s*(?P<ampm>am|pm)?(?-i:(?![a-z]))" + _TZ_SUFFIX + r"$",
    re.IGNORECASE)


def _resolve_tz(tz_text, default_tz):
    if not tz_text:
        return _zone(default_tz) if isinstance(default_tz, str) else default_tz
    m = re.fullmatch(r"([+-])(\d{2})(?::?(\d{2}))?", tz_text)
    if m:
        return _offset_tz(m.group(1), m.group(2), m.group(3))
    return _zone(tz_text)


def _from_match(m, d, default_tz, fold, original):
    g = m.groupdict()
    t = _make_time(g["h"], g["mi"], g["s"], g.get("frac"), g.get("ampm"),
                   original) if g.get("h") else time(0, 0)
    tz = _resolve_tz(g.get("tz"), default_tz)
    return _attach(d, t, tz, fold, original)


def _add_months(d, months):
    total = (d.year * 12 + d.month - 1) + months
    y, m = divmod(total, 12)
    m += 1
    if not 1 <= y <= 9999:
        raise ParseError("resulting year out of range")
    day = min(d.day, calendar.monthrange(y, m)[1])  # Jan 31 + 1mo -> Feb 28/29
    return date(y, m, day)


def _relative(text, now, default_tz, fold):
    low = text.lower()
    base = now
    if low in ("today", "tomorrow", "yesterday"):
        delta = {"today": 0, "tomorrow": 1, "yesterday": -1}[low]
        d = base.date() + timedelta(days=delta)
        return _attach(d, time(0, 0), base.tzinfo, fold, text)
    m = re.fullmatch(r"(?:in\s+)?(\d{1,6})\s+"
                     r"(second|minute|hour|day|week|month|year)s?"
                     r"(\s+ago)?", low)
    if m and (low.startswith("in ") or m.group(3)):
        n, unit = int(m.group(1)), m.group(2)
        sign = -1 if m.group(3) else 1
        if unit in ("month", "year"):
            months = n * (12 if unit == "year" else 1) * sign
            d = _add_months(base.date(), months)
            return _attach(d, base.timetz().replace(tzinfo=None),
                           base.tzinfo, fold, text)
        delta = timedelta(seconds=_UNIT_SECONDS[
            {"second": "s", "minute": "m", "hour": "h",
             "day": "d", "week": "w"}[unit]] * n) * sign
        if abs(delta) > MAX_DURATION:
            raise ParseError("relative offset too large")
        return base + delta
    m = re.fullmatch(r"(next|last)\s+([a-z]+)", low)
    if m and m.group(2) in WEEKDAYS:
        target = WEEKDAYS[m.group(2)]
        diff = (target - base.weekday()) % 7
        if m.group(1) == "next":
            diff = diff or 7  # strictly future: 'next Friday' on Friday = +7
        else:
            diff = -(diff or 7) if diff else -7
            diff = -((base.weekday() - target) % 7 or 7)
        d = base.date() + timedelta(days=diff)
        return _attach(d, time(0, 0), base.tzinfo, fold, text)
    if low in ("next week", "last week", "next month", "last month",
               "next year", "last year"):
        word, unit = low.split()
        sign = 1 if word == "next" else -1
        if unit == "week":
            return base + timedelta(weeks=sign)
        d = _add_months(base.date(),
                        sign * (12 if unit == "year" else 1))
        return _attach(d, base.timetz().replace(tzinfo=None),
                       base.tzinfo, fold, text)
    return None


def parse_datetime(text, *, now=None, default_tz="UTC", date_order=None,
                   fold=None):
    """Parse one datetime. Returns an aware datetime or raises ParseError.

    ``now`` anchors relative expressions ('tomorrow', 'next Friday',
    time-only '15:00'); it defaults to the current time in default_tz.
    ``date_order`` ('DMY' or 'MDY') is required to accept slash dates
    where both numbers could be a month.
    """
    text = _check_text(text)
    if date_order not in (None, "DMY", "MDY"):
        raise ParseError("date_order must be 'DMY' or 'MDY'")
    tz_default = _resolve_tz(None, default_tz)
    if now is None:
        now = datetime.now(tz_default)
    elif now.tzinfo is None:
        raise ParseError("now must be timezone-aware")

    rel = _relative(text, now, default_tz, fold)
    if rel is not None:
        return rel

    m = _ISO.match(text)
    if m:
        d = _make_date(m["y"], m["mo"], m["d"], text)
        return _from_match(m, d, default_tz, fold, text)
    for pattern in (_NAMED1, _NAMED2):
        m = pattern.match(text)
        if m:
            month = MONTHS.get(m["mon"].lower())
            if month is None:
                raise ParseError(f"unknown month name {m['mon']!r}")
            d = _make_date(m["y"], month, m["d"], text)
            return _from_match(m, d, default_tz, fold, text)
    m = _SLASH.match(text)
    if m:
        a, b = int(m["a"]), int(m["b"])
        if date_order == "DMY":
            d = _make_date(m["y"], b, a, text)
        elif date_order == "MDY":
            d = _make_date(m["y"], a, b, text)
        elif a > 12 and b <= 12:
            d = _make_date(m["y"], b, a, text)
        elif b > 12 and a <= 12:
            d = _make_date(m["y"], a, b, text)
        elif a > 12 and b > 12:
            raise ParseError(f"both numbers > 12 in {text!r}; not a date")
        else:
            raise ParseError(
                f"{text!r} is ambiguous (day/month or month/day?); "
                f"pass date_order='DMY' or 'MDY', or use ISO format")
        return _from_match(m, d, default_tz, fold, text)
    m = _TIME_ONLY.match(text)
    if m:
        g = m.groupdict()
        t = _make_time(g["h"], g["mi"], g["s"], g.get("frac"),
                       g.get("ampm"), text)
        tz = _resolve_tz(g.get("tz"), default_tz)
        return _attach(now.astimezone(tz).date(), t, tz, fold, text)
    raise ParseError(
        f"cannot parse {text!r}; accepted shapes include "
        f"'2026-12-20', '2026-12-20T15:00+07:00', '20 Dec 2026 15:00 "
        f"Asia/Jakarta', 'tomorrow', 'next Friday', 'in 3 days', '15:00'")


# --------------------------------------------------------------------------
# ranges
# --------------------------------------------------------------------------

_RANGE_SEP = re.compile(r"\s*(?:\.\.|→|->|\bto\b|\buntil\b)\s*",
                        re.IGNORECASE)
_DATE_ONLY = re.compile(r"^(\d{4}-\d{2}-\d{2}|\d{1,2}\s+[A-Za-z]+\s+\d{4}|"
                        r"[A-Za-z]+\s+\d{1,2},?\s+\d{4})$")


def parse_range(text, *, now=None, default_tz="UTC", date_order=None,
                fold=None):
    """Parse 'A..B', 'A to B' or a single date (its whole local day).

    A date-only end is inclusive: '2026-12-20..2026-12-20' is that day.
    A datetime end is exclusive and must be after the start.
    Returns (start, end) aware datetimes with end > start.
    """
    text = _check_text(text)
    parts = _RANGE_SEP.split(text)
    if len(parts) > 2:
        raise ParseError(f"range {text!r} has more than two endpoints")
    kw = dict(now=now, default_tz=default_tz, date_order=date_order,
              fold=fold)
    if len(parts) == 1:
        start = parse_datetime(parts[0], **kw)
        if not _DATE_ONLY.match(parts[0].strip()):
            raise ParseError(
                "a single datetime is not a range; give 'A..B' or one "
                "date for its whole day")
        return start, start + timedelta(days=1)
    left, right = parts[0].strip(), parts[1].strip()
    if not left or not right:
        raise ParseError(f"range {text!r} has an empty endpoint")
    start = parse_datetime(left, **kw)
    end = parse_datetime(right, **kw)
    if _DATE_ONLY.match(right):
        end = end + timedelta(days=1)  # inclusive final day
    if end <= start:
        raise ParseError(
            f"range end {end.isoformat()} is not after start "
            f"{start.isoformat()}")
    return start, end


# --------------------------------------------------------------------------
# durations and business days
# --------------------------------------------------------------------------

def parse_duration(text):
    """Parse '3d 4h 30m', '2 weeks', '90 minutes', '1.5h' -> timedelta.

    Negative, empty, unit-less and absurd (>100 years) durations are
    rejected. Each unit may appear at most once.
    """
    text = _check_text(text).lower()
    if text.startswith(("-", "+")):
        raise ParseError("signed durations are rejected; state a length")
    tokens = re.findall(r"(\d+(?:\.\d+)?)\s*([a-z]+)", text)
    rebuilt = " ".join(f"{n}{u}" for n, u in tokens)
    if not tokens or rebuilt.replace(" ", "") != text.replace(" ", "") \
            .replace(",", ""):
        raise ParseError(
            f"cannot parse duration {text!r}; examples: '3d 4h', "
            f"'2 weeks', '90 minutes'")
    seen, total = set(), 0.0
    for number, unit in tokens:
        if unit not in _UNIT_SECONDS:
            raise ParseError(f"unknown duration unit {unit!r}")
        canonical = _UNIT_SECONDS[unit]
        if canonical in seen:
            raise ParseError(f"unit {unit!r} appears twice")
        seen.add(canonical)
        total += float(number) * canonical
    result = timedelta(seconds=total)
    if result <= timedelta(0):
        raise ParseError("duration must be positive")
    if result > MAX_DURATION:
        raise ParseError("duration exceeds 100 years")
    return result


def add_business_days(start, n, holidays=()):
    """Add n business days (Mon-Fri, skipping holidays) to a date.

    n may be negative or zero. Landing day is always a business day
    unless n == 0, which returns start unchanged.
    """
    if isinstance(start, datetime):
        start = start.date()
    if not isinstance(start, date):
        raise ParseError("start must be a date")
    if not isinstance(n, int) or isinstance(n, bool):
        raise ParseError("n must be an integer")
    if abs(n) > 36525:
        raise ParseError("n is unreasonably large")
    holiday_set = set()
    for h in holidays:
        holiday_set.add(h.date() if isinstance(h, datetime) else h)
    step = 1 if n > 0 else -1
    remaining, current = abs(n), start
    while remaining:
        current += timedelta(days=step)
        if current.weekday() < 5 and current not in holiday_set:
            remaining -= 1
    return current


# --------------------------------------------------------------------------
# recurrence
# --------------------------------------------------------------------------

def _parse_rule(rule):
    text = _check_text(rule).lower()
    # Optional trailing time/tz: 'every monday 09:00 asia/jakarta'
    wall, tz = None, None
    m = re.search(r"\s(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(am|pm)?"
                  r"(?:\s+([a-z]+(?:/[a-z_+-]+)+|utc|gmt))?$", text)
    if m:
        wall = _make_time(m.group(1), m.group(2), m.group(3), None,
                          m.group(4), rule)
        if m.group(5):
            tz = _zone(m.group(5).title().replace("Utc", "UTC")
                       .replace("Gmt", "GMT")) \
                if "/" not in m.group(5) else _zone(
                    "/".join(p.capitalize() if p not in
                             ("utc", "gmt") else p.upper()
                             for p in m.group(5).split("/")))
        text = text[:m.start()].strip()
    interval = 1
    kind = on = None
    m = re.fullmatch(r"every\s+(day|week|month|year)\s+on\s+(.+)", text)
    if m:
        kind, on = m.group(1), m.group(2)
    m = None if kind else re.fullmatch(
        r"every\s+(\d{1,3})\s+(day|week|month|year)s?"
        r"(?:\s+on\s+(.+))?", text)
    if kind:
        pass
    elif m:
        interval = int(m.group(1))
        if interval == 0:
            raise ParseError("recurrence interval cannot be zero")
        kind, on = m.group(2), m.group(3)
    elif text in ("daily", "every day"):
        kind, on = "day", None
    elif text in ("weekdays", "every weekday", "every weekdays"):
        kind, on = "weekdays", None
    elif text in ("weekly", "every week"):
        kind, on = "week", None
    elif text in ("monthly", "every month"):
        kind, on = "month", None
    elif text in ("yearly", "annually", "every year"):
        kind, on = "year", None
    else:
        m = re.fullmatch(r"every\s+(.+)", text)
        if not m:
            raise ParseError(
                f"cannot parse recurrence {rule!r}; examples: 'daily', "
                f"'every Monday 09:00', 'every 2 weeks on Friday', "
                f"'every month on day 15', 'weekdays'")
        on = m.group(1)
        kind = "week"
    weekdays, month_day, year_md = None, None, None
    if on:
        on = on.strip()
        dm = re.fullmatch(r"day\s+(\d{1,2})", on)
        ym = re.fullmatch(r"([a-z]+)\s+(\d{1,2})", on)
        if dm and kind == "month":
            month_day = int(dm.group(1))
            if not 1 <= month_day <= 31:
                raise ParseError("month day must be 1..31")
        elif ym and kind == "year" and ym.group(1) in MONTHS:
            year_md = (MONTHS[ym.group(1)], int(ym.group(2)))
            _make_date(2024, year_md[0], year_md[1], rule)  # leap-safe check
        else:
            names = [p.strip() for p in re.split(r",|\band\b", on) if p.strip()]
            if not names or any(n not in WEEKDAYS for n in names):
                raise ParseError(f"unknown weekday in recurrence {rule!r}")
            weekdays = sorted({WEEKDAYS[n] for n in names})
            if kind not in ("week",):
                raise ParseError(
                    "weekday lists only apply to weekly recurrences")
    return kind, interval, weekdays, month_day, year_md, wall, tz


def _occurrence(d, wall, tz, gap_policy):
    naive = datetime.combine(d, wall)
    try:
        return _attach(d, wall, tz, fold=0, original="recurrence")
    except ParseError:
        if gap_policy == "reject":
            raise
        if gap_policy == "skip":
            return None
        # shift_forward: move by the gap size (offset change across it)
        before = (naive - timedelta(hours=3)).replace(tzinfo=tz)
        after = (naive + timedelta(hours=3)).replace(tzinfo=tz)
        gap = after.utcoffset() - before.utcoffset()
        if gap <= timedelta(0):
            gap = timedelta(hours=1)
        shifted = naive + gap
        return _attach(shifted.date(), shifted.time(), tz, fold=0,
                       original="recurrence")


def expand_recurrence(rule, start, *, count=None, until=None,
                      gap_policy="shift_forward"):
    """Expand a recurrence rule from ``start`` (aware datetime).

    Exactly one of ``count`` / ``until`` bounds the expansion; the
    default is count=10. At most 1000 occurrences are returned.
    First occurrence is >= start. Monthly 'day 31' skips short months;
    yearly Feb 29 skips non-leap years. DST gaps follow gap_policy
    ('shift_forward' default, 'skip', 'reject'); fall-back overlaps use
    the earlier occurrence (fold=0).
    """
    if not isinstance(start, datetime) or start.tzinfo is None:
        raise ParseError("start must be a timezone-aware datetime")
    if count is not None and until is not None:
        raise ParseError("give count or until, not both")
    if count is None and until is None:
        count = 10
    if count is not None and (not isinstance(count, int)
                              or isinstance(count, bool)
                              or not 1 <= count <= MAX_OCCURRENCES):
        raise ParseError(f"count must be 1..{MAX_OCCURRENCES}")
    if until is not None and (not isinstance(until, datetime)
                              or until.tzinfo is None):
        raise ParseError("until must be a timezone-aware datetime")
    if gap_policy not in ("shift_forward", "skip", "reject"):
        raise ParseError("gap_policy must be shift_forward, skip or reject")
    kind, interval, weekdays, month_day, year_md, wall, tz = _parse_rule(rule)
    tz = tz or start.tzinfo
    wall = wall or start.astimezone(tz).timetz().replace(tzinfo=None)
    if kind == "week" and weekdays is None:
        weekdays = [start.astimezone(tz).weekday()]
    if kind == "month" and month_day is None:
        month_day = start.astimezone(tz).day
    if kind == "year" and year_md is None:
        local = start.astimezone(tz)
        year_md = (local.month, local.day)

    results, cursor = [], start.astimezone(tz).date()
    anchor_monday = cursor - timedelta(days=cursor.weekday())
    guard = 0
    while True:
        guard += 1
        if guard > 200_000:
            raise ParseError("recurrence expansion did not terminate")
        if kind == "day":
            candidates = [cursor]
            cursor += timedelta(days=interval)
        elif kind == "weekdays":
            candidates = [cursor] if cursor.weekday() < 5 else []
            cursor += timedelta(days=1)
        elif kind == "week":
            week_start = anchor_monday + timedelta(
                weeks=interval * ((cursor - anchor_monday).days // 7
                                   // interval))
            if week_start < anchor_monday:
                week_start = anchor_monday
            candidates = [week_start + timedelta(days=w) for w in weekdays]
            cursor = week_start + timedelta(weeks=interval)
        elif kind == "month":
            y, m = cursor.year, cursor.month
            candidates = []
            if month_day <= calendar.monthrange(y, m)[1]:
                candidates = [date(y, m, month_day)]
            total = (y * 12 + m - 1) + interval
            ny, nm = divmod(total, 12)
            if ny > 9999:
                break
            cursor = date(ny, nm + 1, 1)
        else:  # year
            candidates = []
            if year_md[1] <= calendar.monthrange(cursor.year,
                                                 year_md[0])[1]:
                candidates = [date(cursor.year, year_md[0], year_md[1])]
            if cursor.year + interval > 9999:
                # still emit this year's candidate below, then stop
                pass
            cursor = date(min(cursor.year + interval, 9999), 1, 1) \
                if cursor.year + interval <= 9999 else None
        for d in candidates:
            occ = _occurrence(d, wall, tz, gap_policy)
            if occ is None or occ < start:
                continue
            if until is not None and occ > until:
                return results
            if occ not in results:
                results.append(occ)
            if count is not None and len(results) >= count:
                return results
            if len(results) >= MAX_OCCURRENCES:
                return results
        if until is not None and candidates and \
                datetime.combine(candidates[0], wall, tzinfo=tz) > until \
                and kind != "week":
            # further candidates only get later
            if kind in ("day", "weekdays", "month", "year"):
                # one extra iteration is harmless; bound by date check
                if cursor is None or cursor > until.astimezone(tz).date() \
                        + timedelta(days=366):
                    return results
        if cursor is None:
            return results


# --------------------------------------------------------------------------
# conflicts
# --------------------------------------------------------------------------

def find_conflicts(events):
    """Return [(name_a, name_b, overlap_start, overlap_end), ...].

    ``events`` is an iterable of (name, start, end) aware datetimes.
    Events that merely touch (end == start) do not conflict.
    """
    cleaned = []
    for item in events:
        try:
            name, start, end = item
        except (TypeError, ValueError):
            raise ParseError(f"event {item!r} is not (name, start, end)")
        if not isinstance(start, datetime) or start.tzinfo is None \
                or not isinstance(end, datetime) or end.tzinfo is None:
            raise ParseError(f"event {name!r} needs aware datetimes")
        if end <= start:
            raise ParseError(f"event {name!r} ends before it starts")
        cleaned.append((str(name), start, end))
    cleaned.sort(key=lambda e: (e[1], e[2], e[0]))
    conflicts, active = [], []
    for name, start, end in cleaned:
        active = [a for a in active if a[2] > start]
        for other_name, other_start, other_end in active:
            conflicts.append((other_name, name, max(other_start, start),
                              min(other_end, end)))
        active.append((name, start, end))
    return conflicts
