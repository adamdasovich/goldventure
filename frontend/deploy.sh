#!/usr/bin/env bash
#
# Deploy the Next.js frontend without taking the live site down while it builds.
#
# The problem this solves: `next start` serves out of .next, and `npm run build`
# rewrites that directory in place. For the two to four minutes a build takes,
# the running server hands out chunk URLs it is about to delete and then fails
# to require them — MODULE_NOT_FOUND, a 500 for every visitor, on every deploy.
#
# So: build into .next-build, then move it into place and restart. The live
# directory is untouched until the build has succeeded, and the only exposure is
# the pm2 restart itself, which is about a second.
#
# Usage, from /var/www/goldventure/frontend:
#     ./deploy.sh              # build, swap, restart, verify
#     ./deploy.sh --install    # same, but npm install first (package.json changed)
#
# Anything that goes wrong after the swap — a failed restart, a page or asset
# that is not a 200, an interrupted run — puts the previous build back and
# restarts. A broken deploy costs a restart rather than an outage.

set -euo pipefail

APP="goldventure-frontend"
SITE="https://juniorminingintelligence.com"
BUILD_DIR=".next-build"
LIVE_DIR=".next"
PREV_DIR=".next-previous"
LOCK_FILE="/tmp/goldventure-frontend-deploy.lock"

cd "$(dirname "$0")"

log() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }
fail() { printf '\n\033[31mFAILED: %s\033[0m\n' "$*" >&2; exit 1; }

# Wait for the site to answer after a restart. `next start` takes about a second
# to bind, so anything asked before that gets a 502 from nginx — including the
# rollback's own check, which is how a rollback could otherwise report success
# over a site that never came back up.
wait_for_site() {
  local attempts="${1:-30}"
  local i
  for ((i = 0; i < attempts; i++)); do
    sleep 1
    if curl -sf -o /dev/null "$SITE/"; then return 0; fi
  done
  return 1
}

# One deploy at a time. More than one agent works in this repo, and two runs
# overlapping would have each moving the other's directories mid-flight.
exec 9>"$LOCK_FILE"
flock -n 9 || fail "another deploy is already running (lock: $LOCK_FILE)"

SWAPPED=0
BUILD_LOG=""

cleanup() {
  [ -n "$BUILD_LOG" ] && rm -f "$BUILD_LOG"
  return 0
}

rollback() {
  local status=$?
  cleanup
  # Nothing swapped yet means the live build was never touched.
  [ "$SWAPPED" = "1" ] || exit "$status"

  if [ ! -d "$PREV_DIR" ]; then
    printf '\n\033[31mCannot roll back: %s is gone. The site is serving the new build.\033[0m\n' \
      "$PREV_DIR" >&2
    exit "$status"
  fi

  printf '\n\033[1m==> Rolling back to the previous build\033[0m\n'
  rm -rf "$LIVE_DIR"
  mv "$PREV_DIR" "$LIVE_DIR"
  # restart, not reload: a rolling reload would leave instances running the
  # build being rolled back for as long as the roll takes, and the reason we
  # are here is that that build is broken. Take them all down at once.
  pm2 restart "$APP" >/dev/null || true

  # Check the rollback, rather than announcing it. Returning while the site is
  # still down is how "rolled back" becomes a sentence nobody should trust.
  if wait_for_site 30; then
    printf '\033[31mRolled back — the previous build is live again and answering.\033[0m\n' >&2
  else
    printf '\033[31mROLLED BACK BUT THE SITE IS NOT ANSWERING. Check `pm2 logs %s` now.\033[0m\n' \
      "$APP" >&2
  fi
  exit "$status"
}

# ERR covers a failing command under set -e; INT/TERM cover someone pressing
# Ctrl+C between the swap and the verification, which would otherwise leave an
# unverified build serving.
trap rollback ERR INT TERM

if [ "${1:-}" = "--install" ]; then
  log "npm install"
  # Never --omit=optional here: Tailwind 4 compiles through lightningcss, whose
  # platform binary ships as an optional dependency, and dropping it breaks
  # every build with an error that points at globals.css.
  npm install
fi

