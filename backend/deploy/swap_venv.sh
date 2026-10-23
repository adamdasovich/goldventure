#!/bin/bash
# Put a freshly built venv-new in place of the live venv and restart every
# service that runs from it. Run only after deploy/functional_check.py passed
# under venv-new. Rollback: bash backend/deploy/swap_venv.sh rollback
#
# Why the shebang rewrite: `python -m venv venv-new` bakes the absolute path
# /…/backend/venv-new/bin/python3 into every console script in venv-new/bin.
# After `mv venv-new venv` those interpreters no longer exist and systemd
# reports 203/EXEC "Failed to execute …/venv/bin/celery: No such file or
# directory" for the script, not the interpreter. On 2026-10-23 that cost a
# three-minute API outage. Regular files only: venv/bin/python* are symlinks
# into /usr, and sed -i on a symlink would rewrite the system interpreter.
set -u
set -o pipefail   # `migrate | tail` must fail on migrate's status, not tail's
cd /var/www/goldventure/backend || exit 1
SERVICES="celery-worker celery-scrape celery-interactive celery-beat gunicorn daphne gpu-orchestrator"
PREFIX=/var/www/goldventure/backend

fix_shebangs() {  # $1 = venv dir, $2 = name the scripts were built under
  find "$1/bin" -maxdepth 1 -type f -exec grep -lI "$PREFIX/$2/" {} + 2>/dev/null \
    | xargs -r sed -i "s#$PREFIX/$2/#$PREFIX/$1/#g"
  sed -i "s#$PREFIX/$2#$PREFIX/$1#g" "$1/bin/activate" 2>/dev/null
}

health() {
  sleep "$1"
  echo "== services =="; systemctl is-active $SERVICES | paste -sd' '
  echo "== api =="; for i in 1 2 3; do curl -s -o /dev/null -w "%{http_code} " -H "Host: juniorminingintelligence.com" http://127.0.0.1:8000/api/companies/?page_size=1; done; echo
  curl -s -o /dev/null -w "site %{http_code}\n" https://juniorminingintelligence.com/
  curl -s -o /dev/null -w "api via nginx %{http_code}\n" https://juniorminingintelligence.com/api/indexes/
  echo "== service log errors (last 2 min) =="
  journalctl -u gunicorn -u daphne -u celery-worker -u celery-scrape -u celery-interactive -u celery-beat -u gpu-orchestrator --since "2 min ago" --no-pager 2>/dev/null | grep -iE "error|traceback|exception|modulenotfound|importerror|203/EXEC" | grep -v "DEBUG" | tail -15
}

if [ "${1:-}" = "rollback" ]; then
  [ -d venv-old ] || { echo "no venv-old to roll back to"; exit 1; }
  mv venv "venv-failed-$(date +%s)" && mv venv-old venv && echo "venv-old restored"
  fix_shebangs venv venv-old
  systemctl reset-failed; systemctl restart $SERVICES; health 20; exit 0
fi

[ -x venv-new/bin/python ] || { echo "venv-new missing"; exit 1; }
# Preflight: every binary a systemd unit execs must exist in the new venv.
for bin in gunicorn celery daphne python; do
  [ -e "venv-new/bin/$bin" ] || { echo "venv-new/bin/$bin missing: add the package to requirements.txt"; exit 1; }
done
echo "[$(date -Is)] migrate under venv-new"
venv-new/bin/python manage.py migrate --no-input 2>&1 | tail -6 || { echo "migrate failed; venv not swapped"; exit 1; }
echo "[$(date -Is)] swap"
[ -d venv-old ] && rm -rf venv-old
mv venv venv-old || { echo "could not move the live venv aside; nothing changed"; exit 1; }
if ! mv venv-new venv; then
  # Never leave the box with no venv at all: the running services survive on
  # open handles only until the next worker recycle.
  mv venv-old venv && echo "second mv failed; live venv restored, nothing changed"
  exit 1
fi
fix_shebangs venv venv-new
echo "[$(date -Is)] restart"
systemctl reset-failed
systemctl restart $SERVICES
health 20
echo "[$(date -Is)] done; venv-old kept for rollback (rm -rf it once the new stack has run a day)"
