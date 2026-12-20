#!/bin/sh
# Short end-to-end session. Run from the repository root: sh examples/demo.sh
set -e
cd "$(dirname "$0")/.."
echo "== parse =="
python3 -m chronospan parse "20 Dec 2026 15:00 Asia/Jakarta"
echo "== ambiguous input is rejected, not guessed =="
python3 -m chronospan parse "01/02/2026" || true
echo "== DST gap is rejected =="
python3 -m chronospan parse "2026-03-08 02:30 America/New_York" || true
echo "== range (inclusive end date) =="
python3 -m chronospan range "2026-12-20..2026-12-25"
echo "== recurrence across a DST gap (shift_forward) =="
python3 -m chronospan expand "daily" --from "2026-03-07 02:30 America/New_York" --count 3
echo "== conflicts =="
echo '[["standup","2026-12-21T09:00+07:00","2026-12-21T09:30+07:00"],["review","2026-12-21T09:15+07:00","2026-12-21T10:00+07:00"]]' \
  | python3 -m chronospan conflicts
