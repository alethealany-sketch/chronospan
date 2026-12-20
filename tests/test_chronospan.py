"""ChronoSpan test suite.

Organised by the edge cases the README claims. Every claim in the
README has at least one test here; hostile-input tests assert the
parser fails loudly (ParseError) instead of guessing.
Run: python3 -m unittest discover -s tests -v
"""
import json
import subprocess
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from chronospan import (ParseError, add_business_days, expand_recurrence,
                        find_conflicts, parse_datetime, parse_duration,
                        parse_range)

JKT = ZoneInfo("Asia/Jakarta")
NYC = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 20, 9, 0, tzinfo=JKT)  # a Sunday


class TestISO(unittest.TestCase):
    def test_date_only_is_midnight_utc_by_default(self):
        self.assertEqual(parse_datetime("2026-12-20"),
                         datetime(2026, 12, 20, tzinfo=timezone.utc))

    def test_date_only_default_tz(self):
        self.assertEqual(
            parse_datetime("2026-12-20", default_tz="Asia/Jakarta"),
            datetime(2026, 12, 20, tzinfo=JKT))

    def test_full_iso_offset(self):
        dt = parse_datetime("2026-12-20T15:04:05+07:00")
        self.assertEqual(dt.utcoffset(), timedelta(hours=7))
        self.assertEqual(dt.astimezone(timezone.utc).hour, 8)

    def test_z_suffix_and_space_separator(self):
        self.assertEqual(parse_datetime("2026-12-20 15:00Z"),
                         datetime(2026, 12, 20, 15, tzinfo=timezone.utc))

    def test_fractional_seconds_truncated_to_micros(self):
        dt = parse_datetime("2026-12-20T15:00:00.123456789Z")
        self.assertEqual(dt.microsecond, 123456)

    def test_offset_forms(self):
        for text in ("2026-12-20T15:00+07", "2026-12-20T15:00+0700",
                     "2026-12-20T15:00+07:00"):
            self.assertEqual(parse_datetime(text).utcoffset(),
                             timedelta(hours=7), text)

    def test_max_real_offsets(self):
        self.assertEqual(
            parse_datetime("2026-01-01T00:00+14:00").utcoffset(),
            timedelta(hours=14))
        self.assertEqual(
            parse_datetime("2026-01-01T00:00-12:00").utcoffset(),
            timedelta(hours=-12))

    def test_offset_beyond_real_range_rejected(self):
        for text in ("2026-01-01T00:00+14:01", "2026-01-01T00:00-12:01",
                     "2026-01-01T00:00+99:00", "2026-01-01T00:00+07:99"):
            with self.assertRaises(ParseError, msg=text):
                parse_datetime(text)

    def test_leap_day_valid_and_invalid(self):
        self.assertEqual(parse_datetime("2024-02-29").day, 29)
        self.assertEqual(parse_datetime("2000-02-29").day, 29)
        for bad in ("2026-02-29", "1900-02-29", "2026-02-30",
                    "2026-04-31", "2026-13-01", "2026-00-10",
                    "2026-01-00", "2026-01-32"):
            with self.assertRaises(ParseError, msg=bad):
                parse_datetime(bad)

    def test_year_bounds(self):
        self.assertEqual(parse_datetime("0001-01-01").year, 1)
        self.assertEqual(parse_datetime("9999-12-31").year, 9999)
        with self.assertRaises(ParseError):
            parse_datetime("0000-01-01")

    def test_bad_times_rejected(self):
        for bad in ("2026-12-20T24:00", "2026-12-20T25:00",
                    "2026-12-20T15:60", "2026-12-20T15:00:60",
                    "2026-12-20T15:00:61"):
            with self.assertRaises(ParseError, msg=bad):
                parse_datetime(bad)