# Start the build on fresh gunicorn workers. A build makes ~5k API calls,
# enough to push a worker past --max-requests mid-prerender; its recycle resets
# the connections in flight and fails a random company page with ECONNRESET
# ("API unreachable after retry"; three deploys on 2026-11-02 despite the fetch
# retry). The HUP reload replaces every worker with one whose quota is all
# ahead of it; 20 s lets them load the reranker before the first prerender.
# Not fatal: a build on old workers usually passes, and failing here would
# block every deploy on a gunicorn problem the build does not have.
#
# The reload also puts whatever backend code is checked out live in the web
# workers, so it is skipped while migrations are unapplied (or the check
# cannot run): code that expects a new table must not serve before `migrate`.
# A backend change still goes out by the backend steps (migrate, restart
# Celery, reload gunicorn), which this does not replace.
BACKEND_PY="../backend/venv/bin/python"
if command -v systemctl >/dev/null 2>&1 && systemctl is-active --quiet gunicorn; then
  if [ ! -x "$BACKEND_PY" ] || ! (cd ../backend && "$BACKEND_PY" manage.py migrate --check >/dev/null 2>&1); then
    printf '\033[33mUnapplied backend migrations (or the check could not run): not reloading gunicorn. Run the backend deploy steps first; building on the current workers.\033[0m\n' >&2
  else
    log "Reloading gunicorn so the build starts on fresh workers"
    if systemctl reload gunicorn; then
      sleep 20
    else
      printf '\033[33mgunicorn reload failed; building on the current workers\033[0m\n' >&2
    fi
  fi
fi

log "Building into $BUILD_DIR (live site still served from $LIVE_DIR)"
rm -rf "$BUILD_DIR"

# Log the build and show the tail afterwards, rather than piping npm into
# anything: piped, the pipeline's status is the last command's, so a failed
# build could look fine. This way npm's exit status is npm's alone. (Until
# Next 16.4 a `grep -v baseline-browser-mapping` sat here to hide a vendored
# browserslist warning; 16.4 no longer prints it.)
BUILD_LOG="$(mktemp)"
if ! NEXT_DIST_DIR="$BUILD_DIR" npm run build >"$BUILD_LOG" 2>&1; then
  tail -40 "$BUILD_LOG"
  fail "build failed — $LIVE_DIR untouched, site still serving the old build"
fi
tail -12 "$BUILD_LOG" || true

[ -f "$BUILD_DIR/BUILD_ID" ] || fail "no BUILD_ID in $BUILD_DIR — build produced nothing usable"

log "Swapping $BUILD_DIR into place"
rm -rf "$PREV_DIR"
mv "$LIVE_DIR" "$PREV_DIR"
mv "$BUILD_DIR" "$LIVE_DIR"
SWAPPED=1

# Carry the previous build's static assets across, without overwriting any of
# the new ones (-n). Chunk filenames are content-hashed, so the two sets barely
# overlap and the old files are simply extra.
#
# Two things need them. A page already open in someone's browser goes on asking
# for the chunks its HTML named, and during a rolling reload the instance not
# yet cycled is still serving that HTML — while the files it refers to have just
# been moved to $PREV_DIR. Without this, both get a 404 on a stylesheet and
# report it as a MIME type error, which is the confusing failure this repo has
# hit before.
if [ -d "$PREV_DIR/static" ]; then
  cp -rn "$PREV_DIR/static/." "$LIVE_DIR/static/" 2>/dev/null || true
fi

# Rolling reload, not restart: pm2 cycles the cluster's instances one at a time,
# so the other keeps answering. A restart takes every instance down together —
# measured at 4 consecutive 502s over ~0.87s, on every single deploy.
log "Reloading $APP (rolling, one instance at a time)"
pm2 reload "$APP" >/dev/null

# Not `fail`: that exits directly and the ERR trap never runs, which left a
# build that never came up serving with no rollback (audit 2026-10-24).
if ! wait_for_site 30; then
  printf '\n\033[31msite did not answer within 30s of the restart\033[0m\n' >&2
  false   # hands over to the rollback trap
fi

