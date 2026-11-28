#!/bin/bash
# Split the single Celery worker into three queue-dedicated workers.
#
# Pairs with CELERY_TASK_ROUTES in backend/config/settings.py. Run this BEFORE
# deploying that setting — the moment those routes are live, nothing publishes
# to the legacy `celery` queue any more, and any queue without a consumer
# silently swallows every task routed to it.
#
#   scrape       bulk crawling. Browser-heavy. (It also drained the legacy
#                `celery` queue until that reached 0; dropped 2026-09-28.)
#   interactive  user-triggered onboarding. Browser-heavy but usually idle;
#                must never queue behind `scrape`.
#   default      health checks, cleanups, prices, emails, reports. Light.
#
# celery-beat.service is written here too (2026-10-31). It had only ever been
# written by hand on the server, with `EnvironmentFile=/etc/goldventure/ga4.env`
# and no `-`, so a missing GA4 file would have stopped beat from starting at
# all; the workers below have carried the `-` since 2026-10-24.
#
# Memory: written when the box was 7.8 GB with ~2 GB free and had OOM-killed
# Celery twice (2026-08-03, 2026-08-10). The old single unit capped at
# MemoryMax=3G; these three summed to 3.55G rather than tripling it. Chromium
# children live in the spawning unit's cgroup, so the scrape worker gets the
# biggest share. The droplet was resized to 8 vCPU / 16 GB before 2026-09-16
# and only the scrape unit has been raised since (see its write_unit call);
# the other two ceilings were never the bottleneck.
#
# Both ceilings were tuned down from a first pass that was too aggressive.
# Check `cat /sys/fs/cgroup/system.slice/<unit>.service/memory.events` after
# changing them: a climbing `high` means throttling, `oom_kill` means the hard
# wall was hit. MemoryHigh only throttles, so an undersized limit degrades
# throughput silently — there is no error to notice.
#
#   default  400M/500M  -> 650M/850M    3091 `high` events in minutes; three
#                                       Django processes idle at ~130M each, so
#                                       it was throttling the very tasks this
#                                       split exists to keep responsive.
#   scrape   1500M/1800M -> 2000M/2400M 118370 `high` events in under a minute.
#                                       Pre-split, browser work drew on the
#                                       single unit's 2500M; 1500M was a real
#                                       cut, and the reclaim thrash burned CPU
#                                       on an already loaded 4-core box.
#
# Node names MUST be distinct — two workers sharing one produces
# DuplicateNodenameWarning and silently breaks `celery inspect` (cost a day on
# 2026-08-14).

set -euo pipefail

VENV=/var/www/goldventure/backend/venv/bin/celery
WORKDIR=/var/www/goldventure/backend
# 2026-10-31: the workers run as the unprivileged service user that
# deploy/setup-service-user.sh creates (it also owns media/, the logs and
# the caches). Run that script once before this one on a fresh box.
SVC_USER=goldventure
SVC_HOME=/var/lib/goldventure
id "$SVC_USER" >/dev/null 2>&1 || { echo "service user $SVC_USER missing: run deploy/setup-service-user.sh first" >&2; exit 1; }

echo "==> Writing generic cgroup reaper"
cat > /usr/local/sbin/celery-reap.sh <<'REAPER'
#!/bin/bash
# ExecStopPost reaper. Takes the unit name as $1 and kills only what is left in
# THAT unit's own cgroup — never a bare `pkill -f celery`, which cross-kills
# sibling units and, with Restart=always on both, causes restart storms.
# systemd's KillMode=control-group already handles the normal path; this is the
# belt-and-braces net for Playwright/Chromium children outliving the pool.
set -u
UNIT="${1:-}"
[ -n "$UNIT" ] || exit 0

CG="/sys/fs/cgroup/system.slice/${UNIT}/cgroup.procs"
[ -r "$CG" ] || exit 0

SELF=$$
PARENT=${PPID:-0}

# Snapshot first: the file shrinks as we kill, which would truncate a live read.
mapfile -t PIDS < "$CG" 2>/dev/null || exit 0

for pid in "${PIDS[@]}"; do
    [ -z "$pid" ] && continue
    [ "$pid" = "$SELF" ] && continue
    [ "$pid" = "$PARENT" ] && continue
    kill -9 "$pid" 2>/dev/null
done
exit 0
REAPER
chmod 0755 /usr/local/sbin/celery-reap.sh