class TestNamedAndSlash(unittest.TestCase):
    def test_named_formats(self):
        expected = datetime(2026, 12, 20, tzinfo=timezone.utc)
        for text in ("20 Dec 2026", "20 December 2026", "Dec 20, 2026",
                     "December 20 2026", "20 dec 2026"):
            self.assertEqual(parse_datetime(text), expected, text)

    def test_named_with_time_and_zone(self):
        dt = parse_datetime("20 Dec 2026 15:00 Asia/Jakarta")
        self.assertEqual(dt, datetime(2026, 12, 20, 15, tzinfo=JKT))

    def test_unknown_month_rejected(self):
        with self.assertRaises(ParseError):
            parse_datetime("20 Smarch 2026")

    def test_slash_unambiguous_inferred(self):
        self.assertEqual(parse_datetime("20/12/2026"),
                         datetime(2026, 12, 20, tzinfo=timezone.utc))
        self.assertEqual(parse_datetime("12/20/2026"),
                         datetime(2026, 12, 20, tzinfo=timezone.utc))

    def test_slash_ambiguous_rejected_without_order(self):
        with self.assertRaises(ParseError):
            parse_datetime("01/02/2026")

    def test_slash_with_order(self):
        self.assertEqual(
            parse_datetime("01/02/2026", date_order="DMY").month, 2)
        self.assertEqual(
            parse_datetime("01/02/2026", date_order="MDY").month, 1)

    def test_slash_both_over_12_rejected(self):
        with self.assertRaises(ParseError):
            parse_datetime("20/21/2026")

    def test_bad_date_order_rejected(self):
        with self.assertRaises(ParseError):
            parse_datetime("2026-12-20", date_order="YMD")


class TestTimesAndZones(unittest.TestCase):
    def test_ampm(self):
        cases = {"12:00am": 0, "12:00pm": 12, "3:30 pm": 15,
                 "11:59pm": 23, "1:00am": 1}
        for text, hour in cases.items():
            self.assertEqual(
                parse_datetime(text, now=NOW).hour, hour, text)

    def test_ampm_invalid_hour(self):
        for bad in ("13:00pm", "0:30am"):
            with self.assertRaises(ParseError, msg=bad):
                parse_datetime(bad, now=NOW)

    def test_time_only_uses_now_date_in_zone(self):
        dt = parse_datetime("15:00", now=NOW, default_tz="Asia/Jakarta")
        self.assertEqual(dt, datetime(2026, 12, 20, 15, tzinfo=JKT))

    def test_timezone_abbreviation_rejected(self):
        # EST could be several zones; guessing would be wrong somewhere.
        with self.assertRaises(ParseError):
            parse_datetime("2026-12-20 15:00 EST")

    def test_unknown_zone_rejected(self):
        with self.assertRaises(ParseError):
            parse_datetime("2026-12-20 15:00 Mars/Olympus")

    def test_result_always_aware(self):
        for text in ("2026-12-20", "tomorrow", "15:00", "20 Dec 2026"):
            self.assertIsNotNone(
                parse_datetime(text, now=NOW).tzinfo, text)


class TestDST(unittest.TestCase):
    def test_spring_forward_gap_rejected(self):
        # 2026-03-08 02:30 does not exist in New York.
        with self.assertRaises(ParseError):
            parse_datetime("2026-03-08 02:30 America/New_York")

    def test_gap_edges_exist(self):
        self.assertEqual(
            parse_datetime("2026-03-08 01:59 America/New_York")
            .utcoffset(), timedelta(hours=-5))
        self.assertEqual(
            parse_datetime("2026-03-08 03:00 America/New_York")
            .utcoffset(), timedelta(hours=-4))

    def test_fall_back_overlap_ambiguous(self):
        with self.assertRaises(ParseError):
            parse_datetime("2026-11-01 01:30 America/New_York")

    def test_fall_back_fold_selects_side(self):
        early = parse_datetime("2026-11-01 01:30 America/New_York",
                               fold=0)
        late = parse_datetime("2026-11-01 01:30 America/New_York",
                              fold=1)
        self.assertEqual(early.utcoffset(), timedelta(hours=-4))
        self.assertEqual(late.utcoffset(), timedelta(hours=-5))
        self.assertEqual(late.astimezone(timezone.utc) - early.astimezone(timezone.utc), timedelta(hours=1))

    def test_southern_hemisphere_dst(self):
        # Sydney springs forward 2026-10-04 02:00 -> 03:00.
        with self.assertRaises(ParseError):
            parse_datetime("2026-10-04 02:30 Australia/Sydney")

    def test_no_dst_zone_never_gaps(self):
        dt = parse_datetime("2026-03-08 02:30 Asia/Jakarta")
        self.assertEqual(dt.hour, 2)