log "Verifying assets (a 200 on / proves nothing — chunks are what break)"
bad=""
for path in / /pricing /companies /open-financings /investor-tools; do
  page_status=$(curl -s -o /dev/null -w '%{http_code}' "$SITE$path")
  [ "$page_status" = "200" ] || bad="$bad\n  $page_status $path"
  assets=$(curl -s "$SITE$path" | grep -oE '/_next/static/[a-zA-Z0-9/._-]+\.(js|css)' | sort -u || true)
  # A page that references no chunks at all is a build that produced nothing
  # usable for it, which is exactly the failure this check exists to catch.
  [ -n "$assets" ] || bad="$bad\n  no /_next/static assets referenced by $path"
  while read -r asset; do
    [ -n "$asset" ] || continue
    asset_status=$(curl -s -o /dev/null -w '%{http_code}' "$SITE$asset")
    [ "$asset_status" = "200" ] || bad="$bad\n  $asset_status $asset"
  done <<< "$assets"
done

if [ -n "$bad" ]; then
  printf '\n\033[31mBroken after deploy:%b\033[0m\n' "$bad"
  false   # hands over to the rollback trap
fi

trap - ERR INT TERM
cleanup
# The numbers the API publishes must still match the database. Four count bugs
# shipped in one week and every one was a plausible wrong figure with no error.
# check_counts covers three of them: ?status=open returning all 297 financings
# when 21 were open, the homepage counting 1.9k scraped articles instead of
# 17.9k company releases, and a company list that would have kept serving
# soft-deleted rows. None broke a page, so none of the checks above catch them.
#
# It does NOT cover the fourth — "500+ companies" hardcoded in page copy against
# a database of 396. check_counts drives the API through Django's test client and
# never reads the frontend, so no assertion here can see a number typed into a
# component. That is deliberate rather than pending: several pages carry a
# legitimate "500+" about the TSXV market as a whole, so a check that scanned
# rendered copy for company-count claims would fire on true statements. It would
# cry wolf, and a check nobody trusts is worse than no check. Hardcoded copy
# stays a review problem.
#
# Deliberately NOT part of the rollback: a count mismatch means the copy is
# wrong, not that the build is broken. Rolling back would restore an older build
# carrying the same wrong numbers. So this warns loudly and leaves the deploy up.
log "Checking published counts against the database"
if ( cd ../backend && ./venv/bin/python manage.py check_counts ); then
  echo "  counts agree with the database"
else
  echo ""
  echo "WARNING: published counts no longer match the database."
  echo "  The deploy stands - this is a copy/data problem, not a broken build."
  echo "  Run: cd backend && ./venv/bin/python manage.py check_counts"
fi

# The AI assistant does not read the guide pages directly: it searches a copy
# that `import_guides` makes from the rendered live site (Guide table +
# guide_chunks in ChromaDB). The new build is live by this point, so fetching
# now captures whatever this deploy changed. Unchanged guides are skipped by
# content hash, so on most deploys this is 14 fetches and no embedding.
#
# Not part of the rollback either: a failed refresh leaves the assistant
# quoting yesterday's guide text, which is stale, not broken. Celery beat
# retries nightly (import-guides-daily).
log "Refreshing the assistant's copy of the guides"
if ( cd ../backend && ./venv/bin/python manage.py import_guides 2>&1 | grep -v -i warning ); then
  echo "  guides refreshed"
else
  echo ""
  echo "WARNING: the assistant's guide copy was not refreshed."
  echo "  The deploy stands - the assistant keeps the previous guide text until"
  echo "  the nightly import-guides-daily task, or run:"
  echo "  cd backend && ./venv/bin/python manage.py import_guides"
fi

# Every internal link on the pages a person wrote (guides, hubs, tool pages,
# reports, published answers, the static pages), asked for once each:
# core/link_check.py. On 2026-12-09 four glossary links typed into two new
# guides answered 404 for two hours and nothing above read a page's links.
# About a minute (158 pages and 436 links took 51 s that day).
#
# Not part of the rollback: a dead link is a fault in a page's source (or a
# company taken off the site), and the previous build carries the same link.
log "Reading the links on the site's own pages"
if ( cd ../backend && ./venv/bin/python manage.py check_page_links --max-seconds 300 --no-redirects ); then
  echo "  every link asked for answered"
else
  echo ""
  echo "WARNING: a link on one of the site's own pages does not answer (listed above)."
  echo "  The deploy stands - fix the link in the page's source and deploy again."
  echo "  Re-read one page: cd backend && ./venv/bin/python manage.py check_page_links /the/page"
fi

log "Deployed. Every page and asset checked returned 200."
echo "Previous build kept at $PREV_DIR until the next deploy."
pm2 list | grep "$APP" || true
