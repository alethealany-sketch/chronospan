"""ChronoSpan: a strict date-range, duration and recurrence parser.

Correctness contract (see README for the full list):
- Ambiguous input is rejected, never guessed (slash dates, DST overlaps,
  timezone abbreviations other than UTC/GMT).
- Nonexistent local times (DST spring-forward gaps) are rejected when
  parsing a single datetime, and shifted only when expanding a recurrence
  under an explicit policy.
- Every failure raises ParseError with a human-readable reason; nothing
  returns a silently wrong datetime.
"""
from .core import (
    ParseError,
    add_business_days,
    expand_recurrence,
    find_conflicts,
    parse_datetime,
    parse_duration,
    parse_range,
)

__all__ = [
    "ParseError",
    "add_business_days",
    "expand_recurrence",
    "find_conflicts",
    "parse_datetime",
    "parse_duration",
    "parse_range",
]
__version__ = "1.0.0"
