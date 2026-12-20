# ChronoSpan

**Discipline: Precision** — Code Olympics Winter Championship 2026.
Team: Alethea (alethealany@gmail.com), solo.

A strict parser and scheduler for the dates humans actually type —
and a refusal to guess at the ones they shouldn't. ChronoSpan parses
single datetimes, date ranges, durations and recurrence rules, expands
recurrences across DST transitions, adds business days, and finds
scheduling conflicts. Where input is ambiguous or nonexistent, it
fails loudly with the reason instead of returning a plausible wrong
answer.

## Run it

Requires Python 3.9+ (standard library only, no dependencies).

```bash
python3 -m chronospan parse "20 Dec 2026 15:00 Asia/Jakarta"
python3 -m chronospan range "2026-12-20..2026-12-25"
python3 -m chronospan duration "3d 4h 30m"
python3 -m chronospan --tz Asia/Jakarta expand "every Monday 09:00" --from 2026-12-20 --count 4
python3 -m chronospan business-add 2026-12-24 1 --holiday 2026-12-25
echo '[["a","2026-12-20T09:00+07:00","2026-12-20T11:00+07:00"],["b","2026-12-20T10:00+07:00","2026-12-20T12:00+07:00"]]' | python3 -m chronospan conflicts
```

Output is JSON on stdout. Rejected input prints `error: <reason>` on
stderr and exits with code 2. Relative expressions (`tomorrow`,
`next Friday`, `in 3 days`) anchor to `--now` if given, else the
current time in `--tz`.

As a library:

```python
from chronospan import parse_datetime, parse_range, expand_recurrence
parse_datetime("2026-11-01 01:30 America/New_York", fold=1)  # later side
parse_range("20 Dec 2026..25 Dec 2026")                      # inclusive end
expand_recurrence("every month on day 31", start, count=3)   # skips Feb
```

## Run the tests (one command)

```bash
python3 -m unittest discover -s tests -v
```

78 tests, standard-library `unittest`, no network, under a second.
`examples/demo.sh` shows a short end-to-end session.

## What it accepts

- ISO dates/datetimes: `2026-12-20`, `2026-12-20T15:04:05+07:00`,
  `Z`, space separator, fractional seconds, offsets `+07`/`+0700`/`+07:00`
- Named months: `20 Dec 2026`, `December 20, 2026`, optional time and
  IANA zone (`Asia/Jakarta`, case-insensitive) or offset
- Slash dates only when unambiguous (`20/12/2026`) or when the caller
  states `--date-order DMY|MDY`
- 12-hour times (`3:30 pm`), time-only (`15:00`, on `--now`'s date)
- Relative: `today`, `tomorrow`, `yesterday`, `in 3 days`,
  `90 minutes ago`, `next Friday`, `last Monday`, `next month`
- Ranges: `A..B`, `A to B`, `A -> B`; a single date means its whole
  local day; a date-only end is inclusive
- Durations: `3d 4h 30m`, `2 weeks`, `1.5h`
- Recurrence: `daily`, `weekdays`, `every Monday 09:00`,
  `every Mon,Wed,Fri`, `every 2 weeks on Friday`,
  `every month on day 31`, `every year on Feb 29`, each with optional
  trailing time and zone
- Business-day addition with holidays; conflict detection over
  `(name, start, end)` events in any mix of zones

## Edge cases covered (each has a test)

- Leap years incl. century rules: 2024-02-29 and 2000-02-29 valid,
  2026-02-29 and 1900-02-29 rejected; Feb 30, Apr 31, month 13,
  day 0/32, year 0000 rejected; years 0001 and 9999 accepted
- **DST spring-forward gaps rejected** when parsing one datetime
  (`2026-03-08 02:30 America/New_York`, Sydney southern-hemisphere
  gap too), with the gap edges 01:59/03:00 accepted
- **DST fall-back overlaps rejected as ambiguous** unless `fold=0|1`
  picks a side; the two sides are exactly one hour apart in UTC
- Recurrence across DST: gap policy `shift_forward` (default),
  `skip`, or `reject`; overlaps take the earlier occurrence
- Monthly day-31 skips short months; yearly Feb 29 skips non-leap
  years; month addition clamps (Jan 31 + 1 month → Feb 28/29)
- `next Sunday` said on a Sunday is +7 days (strictly future),
  `last Sunday` is −7
- Ambiguous slash dates rejected; both-numbers->12 rejected
- Timezone abbreviations (`EST`) rejected as ambiguous; unknown IANA
  names rejected; offsets beyond −12:00..+14:00 rejected
- `24:00`, hour 25, minute 60, leap second `:60`, `13:00pm` rejected
- Reversed, empty-endpoint, three-endpoint and zero-length ranges
  rejected; a lone datetime is not a range
- Durations: signed, zero, unit-less, duplicated-unit, unknown-unit
  and >100-year durations rejected
- Business days skip weekends and holidays, work backwards, and
  `n=0` returns the start unchanged even on a Saturday
- Conflicts: touching events (`end == start`) do not conflict;
  nested and cross-zone overlaps are found; naive datetimes rejected
- Hostile input: empty/whitespace, 100k-char input, NUL bytes,
  non-string types, shell/SQL injection strings, emoji, and
  `2026/12/20` / `20-12-2026` shapes are all rejected fast
- Property test: every day of 2024 and 2026 round-trips through ISO
- CLI: JSON shape, exit code 2 with the reason on stderr, stdin
  conflicts input, malformed JSON rejected

## Known limitations (not handled, by design)

- No natural-language dates beyond the shapes listed above
  ("the Friday after next", "Easter", fiscal quarters)
- No leap seconds, no `24:00`, no timezone abbreviations
- Recurrence has no `BYSETPOS`-style rules ("last Friday of the
  month") and no exception dates; expansion is capped at 1000
- Durations have no month/year units (their length is ambiguous);
  use `in 1 month` relative parsing for calendar months
- Input is capped at 10,000 characters

## Design decisions

- **Explicit shapes, no guessing.** Every accepted form is a named
  regex; there is no `strptime` fallback chain that might silently
  reinterpret input. If ChronoSpan cannot prove what you meant, it
  asks you to say it unambiguously.
- **DST detection by UTC round-trip.** A wall time is attached to its
  zone, converted to UTC and back; if the wall time changed, it never
  existed. If both folds round-trip with different offsets, it
  happened twice. This works for every IANA zone without hard-coding
  transition tables.
- **Aware datetimes only.** Every result carries a timezone; naive
  `now`/`start`/`until` arguments are rejected at the boundary.
- **Standard library only**, so a clean checkout runs anywhere
  Python 3.9+ does. Zone data comes from the OS / `zoneinfo`.

## How AI tools were used

This project was built with an AI coding assistant (Muse) during the
72-hour window (18–21 Dec 2026), directed by the team member: the
assistant wrote the parser, CLI and test suite, and the human chose
the Precision lane, the strictness contract (reject ambiguity rather
than guess), and reviewed the behaviour against the brief. All code
in this repository was written inside the competition window.
