#!/bin/bash
# Point the live `venv` symlink at the venv that `venv-new` points at, run
# the migrations, restart every service that runs from it, and report health.
# Run only after deploy/functional_check.py passed under venv-new.
# Rollback: bash backend/deploy/swap_venv.sh rollback   (flips back to venv-prev)
#
# Why symlinks: a venv's console scripts carry the absolute path they were
# built at in their shebang, so a venv cannot be renamed or moved (the first
# swap on 2026-10-23 did exactly that and systemd failed every unit with
# 203/EXEC for three minutes). Each build lives in its own dated directory
# for good; `venv` is a symlink and the swap is `ln -sfn`, which is atomic.
#
# First run on a box where `venv` is still a real directory: it is moved to
# venv-legacy-<stamp> and the symlink created; its scripts then resolve
# through the symlink, so nothing breaks before the restart.
set -u
set -o pipefail   # `migrate | tail` must fail on migrate's status, not tail's
cd /var/www/goldventure/backend || exit 1
SERVICES="celery-worker celery-scrape celery-interactive celery-beat gunicorn daphne gpu-orchestrator"

health() {
  sleep "$1"
  echo "== services =="; systemctl is-active $SERVICES | paste -sd' '
  echo "== api =="; for i in 1 2 3; do curl -s -o /dev/null -w "%{http_code} " -H "Host: juniorminingintelligence.com" -H "X-Forwarded-Proto: https" http://127.0.0.1:8000/api/companies/?page_size=1; done; echo
  curl -s -o /dev/null -w "site %{http_code}\n" https://juniorminingintelligence.com/
  curl -s -o /dev/null -w "api via nginx %{http_code}\n" https://juniorminingintelligence.com/api/indexes/
  echo "== service log errors (last 2 min) =="
  journalctl -u gunicorn -u daphne -u celery-worker -u celery-scrape -u celery-interactive -u celery-beat -u gpu-orchestrator --since "2 min ago" --no-pager 2>/dev/null | grep -iE "error|traceback|exception|modulenotfound|importerror|203/EXEC" | grep -v "DEBUG" | tail -15
}

restart_all() {
  systemctl reset-failed
  systemctl restart $SERVICES
}

current_target() { readlink venv 2>/dev/null; }

if [ "${1:-}" = "rollback" ]; then
  prev="$(readlink venv-prev 2>/dev/null)"
  [ -n "$prev" ] && [ -d "$prev" ] || { echo "no venv-prev to roll back to"; exit 1; }
  echo "[$(date -Is)] rollback: venv -> $prev (was $(current_target))"
  ln -sfn "$prev" venv
  restart_all; health 20; exit 0
fi

new="$(readlink venv-new 2>/dev/null)"
[ -n "$new" ] && [ -x "$new/bin/python" ] || { echo "venv-new is not a symlink to a built venv (run deploy/build_venv_new.sh)"; exit 1; }
# Preflight: every binary a systemd unit execs must exist in the new venv.
for bin in gunicorn celery daphne python; do
  [ -e "$new/bin/$bin" ] || { echo "$new/bin/$bin missing: add the package to requirements.txt"; exit 1; }
done
# Its scripts must point at the directory it lives in.
head -1 "$new/bin/celery" | grep -q "/backend/$new/bin/python" || { echo "$new/bin/celery shebang does not point at $new: the venv was moved after it was built"; exit 1; }

if [ -d venv ] && [ ! -L venv ]; then
  legacy="venv-legacy-$(date +%Y%m%d-%H%M)"
  echo "[$(date -Is)] live venv is a real directory; moving it to $legacy and creating the symlink"
  mv venv "$legacy" && ln -sfn "$legacy" venv || { echo "could not convert the live venv to a symlink"; exit 1; }
fi

echo "[$(date -Is)] migrate under $new"
"$new/bin/python" manage.py migrate --no-input 2>&1 | tail -6 || { echo "migrate failed; venv not swapped"; exit 1; }
prev="$(current_target)"
echo "[$(date -Is)] swap: venv -> $new (was $prev)"
[ -n "$prev" ] && ln -sfn "$prev" venv-prev
ln -sfn "$new" venv
rm -f venv-new
restart_all
health 20
echo "[$(date -Is)] done. venv-prev -> $prev kept for rollback; remove older venv-* directories once the new stack has run a day."
