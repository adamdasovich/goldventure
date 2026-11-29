#!/bin/bash
# Build a fresh backend venv from requirements.txt beside the live one.
#
# Layout (since 2026-10-23): the live venv is the SYMLINK
# /var/www/goldventure/backend/venv -> venv-<stamp>. A venv's console scripts
# carry their directory's absolute path in their shebang, so a venv must stay
# where it was built; building into a dated directory and pointing the symlink
# at it needs no shebang rewriting, and rollback is a symlink flip. The systemd
# units and nginx only ever name the symlink.
#
# This script builds venv-<stamp> and leaves `venv-new` as a symlink to it for
# the check scripts and swap_venv.sh. Run detached:
#   nohup bash deploy/build_venv_new.sh > /root/build_venv_new.log 2>&1 &
set -o pipefail
cd /var/www/goldventure/backend || exit 1
STAMP="$(date +%Y%m%d-%H%M)"
TARGET="venv-$STAMP"
echo "[$(date -Is)] start; commit $(git rev-parse --short HEAD); target $TARGET"
rm -rf "$TARGET"
/usr/bin/python3 -m venv "$TARGET" || { echo "venv create failed"; exit 1; }
"$TARGET/bin/pip" install --upgrade pip wheel setuptools >/dev/null 2>&1 || { echo "pip upgrade failed"; exit 1; }
echo "[$(date -Is)] pip $("$TARGET/bin/pip" --version)"
# requirements-lock.txt (since 2026-11-29) pins every package requirements.txt
# does not name at the live venv's version, so a build changes only what the
# commit changed. A caller's own PIP_CONSTRAINT replaces it.
CONSTRAINT_ARGS=()
if [ -z "${PIP_CONSTRAINT:-}" ]; then
  [ -f requirements-lock.txt ] || { echo "requirements-lock.txt missing"; exit 1; }
  CONSTRAINT_ARGS=(-c requirements-lock.txt)
  echo "[$(date -Is)] constraints: requirements-lock.txt"
else
  echo "[$(date -Is)] constraints: PIP_CONSTRAINT=$PIP_CONSTRAINT"
fi
"$TARGET/bin/pip" install -r requirements.txt "${CONSTRAINT_ARGS[@]}" 2>&1 | grep -vE "^\s*$" | grep -viE "already satisfied" | tail -40
rc=${PIPESTATUS[0]}
echo "[$(date -Is)] pip install rc=$rc"
[ "$rc" -eq 0 ] || exit $rc
echo "== pip check =="; "$TARGET/bin/pip" check 2>&1 | head -30
echo "== binaries systemd execs =="
for bin in gunicorn celery daphne python; do
  [ -e "$TARGET/bin/$bin" ] && echo "  $bin ok" || echo "  $bin MISSING (add the package to requirements.txt)"
done
echo "== versions =="; "$TARGET/bin/pip" list --format=freeze 2>/dev/null | grep -iE "^(Django|djangorestframework|crawl4ai|pypdf|pillow|torch|transformers|sentence-transformers|docling|lxml|urllib3|aiohttp|kubernetes|cryptography|PyJWT|Twisted|nltk|playwright|celery|gunicorn|daphne|channels)="
echo "== torch build =="; "$TARGET/bin/python" -c "import torch; print('torch', torch.__version__, 'cuda', torch.version.cuda)"
echo "== size =="; du -sh "$TARGET"
ln -sfn "$TARGET" venv-new
echo "[$(date -Is)] done: venv-new -> $TARGET"
