#!/bin/bash
# Build a fresh backend venv next to the live one from the new requirements.txt.
# The live venv is untouched; the swap happens separately once the functional
# check passes. Run detached: nohup bash /root/build_venv_new.sh > /root/build_venv_new.log 2>&1 < /dev/null &
set -o pipefail
cd /var/www/goldventure/backend || exit 1
echo "[$(date -Is)] start; commit $(git rev-parse --short HEAD)"
rm -rf venv-new
/usr/bin/python3 -m venv venv-new || { echo "venv create failed"; exit 1; }
venv-new/bin/pip install --upgrade pip wheel setuptools >/dev/null 2>&1 || { echo "pip upgrade failed"; exit 1; }
echo "[$(date -Is)] pip $(venv-new/bin/pip --version)"
venv-new/bin/pip install -r requirements.txt 2>&1 | grep -vE "^\s*$" | grep -viE "already satisfied" | tail -40
rc=${PIPESTATUS[0]}
echo "[$(date -Is)] pip install rc=$rc"
[ "$rc" -eq 0 ] || exit $rc
echo "== pip check =="; venv-new/bin/pip check 2>&1 | head -30
echo "== versions =="; venv-new/bin/pip list --format=freeze 2>/dev/null | grep -iE "^(Django|djangorestframework|crawl4ai|pypdf|pillow|torch|transformers|sentence-transformers|docling|lxml|urllib3|aiohttp|kubernetes|cryptography|PyJWT|Twisted|nltk|playwright|celery|gunicorn|daphne|channels)="
echo "== torch build =="; venv-new/bin/python -c "import torch; print('torch', torch.__version__, 'cuda', torch.version.cuda)"
echo "== size =="; du -sh venv-new
echo "[$(date -Is)] done"