class TestRelative(unittest.TestCase):
    def test_today_tomorrow_yesterday(self):
        self.assertEqual(parse_datetime("today", now=NOW).date(),
                         date(2026, 12, 20))
        self.assertEqual(parse_datetime("tomorrow", now=NOW).date(),
                         date(2026, 12, 21))
        self.assertEqual(parse_datetime("yesterday", now=NOW).date(),
                         date(2026, 12, 19))

    def test_in_and_ago(self):
        self.assertEqual(parse_datetime("in 3 days", now=NOW),
                         NOW + timedelta(days=3))
        self.assertEqual(parse_datetime("3 days ago", now=NOW),
                         NOW - timedelta(days=3))
        self.assertEqual(parse_datetime("in 90 minutes", now=NOW),
                         NOW + timedelta(minutes=90))

    def test_month_addition_clamps(self):
        jan31 = datetime(2026, 1, 31, 9, tzinfo=JKT)
        self.assertEqual(parse_datetime("in 1 month", now=jan31).date(),
                         date(2026, 2, 28))
        jan31_leap = datetime(2024, 1, 31, 9, tzinfo=JKT)
        self.assertEqual(
            parse_datetime("in 1 month", now=jan31_leap).date(),
            date(2024, 2, 29))

    def test_next_weekday_strictly_future(self):
        # NOW is Sunday 2026-12-20.
        self.assertEqual(parse_datetime("next Monday", now=NOW).date(),
                         date(2026, 12, 21))
        self.assertEqual(parse_datetime("next Sunday", now=NOW).date(),
                         date(2026, 12, 27))

    def test_last_weekday_strictly_past(self):
        self.assertEqual(parse_datetime("last Sunday", now=NOW).date(),
                         date(2026, 12, 13))
        self.assertEqual(parse_datetime("last Friday", now=NOW).date(),
                         date(2026, 12, 18))

    def test_naive_now_rejected(self):
        with self.assertRaises(ParseError):
            parse_datetime("tomorrow", now=datetime(2026, 12, 20))


class TestRange(unittest.TestCase):
    def test_single_date_is_whole_day(self):
        start, end = parse_range("2026-12-20", default_tz="Asia/Jakarta")
        self.assertEqual(end - start, timedelta(days=1))
        self.assertEqual(start.hour, 0)

    def test_inclusive_end_date(self):
        start, end = parse_range("2026-12-20..2026-12-20")
        self.assertEqual(end - start, timedelta(days=1))

    def test_range_separators(self):
        for text in ("2026-12-20..2026-12-25",
                     "2026-12-20 to 2026-12-25",
                     "2026-12-20 -> 2026-12-25"):
            start, end = parse_range(text)
            self.assertEqual((end - start).days, 6, text)

    def test_datetime_range(self):
        start, end = parse_range(
            "2026-12-20T09:00+07:00..2026-12-20T17:00+07:00")
        self.assertEqual(end - start, timedelta(hours=8))

    def test_cross_zone_range(self):
        start, end = parse_range(
            "2026-12-20 09:00 Asia/Jakarta..2026-12-20 09:00 UTC")
        self.assertEqual(end - start, timedelta(hours=7))

    def test_reversed_and_empty_rejected(self):
        for bad in ("2026-12-25..2026-12-20", "..2026-12-20",
                    "2026-12-20..", "2026-12-20..2026-12-21..2026-12-22",
                    "2026-12-20T17:00Z..2026-12-20T09:00Z",
                    "2026-12-20T09:00Z..2026-12-20T09:00Z"):
            with self.assertRaises(ParseError, msg=bad):
                parse_range(bad)

    def test_single_datetime_not_a_range(self):
        with self.assertRaises(ParseError):
            parse_range("2026-12-20T09:00Z")


class TestDuration(unittest.TestCase):
    def test_compound(self):
        self.assertEqual(parse_duration("3d 4h 30m"),
                         timedelta(days=3, hours=4, minutes=30))
        self.assertEqual(parse_duration("2 weeks"), timedelta(weeks=2))
        self.assertEqual(parse_duration("90 minutes"),
                         timedelta(minutes=90))
        self.assertEqual(parse_duration("1.5h"), timedelta(minutes=90))
        self.assertEqual(parse_duration("1w2d"), timedelta(days=9))

    def test_rejected(self):
        for bad in ("", "-3d", "+3d", "0d", "3", "3 fortnights",
                    "1h 2h", "abc", "3d later", "999999999d"):
            with self.assertRaises(ParseError, msg=bad):
                parse_duration(bad)


