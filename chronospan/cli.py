"""Command-line interface. JSON on stdout, errors on stderr, exit 2."""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime

from .core import (ParseError, add_business_days, expand_recurrence,
                   find_conflicts, parse_datetime, parse_duration,
                   parse_range)


def _read(value):
    if value == "-":
        data = sys.stdin.read(100_001)
        if len(data) > 100_000:
            raise ParseError("stdin input too large")
        return data.strip()
    return value


def _emit(payload):
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="chronospan",
        description="Strict date-range / duration / recurrence parser. "
                    "Ambiguous input is rejected, never guessed.")
    parser.add_argument("--now", help="anchor for relative expressions, "
                                      "e.g. 2026-12-20T09:00+07:00")
    parser.add_argument("--tz", default="UTC",
                        help="default timezone (IANA name or UTC)")
    parser.add_argument("--date-order", choices=["DMY", "MDY"],
                        help="required to accept ambiguous slash dates")
    parser.add_argument("--fold", type=int, choices=[0, 1],
                        help="which side of a DST fall-back overlap")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("parse", help="parse one datetime")
    p.add_argument("text")
    p = sub.add_parser("range", help="parse 'A..B' or one date (whole day)")
    p.add_argument("text")
    p = sub.add_parser("duration", help="parse '3d 4h 30m'")
    p.add_argument("text")
    p = sub.add_parser("expand", help="expand a recurrence rule")
    p.add_argument("rule")
    p.add_argument("--from", dest="start", required=True,
                   help="first possible occurrence (datetime)")
    p.add_argument("--count", type=int)
    p.add_argument("--until")
    p.add_argument("--gap-policy", default="shift_forward",
                   choices=["shift_forward", "skip", "reject"])
    p = sub.add_parser("business-add", help="add business days to a date")
    p.add_argument("date")
    p.add_argument("n", type=int)
    p.add_argument("--holiday", action="append", default=[])
    p = sub.add_parser("conflicts",
                       help="JSON list of [name, start, end] on stdin "
                            "or as argument; reports overlaps")
    p.add_argument("text", nargs="?", default="-")

    args = parser.parse_args(argv)
    try:
        kw = dict(default_tz=args.tz, date_order=args.date_order,
                  fold=args.fold)
        if args.now:
            kw["now"] = parse_datetime(args.now, default_tz=args.tz)
        if args.command == "parse":
            result = parse_datetime(_read(args.text), **kw)
            from datetime import timezone
            _emit({"datetime": result.isoformat(),
                   "utc": result.astimezone(timezone.utc).isoformat(),
                   "epoch": result.timestamp()})
        elif args.command == "range":
            start, end = parse_range(_read(args.text), **kw)
            _emit({"start": start.isoformat(), "end": end.isoformat(),
                   "seconds": (end - start).total_seconds()})
        elif args.command == "duration":
            delta = parse_duration(_read(args.text))
            _emit({"seconds": delta.total_seconds(),
                   "iso8601": f"PT{delta.total_seconds():g}S"})
        elif args.command == "expand":
            start = parse_datetime(args.start, **kw)
            until = parse_datetime(args.until, **kw) if args.until else None
            occ = expand_recurrence(args.rule, start, count=args.count,
                                    until=until,
                                    gap_policy=args.gap_policy)
            _emit({"occurrences": [o.isoformat() for o in occ]})
        elif args.command == "business-add":
            start = parse_datetime(args.date, **kw).date()
            holidays = [parse_datetime(h, **kw).date()
                        for h in args.holiday]
            _emit({"date": add_business_days(
                start, args.n, holidays).isoformat()})
        elif args.command == "conflicts":
            raw = _read(args.text)
            try:
                rows = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ParseError(f"conflicts input is not JSON: {exc}")
            if not isinstance(rows, list) or len(rows) > 10_000:
                raise ParseError("conflicts input must be a JSON list "
                                 "of at most 10000 events")
            events = []
            for row in rows:
                if not (isinstance(row, list) and len(row) == 3):
                    raise ParseError(f"event {row!r} is not "
                                     f"[name, start, end]")
                events.append((row[0], parse_datetime(str(row[1]), **kw),
                               parse_datetime(str(row[2]), **kw)))
            _emit({"conflicts": [
                {"a": a, "b": b, "from": s.isoformat(),
                 "to": e.isoformat()}
                for a, b, s, e in find_conflicts(events)]})
    except ParseError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