# Emit one unit file.
#   $1 unit name  $2 description  $3 -Q value  $4 node name
#   $5 concurrency  $6 MemoryHigh  $7 MemoryMax  $8 max-tasks-per-child
#   $9 MemorySwapMax
write_unit() {
  local unit="$1" desc="$2" queues="$3" node="$4" conc="$5" high="$6" max="$7" maxtasks="$8" swapmax="${9:-infinity}"
  echo "==> Writing /etc/systemd/system/${unit}"
  cat > "/etc/systemd/system/${unit}" <<UNIT
[Unit]
Description=${desc}
After=network.target redis.service postgresql.service

[Service]
Type=simple
User=${SVC_USER}
Group=${SVC_USER}
WorkingDirectory=${WORKDIR}
Environment=DJANGO_SETTINGS_MODULE=config.settings
# 2026-10-31: the service user's home carries the Playwright browsers, the
# Hugging Face cache and crawl4ai's profile; code stays root-owned, so the
# bytecode cache goes under the home too.
Environment=HOME=${SVC_HOME}
Environment=PYTHONPYCACHEPREFIX=${SVC_HOME}/pycache
# 2026-10-24: the leading - makes a missing file a no-op rather than a unit that will not start
EnvironmentFile=-/etc/goldventure/ga4.env
ExecStart=${VENV} -A config worker \\
    -Q ${queues} \\
    -n ${node} \\
    --concurrency=${conc} \\
    --max-tasks-per-child=${maxtasks} \\
    --logfile=/var/log/${unit%.service}.log

# Graceful shutdown - let running tasks finish. CELERY_TASK_ACKS_LATE=True, so
# anything killed mid-flight is redelivered rather than lost.
# -d targets THIS unit's node only: a bare 'control shutdown' is a broker-wide
# broadcast, so stopping one unit was gracefully killing all three workers.
# %H is systemd's hostname specifier, matching the node name celery builds
# from -n ${node} (celery %h = hostname).
ExecStop=/bin/bash -c '${VENV} -A config control shutdown -d "${node%%@*}@%H" 2>/dev/null || true'
TimeoutStopSec=35

ExecStopPost=+/usr/local/sbin/celery-reap.sh ${unit}

Restart=always
RestartSec=10

KillMode=control-group
KillSignal=SIGTERM

MemoryHigh=${high}
MemoryMax=${max}
MemorySwapMax=${swapmax}

[Install]
WantedBy=multi-user.target
UNIT
}

# --max-tasks-per-child recycles a pool child after N tasks, so leaked memory is
# returned to the OS instead of accumulating for the life of the worker. Added
# 2026-08-20: with no recycling the box sat at 383 MB available and PSI
# `full avg300=31` (31% of every 5 min with ALL work stalled on memory) during
# the daily batch. Chromium/Playwright is the main leaker, so `scrape` recycles
# hardest. Cost is a Django re-import per respawn (a few seconds), which is why
# the light `default` queue recycles far less often than the browser queues.
# CELERY_TASK_ACKS_LATE=True, so a task in flight at recycle time is redelivered.

# MemorySwapMax caps how much of the shared 2 GB swapfile one unit can take.
# Added 2026-08-28. MemoryMax bounds a cgroup's RAM but says nothing about
# swap, so `scrape` was free to consume the entire swapfile and did: a single
# Chromium page hit 1592 MB RSS + 863 MB swapped, the cgroup held 1405 MB of
# swap, and the box thrashed at 12-19 MB/s swap-in with 18% iowait — starving
# gunicorn, Postgres and the other workers, which is what made an Ask the
# Editor alert email exceed its 110s Celery soft limit and get killed.
#
# 1024M, not lower: the peak observed was 1405M and oom_kill is still 0 on this
# unit, so the goal is to halve the blast radius on shared swap rather than
# convert "slow" into "killed". The cgroup can still reach 2400M RAM + 1024M
# swap. Tighten only if `memory.swap.events` shows sustained `max` hits AND
# `memory.events` oom_kill stays 0; if oom_kill starts climbing, this is too
# tight and the browser work needs bounding instead.
# CELERY_TASK_ACKS_LATE=True, so a task killed at the wall is redelivered.
# 2026-09-16: droplet resized to 8 vCPU / 16 GB, so scrape goes from 2 slots
# to 4. Measured at 2 slots during that day's batch: ~2.8 cores, 2.0 GB peak
# (about 1 GB per slot with its Chromium), 2.0-2.3 companies/min, so the 397
# companies took ~3 h of worker time. Four slots should be ~5.6 cores and ~4 GB
# against 9 GB free, and halve the batch. The 10 s stagger in
# scrape_all_companies_news_task supplies 6 tasks/min, so it still does not
# bind at 4; at 6 it would, and the box would sit at CPU saturation during
# the crawl. Watch a batch at 4 before going further.
write_unit celery-scrape.service \
  "Celery Worker (scrape queue) for GoldVenture" \
  "scrape" "scrape@%%h" 4 "4000M" "4800M" 25 "1024M"

