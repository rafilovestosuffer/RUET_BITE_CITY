#!/bin/sh
# HARD RULE (Rafi, 2027-01-01): no commit and no push from 13:00 to 14:30 Asia/Dhaka on 2027-01-01,
# the break between the two build sessions. Asia/Dhaka is UTC+6, so the window is 07:00-08:30 UTC.
# Installed as .git/hooks/pre-commit, pre-merge-commit and pre-push. Do not bypass with --no-verify.
now="$(date -u +%Y%m%d%H%M)"
if [ "$now" -ge 202701010700 ] && [ "$now" -lt 202701010830 ]; then
    echo "REFUSED: no commit and no push from 13:00 to 14:30 (Asia/Dhaka). Hard rule, see CLAUDE.md." >&2
    echo "Keep the changes in the working tree and commit at 14:30 or later." >&2
    exit 1
fi
exit 0
