#!/bin/bash
# Run the app services as an unprivileged user instead of root (2026-10-31).
#
# Creates the `goldventure` system user, gives it root's Playwright browsers,
# Hugging Face cache and crawl4ai profile (copied, root keeps its own), hands it
# the paths the app writes (media/, data_backups/, celerybeat-schedule, the
# /var/log files) and read access to .env, installs the gunicorn and daphne
# units from deploy/, re-provisions the Celery units through
# setup-celery-queues.sh, restarts everything and checks it came back.
#
# Idempotent: safe to re-run after a deploy that added a writable path.
# The code tree stays root-owned on purpose: a compromised scraper cannot
# rewrite it. Bytecode goes to PYTHONPYCACHEPREFIX under the service home.
#
# Rollback: the previous unit files are kept in /root/units-before-svc-user/;
# copy them back, `systemctl daemon-reload`, restart the six units.
set -euo pipefail

SVC_USER=goldventure
SVC_HOME=/var/lib/goldventure
APP=/var/www/goldventure
BACKEND=$APP/backend
DEPLOY=$BACKEND/deploy
UNITS="gunicorn daphne celery-worker celery-scrape celery-interactive celery-beat"

echo "==> service user"
if ! id "$SVC_USER" >/dev/null 2>&1; then
  useradd --system --user-group --home-dir "$SVC_HOME" --create-home --shell /usr/sbin/nologin "$SVC_USER"
fi
install -d -o "$SVC_USER" -g "$SVC_USER" -m 750 "$SVC_HOME" "$SVC_HOME/.cache" "$SVC_HOME/pycache"

echo "==> caches (copied from root's; a few GB, rsync skips what is already there)"
for pair in "/root/.cache/ms-playwright:$SVC_HOME/.cache/ms-playwright" \
            "/root/.cache/huggingface:$SVC_HOME/.cache/huggingface" \
            "/root/.crawl4ai:$SVC_HOME/.crawl4ai"; do
  src=${pair%%:*}; dst=${pair##*:}
  if [ -d "$src" ]; then
    rsync -a "$src/" "$dst/"
  fi
done
chown -R "$SVC_USER:$SVC_USER" "$SVC_HOME"

echo "==> paths the app writes"
install -d -o "$SVC_USER" -g "$SVC_USER" "$BACKEND/media" "$BACKEND/data_backups" "$BACKEND/chroma_db"
chown -R "$SVC_USER:$SVC_USER" "$BACKEND/media" "$BACKEND/data_backups" "$BACKEND/chroma_db"
# beat's PersistentScheduler shelve: under the service home, where beat can
# delete and recreate it (a corrupt shelve, a CELERY_TIMEZONE change); the
# code tree stays root-owned. Moved once from its old place in backend/.
if [ -f "$BACKEND/celerybeat-schedule" ] && [ ! -f "$SVC_HOME/celerybeat-schedule" ]; then
  mv "$BACKEND/celerybeat-schedule" "$SVC_HOME/celerybeat-schedule"
fi
[ -f "$SVC_HOME/celerybeat-schedule" ] && chown "$SVC_USER:$SVC_USER" "$SVC_HOME/celerybeat-schedule"
chown "root:$SVC_USER" "$BACKEND/.env" && chmod 640 "$BACKEND/.env"
for f in celery-worker celery-scrape celery-interactive celery-beat gunicorn-access gunicorn-error daphne; do
  touch "/var/log/$f.log"
  chown "$SVC_USER:$SVC_USER" "/var/log/$f.log"
done
# The GA4 env file is read by beat and the default worker; the key file by
# every process that asks GA4 (the Friday report's attention rows, the media
# kit's monthly snapshot). Its directory must open to the group too: left
# root:root 700, every GA4 read from a service answered PermissionError from
# 2026-10-31 until 2026-12-12.
[ -d /etc/goldventure ] && chown "root:$SVC_USER" /etc/goldventure && chmod 750 /etc/goldventure
[ -f /etc/goldventure/ga4.env ] && chown "root:$SVC_USER" /etc/goldventure/ga4.env && chmod 640 /etc/goldventure/ga4.env
[ -f /etc/goldventure/ga4-service-account.json ] && chown "root:$SVC_USER" /etc/goldventure/ga4-service-account.json && chmod 640 /etc/goldventure/ga4-service-account.json
install -m 644 "$DEPLOY/logrotate-goldventure" /etc/logrotate.d/goldventure

echo "==> unit files (previous copies kept in /root/units-before-svc-user/)"
mkdir -p /root/units-before-svc-user
for u in $UNITS; do
  [ -f "/etc/systemd/system/$u.service" ] && cp -n "/etc/systemd/system/$u.service" "/root/units-before-svc-user/$u.service"
done
cp "$DEPLOY/gunicorn.service" /etc/systemd/system/gunicorn.service
cp "$DEPLOY/daphne.service" /etc/systemd/system/daphne.service
# chromadb since 2026-11-29 (service user, 127.0.0.1). Its open-files drop-in
# (chromadb.service.d/nofile.conf) is left where it is.
[ -f /etc/systemd/system/chromadb.service ] && cp -n /etc/systemd/system/chromadb.service /root/units-before-svc-user/chromadb.service
cp "$DEPLOY/chromadb.service" /etc/systemd/system/chromadb.service
systemctl daemon-reload

echo "==> celery units via setup-celery-queues.sh (restarts the four)"
bash "$DEPLOY/setup-celery-queues.sh"

echo "==> restart chromadb, gunicorn and daphne"
systemctl restart chromadb
systemctl restart gunicorn daphne
sleep 8
printf '  chromadb %s uid=%s\n' "$(systemctl is-active chromadb)" "$(ps -o user= -p "$(systemctl show -p MainPID --value chromadb)" 2>/dev/null || echo '-')"
curl -s -o /dev/null -w '  chroma heartbeat %{http_code}\n' http://127.0.0.1:8002/api/v2/heartbeat || true

echo "==> who runs what"
for u in $UNITS; do
  pid=$(systemctl show -p MainPID --value "$u")
  printf '  %-20s %-8s uid=%s\n' "$u" "$(systemctl is-active "$u")" "$( [ "$pid" != 0 ] && ps -o user= -p "$pid" || echo '-')"
done
echo "==> http"
for i in 1 2 3; do curl -s -o /dev/null -w '%{http_code} ' https://juniorminingintelligence.com/api/companies/?page_size=1; done; echo
curl -s -o /dev/null -w 'site %{http_code}\n' https://juniorminingintelligence.com/
echo "==> recent errors"
journalctl -u gunicorn -u daphne -u celery-worker -u celery-scrape -u celery-interactive -u celery-beat --since '1 min ago' --no-pager | grep -i -E "permission|denied|error|traceback" | head -10 || true
echo "==> done"
