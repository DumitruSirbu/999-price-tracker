#!/bin/bash
# Called by cron every hour. Runs `tracker daily` at most once per calendar day, so a Mac that was
# asleep at the usual time still gets its run when it wakes. Never retries the same day, even after a
# failure or a block (politeness rule).
set -u
cd "$(dirname "$0")/.."
mkdir -p logs
TODAY=$(date +%Y-%m-%d)
MARK="logs/.ran-$TODAY"
[ -e "$MARK" ] && exit 0
mkdir logs/.lock 2>/dev/null || exit 0          # another run is in progress
trap 'rmdir logs/.lock' EXIT
LOG="logs/daily-$TODAY.log"
exec >>"$LOG" 2>&1
echo "=== $(date) start"
sleep $(( RANDOM % 1800 ))                      # 0-30 min jitter
export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"
if [ -n "${TRACKER_IN_DOCKER:-}" ]; then
  TRACKER="tracker"                             # inside the scraper container; db is a sibling service
else
  if command -v docker >/dev/null 2>&1; then
    docker compose up -d db || { echo "docker not available, will try next hour"; exit 1; }
    sleep 10
  fi
  TRACKER="caffeinate -i .venv/bin/tracker"     # bare-metal macOS
fi
touch "$MARK"                                   # from here on, today counts as done
$TRACKER daily
rc=$?
echo "=== $(date) end, exit $rc"
exit $rc
