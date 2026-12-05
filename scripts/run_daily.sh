#!/bin/bash
# Daily job for launchd. Starts at a random offset so requests don't hit 999.md at the same minute every day.
set -u
cd "$(dirname "$0")/.."
mkdir -p logs
LOG="logs/daily-$(date +%Y-%m-%d).log"
exec >>"$LOG" 2>&1
echo "=== $(date) start"
sleep $(( RANDOM % 5400 ))          # 0-90 min jitter
# Postgres runs in Docker; start it if Docker Desktop is up.
if command -v docker >/dev/null 2>&1; then
  docker compose up -d db || echo "docker compose failed"
  sleep 10
fi
caffeinate -i .venv/bin/tracker daily   # keep the Mac awake while it runs
rc=$?
echo "=== $(date) end, exit $rc"
exit $rc