# 2026-11-28: 700M / 900M to 1000M / 1200M. Two 48-month crawls at once
# peaked at 799 MB on 2026-11-23 (onboarding's crawl now runs the full sweep,
# 2 to 6 minutes); ~7 GB of the 16 GB box was available that day.
write_unit celery-interactive.service \
  "Celery Worker (interactive queue) for GoldVenture" \
  "interactive" "interactive@%%h" 2 "1000M" "1200M" 25

write_unit celery-worker.service \
  "Celery Worker (default queue) for GoldVenture" \
  "default" "default@%%h" 2 "650M" "850M" 200

# Beat is the scheduler, not a worker: it consumes no queue and runs no task,
# so none of the worker machinery above applies (no -Q, no node name, no
# `control shutdown`, no memory ceiling -- it idles at ~130M now that
# document_processor_hybrid stopped importing docling at module level).
# Scheduler is Celery's default PersistentScheduler (CELERY_BEAT_SCHEDULER is
# not set; django_celery_beat is installed but not in INSTALLED_APPS); its
# state file is ${SVC_HOME}/celerybeat-schedule (moved there from the
# root-owned code tree on 2026-10-31 so beat can recreate it) that settings.py
# says to delete after a CELERY_TIMEZONE change. The pidfile lives in a
# RuntimeDirectory systemd creates at start and removes at stop, so a crash
# never leaves a stale pidfile for beat to refuse to start over.
echo "==> Writing /etc/systemd/system/celery-beat.service"
cat > /etc/systemd/system/celery-beat.service <<UNIT
[Unit]
Description=Celery Beat (scheduler) for GoldVenture
After=network.target redis.service postgresql.service

[Service]
Type=simple
User=${SVC_USER}
Group=${SVC_USER}
WorkingDirectory=${WORKDIR}
Environment=DJANGO_SETTINGS_MODULE=config.settings
# 2026-10-31: the service user's home carries the Playwright browsers, the
# Hugging Face cache and crawl4ai's profile; code stays root-owned, so the
# bytecode cache goes under the home too.
Environment=HOME=${SVC_HOME}
Environment=PYTHONPYCACHEPREFIX=${SVC_HOME}/pycache
# The leading - makes a missing file a no-op rather than a unit that will not start
EnvironmentFile=-/etc/goldventure/ga4.env
RuntimeDirectory=celery-beat
ExecStart=${VENV} -A config beat \\
    --schedule=${SVC_HOME}/celerybeat-schedule \\
    --pidfile=/run/celery-beat/celery-beat.pid \\
    --logfile=/var/log/celery-beat.log

Restart=always
RestartSec=10

# Single process that runs no tasks, but it was uncapped at 615 MB once;
# capped so a beat leak can never make the OOM killer pick a victim
# elsewhere (the live unit carried these before the script wrote it).
MemoryHigh=700M
MemoryMax=900M

KillMode=control-group
KillSignal=SIGTERM
TimeoutStopSec=20

[Install]
WantedBy=multi-user.target
UNIT

echo "==> daemon-reload"
systemctl daemon-reload

echo "==> Enabling + starting"
# celery-worker was missing from this enable line: on a box where it was never
# enabled, a reboot left the default queue with NO consumer — health checks,
# prices, emails and reports silently swallowed (see the header warning).
systemctl enable celery-worker celery-scrape celery-interactive celery-beat >/dev/null
# restart, NOT start: `start` on an already-running unit is a no-op, so on a
# re-provision the new unit files would be written and daemon-reloaded but never
# actually picked up -- the script would report success while the old config
# kept running. ACKS_LATE=True means in-flight tasks are redelivered, not lost.
systemctl restart celery-worker celery-scrape celery-interactive celery-beat

sleep 12

echo
echo "==> Unit states"
for u in celery-worker celery-scrape celery-interactive celery-beat; do
  printf "  %-22s enabled=%-9s active=%s\n" \
    "$u" "$(systemctl is-enabled $u 2>&1)" "$(systemctl is-active $u 2>&1)"
done

echo
echo "==> Queues with a live consumer (beat consumes none; its check is is-active above)"
cd "$WORKDIR"
# shellcheck disable=SC1091
source venv/bin/activate
timeout 45 celery -A config inspect active_queues 2>/dev/null \
  | grep -oE "'name': '[a-z]+'" | sort -u || echo "  (inspect timed out)"

echo
echo "==> Queue depths"
for q in celery default scrape interactive; do
  printf "  %-14s %s\n" "$q" "$(redis-cli llen "$q" 2>/dev/null)"
done
