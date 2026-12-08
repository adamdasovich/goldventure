#!/bin/bash
# Restart the three Celery workers and beat, unless that would land on work.
#
#   bash backend/deploy/safe_celery_restart.sh            check, then restart if clear
#   bash backend/deploy/safe_celery_restart.sh --check    check only
#   bash backend/deploy/safe_celery_restart.sh --force    restart whatever the check says
#
# The check is `manage.py celery_restart_check` (core/celery_guard.py), run as
# the service user: a beat entry that fired in the last 2 minutes or fires in
# the next 5 (read on the Toronto clock, whatever the droplet's own is), a
# task a worker is running, holding or keeping with a countdown, or a worker
# that does not answer. Each is named. Exit 1 or 2 from the check: nothing is
# restarted; wait and run it again, or --force.
#
# Why: on 2026-11-29 a restart 39 s after the 1 PM news scrape fired left
# NewsScrapeJob 3789 `running` for good, and on 2026-12-08 a restart meant to
# wait out the 11:30 ET financial finalize ran at 11:30:23, 16:30 UTC having
# been read as Eastern time.
set -u
cd /var/www/goldventure/backend || exit 1
UNITS="celery-worker celery-scrape celery-interactive celery-beat"

check_only=0
force=0
for arg in "$@"; do
  case "$arg" in
    --check) check_only=1 ;;
    --force) force=1 ;;
    *) echo "usage: $0 [--check | --force]"; exit 64 ;;
  esac
done

runuser -u goldventure -- venv/bin/python manage.py celery_restart_check
rc=$?

if [ "$check_only" -eq 1 ]; then
  exit "$rc"
fi
if [ "$rc" -ne 0 ]; then
  if [ "$force" -eq 0 ]; then
    echo "Not restarting (check exit $rc). Wait and run it again, or pass --force."
    exit "$rc"
  fi
  echo "--force: restarting despite the above."
fi

systemctl restart $UNITS
sleep 3
echo "== $(date -u '+%H:%M:%S UTC') =="
systemctl is-active $UNITS | paste -sd' '