class TestBusinessDays(unittest.TestCase):
    def test_weekend_skip(self):
        friday = date(2026, 12, 18)
        self.assertEqual(add_business_days(friday, 1), date(2026, 12, 21))
        self.assertEqual(add_business_days(friday, 5), date(2026, 12, 25))

    def test_negative_and_zero(self):
        monday = date(2026, 12, 21)
        self.assertEqual(add_business_days(monday, -1), date(2026, 12, 18))
        saturday = date(2026, 12, 19)
        self.assertEqual(add_business_days(saturday, 0), saturday)

    def test_holidays(self):
        self.assertEqual(
            add_business_days(date(2026, 12, 24), 1,
                              holidays=[date(2026, 12, 25)]),
            date(2026, 12, 28))

    def test_bad_inputs(self):
        with self.assertRaises(ParseError):
            add_business_days(date(2026, 1, 1), True)
        with self.assertRaises(ParseError):
            add_business_days("2026-01-01", 1)


class TestRecurrence(unittest.TestCase):
    def test_daily(self):
        occ = expand_recurrence("daily", NOW, count=3)
        self.assertEqual([o.day for o in occ], [20, 21, 22])

    def test_weekly_weekday(self):
        occ = expand_recurrence("every Monday 09:00", NOW, count=2)
        self.assertEqual([o.date() for o in occ],
                         [date(2026, 12, 21), date(2026, 12, 28)])
        self.assertTrue(all(o.hour == 9 for o in occ))

    def test_weekday_list(self):
        occ = expand_recurrence("every Mon,Wed,Fri 09:00", NOW, count=3)
        self.assertEqual([o.weekday() for o in occ], [0, 2, 4])

    def test_every_two_weeks(self):
        start = datetime(2026, 12, 21, 9, tzinfo=JKT)  # Monday
        occ = expand_recurrence("every 2 weeks on Monday", start,
                                count=3)
        self.assertEqual([o.day for o in occ], [21, 4, 18])

    def test_weekdays_skip_weekend(self):
        friday = datetime(2026, 12, 18, 9, tzinfo=JKT)
        occ = expand_recurrence("weekdays", friday, count=3)
        self.assertEqual([o.day for o in occ], [18, 21, 22])

    def test_monthly_day_31_skips_short_months(self):
        start = datetime(2026, 1, 31, 9, tzinfo=JKT)
        occ = expand_recurrence("every month on day 31", start, count=3)
        self.assertEqual([(o.month, o.day) for o in occ],
                         [(1, 31), (3, 31), (5, 31)])

    def test_yearly_feb29_skips_non_leap(self):
        start = datetime(2024, 2, 29, 9, tzinfo=JKT)
        occ = expand_recurrence("every year on Feb 29", start, count=2)
        self.assertEqual([o.year for o in occ], [2024, 2028])

    def test_until_bound_inclusive(self):
        occ = expand_recurrence(
            "daily", NOW, until=datetime(2026, 12, 22, 9, tzinfo=JKT))
        self.assertEqual(len(occ), 3)

    def test_dst_gap_shift_forward(self):
        start = datetime(2026, 3, 7, 2, 30, tzinfo=NYC)
        occ = expand_recurrence("daily", start, count=3)
        self.assertEqual((occ[1].day, occ[1].hour), (8, 3))
        self.assertEqual(occ[1].utcoffset(), timedelta(hours=-4))

    def test_dst_gap_skip_and_reject(self):
        start = datetime(2026, 3, 7, 2, 30, tzinfo=NYC)
        occ = expand_recurrence("daily", start, count=3,
                                gap_policy="skip")
        self.assertEqual([o.day for o in occ], [7, 9, 10])
        with self.assertRaises(ParseError):
            expand_recurrence("daily", start, count=3,
                              gap_policy="reject")

    def test_dst_overlap_uses_earlier(self):
        start = datetime(2026, 10, 31, 1, 30, tzinfo=NYC)
        occ = expand_recurrence("daily", start, count=2)
        self.assertEqual(occ[1].utcoffset(), timedelta(hours=-4))

    def test_bounds_validation(self):
        with self.assertRaises(ParseError):
            expand_recurrence("daily", NOW, count=0)
        with self.assertRaises(ParseError):
            expand_recurrence("daily", NOW, count=1001)
        with self.assertRaises(ParseError):
            expand_recurrence("daily", NOW, count=2, until=NOW)
        with self.assertRaises(ParseError):
            expand_recurrence("daily", datetime(2026, 1, 1), count=2)

    def test_bad_rules_rejected(self):
        for bad in ("every Funday", "every 0 days", "sometimes",
                    "every month on day 32", "every year on Feb 30"):
            with self.assertRaises(ParseError, msg=bad):
                expand_recurrence(bad, NOW, count=2)


class TestConflicts(unittest.TestCase):
    def _ev(self, name, h1, h2):
        return (name, datetime(2026, 12, 20, h1, tzinfo=JKT),
                datetime(2026, 12, 20, h2, tzinfo=JKT))

    def test_overlap_found_touching_ignored(self):
        events = [self._ev("a", 9, 11), self._ev("b", 10, 12),
                  self._ev("c", 12, 13)]
        conflicts = find_conflicts(events)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0][:2], ("a", "b"))
        self.assertEqual(conflicts[0][2].hour, 10)

    def test_nested_and_unsorted(self):
        events = [self._ev("inner", 10, 11), self._ev("outer", 9, 12)]
        self.assertEqual(len(find_conflicts(events)), 1)

    def test_cross_zone_conflict(self):
        a = ("a", datetime(2026, 12, 20, 9, tzinfo=JKT),
             datetime(2026, 12, 20, 11, tzinfo=JKT))
        b = ("b", datetime(2026, 12, 20, 3, tzinfo=timezone.utc),
             datetime(2026, 12, 20, 5, tzinfo=timezone.utc))
        self.assertEqual(len(find_conflicts([a, b])), 1)

    def test_invalid_events_rejected(self):
        with self.assertRaises(ParseError):
            find_conflicts([self._ev("x", 11, 9)])
        with self.assertRaises(ParseError):
            find_conflicts([("x", datetime(2026, 1, 1),
                             datetime(2026, 1, 2))])
        with self.assertRaises(ParseError):
            find_conflicts([("only-name",)])


class TestHostileInput(unittest.TestCase):
    def test_empty_and_whitespace(self):
        for bad in ("", "   ", "\n\t"):
            with self.assertRaises(ParseError, msg=repr(bad)):
                parse_datetime(bad)

    def test_huge_input_rejected_fast(self):
        with self.assertRaises(ParseError):
            parse_datetime("2026-12-20" + "x" * 100_000)

    def test_nul_and_control(self):
        with self.assertRaises(ParseError):
            parse_datetime("2026-12-20\x00")

    def test_non_string(self):
        for bad in (None, 20261220, ["2026-12-20"]):
            with self.assertRaises(ParseError, msg=repr(bad)):
                parse_datetime(bad)

    def test_garbage_and_injection(self):
        for bad in ("'; DROP TABLE events; --", "$(rm -rf /)",
                    "2026-12-20T15:00;evil", "next Funday",
                    "in -3 days", "in 999999999 days", "🎄🎄🎄",
                    "2026/12/20", "20-12-2026"):
            with self.assertRaises(ParseError, msg=bad):
                parse_datetime(bad, now=NOW)

    def test_extra_whitespace_tolerated(self):
        self.assertEqual(parse_datetime("  20   Dec   2026  "),
                         datetime(2026, 12, 20, tzinfo=timezone.utc))

    def test_round_trip_property(self):
        # Every day of a leap and a non-leap year round-trips via ISO.
        for year in (2024, 2026):
            day = date(year, 1, 1)
            while day.year == year:
                parsed = parse_datetime(day.isoformat() + "T12:00Z")
                self.assertEqual(parsed.date(), day)
                day += timedelta(days=1)


class TestCLI(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[1]

    def run_cli(self, *args, stdin=None):
        return subprocess.run(
            [sys.executable, "-m", "chronospan", *args],
            cwd=self.ROOT, capture_output=True, text=True, input=stdin,
            timeout=30)

    def test_parse_json(self):
        proc = self.run_cli("parse", "2026-12-20T15:00+07:00")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        payload = json.loads(proc.stdout)
        self.assertEqual(payload["utc"], "2026-12-20T08:00:00+00:00")

    def test_error_exit_code_and_stderr(self):
        proc = self.run_cli("parse", "01/02/2026")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("ambiguous", proc.stderr)

    def test_expand_and_conflicts(self):
        proc = self.run_cli(
            "--tz", "Asia/Jakarta", "expand", "every Monday 09:00",
            "--from", "2026-12-20", "--count", "2")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(json.loads(proc.stdout)["occurrences"]), 2)
        proc = self.run_cli(
            "conflicts",
            stdin=json.dumps([
                ["a", "2026-12-20T09:00+07:00", "2026-12-20T11:00+07:00"],
                ["b", "2026-12-20T10:00+07:00", "2026-12-20T12:00+07:00"]]))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(len(json.loads(proc.stdout)["conflicts"]), 1)

    def test_conflicts_bad_json(self):
        proc = self.run_cli("conflicts", stdin="not json")
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
