# GoldVenture Platform - Claude Context Guide

## Project Overview

**GoldVenture Platform** (aka Junior Mining Intelligence) - mining investment platform aggregating junior mining company data, AI research tools, financing tracking, and a property exchange marketplace.

**Live URL:** https://juniorminingintelligence.com

### Servers (DigitalOcean)

| Server         | IP                  | Purpose                                                            |
| -------------- | ------------------- | ------------------------------------------------------------------ |
| **Main (CPU)** | 137.184.168.166     | Django, Celery, PostgreSQL, ChromaDB, GPU Orchestrator             |
| **GPU Worker** | Dynamic (on-demand) | Docling PDF processing (~$1.57/hr, auto-destroyed after 5min idle) |

**User Timezone:** EST (UTC-5)

**Cloud Firewall** `goldventure-main` (DigitalOcean, created 2026-10-23, id
`921636e2-f4bd-46cf-a529-8da52cfc1317`) is attached to the main droplet:
inbound tcp 22/80/443 and ICMP from anywhere, tcp 5432 only from the tor1
default VPC `10.118.0.0/20`, everything else dropped at DO's edge (3000, 8000,
8001, 8002, 6379 are loopback-only behind nginx anyway). The GPU worker reaches
PostgreSQL over the VPC (`MAIN_SERVER_PRIVATE_IP`, default `10.118.0.3`, in
`gpu_orchestrator.py`); a GPU droplet created without `vpc_uuid` lands in that
VPC because it is the region default. A new service port or a new source for
5432 is a firewall edit in the DO console (Networking → Firewalls), not a
`pg_hba.conf` line. Script that built it: `backend/deploy/create_firewall.py`
(needs a token with firewall scope in `/root/.do_firewall_token`; the
orchestrator's token is droplet-only and gets 403).

---

## Backlog

Open items live in `BACKLOG.md` at the repo root. It is the single list --
ideas do not go on paper and do not become a new `*_PLAN.md` file.

- **"add to backlog: X"** -> append ONE line under the right section with
  today's date in an HTML comment. Do not reorder, re-word or tidy anything
  else in the file.
- **"what's next" / "what's open"** -> read `BACKLOG.md` and answer from it
  rather than from the conversation.
- **When work finishes** -> move its line to `## Done` under the current
  month and flip the marker to `[x]`. Keep roughly 90 days there, then
  delete; git history is the archive.
- **Markers:** `[ ]` not started, `[>]` in progress, `[?]` waiting on someone
  else, `[~]` parked, `[x]` done. Order within a section is the priority.
- At the start of a session that begins with open-ended work, read it
  unprompted so nothing already captured gets rebuilt or forgotten.

---

## Deployment

### Backend (Django / Celery / Gunicorn)

```bash
# 1. Push locally
git add -A && git commit -m "Description" && git push

# 2. Deploy to server
ssh root@137.184.168.166
cd /var/www/goldventure && git pull

# 3. Apply migrations BEFORE any worker sees the new code. A recycled
#    gunicorn worker imports the pulled tree on its own; if the code expects
#    a table that does not exist yet, every request touching it 500s.
#    EXCEPTION: a migration that adds or redefines a GENERATED column
#    (NewsRelease.search_vector, 0125) runs AFTER steps 4-5. Old code
#    names the column in its INSERTs, which a generated column rejects;
#    new code never names it and works on the old schema.
cd backend && venv/bin/python manage.py migrate --no-input && cd ..

# 4. Restart services (if backend changes) — THREE workers, not one, and
#    only when nothing is due or running: the script refuses while a beat
#    entry fired in the last 2 min or fires in the next 5 (Toronto clock),
#    or a worker runs, holds or keeps a countdown task, naming each; wait
#    and run it again. --check only checks; --force restarts regardless.
bash backend/deploy/safe_celery_restart.sh

# 5. Reload Gunicorn (zero-downtime, picks up new code)
systemctl reload gunicorn
```

> **Dependency changes (requirements.txt) do not go into the live venv.** A
> gunicorn worker recycled by `--max-requests` mid-`pip install` imports a
> half-upgraded tree. Build a fresh venv beside the live one and swap:
>
> ```bash
> cd /var/www/goldventure/backend
> nohup bash deploy/build_venv_new.sh > /root/build_venv_new.log 2>&1 &   # builds venv-<stamp>, leaves venv-new -> it, ~5 min
> venv-new/bin/python deploy/import_coverage.py    # every module backend/ imports resolves
> venv-new/bin/python deploy/functional_check.py   # read-only: ORM, DRF, JWT, reranker scores, RAG, crawl4ai, PDFs
> bash deploy/swap_venv.sh                         # preflight binaries, migrate, flip the `venv` symlink, restart, health
> bash deploy/swap_venv.sh rollback                # flips back to venv-prev
> ```
>
> `venv` is a **symlink** to a dated `venv-<stamp>` directory (first swap after
> 2026-10-23 converts a real directory in place). A venv's console scripts bake
> their directory into the shebang, so a venv can never be renamed or moved:
> the first swap did exactly that and systemd failed every unit with
> `203/EXEC ... No such file or directory` for three minutes. Second trap from
> the same day: `gunicorn` is exec'd by systemd, never imported, so the import
> scan cannot notice it missing; it stays pinned in requirements.txt and the
> swap preflight checks gunicorn/celery/daphne exist.
>
> `requirements.txt` is **exact pins throughout** (2026-10-23), including the
> transitive packages pip-audit flagged: floors made pip backtrack through the
> docling / chromadb / pyOpenSSL trees until it gave up. Verify a change with
> `pip install --dry-run -r requirements.txt` before pushing it. torch comes
> from PyTorch's CPU index (the `--extra-index-url` line); the droplet has no GPU,
> and the CPU wheels took the venv from 8.4 GB to 2.9 GB.
>
> **Every other package is pinned in `backend/requirements-lock.txt`**
> (2026-11-29). requirements.txt names the 84 packages the code imports; the
> other ~167 of the live venv (kombu, billiard, amqp, openai, onnxruntime,
> langchain-core ...) a fresh build took at their newest release
> (2026-11-28), and a `--dry-run` against the live venv does not show that (it
> keeps what is installed). The lock is the live venv's `pip freeze --all`
> less pip, setuptools and wheel, and `build_venv_new.sh` passes it as `-c`
> (a caller's own `PIP_CONSTRAINT` replaces it). A bump changes the version in
> both files, or only in the lock for a package requirements.txt does not
> name; a pin there that disagrees with requirements.txt fails the build.
> After a swap, regenerate it from the venv that went live (keep the header):
>
> ```bash
> venv/bin/pip freeze --all | grep -v -E '^(pip|setuptools|wheel)==' > /tmp/freeze.txt   # then replace the lock's body
> diff <(venv/bin/pip freeze --all | grep -v -E '^(pip|setuptools|wheel)==' | sort) <(grep -v '^#' requirements-lock.txt | sort)   # empty when in step
> ```
>
> `chromadb.service` (`venv/bin/chroma run`) is not in `swap_venv.sh`'s restart
> list and keeps running from the venv it started in: restart it after a swap
> (`systemctl restart chromadb`; heartbeat in 3 s on 2026-11-28, collection
> counts unchanged) before deleting the old directory.

> **NOTE:** `backend/gunicorn.conf.py` (auto-discovered via the unit's
> WorkingDirectory; holds the RAG-warmup `post_worker_init` hook) is only
> re-read by a full `systemctl restart gunicorn` — HUP reload keeps the config
> gunicorn parsed at startup. Code changes: reload. `gunicorn.conf.py`
> changes: restart.

### Frontend (Next.js — pm2)

The Next.js app runs under **pm2** as process `goldventure-frontend` (`next start`).
A rebuild is required for any frontend change — `next start` serves the built
output, so editing source without `npm run build` has no effect.

Node is **22 LTS** from the NodeSource apt repo (`/etc/apt/sources.list.d/nodesource.list`,
moved from `node_20.x` on 2026-10-23 when Node 20 was six months past end-of-life).
After any Node upgrade run `pm2 update` so the daemon itself runs on the new
binary, then **check `pm2 ls` and the site at once**: on 2026-10-23 the restarted
daemon came back with only the `pm2-logrotate` module and the site returned 502
until `pm2 resurrect` restored the saved process list (~1 min). Do the upgrade
with `pm2 save` fresh and `pm2 resurrect` ready.

```bash
# After git pull on the server:
cd /var/www/goldventure/frontend
./deploy.sh                 # ~2-4 min
./deploy.sh --install       # same, but npm install first (package.json changed)

# Useful:
pm2 list                            # status / restart count
pm2 logs goldventure-frontend       # tail logs (check after a deploy)
```

> **NOTE:** A change under `frontend/public/` (an image, a favicon) needs no
> rebuild — `next start` serves that folder from disk, so `git pull` alone
> puts the file live. But a page that loads the image through `next/image`
> serves the optimiser's cached output from `.next/cache/images`, kept for the
> seven days nginx declares on images; on 2026-09-18 a replaced mascot PNG
> stayed old through every hard refresh. The server's git `post-merge` hook
> (`frontend/deploy/post-merge-hook.sh`, symlinked into `.git/hooks`) clears
> that directory whenever a pull touches `frontend/public/`. If the hook is
> missing — a fresh clone — reinstall it with the `ln -sf` line at the top of
> the script.

The app runs in **pm2 cluster mode with two instances**, so `deploy.sh` can use
`pm2 reload` and cycle them one at a time — the other keeps answering, and a
deploy costs no downtime at all. A single fork-mode process had to be restarted
outright, which measured 4 consecutive 502s over ~0.87s on every deploy. The
second instance costs about 190MB resident. The pm2 config is `ecosystem.config.js` at the repo root, deployed by `git
pull` to `/var/www/goldventure/ecosystem.config.js`. It must point `script` at
`./node_modules/next/dist/bin/next` rather than npm — pm2 cannot cluster a shell
wrapper, npm being a shell script that owns no listening socket. Its `args` is
`start -H 127.0.0.1`: the droplet has no host firewall, and without the flag
`next start` binds every interface, so port 3000 answered the internet directly
until 2026-10-23. nginx proxies to `127.0.0.1:3000` to match (not `localhost`,
which also resolves to `::1`). Keep the two in step.

> **A cached page after a data fix (2026-11-28).** Each instance keeps its
> own ISR copy and `revalidatePath` reaches only the instance that ran it.
> `manage.py revalidate_pages --company ID [--path P]` (as the service user)
> posts the company's profile and news-archive addresses, `/news/[commodity]`
> and `/news` to `frontend/app/internal/revalidate/route.ts` at
> 127.0.0.1:3000, a new connection each time until both instances have
> confirmed (`core/frontend_cache.py`). The route needs `REVALIDATE_SECRET`
> (the same value in `backend/.env` and `frontend/.env.production.local`,
> the latter mode 600 since 2026-11-29: pm2 runs as root)
> and refuses anything carrying `X-Real-IP`, which nginx sets; not
> `X-Forwarded-For`, which Next adds to every request itself. Run it after
> deleting or re-dating a company's releases. Since 2026-11-29 these do it
> themselves through `frontend_cache.revalidate_companies(ids)`: the release
> admin (a hand edit of date, headline, address or company, and every
> delete, after the commit), the held-item Allow action, and the --apply of
> `audit_junk_releases`, `merge_duplicate_releases`,
> `repair_release_titles_dates` and `resync_company_releases`, each printing
> one line from `summary()`. A one-off repair script calls it after its
> --apply (`_release_backup.py`'s docstring has the two lines).
>
> **Editing that file is not picked up by a deploy.** `deploy.sh` runs
> `pm2 reload goldventure-frontend`, which reloads the _running_ process using
> the config pm2 already has in memory. After changing `ecosystem.config.js`,
> apply it explicitly:
>
> ```bash
> cd /var/www/goldventure
> pm2 delete goldventure-frontend      # required for instances / exec_mode changes
> pm2 start ecosystem.config.js
> pm2 save                             # or a reboot reverts to the last saved list
> ```
>
> `pm2 save` matters: `pm2-root.service` restores the **saved** process list on
> boot, not the file.

`deploy.sh` builds into `.next-build`, and only once that succeeds does it move
the directory into place and reload pm2. It also copies the previous build's
`static/` across without overwriting (chunk names are content-hashed, so they
barely overlap), which keeps pages already open in a browser — and the instance
not yet cycled — from 404ing on chunks that just moved. It then checks every `/_next/static/`
asset on five pages and, if any is not a 200, **puts the previous build back and
restarts**. A failed deploy costs a restart rather than an outage.

Before the build, `deploy.sh` runs `systemctl reload gunicorn` and waits 20 s
(since 2026-11-04): a build makes ~5k API calls, and a worker recycled by
`--max-requests` mid-prerender failed three deploys on 2026-11-02 with
ECONNRESET on a random company page. The reload also puts the checked-out
backend code live in the web workers, so it is **skipped while
`manage.py migrate --check` reports unapplied migrations** (or cannot run),
with a yellow warning; the build then runs on the current workers. It does
not replace the backend deploy steps: migrate, restart Celery, reload
gunicorn as above.

> **Do not go back to `npm run build` in place.** `next start` serves out of
> `.next`, and building into that same directory rewrites it underneath the
> running server: for the whole 2-4 minutes, live requests get chunk URLs the
> server is about to delete and then `MODULE_NOT_FOUND` when it tries to load
> them — a 500 for every visitor, on every deploy. On 2026-08-31 that put
> ~15,000 lines into the pm2 error log across six deploys before anyone looked.
> `next.config.ts` reads `NEXT_DIST_DIR` for exactly this; unset — which is how
> `next start` and `next dev` run — it is `.next`.

> **NOTE (historical, now handled):** this stale-chunk trap is why
> `rm -rf .next/cache` used to be mandatory. `deploy.sh` builds into a fresh
> `.next-build` every time, so there is no cache left to go stale — but the
> failure mode is worth keeping, because it returns the moment anyone builds
> in place again. Next reuses
> prerendered HTML from that directory across builds, and it can serve pages
> referencing CSS/JS chunk hashes from an **earlier** build. Those chunks no
> longer exist, so the browser gets a 404 with an HTML body and reports
> `Refused to apply style ... because its MIME type` — the page returns **200
> with broken styling and dead client JS**. It happened on 2026-08-28: the
> homepage served a missing stylesheet and a missing script, `MetalsTicker`
> rendered nothing, and the only outward symptom was that a component silently
> disappeared. Deleting `.next/cache` (NOT `.next` itself, which the running
> `next start` is serving) and rebuilding fixes it.
>
> Because a broken page still returns 200, `curl -o /dev/null -w '%{http_code}'`
> on `/` proves nothing. Run the asset loop above, or load the page in a real
> browser and check for console errors.

> **NOTE (local builds only):** deleting a route makes the next **local**
> `next build` fail with a type error naming the route you just removed:
>
> ```
> Type error: Type 'Route' does not satisfy the constraint 'LayoutRoutes'.
>     Type '"/financial-hub/private-placements-guide"' is not assignable to type 'LayoutRoutes'.
> ```
>
> Next's typed-routes definitions live in the dist directory and are not
> regenerated from scratch, so they still name the deleted route. `rm -rf .next`
> and rebuild — `.next/cache` alone is not enough here, the types sit outside
> it. Hit on 2026-08-31 removing `/financial-hub/private-placements-guide`.
>
> `deploy.sh` is NOT immune, despite building into a fresh `.next-build`:
> `tsconfig.json` includes `.next/types/**` as well as `.next-build/types/**`,
> and `.next` on the server is the _running_ build, whose types still name the
> old route. The deploy then fails at "Running TypeScript" (site untouched,
> still serving the old build). Hit on 2026-09-14 moving `[id]/page.tsx` into
> a `(profile)` route group. Fix on the server, then re-run the deploy:
>
> ```bash
> rm -rf /var/www/goldventure/frontend/.next/types   # runtime never reads these
> ./deploy.sh
> ```

> **NOTE (historical):** on Next 16.0.x every build printed an unsuppressable
> `[baseline-browser-mapping] The data in this module is over two months old`
> warning from Next's vendored browserslist, and `deploy.sh` filtered it with
> `grep -v`. Next 16.4.2 (2026-10-23) no longer prints it and the filter is
> gone. If a future Next brings it back, filter the saved log file as the
> script does now, never pipe `npm run build` itself: the pipeline's status
> would be the filter's and a broken build would look like it succeeded.

> **NOTE:** `npm run test:mobile` (Playwright, `frontend/tests/mobile/`) guards
> the mobile layout at 320/375/390 and 667x375 landscape — viewport overflow,
> the nav trigger, the auth dialogs, and touch-target sizes.
> Against a deploy: `BASE_URL=https://juniorminingintelligence.com npm run test:mobile`.
> It uses the locally installed Chrome, so there is no browser download.
> Read `frontend/tests/mobile/README.md` before changing it — in particular,
> `scrollWidth` does **not** detect overflow on this site, because the
> `overflow-x: clip` guard on `body` in `globals.css` suppresses it. That is how
> a 660px-wide row on `/metals` survived a full static review and three deploys.

> **CRITICAL:** NEVER pass `--omit=optional` (or `--no-optional`) to npm here.
> Tailwind 4 compiles CSS through `lightningcss`, whose platform binary
> (`node_modules/lightningcss/lightningcss.linux-x64-gnu.node`) ships as an
> **optional** dependency. Omitting it deletes the binary and every build then
> dies with `Cannot find module '../lightningcss.linux-x64-gnu.node'` while
> pointing at `app/globals.css`, which reads like a CSS problem and is not.
> Recovery is a plain `npm install` on the server, then rebuild. This took the
> site down for ~5 minutes on 2026-08-24. Use plain `npm install`; if you want a
> clean tree use `npm ci` with no flags.
>
> **CRITICAL:** Gate the pm2 restart on the build's exit code. Chain them with
> `&&` — never two separate lines, never `;`. `next start` serves `.next/`, so
> restarting after a failed build swaps a working process for one with no valid
> build, and every route returns **502**. Watch for the subtler version of this:
> in `npm run build ...; echo "done" && pm2 restart` the restart is gated on the
> `echo`, not on the build. That is what caused the 2026-08-24 outage.
>
> **CRITICAL:** Server path is `/var/www/goldventure` (NOT `/var/www/goldventure-platform`). Always deploy immediately after pushing — don't wait for the user to notice.
>
> **CRITICAL:** Gunicorn is managed by systemd (`/etc/systemd/system/gunicorn.service`). NEVER use `pkill -f gunicorn` + `gunicorn --daemon` — this creates duplicate processes because systemd auto-restarts the killed process (`Restart=always`). Use `systemctl reload gunicorn` for normal deploys: the unit defines `ExecReload=/bin/kill -s HUP $MAINPID`, so the master survives and gracefully cycles workers (zero downtime), and each worker re-imports the new code. Use `systemctl restart gunicorn` only when the master itself must restart (e.g. changed `ExecStart` args or env vars).
>
> **NOTE:** Zero-downtime reload works because `ExecStart` does NOT use `--preload`. If `--preload` is ever added, HUP no longer picks up code changes — a full `restart` would be required again.
>
> **NOTE:** Since 2026-10-31 gunicorn, daphne and the four Celery units run as
> the unprivileged `goldventure` user (home `/var/lib/goldventure`, which holds
> the Playwright browsers, the Hugging Face cache, crawl4ai's profile and the
> bytecode cache); `deploy/setup-service-user.sh` creates it, copies the caches
> from root's, and chowns `media/`, `data_backups/`, beat's schedule file
> (moved to `/var/lib/goldventure/celerybeat-schedule`),
> `.env` (640, group goldventure), `/etc/goldventure` with the GA4 key in it
> (750, group goldventure; until 2026-12-12 it stayed root:root 700 and every
> GA4 read from a service failed: six Friday reports and a media-kit month)
> and the `/var/log` files. Since 2026-11-29
> `chromadb.service` runs as the same user too, on 127.0.0.1:8002 only (it was
> root on 0.0.0.0; chromadb 1.3.7 has unfixed pre-auth advisories and every
> client is on the box): canonical unit `backend/deploy/chromadb.service`, the
> script chowns `chroma_db/`; its LimitNOFILE drop-in stays in
> `/etc/systemd/system/chromadb.service.d/`. The GPU
> orchestrator and pm2 stay root. A `manage.py` run as root that writes under
> `media/` or `data_backups/` leaves root-owned files the services cannot
> touch: run such commands as `runuser -u goldventure -- venv/bin/python
manage.py ...` or chown afterwards. Code stays root-owned on purpose.
>
> **NOTE:** `backend/deploy/gunicorn.service` is the canonical unit file
> (tracked since 2026-09-16, when it went to 3 workers and
> `--max-requests 5000`). Edit it there, commit, then on the server:
> `cp backend/deploy/gunicorn.service /etc/systemd/system/ && systemctl daemon-reload && systemctl restart gunicorn`.
> Never edit `/etc/systemd/system/gunicorn.service` directly. `MemoryMax`
> must move with `--workers`: each worker is ~1 GB at birth.

### nginx

`nginx/` in the repo is the **canonical** configuration (reconciled from the
live server 2026-09-06 — four divergent root-level copies were deleted then).
Edit there, commit, then on the server: `cp` into `/etc/nginx/` per
`nginx/README.md`, `nginx -t`, `systemctl reload nginx`. Never edit
`/etc/nginx/` directly — that is how the repo and the server drifted apart in
the first place. The `/admin/` location split (Django-admin URLs vs Next.js
`/admin/*` pages) is load-bearing; see the README before touching it. The
security headers (HSTS, `X-Frame-Options: DENY`, `Referrer-Policy`, nosniff)
are set in nginx for both hosts since 2026-10-24, not in `next.config.ts`
(the deprecated `X-XSS-Protection` was dropped on 2026-10-31);
both `/ws/` locations have `access_log off` because older clients still put
the JWT in the URL.

**jmi.rocks (2026-12-01)** is a short alias: the last two server blocks of
`nginx/goldventure-redirect.conf` answer `jmi.rocks` and `www.jmi.rocks`, on
80 and 443, with one 301 to the main site, path and query kept. Its own
certificate (cert name `jmi.rocks`, both names, to 2027-03-01) renews with
the others; DNS is at GoDaddy (`@` A to the droplet, `www` CNAME to the apex,
which must stay while the certificate names it). No HSTS on the alias on
purpose. Since 2026-12-04 both blocks also write
`/var/log/jmi-rocks.access.log` (outside `/var/log/nginx`, whose rule keeps
14 days; `backend/deploy/logrotate-goldventure` keeps this one a year): the
one count of visits through the alias, crawlers and X's card fetch
included. `nginx/README.md` has the rest.

Django sits behind `upstream django_backend` (since 2026-11-30): gunicorn's
two loopback addresses, both `max_fails=0`. A gunicorn reload or a worker's
max-requests recycle can still drop a connection an exiting worker had
accepted ("recv() failed (104: Connection reset by peer) while reading
response header from upstream" in error.log); nginx retries the GET on the
other address. Until then the locations named `localhost:8000`, the
defaults marked an address down for 10 s after one reset, and with both down
nginx answered "no live upstreams": 7 requests got a 502 in five seconds that
day. Load test after the change: 8 clients for 32 s across two reloads, 405
of 405 answered 200 with three resets in error.log. POST is not retried, so a
dropped POST still 502s.

**Country block (2026-11-26, the owner's decision):** China, Russia and
Singapore are answered 444 on both hosts; Brazil was a fourth until the
owner released it for the whole site on 2026-12-04 (it came up when the
index chart's embed was a broken picture for a reader in a blocked
country). GA4, 28 days before the block: China 437 sessions
with 7 engaged at 1.5 s, Singapore 593 / 26, Brazil 106 / 12, Russia 43 / 5;
in 7 days of logs about 98,000 requests (18% of all) and no sign-in.
`backend/deploy/build_country_blocklist.py` (stdlib, run as root; a dry run
without `--apply`) downloads DB-IP's free monthly country table and writes
`/etc/nginx/snippets/country-ranges.conf`, a `geo $blocked_country` of ~29,000
IPv4 ranges that is not in the repo; `/etc/cron.d/goldventure-country-blocklist`
rebuilds it on the 2nd. `COUNTRIES` in the script is the list; `ALLOW` keeps
Meta's and LinkedIn's Singapore networks open (link previews are fetched from
there). Since 2026-12-11 (a62e8a58) every build also cuts out the ranges
the search and AI crawlers' operators publish (`CRAWLER_RANGE_LISTS`:
OpenAI's ChatGPT-User, OAI-SearchBot and GPTBot, Google's four lists,
Bingbot, Perplexity's two, Applebot; 1,603 prefixes that day): the block
had refused 157 ChatGPT-User fetches in 14 days from 9.129.48.x, inside
OpenAI's 9.129.0.0/16, which DB-IP places in Singapore. A list that does
not load, holds no IPv4 prefix or names a network wider than /12 refuses
the build, and the installed file stays. The table is geolocation, not GA4's: a cloud range it places elsewhere
still shows in GA4 and goes into `bot-ranges.conf` by range. The crawler
behind Brazil and Russia (Windows Chrome at 1280x1200, one page) rides
residential proxies and also exits through Mexico, Argentina, Vietnam,
Pakistan, Morocco, Colombia, Ukraine and Turkey: a country block does not end
it. Before adding a country, replay the logs against the built file
(`--write PATH`) and read which named clients (Googlebot, Stripe, the
preview fetchers) have an address on it.

### Bing: IndexNow and meta descriptions (2026-12-08)

Bing sends about as many clicks as Google (748 in the three months to
2026-12-08, against Google's 718 in the 90 days to 2026-11-17).

- **IndexNow sweep** (`core/tasks_indexnow.py`, `core/social/indexnow.py`):
  hourly at :35 (the owner's choice) it reads the live sitemap (an index of per-template sitemaps since
  2026-12-11, followed through `core/sitemap_read.py`) and sends
  IndexNow every address it has never sent or whose `<lastmod>` differs from
  the one it last sent, in one POST. The sitemap's lastmod is the change
  record (a profile and its news archive carry the newest release's date, an
  insider page its last filing, published pieces their publish time, static
  pages `lib/routeLastModified.ts`), so a page whose content changes without
  its lastmod moving is not sent: keep lastmod honest. The record of what was
  sent is the cache key `indexnow:sitemap-sent:v1` (Redis, no expiry); lost,
  the next run sends the whole sitemap once. A refusal (429) records nothing
  and the next hour sends the same addresses. `manage.py indexnow_submit
--changes` is the dry run (`--apply` sends, `--seed` records without
  sending); `INDEXNOW_SITEMAP_SWEEP=0` in `.env` stops it. Until then
  IndexNow heard of the weekly report's four pages only (that ping stays).
  Tests: `core/tests_indexnow.py`.
- **Descriptions**: Bing reported "meta descriptions on many pages are too
  short" and publishes no threshold; `frontend/lib/metaDescription.ts`
  (`fitDescription`) adds the page's own sentences to a lead while it is
  under 120 characters and the next still fits under 160. Used by glossary
  terms (median 106 before), service firms and categories, insider pages;
  a company profile without projects takes a longer tail, a project page
  keeps as many of its "filed under it here" counts as fit, then the compact
  "On file here: ..." form, and a company news archive adds its "That
  includes ..." sentence, else "Each headline links to the original
  release." or "Newest first." (read in full that day as bingbot: 50 of 407
  archives at 89 to 119, 18 of 658 project pages at 115 to 119; profiles
  130 to 160). The groups the first checks sampled were read in full the
  same day (806 insider pages, 67 service firms, 108 glossary terms): an
  insider page leaves a bracket in the filer's name out of its title and
  description when the whole would not fit (one page, 117 and 186), a
  service firm says how many of its own posts the page lists, and three
  firms with nothing on file but a name and a category stay under 120.
  Tests:
  `tests/unit/metaDescription.test.mjs`. The other side the same day: 113
  of 308 pages checked ran over 160 (the financing roundups at 215 to 223,
  guides to 216, /platform 293). The templates drop their last clause or a
  company name where the whole would pass 160 (`fitDescription`'s
  alternatives: roundups, /news and its commodity pages, commodity company
  pages, insider pages, index pages, weekly reports), and 43 hand-written
  descriptions were cut to 120-160 keeping their points. A new description
  goes in that band; measure it as bingbot (Next streams a slow page's
  metadata into the body for other user agents). Titles: at most 70
  (`TITLE_MAX`); a published answer's is its question cut at a word
  (`cutAtWord`) plus " · Ask Socrates" with no site name (23 of 26 ran 73 to
  163 and lost "Ask Socrates" off the results page; the h1 keeps the whole
  question), an insider page's drops the company's legal form, then the
  company (`withoutLegalForm`), a project page's (`projectTitle`) drops the
  ticker, then the name's bracketed part, then the company, and last cuts the
  name at a word (two of 658 ran 76 and 93: the name alone had no limit;
  profiles, 409, and news archives, 407, were all within 70).
- **Bing's own numbers** (`core/bing_webmaster.py`, `manage.py
bing_webmaster [--days N] [--top N] [--section traffic,queries,pages,crawl,
issues,links,feeds] [--json FILE]`): read-only, nothing sent to Bing or
  stored. GET `ssl.bing.com/webmaster/api.svc/json/<Method>` with the key
  as `apikey` (Microsoft's protocols page, 2026-12-08; the legacy SOAP and
  POX forms were retired 2026-08-31 and no REST address was found, so a
  refusal is printed with its status and body). The key is
  `BING_WEBMASTER_API_KEY` in the server `.env` (Webmaster Tools, Settings
  → API Access); it rides in the query string, so no error message carries
  a request's URL. Queries and pages are Bing's weekly rows summed over the
  window. Tests: `core/tests_bing_webmaster.py`. First run 2026-12-08 (90
  days): the JSON form answered; 721 clicks, 32,400 impressions, guides the
  top pages (gold grade 124 clicks), 0 crawl issues, 0 incoming links, two
  sitemaps (the apex's and a harmless www copy). Crawl stats'
  `BlockedByRobotsTxt` and `InIndex` are running totals, not per day:
  blocked sat at 27 (each weekly report's "Print view" link into `/api/`)
  until the `/ask-socrates?q=` Disallow of 2026-11-29, and has risen since
  as Bing re-crawls pages carrying chips (187 on 2026-12-07). Expected and
  left as is (the owner, 2026-12-08); `rel="nofollow"` on the chips would
  only lower the count. The Monday quality mail carries a "Bing, past 7
  days" block from 2026-12-14 (`weekly_summary` / `render_lines`, three
  reads: clicks and impressions against the week before, pages in the
  index then and now, the top pages), fenced in `quality_stats`; a refusal
  is printed in the mail, no key leaves the block out.
- **Socrates for crawlers**: `/ask-socrates`'s server HTML (the Suspense
  fallback, which is what a crawler reads) lists `CAPABILITY_SECTIONS` from
  `lib/socratesCapabilities.ts` as "What he can do", and its WebApplication
  JSON-LD carries them as `featureList`; that list was only in the pop-up.
  Keep the file in step with the tools, as its docstring says, and move
  `"/ask-socrates"` in `routeLastModified.ts` when the list changes.

---

## Architecture

```
goldventure-platform/
├── backend/                    # Django REST API + Celery
│   ├── config/                 # Settings, celery config
│   ├── core/                   # Main app
│   │   ├── models/            # ~115 models split into 15 domain files
│   │   ├── views/             # ViewSets split into 48 domain files
│   │   ├── serializers/       # DRF serializers split into 11 domain files
│   │   ├── tasks.py           # Celery tasks (~4,900 lines; domain tasks in tasks_*.py)
│   │   └── urls.py            # 150+ routes
│   ├── mcp_servers/           # Scrapers & processors
│   │   ├── website_crawler.py # Company news scraping (109KB)
│   │   ├── company_scraper.py # Company profile scraping (140KB)
│   │   ├── news_scraper.py    # Industry news
│   │   └── rag_utils.py       # ChromaDB vector search
│   ├── gpu_orchestrator.py    # On-demand GPU management
│   └── gpu_worker.py          # GPU document processing
└── frontend/                   # Next.js React application
```

---

## CRITICAL: Two Scraping Systems

| Function                   | File                 | Purpose                             | Strategies                                                                                 |
| -------------------------- | -------------------- | ----------------------------------- | ------------------------------------------------------------------------------------------ |
| `crawl_news_releases()`    | `website_crawler.py` | **Company news** (comprehensive)    | NEWS-ENTRY, G2, WP-BLOCK, ELEMENTOR, UIKIT, ITEM, LINK, ASPX, WIX-\*, JOOMLA, STRAPI, etc. |
| `scrape_company_website()` | `company_scraper.py` | **Profile scraping** (limited news) | Basic article selectors only                                                               |

**Rules:**

- For company news: use `scrape_company_news_task` → `crawl_news_releases()`
- Onboarding uses the LIMITED scraper — manually trigger `/api/companies/{id}/scrape-news/` if news is missing
- Company news = press releases ONLY. Media coverage (Mining.com, Northern Miner, etc.) belongs in `NewsArticle` table (homepage). Blocked by `is_news_article_url()` in website_crawler.py
- Homepage news = `scrape_mining_news_task` (separate system)
- Homepage sources (2026-11-29, `mcp_servers/news_scraper.py`): The
  Northern Miner is read in the browser; a `NewsSource` whose url is a
  feed (`/feed/`, `/rss...`, `.rss`, `.xml`), or whose host is in
  `SOURCE_FEEDS`, is read from the feed. Mining.com's CloudFront answers
  the droplet 403 on every address, feed included (nothing stored from
  2026-03-21 to 2026-11-29): its feed goes through the egress proxy
  (`PROXIED_SOURCE_HOSTS`, Chrome user agent; a bare one is refused there
  too). Resource World and North of 60 Mining News were added by feed url
  that day. North of 60's feed also lists its site's own pages (its Events
  Calendar showed on the homepage as a story): a feed item outside the
  path `SOURCE_STORY_PATHS` gives its host (`/story/`) is left out
  (2026-11-30). Its stories are open to a reader with no session, and an
  address's date is the weekly issue's, the feed's the story's own. Feed items are stored on their Toronto day at midnight, like
  the card scraper's, or one source fills the homepage's 5 slots; the
  list endpoint (`news_articles_list`) then gives each source a turn
  within a day, since a day's rows all tie on the date. A second copy
  of a story visible within 4 days is stored hidden (`HeadlineIndex`;
  mining.com, TNM and Canadian Mining Journal share stories): the same
  headline from any source, or from another source a rare-word-weighted
  overlap of 0.6 or more, or from 0.4 to 0.6 when Claude Haiku says the
  two report one event (at most 20 calls a run; no answer means shown).
  Replayed over every pair on file on 2026-11-29: from 0.6 one story in
  all but one of 91, and Haiku called none of 28 middle pairs the same
  wrongly. A new source's host also goes in
  `MEDIA_COVERAGE_SITES` (`website_crawler.py`). Tests:
  `core/tests_news_feed.py`. `NewsArticle.url` and `.image_url` hold 500
  characters since 2026-11-30 (migration 0154; `URL_MAX_LENGTH`): at
  Django's default 200, Resource World's longer addresses were skipped. A
  NewsScrapeJob still pending or running two hours after it was created is
  closed as failed by the stuck-job cleanup, every 30 minutes (`NewsScrapeJob.close_stale`;
  a worker restart mid-run left rows `running`, which blocked `manage.py
scrape_mining_news`). The list's order has tests in
  `core/tests_news_articles_list.py`

**News-crawl health (2026-11-22, `core/news_crawl_health.py`, migration 0142).**
The daily crawl looks back three months, so a company whose news page moved
logs the same "0 new, 0 updated" as a quiet one: Westhaven went two months
unread. Daily at 10:30 AM ET (`tasks_news_health`, `scrape` queue) a dozen
active companies with no release stored in 30 days (each at most every 14
days, longest unchecked first) get the same crawl over 12 months, which
stores nothing, compared with the rows on file. The verdict is kept on
`NewsCrawlCheck` (Django admin, read-only; `manage.py news_crawl_health
[--due | --company ID [--apply] | --run N --apply]`): `ok`, `quiet`,
`missing` (dated releases on the site that are not on file), `undated` (read
without a date, so never stored: a crawler fix), `blind` (nothing read: set
`Company.news_url`), `error`. `missing` of 1 to 60 releases queues the
48-month `scrape_company_news_task` itself, once a company per 30 days
(`NEWS_CRAWL_HEALTH_AUTOSCRAPE=0` in `.env` keeps it to reporting); every
change to a problem verdict is mailed to ADMIN_EMAIL once.

**News guard (2026-11-27, `core/news_guard.py`, migration 0145).** BULGOLD's
website was compromised and published gambling and filler posts on its own
domain, ordinary WordPress posts at the site's root, which the post feed the
crawler reads lists (all fifteen of its newest that day). Twelve were stored
as BULGOLD releases over five weeks and two reached the public /news page
dated that day; deleted 2026-11-27 (backups `bulgold_spam_rows-20261127-073023-425133.json`,
`bulgold_spam_ten-20261127-073652-324569.json`).

- `guard(company, items)` runs before any item of a crawl is stored, in both
  scrape tasks and `store_news_releases`; the crawl-health check screens
  with it too (`screen`, writes nothing), or held posts would read as
  releases missing from the file. Only what the store would take is judged
  (dated, not a French twin). It never raises: a guard that fails lets the
  crawl through.
- Rule 1, out of character: once a company has 10 releases on file from its
  own website, an item from that website is held when its address is in a
  part of the site none of them is in (`place`: the first path segment, a
  dated permalink as one place, a single-segment address as the root) and
  its headline does not name the company (name, former name, or a ticker of
  three letters). Not held: a place where the same crawl found a headline
  that does name it (a history scrape reading a section for the first time:
  Peloton's PDFs under `/wordpress/`), and an item the store would take for
  a release already on file.
- Rule 2, script: a headline mostly in a non-Latin script, any host.
- Not rules, tried on the 26,448 headlines on file: a gambling vocabulary
  (101 real headlines: the Casino project, the Blackjack deposit, Surebet,
  Bethania) and "not English or French" (German versions of real releases).
- A held item is a `HeldNewsItem` row (Django admin, "Held news items"):
  **Allow** stores it as a release at once through `store_news_releases`
  (a daily crawl would never bring back an item older than three months)
  and lets later crawls pass it; **Dismiss** settles it as not a release.
  The report recipients get one mail when a company's site first yields
  held items, again after 14 days at the earliest: it is also the notice
  that a site may be compromised. Log tag `[NEWS GUARD]`.
- Replayed day by day over the rows stored since January
  (`c:/tmp/decisions/news_guard_replay_2026_11_27.py`, read-only, takes the
  edited module beside the deployed one): 26 held in seven companies, none
  a release (ATEX's event pages, American Lithium's statements, Bold
  Ventures' newsletters, Nuvau's blog, three Korean articles about NEO
  Battery). BULGOLD's crawl that day: 12 posts held of 12, none of its 18
  dated releases. Rule 1 without the two exceptions held 16 real releases:
  replay any change to it the same way.
- Limits: 89 of the 375 companies with ten releases keep every release at
  the site's root, where a root-level post passes rule 1 and only rule 2
  protects; a company under ten releases is not judged by rule 1. A stored
  row is its company's habit: delete spam that got in, or its place stays
  known. A row judged `rejected` (the summariser's verdict, or an editor's
  through `news_bodies.reject_by_hand`) is not, since 2026-12-04
  (`profile_for`): Bold Ventures' September newsletter, rejected by hand,
  had made /newsletter/ a known place and November's was stored the next
  morning. Such rows alone held six places that day, none a release's. No
  address or headline blocklist exists.
- Tests: `core/tests_news_guard.py`.

**Wire watch (2026-12-02, `core/wire_watch.py`).** The crawl reads company
sites only; some releases are on a newswire and on no company page (measured
over 90 days: 27 at 18 companies, among them Axo's C$63.25M and Silver
Tiger's C$100M bought-deal closings; 26 more at 4 companies were on the
site and missed by the crawl). The owner chose a weekly list over a wire
source: Monday 6:30 AM ET (`tasks_wire_watch.wire_watch_weekly_task`,
`scrape`, about 8 minutes) mails the report recipients TMX Money's
headlines (`getNewsForSymbol`, every wire via QuoteMedia; non-commercial
terms, as the insider feed) of the 7 days ending 2 days ago for every active
TSX / TSX-V / CSE company, less media pieces, releases on file (headline
words within 5 days: never at any date, headlines recur), noise classes
(halts, conferences, paid features, law firms, holders' early-warning
reports, exchange and research items) and headlines that do not name the
company (TMX returns AAR Corp's news for Clean Air Metals, AIR, and Terex's
for Targa, TEX); financings first. Nothing is stored or shown to readers.
`manage.py wire_watch [--days N] [--lag N] [--company ID] [--send]` is the
dry run. A wire release's text can be read where the wire refuses the
droplet (GlobeNewswire, Cision): the TMX `newsid` is QuoteMedia's story id,
which `news_bodies._quotemedia_story_text` reads with a QuoteMedia story
page's spec (Hercules' `qmodStoryID` page, id swapped). Tests:
`core/tests_wire_watch.py`.

---

## GPU Document Processing

- GPU Orchestrator polls every 60s, creates GPU droplet when `DocumentProcessingJob` records are pending
- GPU Worker processes with Docling + GPU, stores chunks in PostgreSQL + ChromaDB
- Auto-destroyed after 5min idle
- Batched since 2026-10-22: a pending queue starts the droplet only on
  Mon/Wed/Fri (Toronto) from 05:00 once no job has been queued for 15 min
  (so the weekend's leftovers and the 04:00/04:05 hunts' jobs share one
  droplet), or any day once 10 jobs are pending or the oldest never-retried
  job has waited 48 h (`GPU_BATCH_DAYS` / `GPU_BATCH_START_HOUR` /
  `GPU_BATCH_SETTLE_MINUTES` / `GPU_BATCH_MIN_PENDING` /
  `GPU_BATCH_MAX_WAIT_HOURS` in `gpu_orchestrator.env`, read at start, a
  malformed value logged and defaulted). A nightly spin-up for one or two
  reports was mostly boot plus idle time.
- **NEVER process documents on CPU** — causes 100% CPU, very slow. Since
  2026-10-31 docling is not in the main server venv at all:
  `document_processor_hybrid.py`'s CPU path raises `CPU_PROCESSING_DISABLED`.
- The droplet's cloud-init installs the pins in `deploy/requirements-gpu.txt`
  (inlined by `_get_cloud_init_script`; torch from the CUDA index named by
  `GPU_TORCH_INDEX_URL`, default cu126). `GPU_DROPLET_VPC_UUID` is optional.
  The image is DigitalOcean's `gpu-h100x1-base` slug, which they update under
  us: it was Ubuntu 22.04 / **Python 3.10** when the pin below failed, and
  Ubuntu 24.04.5 / Python 3.12.3 on the droplets read on 2026-11-04 and
  2026-11-25 (`head -4 /etc/os-release; python3 -V` over ssh from the main
  server with the orchestrator's known_hosts options, while a batch runs).
  Every pin in that file must support both 3.10 and 3.12, checked on PyPI
  before a bump.
  Pillow 13.0.0 (3.11+) killed every cloud-init on 2026-11-02 and the
  orchestrator cycled 58 droplets at ~$0.28 each, about $17. Since then the
  cloud-init wait reads `cloud-init status` and gives up the moment it says
  error or done-without-ready (the error lines of cloud-init-output.log go
  to the orchestrator log; since 2026-12-09 the status is read before
  `.ready` is tested, which closed a race that destroyed a good boot as
  failure 1/3 on 12-08), and after `GPU_MAX_BOOT_FAILURES` (3)
  consecutive droplets that never reached a running worker no droplet is
  created for `GPU_BOOT_FAILURE_HOLD_HOURS` (12); ADMIN_EMAIL gets one
  notice. The hold lifts by itself when a fix arrives: a pull that changes
  `requirements-gpu.txt` or `gpu_orchestrator.py`, an edit to
  `gpu_orchestrator.env`, or `touch /var/run/gpu_orchestrator_retry` after
  a fix made elsewhere (DO console); no restart needed. Counter and hold
  live in `/var/run/gpu_orchestrator_state.json`, so the restart every
  deploy performs does not reset them (editing that file while the
  service runs does nothing: it is rewritten from memory).
- A job put back to pending keeps its first `created_at`. Read by that, a
  revived job with `retry_count` 0 was months overdue under the 48-hour
  rule and started a droplet on any day (2026-12-08, four requeued
  documents on a Tuesday night, caught within a minute). Since 2026-12-09
  (migration 0179) the batch rules read `DocumentProcessingJob.queued_at`
  (set on creation by its default, and by every revive to pending), else
  `created_at` for rows from before it: the 48-hour rule (never-retried jobs
  only, so a transient retry still rides with the next batch day) and the
  batch day's 15 quiet minutes. `requeue_circular`,
  `requeue_financial_document`, the flag page's resubmit (which resets
  `retry_count` to 0 on purpose, a reviewer's pick), the transient retry and
  `requeue_failed_jobs` set it; a one-off script that sets a job pending
  must too. The 3dc0fc33 stopgap (a revive counted as a retry, spending the
  automatic retry budget) is gone. The orchestrator's release of jobs after
  a worker crash keeps their `queued_at`: they resume on the droplet running.
- A text layer of glyph codes (a PDF font with no Unicode map: Docling
  returns runs of digits) is read again with full-page OCR
  (`gpu_worker.reads_as_glyph_codes`, 47e99fd7): under 10% letters among
  2,000+ non-space characters, then `force_full_page_ocr`, kept when it
  reads better; log tag `[GLYPH]`. Six documents of 6,156 had under 5% that
  day, the next 26%. Four (Pirate Gold FD12391 / FD12377, Altius FD1580,
  Northern Dynasty IC265) were requeued for the 12-09 batch; DFR Gold's two
  Labola reports (D1504, D1505, ~770 chunks each) were not. RapidOCR on this
  PC's CPU took 258 s for 12 pages. The four were processed on 12-09's
  04:05 droplet at 85% to 91% letters. Since 2026-12-09 (1f7e4fb2) a
  document over `GLYPH_OCR_MAX_PAGES` (40) is not read again: the layer is
  kept and the job's completion message says "full-page OCR left for a
  supervised run (N pages)" (the worker's log goes with the droplet); and
  the OCR text is compared with no 2,000-character floor, so a short one
  that reads as words wins.
- Let GPU orchestrator handle all `DocumentProcessingJob` records
- A new technical report (`ni43101` / `pea` / `technical_report`) with the
  chunk count and opening chunk (whitespace aside) of a document the company
  already has is that document (2026-11-24, `find_duplicate_document` in
  `gpu_worker.py`): the job is attached to it (`document_id`), nothing is
  stored, and the job's progress message names the document. The hunt and
  discovery know a document only by URL, so a SEDAR+ link, an upload, the
  company's PDF, `www.` and a second folder had each stored a report again
  (15 copies of 14 reports removed that day). Strict on purpose, the
  morning audit's twin rule: an amended report keeps its cover and length,
  so a near match is not enough; two SEDAR+ copies whose contents page
  differed by a comma or an extraction artifact are not caught. Nor is one
  file processed twice at two addresses: two Docling runs of the same bytes
  differ (chunk texts alike 0.90 to 0.96 by word 8-grams, the opening chunk
  with or without an image's caption), so a pair found later is judged by
  the files themselves, the same sha256 or the same page count and pypdf
  text layer (six copies removed 2026-12-05,
  `c:/tmp/decisions/backlog_run_2026_12_05/fix2_report_copies.py`;
  Silvercorp's two Chaarat files of 222 pages differ and both stay). Decks and
  filings are not checked (updated figures, same cover). The orchestrator
  `scp`s `gpu_worker.py` from the server's checkout onto each droplet it
  starts, so a `git pull` on the server ships a worker change.

```bash
# Check status
ps aux | grep gpu_orchestrator | grep -v grep
tail -100 /var/log/gpu_orchestrator.log
cat /var/run/gpu_orchestrator_state.json
```

---

## Technical Reports page (report flags and the GPU queue, 2026-12-07)

`/admin/news-flags-reports` is the one page for technical-report flags and
the document queue; `/admin/document-queue` redirects to its Queue tab
(the address stays: old digest emails, flag notes and the orchestrator's log
name it; the redirect is the entry in `next.config.ts`, a 307: `redirect()`
in the prerendered page alone answered 200 in production and left the move
to the browser, which `next dev` does not show). Until then a pending flag was listed on both pages, the hunt's
shortlist was stored and drawn on neither, Jev's pick was shown on one page
and Submit / Dismiss sat on the other.

- Measured first (90 days to 2026-12-07): 220 flags dismissed (84 the hunt
  had already classed `not_expected`; about 160 with the same typed note),
  53 reports submitted by hand (15 a document already on the flag's
  shortlist; 25 uploads and 14 SEDAR+ links, which the hunt cannot reach;
  52 kept the form's NI 43-101), 9 Jev picks approved (8 without waiting for
  the 04:00 hunt), none rejected, and the queue's Cancel note on no job.
- Tabs (`?tab=`, `lib/reportFlags.ts` `groupOf`): **To do** (held picks to
  approve, flags with a shortlist, flags with nothing found), **No report
  expected** (`hunt_status` `not_expected`, with Dismiss all; not closed by
  the hunt itself: one of 85 was a real report), **Queue** (the job list
  with Cancel; technical reports, financial filings or everything), **Done**
  (Report queued / Job failed / Dismissed, newest decision first, 100 then
  Show all).
- A card (`components/admin/reports/FlagCard.tsx`) shows the hunt's reading,
  the shortlist (three rows and Jev's pick; rejected entries left out) and
  **Use this** on each row: `process-report` with no `report_type`, which
  then comes from the headline (`default_report_type`: the hunt's own
  `detect_report_type`, else NI 43-101). **Approve** is one button and sends
  `process_now: true` (the owner's choice; the deferred path and a flag
  already `approved` still work, the latter drawn with Process now). Dismiss
  opens Not a report / Duplicate / Other… in place.
- Every card says in words whether the flag needs a person (`standing()` in
  `lib/reportFlags.ts`, the same day): "Needs you" (the hunt has stopped, a
  held pick, a `not_expected` flag), "Nothing to do yet" (results announced,
  the hunt still looking) or "The hunt is still looking". The first build
  left that to a grey line, and a shortlist with "Use this" on every row
  read as reports awaiting approval: the owner asked what the button would
  do on a different project's report from ten months before the release. A
  row the hunt dated before the release (`vintage_blocked` with a
  `newest_date`) is drawn greyed with "older than the release"; it can still
  be taken. `expected_filing_by` is when the hunt stops looking (release +
  45 days to file + 30 of grace), not the report's due date: the card says
  "keeps looking until".
- What a click did is said where the reader is (2026-12-07, the same day):
  the owner took a row on Adyton's card whose PDF had been processed ten
  days before; the flag closed on that copy with nothing queued, the
  confirmation was at the top of the page, far above him, and Adyton's
  second card (the filing release, the same five PDFs) slid into the first
  one's place: "nothing happened". Since then the confirmation is pinned to
  the bottom of the screen until closed or replaced, names the company and
  flag, says where the card went and names the company's other cards still
  in To do (`flagWho`, `submitNotice`, `siblingNote`); a row whose address a
  job already holds says so before the click ("already on file", "in the
  queue", "its job failed": `on_file` on each shortlist entry of the pending
  list, `jobs_on_file` in `core/views/news_report_flags.py`, one query,
  matching the exact canonical address as `process-report` does); and the
  form's button reads "Submit a URL or PDF…" (it was "Another document…",
  which he did not take for the place to paste an address).
- A row the hunt itself doubts is greyed under its reason (2026-12-07;
  `report_hunter.candidate_doubt`, sent as `doubt` on each shortlist entry
  of the pending list, `rowDoubt` in `lib/reportFlags.ts`): `older` (dated
  well before the release), `news` (`is_negative`: a release, deck or
  financials), `small` (under `TOO_SMALL_MB`, 0.4) or `unnamed` (nothing in
  its link text or address says technical report). The shortlist is in
  score order and a release's own PDF often tops it (linked from the
  announcement, named after the report it announces): that morning the
  owner queued two press releases and a 2022 report for a 2026 release from
  first rows that looked like any other (cancelled while still pending; the
  GPU had no capacity). Jev's pick is never greyed as `unnamed`. Replayed
  over the 110 rows that had been taken as the report and processed: `news`
  and `small` on none, `unnamed` on one, `older` on six a person chose. A
  greyed row can still be taken. Tests:
  `core/tests_report_candidate_doubt.py`.
- A row whose address the GPU worker would refuse says "the GPU cannot
  fetch this", with the way round: open it, download the PDF, upload it
  (2026-12-07; `unfetchable` on the pending list's shortlist entries,
  `fetchLine` in `lib/reportFlags.ts`). Oreterra's report was linked as
  `drive.google.com/file/d/<id>/view`, a viewer page on a host outside the
  worker's allowlist with no ".pdf" in its path, and was queued from its
  card; the worker would have answered "URL blocked by security policy".
  `core/gpu_fetch.py` is a **copy** of `gpu_worker.is_url_allowed`'s allow
  decision (listed document hosts, tracked companies' own sites, object
  stores, any HTTPS address with ".pdf" in its path): the worker cannot be
  imported into gunicorn, since its import opens `/var/log/gpu_worker.log`
  and configures the root logger. `core/tests_gpu_fetch.py` compares the
  copy's lists and answers with the worker's own, so a change to the
  worker's allowlist fails that test until `gpu_fetch.py` follows. The
  label does not predict a download that the host then refuses (SEDAR+
  answers 403 to the worker though it is on the list).
- The Queue tab says when the GPU provider has no machines (2026-12-07):
  that morning DigitalOcean answered 422 ("Size is not available in this
  region") for every size in `GPU_SIZES` from 07:51, the orchestrator asked
  again every minute, and six reports queued at 07:31 read "Pending" with
  the reason in `/var/log/gpu_orchestrator.log` only. The orchestrator now
  keeps each refusal in its state file (`no_capacity_since` / `_last` /
  `_attempts`, aware UTC, cleared when a droplet is created;
  `_record_no_capacity`, which never raises); `core/gpu_status.py` holds the
  counting rule and the reader, `document-queue/gpu-status/` serves it
  (nothing when no job is pending) and `capacityLine` prints it over the
  list: "has refused every request for a GPU machine since…". The run of
  refusals ends when a droplet is created, not when the asking pauses: the
  orchestrator waits `GPU_BATCH_SETTLE_MINUTES` (15) after every newly
  queued job, and the first version (ten minutes without a refusal = a new
  outage, five = no longer now) had the line vanish and come back reading
  "since 8:43 AM (1 try)" after a job queued at 08:28. `OUTAGE_GAP` is 6
  hours and `FRESH` 30 minutes for that reason. A change to
  `gpu_orchestrator.py` needs `systemctl restart gpu-orchestrator`, and not
  while a new droplet is still booting (the state file's `droplet_id` set
  and no worker yet): the restarted process would try to start a worker on
  a droplet whose cloud-init has not finished. Tests:
  `core/tests_gpu_status.py`.
- **Reopen** (`POST news-flags-reports/<id>/reopen/`, superuser): a flag
  closed on a job that failed, was cancelled or is gone goes back to pending
  with its shortlist and a dated note of what the job said; the job row is
  left, so the hunt's failed-job check stops it re-queueing the same address
  (submitting it by hand revives the job). Refused for a pending, processing
  or completed job. `list ?job=failed` gives those flags; the Done tab shows
  their count in red (4 on 2026-12-07: job 9790, Spanish Mountain's expired
  certificate, was the one that showed the dead end).
- The digest's "Approve or reject" link is the page, its cancel link
  `?tab=queue`. The Queue tab states the orchestrator's batch defaults
  (Mon/Wed/Fri from 05:00, 10 pending, 48 h): keep its sentence in step with
  `gpu_orchestrator.env`.
- The page was drawn locally against a stand-in API that answers every POST
  itself (`c:/tmp/decisions/admin_pages_review_2026_12_07/`). Tests:
  `core/tests_report_flag_page.py`, `tests/unit/reportFlags.test.mjs`.

---

## Jev beyond release types (2026-12-08)

The audit of that day (the owner: "fix the bugs and then go ahead with
everything else"). Jev bills input tokens only ($0.042/Mtok) and answers each
question of a request on its own (docs.typesafe.ai: adding a question leaves
the others' answers unchanged), so the one call per new release carries eight
more questions (`core/release_signals.py`, `combined_questions()`), stored on
`NewsRelease.jev_signals` with `VERSION` (migration 0176). Every rule below
was replayed read-only on production first (`c:/tmp/decisions/jev_audit_2026_12_08/`:
`replay.py` 4,866 rows twice, US$0.81; the figures are in each module's
comments). Thresholds are `settings.JEV`.

- **Report flags** (`report_status`, `report_kind`): `_maybe_flag_report`
  skips a keyword hit Jev reads as a passing mention, an update about an
  existing study or no report (0.75), and flags a sure filed / results
  headline with no keyword (0.90; `detected_keywords` `['jev: results']`).
  `report_hunter.build_target` takes Jev's category at 0.75 before
  `classify_release`, and its kind when the type patterns read none.
- **Not a press release** (`item_kind`): a review list only, the Django
  release list's "Jev: not a press release" filter and the "Jev reads"
  column; the verdict stays the editor's "Not a release" action. 'unrelated'
  on a headline that names the company by a former name is taken back
  (`names_own_company`); a former name the record lacks reads as another
  company's news (six were added that day from the companies' rename
  releases, backup `former_names_jev_audit-*.json`).
- **Identity events** (`share_consolidation`, `name_or_symbol_change`,
  `taken_over`, `listing_change`, 0.85): the release list's "Jev: identity
  event" filter and the Monday quality mail's Jev section. A share
  consolidation also holds a Dilution Receipt and a terms mark beside
  `CONSOLIDATION_TITLE` (`share_terms.names_consolidation`; at 0.85 the
  replay found Rio Silver's unrecorded 5:1 and five more the pattern missed,
  nothing false). "Called off" stays regex-only (Jev read a terminated
  business combination as one).
- **Financing step** (`financing_step`, 0.80): for a flag Claude has not read,
  the supersede pass (`unread_reads_as_closing`), `backfill_closing_flags`'
  pre-filter (`reads_as_closing`) and the review page's round match. Not
  used: `jev_financing_type` as a debt test in `rejection()` (it types "LIFE
  Financing" as debt; 13 right links would have been refused).
- The nightly catch-up (`jev_release_type_backfill`) writes the signals with
  the type and, since that day, the financing answers onto a flag that has
  none. History: `manage.py jev_signals_backfill [--shown-only] [--apply]`
  asks only the eight questions (about US$0.0001 a release).
- **Service mentions** (`service_mentions.jev_role_probability`,
  `ServiceMention.jev_role_p`, migration 0177): a new mention is asked once
  at save; a neighbour-sentence (0.6) mention is confirmed at >= 0.92 and
  rejected under 0.1, and a trusted firm's mention under 0.1 waits for a
  person (executives' biographies naming a past employer). Existing rows:
  `manage.py jev_service_roles [--confirmed] [--apply]` (run that evening:
  of the 173 pending, 55 confirmed, 33 rejected, 85 left; backup
  `jev_service_roles-20261208-195921.json`).
- **Socrates answers** (`socrates_quality.jev_answer_labels`,
  `SocratesTurn.jev_labels`, migration 0178): after each save
  `label_socrates_turn_task` (default queue, on commit) stores outcome
  (answered / partly / nothing / declined), a view on a stock and a disputed
  figure, and `negative` follows the outcome at 0.6 (the phrase regex
  without an answer). Replayed against Reader Needs' labels: of 23 answers
  Opus called not served Jev read 10 as nothing (regex 5); of 64 served,
  none (regex 4). History: `manage.py jev_label_socrates_answers --apply`.
- **Release texts** (`news_bodies.jev_weak_text_kind`, 0.85): a text that
  does not read like a release is not kept as the fallback when Jev reads it
  as a deck, a listing, an empty template, an article or an error page;
  filings never (an ASX quarterly is the announcement). Strong texts are
  never asked.
- **Former names in the state** (`jev.company_label`, the same evening):
  Jev reads `company` literally, so a headline under a former name read as
  another company's news. The per-release call, the financing flagger's
  own call, the backfills (and so the nightly catch-up), the weak-text
  question and the service-role question name the company as "Name
  (formerly X; earlier Y)". Replayed both ways over the 35 companies with a
  former name (`c:/tmp/decisions/jev_audit_2026_12_08/former_replay.py`):
  of 615 headlines under a former name, `unrelated` at 0.75 went from 136
  to 0 and real financings from about 0.2 to 0.9 or more; 400 other
  releases of those companies kept their item kind (one change, also a
  former name) and moved only at a threshold's edge; rename releases read
  as name changes more firmly (0.7 to 0.95). Service mentions there: under
  0.1 from 23 to 7, none fell below it. A company without a former name
  sends its name as before. Still the name alone: the wire watch, the
  report pick and the tech-doc audit.
- **Financial finalize tie-breaker** (`core/financial_content_decisions.py`,
  `tasks_financials._content_kind_tiebreak`, the same evening): asked only
  when `audit_document` reads the other family than the row claims (an
  MD&A catalogued as statements, or the reverse). Jev reads the first two
  chunks: the other family at 0.90 (`FIN_REKIND_MIN`) re-kinds the row
  (annual/interim kept; classification_reasons `kind read from the text`,
  which `reclassify_financial_documents` keeps like a hand fix; the
  company's duplicate_period flags recomputed), a news release or deck at
  0.95 (`FIN_NOT_A_FILING_MIN`) holds it, else the flag as before.
  Calibrated on production (`fin_audit_replay.py`, `fin_audit_split.py` in
  `c:/tmp/decisions/jev_audit_2026_12_08/`): of 23 family mismatches Jev read
  the other family on 22 (20 at 0.9) and Adyton's filing announcement as a
  release; on 300 agreed filings, the catalogued family on 293 and a release
  or deck on none. Every such link names one kind and its file the other
  (Domestic Metals' "MD&A ... Download FS" over MDA-Q1-2026.pdf), and the
  file was right each time. Not a rescue for held rows: the three held rows
  Jev read as filings were glyph-coded digits and it read the filename.
- **Deck links** (`company_decks.jev_refuses_link`, in `decide()`, both the
  finder and the nightly discovery): a candidate whose own words name no
  deck is asked about from its words and file name; read as something else
  at 0.95 (`DECK_LINK_REFUSE`) it is skipped (a note) and does not use up
  one of the three tried. Calibrated against Jev's content reading of the
  980 decks on file (`deck_content_replay.py`, `deck_link_replay.py`): 84 had
  come in by such words, 75 decks and 9 not; the link reading put 7 of the 9
  at 0.98-1.00 and no deck above 0.94.
- **Financing type wording** (`financing_decisions.FINANCING_TYPES`, the
  same evening): private_placement names LIFE and a bare share or unit
  "financing", debt is money borrowed. Replayed over the 1,959 flags linked
  to a round (`fin_type_replay.py`): equity typed equity 1,778 to 1,825, as
  debt 14 to 6, as none 61 to 23; debt 37 to 36. The flag decision is its
  own question and does not move. Since 2026-12-11 the type is asked again
  with the release text once the flag's read (`extract_financing_terms_task`)
  has it (`tasks_financing.retype_with_text`): over 1,968 linked flags the
  family was right on 1,931 from the headline and 1,955 with the text (debt
  44 of 44, Selkirk's flag 2963 among them; one warrant exercise lost),
  US$0.24 (`fin_type_body_replay.py`).
- **Not built, calibrated (2026-12-08):** a Jev question on circular links
  (`circ_link_replay.py`: on the 153 processed or rejected rows it would
  stop 3 non-circulars and read 2 real ones, notices bound with their
  circular, as notices at 0.98; a wrong link costs one GPU job and a hold);
  a link-time question for financial kinds (every family error on file was
  a link naming one kind over a file named for the other, and the content
  settles it at finalize, above).
- `manage.py test` blanks `TYPESAFE_API_KEY` (settings): a test that wants
  Jev sets the key with `override_settings` and mocks `core.jev.ask`.
- Tests: `core/tests_release_signals.py`, `core/tests_service_roles_jev.py`,
  `core/tests_socrates_jev_labels.py`.

---

## Financial Documents Pipeline (annual reports, quarterly financials, MD&A)

Calendar-driven counterpart of the technical-report hunt; same GPU/Chroma
path. Full doc: `docs/FINANCIAL_DOCUMENTS_PIPELINE.md`.

- Models in `core/models/financials.py`: `FinancialDocument` (catalogue by
  company/kind/period, 1:1 to `Document` once processed), `FinancialHuntState`
  (per company: learned year-end, next visit), `FinancialDocumentSection`
  (balance sheet / cash flow / MD&A ranges over chunks), `FinancialPipelineRun`.
- Hunter `mcp_servers/financial_hunter.py`; tasks `core/tasks_financials.py`
  (names are `core.tasks_financials.*`); sections `core/financial_sections.py`.
- Nightly at 04:05 on the `scrape` queue, deliberately 5 min after the
  technical hunt so both crawls put their jobs on ONE GPU droplet.
- GPU jobs are created on queue nights only (`QUEUE_WEEKDAYS`, Mon/Wed/Fri,
  `FINANCIAL_QUEUE_WEEKDAYS` in `.env`; keep equal to the orchestrator's
  `GPU_BATCH_DAYS`, as the circular hunt's are), since 2026-12-09 (the
  owner's choice): on Tuesday 2026-12-08 the hunt queued 40, past the
  orchestrator's 10-pending rule, and a droplet started on a day with no
  batch. Other nights catalogue only; a queue night's `queue_backlog` then
  queues every active company's `discovered` rows, newest period first,
  within `MAX_QUEUE_PER_COMPANY` (25) and the run's `MAX_QUEUE_PER_RUN` (250,
  kept by the owner over 15: about 200 filings a week were queued in the 56
  days to 12-09, and 577 waited that day). The beat run, onboarding and the
  admin's hunt-now follow the rule (`queue=None`); the command's
  `--queue-now` forces jobs on any day, `--no-queue` never.
- `core/resource_guard.py` checks free memory / load / memory PSI before every
  company (thresholds in `FINANCIAL_PIPELINE` in settings) and ends the run
  under pressure. Each run's readings: `manage.py financial_pipeline_status`.
- GPU worker chunks financial job types (`financial_statement`, `mda`,
  `annual_report`) with `chunk_markdown_structured` (headings kept, tables
  whole, `section_title` filled). Chroma metadata for these chunks adds
  `doc_kind`, `fiscal_year`, `fiscal_quarter`, `period_end`, `section_type`,
  built in `core/chroma_payload.py` (shared with `reindex_chroma`).
- Socrates reads them through `documents_search` / `documents_list`
  (`kind='financial'`, `section_type`); the `reports_financials_list` /
  `reports_financials_search` tools were retired on 2026-10-14
  (`ToolRegistry.RETIRED_TOOLS`).
- Company website is the only source; SEDAR+ is not fetched.
- Site quirks are data: `core/financial_quirks.py` sets `review_flags` /
  `needs_review` on rows; `manage.py financial_quirks` shows them with the
  inputs to reproduce, `--export-cases` turns them into test cases in
  `core/test_data/financial_hunter_cases.json`, and after a parser fix
  `manage.py reclassify_financial_documents --apply` replays the catalogue
  with no crawl. Doc §9.
- Review queue (admin "Needs Review") = `needs_review` on live rows only;
  "Mark reviewed" fills `reviewed_flags`. Finalize's two content flags
  (2026-12-11): `content_kind_mismatch` is the audit reading the other
  filing family, `cover_period_conflict` a cover period the row's kind
  cannot have (a year on an interim row, a quarter on an annual one); until
  then both raised the first, and of the 75 processed rows flagged on
  2026-12-09 none read a family mismatch. Both ride `CONTENT_REVIEW_FLAGS`
  through the replays; a person's relabel (`recheck_content_kind`) clears
  both. Links with no period:
  `read_financial_covers` (pypdf, first two pages). Batch verdicts:
  `apply_financial_decisions FILE`. A wrong learned year-end:
  `fiscal_year_end_locked`. A changed year-end: `previous_fiscal_year_end_*` +
  `fiscal_year_end_changed_after` on the hunt state (`FiscalCalendar`);
  since 2026-10-19 finalize's cover read fills them itself from a
  transition cover ("fifteen months ended", "nine months ended ... and
  the year ended", "changed its year end from ... to ...";
  `core/year_end_change.py`), writes a dated note on the state, reads the
  transition period as annual, and flags the row `year_end_changed` (a
  locked year-end is only flagged). Doc §9.

---

## Information Circulars Pipeline (management information circulars)

The financial pipeline's shape on the meeting's calendar (2026-11-29,
96402138 and 6efc5899, migration 0151): a circular (NI 51-102 Form 51-102F5)
is posted on the company's site three to six weeks before its meeting
(notice-and-access under NI 54-101 requires a site other than SEDAR+), one
annual meeting a year plus the odd special meeting. Same GPU / Chroma path.

- **State:** on since 2026-11-29 (`CIRCULAR_PIPELINE_ENABLED=true`),
  catalogue-only until 2026-11-30, when the owner had the queue days
  switched on (`CIRCULAR_QUEUE_WEEKDAYS=0,2,4` in the server `.env`,
  celery-scrape restarted 06:39 ET; the old file is
  `/root/env-before-circular-queue-days-20261130`): the first hunt that
  queues GPU jobs is Wednesday 2026-12-02 at 04:10 ET, on that morning's
  droplet. Settings block `CIRCULAR_PIPELINE`; the resource floors are
  `FINANCIAL_PIPELINE`'s.
- **Models** `core/models/circulars.py`: `InformationCircular` (the
  catalogue, unique `canonical_url`, 1:1 `Document`; `circular_kind` annual /
  annual_special / special / unknown, `meeting_year`, `meeting_date` and
  `meeting_date_from_text`, `record_date`, `circular_date`,
  `special_business`), `CircularHuntState` (`circulars_url`, the learned
  `meeting_month` / `meeting_day` and their `meeting_source`,
  `expected_meeting_date`, `misses`, `trigger_release_date`),
  `CircularSection` (chunk ranges), `CircularPipelineRun`. Job type and
  `Document.document_type` are `info_circular`.
- **Hunter** `mcp_servers/circular_hunter.py`: pages are the known circulars
  page, the financial hunt's `financials_url`, the homepage's AGM /
  shareholder-meeting / meeting-materials links, then conventional paths (8
  at most, 1 s apart); links come from
  `financial_hunter.extract_financial_candidates`. The classifier reads the
  link text and the file name, and a link that says nothing ("Download",
  "PDF", "VIEW") by its row, not its heading: a "Download" in a "Form of
  Proxy" row under an "Information Circular and Proxy Materials" heading is
  the proxy. Refused beside the circular: the form of proxy, the VIF, any
  "notice (and) access" paper, the notice of meeting alone, voting results,
  request cards, a release about a circular. French twins of an English
  circular of the same year are dropped. A row dated only by its year is
  judged at a June 15 meeting. A link that says nothing is also judged by
  its file name (2026-12-02, efb6a446): a name with "notice of meeting" and
  no circular in it is the notice alone, and "proxy" anywhere in a name that
  does not name the circular is the proxy (Argentina Lithium links every
  AGM paper as "PDF"; its notice and proxy had been processed as circulars).
- **Calendar:** the expected meeting E is the latest meeting known for sure
  (a circular's text, or a meeting-results release, `AGM_RESULTS`), else a
  meeting date read off a link, else the fiscal year-end plus six months,
  else June 15. Visits at E-45, E-28, E-14 and E+7; nothing by E+21 is a
  miss and the schedule rolls to next year; at least every 180 days (a
  found circular in spring therefore means a November visit). A release of
  the last 3 days that names a special meeting, an arrangement or a circular
  (`MEETING_TRIGGER`) makes the company due that night, then 14 and 28 days
  after the release. A special meeting's circular never counts as the annual
  cycle's. `AGM_RESULTS` reads annual meetings only (widened 2026-12-08,
  13ad4085: a year before AGM, "Annual and General", "Shareholders Approve
  all Resolutions at Annual Meeting", directors elected at the AGM; 39
  gained over 27,165 headlines, none lost): "Results of Shareholder Meeting"
  and transaction votes stay out, since a special meeting's date would
  become the annual meeting day.
- **Tasks** `core/tasks_circulars.py`: the hunt at 04:10 ET (`scrape`, 20
  companies, resource guard) catalogues every night and creates GPU jobs
  only on `CIRCULAR_QUEUE_WEEKDAYS` (keep equal to the orchestrator's
  `GPU_BATCH_DAYS`: a backlog queued on another day passes
  `GPU_BATCH_MIN_PENDING` and starts a droplet of its own), at most 60 a day
  and 4 a company, newest meeting first, 2-year backfill (two circulars
  cover three to four years of pay). Finalize at :15 and :45 (off the
  financial finalize's :00 / :30; both import the embedding stack): a text
  that does not call itself a circular is **held** (rejected, Document and
  job kept; the audit reads the first 20,000 characters however many
  chunks they take, since 2026-12-02: Altius's circular opens with an
  image marker, a heading and its notice in short chunks and names itself
  in the eighth; since 2026-12-09 an ASX company's "Notice of (Annual)
  General Meeting" with its "Explanatory Statement" counts as naming
  itself, Mithril's 2025 papers, circular 354, never saying "circular"; and
  a meeting type the first six chunks do not give is read over the same
  20,000 characters, `&amp;` read as "and"), the meeting, record and circular dates and the meeting type
  are read from the opening pages (the record date since 2026-12-02 from the
  first 60,000 characters, `read_record_date`: the sentence that names a
  record, the date before its '(the "Record Date")' definition or nearest
  the cue, never one the meeting does not follow by 10 to 90 days; it had
  been read on 9 of 49, now 46; a date right after "ended" is never the
  meeting; the meeting date too, when the first six chunks give none, since
  2026-12-02 evening (b22707ea, `read_meeting_facts`), and "to take place"
  and "shall be held" count as its cue: Scorpio's notice sits past the sixth
  chunk, Solstice's says "is currently scheduled to take place"), sections classified by heading (a
  sub-heading stays in its section), special business read from the
  **notice of meeting only** (every circular describes its option plan),
  Document retitled and redated, Chroma metadata `doc_kind='info_circular'`,
  `circular_kind`, `meeting_year`, `meeting_date`, `section_type`;
  `processed` only after the upsert. A second address of a circular already
  on file (the worker's duplicate check, circulars against circulars only)
  is archived; so is a job whose Document belongs to a financial filing.
- **Separation:** the financial and technical hunters still refuse circular
  links. `rag_utils.search_documents` leaves `info_circular` out of both
  legs by default (`DEFAULT_EXCLUDED_DOCUMENT_TYPES`), so no existing search
  (Socrates' technical arm, the document server, due diligence) returns a
  circular passage; a circular search must pass `exclude_document_types=()`
  and its own filter. Since 2026-11-30 (the owner: "Socrates needs direct
  access to circulars") Socrates has them as their own kind:
  `documents_search(kind='circular', section_type=exec_comp | director_nominees
| equity_plans | governance | special_business ...)` searches both indexes
  limited to `info_circular` (`include_document_types`) and reads the section
  from `CircularSection`'s chunk ranges; a circular section asked of every
  kind is a circular search; `documents_list(kind='circular')` and the
  dossier read `InformationCircular` (every row but a rejected one, with
  `document_id` once processed). The technical arm still leaves them out. No
  Django admin page, API or frontend.
- **Commands:** `hunt_information_circulars` (a dry run by default;
  `--apply`, `--queue-now`, `--no-queue`, `--company-id` / `--company-name`;
  an explicit run ignores `ENABLED`), `circular_pipeline_status
[--company-id N] [--requeue ID | --reject ID --reason ...]`.
- **First dry run** (2026-11-29, 15 companies: 11 with a meeting-results
  release in 18 months, 4 others): 24 circulars on 12 sites, 2 sites
  SEDAR-only, 1 with none in 8 pages. Two misreadings, fixed: Velocity's
  `notice_access.pdf` read as a circular, and year-only 2024 rows kept
  inside a window that began in November 2024. The script
  (`c:/tmp/decisions/circular_dry_run_2026_11_29.py`, company ids as argv,
  run as the service user from a `/tmp` copy) prints every meeting-related
  link with its verdict.
- After changing `HEAVY_JOB_TYPES`, restart `gpu-orchestrator`; the worker
  ships with the pull (the orchestrator `scp`s it to each droplet).
- Tests: `core/tests_circulars.py` (44, passing on the server 2026-11-29;
  run with a private TEST NAME while another session may be testing).

---

## Corporate presentations and fact sheets (2026-11-30)

Asked for "the highlights of the latest corporate presentation" of 1911 Gold,
Socrates said he could not open PDFs: the deck was on file (Document 3288,
20 chunks) but no tool listed presentations, his prompt said they were not
stored, `company_web_read` refused a PDF, and the copy was August's (the site's
was replaced on October 7). Decks were processed once, at onboarding (links
last touched Jan-Feb 2026; median deck on file 301 days old; 58 active
companies with a link never processed), and the nightly discovery dropped
every deck and fact sheet it found.

- **Socrates:** `documents_search(kind='presentation')` searches decks and
  fact sheets in both indexes (`include_document_types`; the technical arm
  now leaves them out, with the circulars) and names the newest deck on
  file; `documents_list(kind='presentation')` lists them newest first with
  dates and the profile header's current link and its copy on file, with a
  note to read the site when the newest copy is over 120 days old; the
  dossier carries `latest_presentations`, `presentation_link_on_profile`,
  the circular count and the latest circular. `TECHNICAL_REPORT_TYPES`
  (`ni43101_reports.py`) gained `pea` and `technical_report`: the 34 PEAs on
  file were in no list. `company_web_read` reads a PDF on the company's own
  site (pypdf text layer, 80 pages, 30,000 characters to the model, 25 MB
  fetch cap; not Docling) and names the processed copy at that address
  (`stored_copy`). Prompt lines in `claude_integration/socrates.py`.
- **Keeping them current:** `core/company_decks.py` decides. A deck's file
  hash is kept on its `CompanyDocument` row (`content_sha256`, `checked_at`,
  migration 0153): the same file again is `unchanged`, another file at a
  recorded address `changed`, an address with no copy `new`; a copy from
  before the hash is compared by the deck's date (31 days' slack), else by
  age (`STALE_DAYS` 90). A deck's date (`deck_date`) is the later of the
  date its link text or file name gives and the date on its cover: the
  cover alone often read a date from the cautionary text (the first dry
  run had Fireweed's 2026-11-12 deck as 2017, Salazar's "Q3 2026" as 2021),
  and that date sets the new row's year, which orders the header's links.
  Ranking counts a year in a deck's name only from last year on, so an old
  file with a year ("Investor Day 2023") does not outrank a current deck
  whose name has none; a file its name dates before last year (Firefox
  Gold's 2018 MD&A on its presentations page) is not fetched at all, nor an
  address over the job's 500 characters. `new` and `changed` queue a GPU job at the address as
  found (a CDN may serve a cached file without its cache-buster); the old
  Document stays, so each deck keeps its date. A new row has no
  publication_date and the year of its cover, so it becomes the header's
  link unless an editor set one (`update_document_link` rows carry a
  publication_date and still win).
- The nightly discovery (`auto_discover_and_process_documents_task`) passes
  its crawl's decks and fact sheets to `refresh_from_crawl` instead of
  dropping them: about every three weeks per company.
- `manage.py refresh_company_decks` (dry run by default; `--company`,
  `--limit`, `--plan FILE`; `--from-plan FILE --apply` writes a plan under
  24 h old without reading the sites again): the plain finder reads the
  home page, the pages it links as presentations or investor pages and the
  usual addresses (8 pages, 1 s apart), falls back to the header's link,
  and prints the GPU estimate (medians 46 s a deck, 9 s a fact sheet).
  A header link that is a page is read first; a PDF on a deck page is a
  deck unless its words say otherwise (`_NOT_A_DECK`: reports, filings,
  circulars, annual reports, ESG). Aston Bay's deck sits on its
  presentations page as "Aston Bay Corpdeck_Jan2026_reduced".
  The 7 companies on the egress proxy were left out of the backfill
  (Solitario's host bans an address that probes many URLs); the nightly
  discovery reaches them.
- A deck or circular search first checks that the company has one processed
  (no index query otherwise; no circular anywhere had text on 2026-11-30).
- Speed (2026-11-30, measured on a quiet server, no model calls): a deck
  search alone took 6 to 10 s, 8 s of it the cross-encoder reranking twice,
  because `_vector_search` widened a short page with a second pass at three
  times the candidates. A search filtered inside the index
  (`document_types`) now makes one pass at three times `max_results`: 3 to
  5 s, the same passages on five companies' questions.
  `documents_search(kind='all')` runs its kinds at once
  (`SocratesToolsServer._run_legs`: a thread each, its DB connection closed
  on exit; in series for one kind and inside a transaction, which a test
  is), so it takes about its slowest kind: 5 to 11 s for those five
  questions where it took 6 to 17 s. The reranks still queue on the
  cross-encoder's lock (`retrieval_enhancements._cross_encoder_lock`).
- "The latest presentation" is the newest `presentation` row
  (`_newest_decks(types=...)`): the dossier's `latest_presentations` and the
  search's `newest_on_file` named 1911 Gold's fact sheet, processed the same
  hour as its October deck; a fact sheet is `latest_fact_sheet`.
- **The backfill (2026-11-30):** two dry runs (the first one's misreadings
  fixed: cover dates, old years ranking, "Corpdeck", financials / MD&A on a
  deck page); the owner queued 406 (the second plan's 414 less 8 dated no
  later than the copy on file; plans `/root/deck_plan_2026_11_30*.json`).
  One droplet processed 405 in 1.83 h for US$2.88 (median 12 s a job, not
  the 46 s estimated): 300 presentations, 105 fact sheets, 3,331 chunks, all
  indexed within the hour; 74 unchanged files had their hash recorded.
  Mundoro's deck failed: it is on `cdn.ploy.ai`, which the GPU worker's
  allowlist refused (the HTTPS-PDF fallback does not take `.ai`); the host is
  in `ALLOWED_HOST_PATTERNS` since a3ba916a, and a one-off systemd timer
  (`requeue-job-9455`) sets job 9455 pending on 2026-12-01 06:00 ET so it
  rides Wednesday's batch droplet (log `/root/requeue_9455_2026_12_01.log`).
  One technical report ("MRE NI43 101") went
  in as a deck: `_NOT_A_DECK` now matches "NI43" and "MRE".
- **Deck dates:** the worker stores none. `backfill_document_dates` reads a
  document's opening text before its file name, right for a release's
  dateline and wrong for a deck, whose opening chunk is the cautionary page:
  of the batch's 405 it dated 271, 31 of them years early (Wolfden's "Nov24
  2026" deck as 2020-09-14). Since 2026-11-30 (022737c2, 41385bde) a deck or
  fact sheet takes the date its title or address gives
  (`company_decks.name_date`: what `parse_date_from_text` reads, else a
  year and month with no day, "2026_09", in the title or file name only,
  never an upload folder's /2026/11/), and only without one is read as any
  document. The latest date in a deck's opening was tried first and dropped
  the same day: its milestones, ahead of it when written and past now, won
  (Forte's 2025-11-04 deck read 2026-06-30). The deck refresh dates a file
  the same way, its first two pages standing in for the opening text.
- The 928 decks and fact sheets on file were re-dated by that rule where the
  name gives a date and the stored one was empty or over 31 days from it
  (`c:/tmp/decisions/deck_redate_2026_11_30.py`, 60 written; backups
  `/root/deck_redate_backup_2026_11_30_first41.json` and `_next19.json`), after
  39 undated ones of the batch were dated from the plans (backup
  `/root/deck_dates_backup_2026_11_30.json`). 379 have no date in their
  name and keep the opening-text reading. The backfill's cascade to
  estimates and studies matches their `report_url` to `doc:<id>` exactly
  since 2026-11-30 (`__contains` let document 17 take 170's rows).
- Tests: `core/tests_company_decks.py` (43, passing locally 2026-11-30 with
  the suites around it).

---

## The Core Shack (paid featured company)

The homepage's paid placement, named for the PDAC room where juniors lay out
drill core: one issuer a week, labelled "Paid placement" in gold, built
mostly from the platform's own live data. The company's paid copy is a
headline (60) and a pitch (160); the price, market cap, last financing,
90-day SEDI insider net, latest release, flagship project and next event are
the platform's rows and the buyer cannot remove them. Promotional language
("undervalued", price targets, "10x") is refused server-side
(`BANNED_PHRASES`); the CTA must be the company's own domain or a path here.

- Model `CoreShackFeature` (`core/models/core_shack.py`, migration 0107);
  `CoreShackFeature.current()` = the active row whose window covers today.
- Views `core/views/core_shack.py`: public `core-shack/current/` (card +
  dossier, cached 10 min) and `core-shack/archive/`; superuser
  `admin/core-shack/` CRUD, `.../preview/`, `.../image/` (multipart, 2 MB),
  `admin/core-shack/projects/<company>/`.
- Frontend: `components/core-shack/CoreShackCard.tsx` (GA4 `core_shack_*`
  events via `trackCoreShack`), rendered on the homepage between the hero
  and the platform map (server-fetched in `app/page.tsx`, ISR 600 s),
  `/core-shack` (current + archive + explainer, in the sitemap),
  `/admin/core-shack` (list, form, live preview; also the "The Core Shack"
  button on the dashboard's Admin Actions and the admin sidebar).
- Not built: Stripe checkout for the slot (beta blocks company checkout
  anyway) and the Monday recap email to the buyer. Pricing is by email.
- `paid_by` on each feature (migration 0139): `invoice`, `company_plan`,
  `unpaid` (every run before 2026-11-10 was a demo). A paid, `active` annual
  company plan includes two weeks per Stripe billing period
  (`COMPANY_PLAN_CORE_SHACK_WEEKS`, `plan_weeks()` / `check_plan_week()` in
  `core/advertising.py`); a `company_plan` feature is refused when the plan is
  absent, monthly, trialing or lapsed, starts outside the plan year, or would
  exceed the weeks left. `admin/core-shack/plan/<company>/` is the form's
  count. The weeks are scheduled by the admin; nothing books them itself.

---

## Service and dealer directory (advertising programme, Phase 1)

The plan is the "JMI Advertising Revenue Plan" doc
(claude.ai/artifact/Pk8fJXpMjVgzgJZMBehNYT): flat-fee placements sold to
issuers, service companies and dealers, and a directory built from the firms
the releases already name. Phase 1 (2026-11-09) is the data and the
superuser tools; nothing is public yet.

- Models `core/models/services.py` (migration 0135): `ServiceCategory`
  (two-level tree), `ServiceProvider` (kind `service` / `dealer`; `domain`
  is the duplicate check and, later, the claim check), `ServiceProviderAlias`,
  `ServiceOffering`, `ServiceOffice`, `ServiceCertification`,
  `ServiceMention`, `ServiceOnboardingRun`. Deliberately not `Company` rows:
  nothing in the issuer pipelines has to learn to skip a lab or a dealer.
- `core/service_catalog.py`: category tree, the roles each top-level
  category can hold (a lab is only ever `assay_lab`, a dealer `lead_agent` /
  `finder`), and the seed firms (names and aliases, never a guessed
  website). `manage.py seed_service_directory [--apply]`.
- `core/service_mentions.py`: regex extraction, no model calls. A name
  counts only with a role cue in its sentence (0.8) or a neighbour (0.6, the
  review queue); `Financing.lead_agent` gives 0.9. Binary bodies (raw PDF
  bytes, 214 releases on 2026-11-09) are skipped. Dry run on prod
  2026-11-09: 2,992 mentions in 6,858 releases, 60 s.
  `manage.py extract_service_mentions [--provider ID] [--apply]`; nightly
  2:50 AM ET (`tasks_services.extract_service_mentions_task`, `default`).
- `core/service_onboarding.py`: superuser onboarding from a website URL
  (check, read up to 7 pages plain HTTP, one Claude call with structured
  output, keep only what the pages support, save or fill the seeded row,
  aliases, back-fill mentions, dealer checks). One URL on `interactive`, a
  list on `scrape`; a site needing Chromium re-queues on `scrape`. IR and
  promotion firms are stopped (51-356). `manage.py onboard_service_provider
--url URL [--preview | --apply]`.
- API `core/views/services_admin.py` under `/api/admin/services/`
  (superuser); page `/admin/service-providers` (onboard, firms and aliases,
  mention review), in the admin sidebar and the dashboard's Admin Actions.
- Firm-level review (2026-11-09): the queue is one card per firm
  (`admin/services/review/`) with five random 0.8 samples; "trust" sets
  `mentions_trusted_at`, confirms the firm's pending 0.8 mentions and makes
  every later extraction confirm its new ones (`save_found`). Below 0.8 is
  still read sentence by sentence.
- A firm's own posts: `ServiceProviderRelease` (not `NewsRelease`, which
  needs an issuer), filled by `core/service_releases.py`: the site's RSS /
  Atom feed first (firm blogs are HubSpot, WordPress, Squarespace, Wix; the
  issuer crawler finds nothing on them), then the news page's links with
  `/page/N`, then `crawl_news_releases` (browser) last; 24 months, own
  domain only, SSRF-checked fetches. Queued on `scrape` by every onboarding
  (step `releases`), weekly for the 40 least recently checked firms (Sunday
  6:30 AM ET), and from the firm's admin card. `manage.py
crawl_service_releases --provider ID [--news-url URL] [--apply]`.
- Socrates: `services_search` and `services_provider`
  (`mcp_servers/services_tools.py`, server `services`): published firms
  only, the tier never read; mentions count when confirmed or at 0.8;
  Evidence rows kind `provider` (the firm), `web` (its posts), `release`.
- Tests: `core/tests_service_mentions.py`, `core/tests_service_directory.py`
  (no database).
- Roles in report sentences (2026-11-10, `_role_in` in
  `core/service_mentions.py`): a firm that can be a report author is one in
  a sentence about a report or study unless lab words (`_LAB_NEAR`: samples,
  assay, analysed, laboratory...) sit within 40 characters of its name; a lab
  named beside a P.Geo./P.Eng./QP is a lab only with lab words there too.
  QP lists had filed G Mining, AGP, Moose Mountain and SGS as labs (22 rows
  removed). `extract_service_mentions --reclassify [--provider ID] [--apply]`
  re-reads stored mentions after a rule change; a firm whose name has gone
  from a release is left alone. Onboarding can add categories that widen a
  firm's roles (engineering firms got "Metallurgical testing", MSALABS
  "Engineering"); check them on the firm's admin card.
- Outreach: `manage.py send_directory_outreach [--status | --send --limit N
| --draft IDS]` (dry run by default) mails each public, unclaimed firm
  with a published address on record once (log
  `backend/outreach/directory_outreach_log.csv`), signed "The Editor" from
  "Junior Mining Intelligence", with the CASL footer and the firm's own
  12-month numbers; `--draft` prints the text for the large firms the owner
  writes to himself. First send 2026-11-11: 13 firms.
- Public directory (Phase 2, published 2026-11-10: `DIRECTORY_PUBLIC` in
  `frontend/lib/serviceDirectory.ts` switches the noindex, the sitemap
  entries and the company/project panels, which show to superusers only
  when it is false; the menu link is "Service Directory" in the Tools
  menu's Research group, `TOOLS_MENU` in `components/SiteHeader.tsx`, which
  the homepage footer also lists). `/services` (filters: kind,
  commodity, region code, words), `/services/<category-slug>`,
  `/services/<id>-<slug>` (evidence table, quoted release sentences, the
  firm's own words and posts, claim panel); unknown ids and categories call
  `notFound()`. Data and ordering in `core/service_directory.py` (public
  statuses only, the tier never read, cached under a version key that every
  admin, claim and member change bumps); API in `core/views/services.py`
  (`services/`, `services/<id>/`, `services/sitemap/`,
  `companies/<id>/service-providers/`, `projects/<id>/service-providers/`).
  Panels: `components/services/ServiceProvidersPanel.tsx` on the company
  profile (after Reports on file) and the project page (before Related).
  A round's lead agent links to the dealer's profile on the company's
  financing page (`FinancingDealerLinks`, `financings/<id>/dealers/`, from
  the extractor's `source='financing'` mentions).
- Claims (migration 0140, `core/service_claims.py`): a signed-in user asks
  to claim or remove a profile with a work email (personal domains refused)
  and job title; a link (SHA-256 stored, 7 days) confirms the address, the
  admin is mailed, and the Claims tab on `/admin/service-providers` approves
  or rejects. A claim adds a `ServiceProviderMember` and sets `claimed`
  (`verification_method` domain_email when the email's domain is the
  firm's, else admin); a removal sets `opted_out`, which hides the firm
  everywhere, Socrates included. Members edit the basics on
  `/account/service-listing` (`account/service-listings/<id>/`); categories,
  aliases and mentions stay the admin's. Privacy policy updated 2026-11-10.
- Media kit `/advertise` (2026-11-09; published 2026-11-10: indexed, in the
  sitemap and the homepage footer): the Core Shack rate card,
  edited by the owner on `/admin/advertise` (`AdvertisingRates`, one row,
  migration 0138; terms and default prices in `core/advertising.py`
  `CORE_SHACK_RATES`; a save clears the API cache and the page's ISR is
  60 s) and the month's audience from `AudienceSnapshot` (migration 0137):
  GA4 with Singapore and China excluded and, since 2026-11-28, sessions
  on a 1280x1200 Windows screen (`EXCLUDED_SCREENS`, the proxy crawler the
  GA4 tag marks: 291 of November's first 2,041 sessions, 13 of them
  engaged; October 6) plus the database's own counts,
  frozen on the 1st at 5:20 AM ET (`tasks_advertising`, `default`);
  `manage.py refresh_audience_snapshot [--month YYYY-MM] [--apply]`.
  API `advertise/` (public, cached an hour).

---

## JMI Market Indexes (the Junior Mining Index and four sub-indexes)

Five divisor-based, capped market-cap price indexes in CAD, built 2026-10-12
from the "Junior Mining Index Proposal" doc: `jmi` (master), `jmi-gold`,
`jmi-silver`, `jmi-copper`, `jmi-lithium`. Base 1,000 on 2026-03-02.

- Rules and arithmetic: `core/index_calc.py` (module docstring is the
  spec). Universe = public, active, TSX/TSX-V/CSE, ticker set. Entry: cap
  C$5M-C$500M (price x shares), price >= C$0.05, 60 closes, a close on 20
  of the last 30 trading days; incumbents keep to C$3M-C$625M, C$0.03, 10
  of 30. Liquidity screen (median daily value >= C$10K over 63 days) is in
  the code and switches on at reference dates >= 2027-01-01, when the feed
  has three months of volume (stored since 2026-09-29 only). Cap 10%
  master / 15% sub-index; a sub-index under 15 members is equal-weighted,
  under 5 is not calculated. Commodity = `Company.index_commodity` override,
  else flagship project, else majority of projects, else stage tie-break.
- Models `core/models/indexes.py` (migration 0109): `IndexDefinition`,
  `IndexConstituent` (membership spells with the share snapshot and cap
  factor), `IndexValue` (level, divisor, `divisor_after`, coverage,
  status published/carried/held), `IndexEvent` (every divisor change),
  `ShareCountSnapshot`. Share counts come from `Company.shares_outstanding`
  at each review (no history exists), so the back-history uses today's
  counts and `live_from` on the definition marks where real data starts.
- Calendar: weekdays minus the TSX holidays, derived by rule in
  `core/trading_calendar.py` (`tsx_holidays(year)`, since 2026-10-31;
  `tests_trading_calendar.py` pins the former hand-typed 2026/2027 sets and
  TMX's 2021-2023 closures). The price feed stamps rows with the fetch
  date, so holiday rows exist and are ignored; check each new year's TMX
  schedule (posted early December) against the rule's output.
- Daily: `fetch_stock_prices_task` dispatches
  `tasks_indexes.calculate_indexes_task` (default queue) when the closes
  are in; 6:00 PM ET `retry_held_indexes_task` re-fetches once if the day
  is not published. Reviews: proposal on the second Friday of
  Mar/Jun/Sep/Dec (`propose_reconstitution_task`), applied after the third
  Friday's close (`apply_reconstitution_task`); nothing is added between.
- Commands: `index_backfill [--reset]`, `index_calculate [--date]
[--force] [--status]`, `index_reconstitute [--reference-date]
[--effective-date] [--apply]` (dry run by default), `index_verify`
  (recompute, never writes).
- A company onboarded without its ticker has no feed history, and the
  entry rule wants 60 closes: `backfill_price_history` (dry run by
  default; `--company ID`, `--since DATE`, `--apply`) writes the missing
  days before today from Yahoo's chart endpoint, never a day already
  stored, and refuses a series whose latest close is outside
  `PRICE_JUMP_RATIO` of ours or that jumps that far between two bars
  (Yahoo's closes are raw prints, unadjusted for a consolidation; re-run
  with `--since` the day after it). Published levels are not restated.
  Yahoo rounds a TSX-V half-cent close to the cent and reports the
  listing venue's volume only, so a back-filled day is a fair close, not
  Stockwatch's print. Yahoo is also the daily source for ASX and US
  listings (`StockPriceScraper.fetch_quote_yahoo`, suffixes in
  `YAHOO_SUFFIXES`; requests spaced, one retry on 429, and a run-level
  breaker after two 429s or two timeouts); a zero-volume bar there is a
  halt and gets no row, which the stale-price alarm (scope
  `PRICE_FEED_EXCHANGES`, now every exchange the fetch covers) reports.
  For TSX/TSX-V/CSE Yahoo is only the fallback for a Stockwatch transport
  miss, takes today's bar with trades in it, and never answers over a
  DEFUNCT / no-bid-ask verdict. Alpha Vantage's key is the
  25-calls-a-day tier and is the last resort. Each daily save stamps the
  day's market cap in USD (shares x close x Yahoo FX, one FX call a run)
  on the MarketData row and the company.
- Share counts: `Company.shares_outstanding` carries its source and date
  (`shares_outstanding_source` / `_as_of`). The weekly
  `tasks_share_counts.refresh_share_counts_task` (Saturday 7 AM ET) writes
  the exchange's own figure from TMX Money's quote for every TSX / TSX-V /
  CSE issuer (`fetch_share_count`, CSE as `SYM:CNX`, the insider feed's
  `symbol_override` honoured), Yahoo for ASX / US. Any change is applied;
  a 2x move is reported, and a drop the exchange's price mirrors is
  reported as a consolidation to restate with `adjust_price_history`.
  `manage.py refresh_share_counts [--company ID] [--apply]` is the dry
  run. Why not Yahoo alone: on 2026-10-14 it had Strikepoint at 102M
  against the exchange's 7.2M. The index still snapshots counts at each
  review and flags a 2x move until the admin page accepts it. After the
  walk, `core/share_count_filings.py` reads the count the company's own
  latest processed MD&A states (its `mda_share_data` section: a dated
  sentence, a table under a "date of this MD&A" header, or a share
  roll-forward) and the mail lists every filing more than 25% from the
  count on file, unless the filing is over 270 days old or a restated
  consolidation explains the gap; nothing is applied from a filing.
  `manage.py share_count_filings [--all] [--company ID]` lists the
  figures with their verdict (103 companies had one on 2026-10-19). Since
  2026-11-23 the mail also lists every close that moved 5x or more from one
  stored day to the next in 400 days, less moves accepted on
  /admin/indexes (`core/price_jumps.py`): six consolidations had stayed
  unrestated for months, found only from an answer quoting the move.
- A company stored under another issuer's symbol collects that issuer's
  closes (Power Metallic under CRE, Mogotes under ISO, found 2026-10-15 by
  the refresh's issuer-name guard). `manage.py fix_listing --company ID
--ticker SYM [--shares N] [--apply]` checks the name with TMX, backs up
  and deletes the wrong history, sets the ticker and count, writes the
  real history from Yahoo, and for an open constituent calls
  `index_calc.correct_price`: the switch from the old close in use to the
  new one is absorbed by the divisor (a `correction` event dated to the
  day it adjusted, carrying the replaced closes so a forced recompute and
  `index_verify` still reproduce the published days).
- API (`core/views/indexes.py`, cached 10 min): `indexes/`,
  `indexes/<code>/history/` (`?days`, `?overlay=1` adds the metal),
  `.../constituents/`, `.../events/`, `companies/<id>/benchmark/`;
  superuser `admin/indexes/review/` (GET flags + unassigned, POST
  `{company_id, index_commodity}`).
- Frontend: `/indexes` (tiles, chart with metal overlay, methodology),
  `/indexes/<code>` (members, changes), `components/indexes/*`
  (hand-drawn SVG chart like `MetalChart`), `CompanyBenchmark` under the
  profile's key facts, `IndexStrip` under the homepage ticker; both in the
  sitemap. Tests: `core/tests_indexes.py`.
- Live since 2026-10-13 (`live_from`); the history from 2026-03-02 is
  reconstructed. Owner decisions: ceiling C$500M. Bunker Hill was kept
  out on 2026-10-12 on a pre-split share count (1.37B, a C$4.85B cap);
  with the exchange's 47.2M it is a C$153M TSX name, so on 2026-10-15
  its history was restated 35:1 through 2026-03-05, the count accepted,
  and it enters at the December review.
- `/indexes/methodology` is the full rule page; its numbers come from
  `indexes/methodology/` (`methodology_rules()` in `core/views/indexes.py`,
  read from `index_calc.py`'s constants and the definitions, cached with
  `cache_version()`); the literals in `page.tsx` are only the fetch-failure
  fallback, keep them in step. It also discloses the feed-age scaling of
  the entry rules in the reconstructed period. `/indexes/<code>` has a Composition
  section from `indexes/<code>/composition/` (weight by commodity, exchange,
  cap band; concentration). `/admin/indexes` (sidebar + dashboard button)
  shows the next review as today's data would run it, flagged share
  counts, unassigned companies with the `index_commodity` override, and
  the latest day per index; it reads the review endpoint, which
  includes the live proposal. The screen is cached per data version and
  day (~6 s cold, 0.15 s after); every admin action bumps the version.
- Socrates tools `indexes_levels`, `indexes_constituents`,
  `indexes_company_benchmark` (`mcp_servers/indexes_tools.py`, prefix
  `indexes_`). Weekly report snapshot key `indexes` from
  `get_index_week` in `core/reports/weekly_industry.py`, rendered as the
  "JMI indexes" section in `WeeklyReport.tsx` (absent on older reports),
  in the emailed HTML / PDF (`_render_indexes_rows_html`) and passed to
  the narrative prompt as `jmi_indexes` so the executive summary can
  cite the master's week. Daily briefing (`core/views/dashboard.py`):
  `core/index_briefing.py` gives the response an `indexes` strip (level,
  day / 7-day / since-base change per published index with an open
  basket) and each watched company an `index` block (its move over the
  briefing's window against its own index on the same dates,
  `company_vs_index`; the dates are the session's, see "Briefing prices"
  under the dashboard section); the headline writers, the
  dashboard card and the Saturday briefing email all read them. An index
  is `is_new` for `NEW_FOR_DAYS` (30) after `live_from`: both surfaces
  then carry a "new" tag and a one-paragraph introduction.
- The price fetch skips TSX holidays and weekends
  (`fetch_all_company_prices`), so holiday-stamped rows stop accruing, and
  every date in it is Toronto's (`today_et`). One fetch at a time
  (`PRICE_FETCH_LOCK`): the 6 PM index retry skips while the 4:30 PM task
  is still fetching or retrying. The calendar (holiday set, trading-day
  helpers) is `core/trading_calendar.py`, shared by the index calculation
  and the stale-price alarm.
- `is_published` on a definition hides an index from every public endpoint,
  page, Socrates tool and the weekly report. A name whose close jumps 5x
  (`trading_calendar.PRICE_JUMP_RATIO`, the feed's own band) is frozen:
  `IndexConstituent.held_price` prices it every day until
  `adjust_price_history` restates the history or the admin page accepts
  the print; both releases are divisor-neutral (`restatement` / `accept`
  events). A restatement made after a spell closed restates that spell's
  count too (`restate_closed_spells`, every daily run, divisor-neutral);
  `verify` pairs each day's count with the close it was priced on, so a
  day past `through` still carried on a restated close recomputes on the
  restated count. A restatement made today for a consolidation that
  predates an open spell (`through` before the spell's first day) leaves
  that spell's count alone when the count is the exchange's of today rather
  than that count times the ratio (`_count_already_restated`): the spell
  records the marker and no event is written. Until 2026-11-22 the open path
  divided the count by any marker the spell had not recorded (Avalon's July
  180:1, restated in November, would have taken its count from 4.6M to
  25,790 at the next run; that day the marker was written by hand onto the
  eight open spells concerned). A frozen spell whose count passes the same
  test keeps it too, and is released (since 2026-11-23: its count was
  divided as well and the name sat at 1/ratio of its weight), so only the
  switch from the held price to the restated close is absorbed. A count that is nearer
  the exchange's once restated still takes the restatement; since
  2026-11-23 so do a spell that entered on a close dated on or before
  `through` (a carried pre-consolidation close the restatement has just
  multiplied, `_entered_after`: keeping the count moved the level with
  nothing to absorb it), a spell whose share-count snapshot is dated on or
  before `through`, and any spell while the company's count was last read
  (`shares_outstanding_as_of`) on or before `through`. Before a
  restatement that touches index members, play the next run in a rolled-back
  transaction and `verify`; until the run that restates closed spells,
  `index_verify` reports their days as differences, which is expected.
  Since 2026-12-05 the two restatement steps (`restate_closed_spells`,
  `apply_split_adjustments`, events dated the next trading day) are run
  right after the prices are restated and kept when `verify` is clean
  (`c:/tmp/decisions/backlog_run_2026_12_05/restate_two.py`: Sirios 15:1
  through 2026-12-02, Nevada King 5:1 through 2026-05-06, 0 differences on
  all five indexes before and after). Left to the next daily run, an open
  spell holds its old-share count against restated closes until 4:30 PM:
  Sirios at fifteen times its weight on the members list and in the Monday
  8:30 AM post's contributions. Neither step needs the divisor when the
  previous close in use is dated on or before `through`. A consolidation
  under 5x is stored by the feed and reported by nothing (Nevada King's
  0.245 to 1.17 of 2026-05-07, a 4.78x step, sat unrestated for seven
  months: the price-jump mail lists 5x and over). An accept is dated to the day whose divisor it adjusted and a
  forced recompute of that day replays it. An accepted share count is
  snapshotted at the pending review's reference date and is the baseline
  there. Moves inside 5x flow. Since C29 (2026-10-31) a no-trade day has no
  price row, so an equal-weighted basket counts a close inside the last
  `FRESH_WINDOW_DAYS` (5) trading days as fresh for the coverage gate, and
  only on a day the master published. A share-count sanity flag excludes the
  name until the admin page accepts the count (a dated snapshot).
- Every reader uses `trading_calendar.today_et()` (Toronto), never
  `date.today()`: the droplet is UTC and a day ahead from 8 PM ET. Public
  index cache keys carry `cache_version()`; `bump_index_cache()` runs after
  every run, admin action and definition save.
- Review findings and the deferred design items: `docs/INDEX_REVIEW_3.md`.

---

## Ask Socrates (the research assistant)

The Claude-backed chat is branded **Ask Socrates** everywhere (renamed from
"Claude Mining Assistant" on 2026-10-10); the human live chat is **Message the
Editor** (was "Ask the Editor"; its routes `ws/ask-editor/` and
`/admin/ask-editor` are unchanged). Persona, Socratic follow-up and the
structured sources live in `backend/claude_integration/socrates.py`; the
chat views in `core/views/ai_chat.py` build the prompt from it, the client
in `claude_integration/client_optimized.py` streams it.

- **Surfaces:** `/ask-socrates` (full page: dialogues rail, conversation,
  Evidence panel, `@company` scope, `/` focuses the composer), the modal
  (Cmd/Ctrl+K, and every header's "See what Socrates can do", which until
  2026-12-01 read "Ask Socrates": `openCapabilities` opens it on what he can
  do, `lib/socratesCapabilities.ts`, as his own message with the example
  chips under it, nothing asked; keep that text in step with the tools), the
  company dock ("Ask Socrates about X"), the NI 43-101 analyzer embed. All share
  `hooks/useSocrates.ts` + `components/socrates/SocratesConversation.tsx`;
  the send policy is `lib/chatStream.ts`.
- **Mascot:** `components/socrates/SocratesMascot.tsx`. Left click goes to
  `/ask-socrates`. The homepage's mascot passes `capabilitiesHint`
  (`?hint=capabilities`): the box opens empty and its grey placeholder reads
  Try "What are your capabilities?" (`CAPABILITIES_HINT` in
  `lib/socrates.ts`; the words are the page's, never the URL's). Until
  2026-11-22 it typed the question into the box, as the hero's "See what
  Socrates can do!" button did until 2026-11-26, when the question box took
  its place (below, "The home hero's question box"). Right click (long
  press on a phone) vibrates and plays `public/sounds/fart.mp3`.
- **Wire format additions:** SSE `sources` events (per tool result), and
  `follow_up`, `sources`, `tools_called`, `dialogue_id` on `done` / the
  blocking response; since 2026-11-26 also `first_question`, true on the
  answer that takes the account's `UserAIUsage.total_messages` from 0 to 1
  (`_is_first_question` in `core/views/ai_chat.py`, both chat paths; tests
  `core/tests_socrates_first_question.py`). Request body takes `mode` (`cross_examine`),
  `dialogue_id`, `save`. The model ends answers with a
  `[[follow-up]] <question>` line; `FollowUpSplitter` strips it from the
  stream so it only ever renders as the chip.
- **Persistence:** `SocratesDialogue` / `SocratesTurn`
  (`core/models/socrates.py`, migration 0105). Endpoints under
  `/api/socrates/` (`core/views/socrates.py`): dialogues CRUD, `public/`
  (the published answers; each renders at `/ask-socrates/q/<slug>`, in the
  sitemap; publishing itself is the admin queue's, below), `agora/`
  (anonymised recent questions, `listed_in_agora` per dialogue, opt-in and
  off by default since 2026-10-24; the empty state's Agora row shows only
  while loading, on an error or once a question is listed, fd82fb52),
  `question-of-the-day/` (templated from a release of the last 4 days,
  deterministic per day), `glossary-terms/` (the underline pass in
  `SocratesMarkdown`).
- **Published answers (2026-11-22):** an answer is public only once the
  superuser publishes its dialogue, one at a time, on
  `/admin/socrates-answers`. **Nothing is published automatically and
  nothing in bulk: which answers are public is the owner's choice alone.**
  Two batches (44 of the owner's own dialogues) were published by script
  that day at his request and taken down the same evening when he called
  that a misdirection (`/root/socrates_unpublished_2026_11_22.json`; each
  keeps its slug, so one published again returns at its address). Never
  propose or run a bulk publish. The queue is the only place and it is
  superusers only (`IsSuperUser` on its three endpoints): the dialogue
  menu's "Publish as a public answer" item and its staff-level endpoint
  (`socrates/dialogues/<id>/publish/`) were removed that day, and since
  2026-11-23 the Django admin publishes nothing: the publishing fields and
  `publish_consent` are read-only to everyone there, and to staff who are
  not superusers the title, owner, company and turns too. What the batches taught stays true for
  whoever publishes: of 55 that looked fit by title and flags, eleven were
  not when read in full (an empty answer, an answer cut off mid-table, "not
  on the platform", a +7,643% move from an unadjusted consolidation, a
  solvency verdict, a takeover shortlist); the flags only say where to
  look. The rules are
  `core/socrates_publishing.py`: the superuser publishes their own
  dialogue, or one whose owner switched `publish_consent` on ("Allow the
  editor to publish this dialogue" in the dialogue menu, shown to everyone
  but a superuser, off by default);
  a dialogue with an empty answer is refused (blank, or the client's
  `RAN_OUT_TEXT` / `NO_ANSWER_TEXT` stand-in marked partial:
  `answer_unwritten`, which the Saturday email skips too); Publish sends
  the newest turn the editor was shown (`seen_turn_id`, required since
  2026-11-23) and a turn added since is a 409, which opens a closed row's
  transcript; the public page shows the
  turns that existed at `published_at` (publishing again takes in later
  ones); switching consent off takes down a page someone else published
  (the publish and the consent change lock the same row; 2026-11-23), and
  the owner can take down any public page of their dialogue from its menu
  ("Take down the public page", PATCH `is_public: false`; only the editor
  publishes). A publish fills `public_title` from the title when none is
  typed, so renaming a public dialogue leaves the page's heading, and a
  later question never sets a public dialogue's company. Publishing touches
  neither `updated_at` nor the Saturday re-ask (its answers come after
  `published_at`, so they stay off the page).
  The editor's queue is `/admin/socrates-answers`
  (`core/views/socrates_answers.py`, `admin/socrates-answers/`): To review /
  Published / Passed; a reader's dialogue never offered is counted and never
  listed or opened; Publish is on each row (asked for by the owner on
  2026-11-23, who did not find it under the transcript) and again under the
  transcript beside the heading box, and `screen()` flags what to read for (empty or cut-off answer, nothing found, no sources, a
  view on a stock, a repeat of a published question). `public_title` is the
  page's heading when the typed question will not do, `publish_passed_at`
  the Pass mark (migration 0143). The public list and page carry `asked_at`
  and the list is in that order, newest question first.
  `/ask-socrates/answers` reads the API again on arrival: `revalidatePath`
  reaches only the pm2 instance that ran it (Next 16 keeps tag invalidations
  in process memory), so a Server Action cannot make a change show at once
  on a two-instance site; the answer page's ISR is 60 s for that reason, so a
  page taken down goes within a minute. The list's server HTML is the same
  rows (`AnswerRowList`, the Suspense fallback), so crawlers get the links.
  Tests: `core/tests_socrates_publishing.py`.
- **Output ceiling (2026-11-22):** `ANSWER_MAX_TOKENS` (16,000) in
  `client_optimized.py` is `max_tokens` for both chat paths. Sonnet 5 thinks
  by default when no `thinking` field is sent and thinking counts toward
  `max_tokens`; the 2,000 kept from Sonnet 4.6 left four of the first 207
  answers empty and one cut off mid-table, none marked. An answer that stops
  at the ceiling, or ends with no text, now says so (`RAN_OUT_TEXT`,
  `CUT_OFF_NOTE`) and is stored `partial`; since 2026-11-23 that is judged
  on the last round (a preamble from an earlier round followed by nothing is
  no answer), and an answer cut inside its `[[follow-up]]` line is whole
  (the cut question is dropped). The streamed answer asks for
  `thinking: {type: adaptive, display: summarized}` (`STREAM_THINKING`): the
  summary deltas, never shown, become an SSE `: keep-alive` comment every
  15 s, so a long silent round stays inside nginx's 300 s read timeout;
  `display` changes what comes back, not what is billed. How much the model thinks is
  `output_config.effort` (default high, not set here), the lever if output
  cost matters. Tests: `core/tests_socrates_answer_ceiling.py`.
- **Analytics:** GA4 `socrates_*` events via `trackSocrates` in
  `lib/analytics.ts`. Since 2026-11-26 (item 12 of the engagement plan,
  claude.ai/artifact/DKNJkr6QxCYMEATADzMc83): every launcher's
  `socrates_open` carries `via` (`header`, `mobile_header`, `shortcut`,
  `home_ask_box`, `guide_chip`, `guide_link`, `platform_preset`,
  `platform_panel`, `company_dock`, beside the older `mascot`, `home_hero`
  and chip names; `mobile_menu` was the phone menu's own row, sent for part
  of 2026-11-26 only, until the row was dropped for the header's button);
  until then the header button and the phone menu sent the same bare event
  and Cmd/Ctrl+K, the company dock and the guides' two links sent none.
  `socrates_first_question` fires once per account, when the final event
  says `first_question`: the trial itself, and the event Google Ads can
  import. A browser that has held a superuser session tags all it sends
  with `traffic_type: internal` and `internal_traffic: 1`
  (`markInternalTraffic`, read at each page load by
  `components/GoogleAnalytics.tsx`; flag `jmi_internal` in localStorage,
  removed by hand): the owner's questions were 69 of the 114 answers in the
  28 days to 2026-11-25. GA4 shows an event parameter in reports only once
  it is registered as a custom dimension (Admin → Custom definitions:
  `via`, `surface`, `guide`, `label`, `key`, `tool`, `step`, `user_type`,
  `internal_traffic`); until 2026-11-26 none was, so `via` and `surface`
  had been collected and unreadable since October. `User.last_login` is
  never set (neither registration nor the JWT refresh writes it): read
  return visits from `User.last_seen_at` (since 2026-12-02, once a day per
  account) or, before that, `last_briefing_seen` and the outstanding-token
  table.
- Markdown in answers is rendered by `components/socrates/SocratesMarkdown.tsx`
  (no dependency; bold, lists, tables, links, glossary underlines).
- **Tools (2026-10-14 consolidation):** 41 tools (with the two `services_`
  tools of 2026-11-09, and since 2026-11-28 `insights_liquidity` and
  `insiders_placement_takeup`: the Liquidity Screener's and the Insider
  Placement Tracker's own data, ranked in one call; `liquidity_data()` in
  `core/views/market_quality.py` is shared with the page; both gated as their
  pages in `tool_gates.RULES`), all sent on every message.
  `mcp_servers/socrates_tools.py` holds the seven that replaced 29 overlapping
  ones (`ToolRegistry.RETIRED_TOOLS`): `company_dossier` (one call per
  company), `screen_companies` (the screener: one row per company; since
  2026-12-02, with a project filter, each row counts the company's matching
  projects and gives the most advanced stage among them, its project is the
  flagship or else that one, and `total_matching_projects` counts them across
  every match: "how many gold projects in Saskatchewan" had been answered from
  the row count), `news_search` (keyword via the
  full-text index, or semantic; fetches bodies for the top text-less rows on
  the spot), `news_read_release` (full text, fetched on demand),
  `documents_search` / `documents_list`, `industry_news`. `people_tools.py`
  has `people_search_person` (management table + SEDI + releases naming the
  person + their financings + news RAG). Retired names are refused by
  `is_chat_tool`. Tool rounds cap at 8 with a nudge at 6; several tool_use
  blocks in one response run in parallel. Every tool call adds a `checked`
  row to the Evidence panel (what was consulted, found or not).
- **Tier gate (2026-11-07):** every tool result passes through
  `mcp_servers/tool_gates.py` in `OptimizedClaudeClient._route_tool_call`,
  which applies the matching page's `tier_gated` teaser below Prospector.
  A new tool with a gated page needs a rule in `RULES`. Inert while the beta
  override makes every signed-in reader Prospector. A tool server must pass
  `company_id` and `user` to `BaseMCPServer.__init__`, which assigns both:
  until 2026-11-29 `SocratesToolsServer` set them and then called it bare,
  so the dossier's sub-servers had no reader and its insider block was
  gated for everyone, beta or not (2fcfdf7f). Its sub-servers get the
  reader and no company (`_server`): `NI43101ReportsServer._resolve_company`
  falls back on its own `company_id`, and with the chat's company passed on,
  `documents_search` with no company searched every company's technical
  reports but only the chat company's financial filings.
- **Result size and hints (2026-11-24):** past about 3,000 estimated tokens
  `_route_tool_call` cuts every string in a tool result to 400 characters
  and every list to 30 rows (`mcp_servers/data_filter.py`). Keys in
  `DEFAULT_EXEMPT_KEYS` pass whole: source text, and since that day `hint`,
  a tool's own instructions to the model. The watchlist briefing's hint
  (about 1,570 characters) reached the model cut for any watchlist of ten
  companies or so. A tool tested by calling its method directly has not
  been through this filter: test a long result through `_route_tool_call`.
- **Watchlist briefing tool (2026-11-24):** `insights_daily_briefing` reads
  `core/briefing_prices.py` ("Briefing prices" under the dashboard
  section), so an answer and the dashboard give the same figures. Per
  company: `last_session_change_pct`, `change_pct` over `days_back` (1 to
  60; null or words fall back to 7) from `change_from_close_of`, and
  `closes`, the daily closes behind the window (at most 10 a company and
  about 150 a watchlist). The result opens with `period` ("the past 7
  days, to the close of Monday, November 23, 2026") and its hint ends on
  how to name it. A hint lowers the rate of a wording slip and does not
  remove it: with "not this week" beside each figure the model still wrote
  "this week" in its own closing line; with `period` as data and the rule
  last, none of five live answers did (one wrote "through the week" of the
  week before's sessions). To sample wording before a deploy: on the
  server, load the edited tool file in a throwaway process, put its method
  on the deployed class and call `views.ai_chat.answer_question` with
  `options={'save': False}` as the service user. Each answer is billed and
  counts as a message for that user; none is saved as a dialogue.
- **Site content (2026-11-07):** `mcp_servers/site_tools.py` has
  `properties_search` (active listings), `reports_weekly` (the Weekly Snapshot
  by section) and `events_upcoming`. `import_guides` also copies the index
  methodology, each tool page's help text, pricing, the platform tour, the
  board explainers, the privacy policy, and since 2026-11-23 the Core Shack
  and media-kit pages (Socrates had told a reader the Core Shack was not a
  feature) into `Guide` (`kind`), and the
  glossary's expanded text (`/glossary-extras.json`, from
  `lib/glossaryTermExtras.ts`) onto `GlossaryTerm`. Pages that mix live data
  with prose are read only where the markup has `data-socrates-content`.
- **Web access (2026-11-07):** `company_web_read` (site_tools.py) reads one
  page of a company's own website: host must be `Company.website`'s (or its
  www twin) before and after redirects, SSRF-checked `fetch_page`, no
  browser, cached a day. Anthropic's `web_search` / `web_fetch` (basic
  versions, `WEB_ALLOWED_DOMAINS` in `client_optimized.py`: newswires, trade
  press, exchanges, regulators; 3 searches and 3 fetches an answer) are
  switched by `SOCRATES_WEB_TOOLS` in the server `.env`, **on since
  2026-11-07**. A change needs only `systemctl reload gunicorn` (each worker's
  `load_dotenv()` reads it); Celery does not, the Saturday re-ask is always
  without them. $10 per 1,000 searches plus result tokens; one measured web
  answer (2 searches, 2 fetches) was ~287K prompt tokens with cache reads,
  at most ~$0.60. The search allowlist leaks `sec.gov`: every search
  returned 4-5 EDGAR results despite `allowed_domains` (other off-list
  hosts stayed out); left as is by the owner. `web_fetch` does enforce it
  (`url_not_allowed`), so a sec.gov page is never read in full.
  The chat loop resumes `pause_turn` (3 at most); web results are `web`
  Evidence rows and `web_search` / `web_fetch` entries in the tool_log.
- **Cost ledger and web governor (2026-11-07):** every answer writes a
  `SocratesSpend` row (`core/models/socrates.py`, migration 0134) from the
  API's own usage summed over its requests: uncached input, 5m / 1h cache
  writes, cache reads, output, web searches and fetches, priced by `PRICES`
  in `core/socrates_costs.py` (Sonnet 5: $2 / $2.50 / $4 / $0.20 / $10 per
  MTok, $0.01 a search; a new model needs a row there or it counts $0 and
  the page flags it). Written by `OptimizedClaudeClient` for saved and
  unsaved answers, failed ones and readers who left mid-stream
  (`outcome`). Below the `.env` master switch, `web_policy` decides per
  answer from `SocratesCostSettings` (one row, edited on
  `/admin/socrates-costs`, applied to the next question): who (off / staff
  / paying subscribers / everyone), searches and fetches per answer, and a
  daily and monthly web budget (Toronto days); from `step_down_pct` (80%)
  of either, the reduced allowance (1 and 1); at 100% off until midnight or
  the 1st. It fails closed. The web budget counts the whole cost of the
  answers that used the web. Each crossing mails the report recipients
  once (`check_budget_alerts`). The Monday quality mail carries the cost
  section and the week's cost in its subject. `core/anthropic_usage.py`
  reads Anthropic's own bill (Usage and Cost Analytics API, raw HTTP since
  SDK 0.75.0 has no client for it) with `ANTHROPIC_ADMIN_API_KEY` in
  `.env` and compares `claude-sonnet-5`'s cost (Socrates alone uses that
  model; keep it so) with the ledger per complete UTC day, cached an hour.
  Not active: the account is an individual org, which the Admin API
  refuses (BACKLOG, 2026-11-07); the page says "not checked".
- **Question context:** `core/socrates_context.py` resolves the companies
  (name or ticker), projects, people and metals a question names and puts a
  verified card per company into the system prompt before the model runs.
  A project is also found by its leading word written capitalised ("Storm's
  mineral reserve", 2026-11-28) when that word starts exactly one active
  project's name and is not in `_HEAD_STOPWORDS`, is not preceded by another
  capitalised word (a possessive is fine) and is followed by nothing
  capitalised but the project's second word or an abbreviation. Replayed over
  the 239 questions on file: 5 added, all right; the first, looser rule had
  also taken Freegold Ventures, Meta Critical Minerals, Newmont and Timmins.
- **Release bodies:** the scrapers store title/date/URL; `core/news_bodies.py`
  fetches the body the moment a row is created (`tasks_news_bodies`, scrape
  queue, two browser slots) and records the outcome on the row
  (`body_status`, `body_source`, `body_attempts`, `body_checked_at`).
  `manage.py fetch_release_bodies` (dry run by default; `--include-final`
  takes every release without a body), `/admin/news-bodies` (coverage by
  age, outcomes, retry with browser, run the sweep),
  `NEWS_BODY_FETCH_AUTO=0` switches the per-release enqueue off.
  - **A stored text with no chunks (2026-11-30):** the financing auto-fill
    (`financing_extraction._store_full_text`) stores a body and embeds
    nothing, as does a fetch whose embed failed, and the 3 AM embed run
    reaches only releases dated in its 30 days (each company's newest 20):
    81 such releases that day, nearly all financings. 3:50 AM ET
    `embed_stored_bodies_task` chunks and embeds up to 200 a night from the
    stored text, any date, nothing fetched (`news_bodies.embed_stored_bodies`;
    a text the processor refuses is counted and left). Tests:
    `core/tests_news_stored_embed.py`.
  - **Sources (2026-11-22, migration 0141):** a release is read through
    `SOURCES` in order until one gives a text that reads like a release
    (`reads_like_release`: 600 characters and three of a release's marks,
    one of them naming the issuer; measured on 4,000 good bodies and 468
    refused ones, 95.6% against 5.6%): `page` (plain request), `pdf` (a PDF
    the page links or embeds, any host, that opens with the headline:
    `pdf_is_the_release`), `wp` (the site's WordPress API and the PDF
    attached to the post, when the page is broken or thin: every Globex
    release page answers 500), `browser` (rendered), `browser_pdf` (a PDF
    the rendered page links, including one the plain page linked that a
    plain request could not get; until 2026-11-23 that one was never asked
    from the browser). A text that does not read like a release is
    kept only when nothing better is found and it is not a cookie banner
    or another headline's page. Before that day 400 characters of anything
    was a body: 308 of the 994 releases without one had stored a menu, a
    ticker bar or a disclaimer. Nor, since 2026-11-26, the site's template
    with nothing in it (`template_stub`): the headline, then under 80
    characters that are not a date before an "About <company>" paragraph.
    Adyton's rebuilt site keeps such a page for each release before April
    2025, and 23 were stored as text that morning (cleared, marked
    `duplicate`). Replayed over the 1,472 stored texts that do not read like
    a release, it refused 6 more, all stubs (Hercules 3, Viva Gold 2, Puma 1;
    cleared that morning, backup `stub_rows_clear-20261126-064135-665635.json`:
    Viva Gold's two were then read from the PDF their pages link, the other
    four have no text anywhere on their sites and are `short`). Nor, since
    2026-12-03, a page of the headline, its date and the page around them
    with no "About" paragraph (`no_release_sentence`: after the cookie
    banner, no line of ten words or more that is not furniture or the
    headline; a line of 60 words always counts): Cerro de Pasco's rendered
    pages, a banner, the headline, the date, "View Presentation" and the
    newsletter box, had been stored as 24 texts, one summarised. Replayed
    over the 1,031 stored texts that do not read like a release: 34 refused,
    every one a stub or a link page (the first version refused Legacy Gold's
    short release over "per share", so furniture is matched by its own
    phrases). Since 2026-12-04 a consent banner printed after the page
    (GDPR Cookie Compliance's "This website uses Google Analytics ...",
    Complianz's "technical storage or access"), a sign-up box ("keep you
    posted") and the line after a "Previous Post" / "Next Post" line (the
    neighbouring release's headline, `_NEIGHBOUR_LINK`) are furniture too:
    replayed over the 1,424 texts on file that do not read like a release,
    any status, 19 more refused, all stubs (Headwater 10, Pelangio 4, Aston
    Bay 2, Peruvian, Rokmaster, RPX), none no longer refused.
  - **A summariser verdict judges the text, not the release:** `apply()`
    calls `on_verdict`, the row goes to `reread` and the sources after
    `body_source` are queued; after a verdict only a text that reads like a
    release is stored; `rejected` means every source was judged (videos,
    interviews, conference notices end there, correctly). A verdict with no
    `body_source` (before 2026-11-22; 220 of them judged a listing teaser)
    starts again from the page. The verdict still goes with the URL
    (`set_release_url` clears it); the admin's single-release retry
    overrides it. A `rejected` row stays in the table (it keeps the address
    known to the crawl) and, since 2026-12-03, out of the public lists:
    the news tab, the archive page, `/news` and the archive's `news_count`
    filter on `NewsRelease.shown_q()`, which keeps a rejected row a
    recorded financing came from (`financing_flag` reviewed_financing:
    Osisko Development's notes closing, 18577). Before, 98 at active
    companies showed with their text cleared (Purepoint's commentary,
    interviews, webcasts). Since later that day the dashboard briefing and
    its since-last-visit count, the alerts digest (and so the Friday
    Snapshot's watchlist block), the weekly report's release lists and
    Socrates' keyword `news_search` and `company_dossier` apply it too; a
    release read by id or address (`news_read_release`) is still read.
    Tests: `core/tests_news_shown.py`. A person's verdict on a row (a deck
    link, a newsletter, a paid media feature in the company's news list) is
    `news_bodies.reject_by_hand(release)` (2026-12-03 afternoon): text,
    summary and chunks removed, `rejected`, and `summary_model`
    `editor_not_a_release` (`EDITOR_REJECTED_MARK`), which no fetch reads
    over (a company's retry on the admin board, `--include-final`, a chat
    tool's quick read; until then such a row carried the status alone and
    any of the three put it back with whatever its page gave) except the
    admin's retry of that one release; a body stored then, or pasted,
    clears the mark. Back up first, revalidate the company after. Since
    2026-12-04 the editor does it from the Django release list: the action
    "Not a release" (`NewsReleaseAdmin.mark_not_a_release`) backs the rows
    and chunks up (`admin_not_a_release-*.json`), leaves any row with a
    financing flag or round, and drops the companies' cached pages. Tests:
    `core/tests_release_admin_not_a_release.py`.
  - **Page text (2026-12-11, `financing_extraction.html_to_text`):** two
    strings of a page are joined, as a browser shows them, when only
    `<strong>`, `<b>`, `<em>`, `<i>`, `<u>` or `<sub>` stand between them
    and both are in one `<p>` or `<li>` (`page_text`). A line break stood
    between every two strings, so '("<strong>Gladiator</strong>" or the
    "<strong>Company</strong>")' came out over five lines (1,057 stored
    texts), "U3O8" over four, and a claim set partly in bold was no line
    of eight words for the card. Not across `<span>` or `<a>` (a site's
    CSS may set them as blocks: 'Corporate' + 'July 28, 2026') or `<sup>`
    (a footnote mark glued to its word), and not where the next string
    opens with a capitalised word after a full stop, a letter or a bold
    run (a heading run into its paragraph: Mundoro's "Projects.<strong>
    Regional Setting</strong>The Timok"). Measured on 225 pages fetched
    again (`inline_join_narrow.py`, `inline_join_j4.py` in
    `c:/tmp/decisions/backlog_run_2026_12_11_p3/`): the defined terms
    whole in 553 of 569, every join left one a browser shows (subscripts,
    words a site split in its markup), 35 texts changed downstream; the
    wider join of part 3 had glued 253 pairs in 48 texts. New reads only:
    the stored texts were not read again for it. A Mailchimp campaign page
    loses the archive's bar (`#awesomewrap`), the email's preheader and
    the hidden inbox preview (Frontier Lithium's 21 texts opened with
    600 to 800 characters of them; read again that day,
    `mailchimp_apply.py`; AuMEGA's "CEO Holiday Message" on the same host
    marked not a release), and a bar after the dateline's date counts as a
    dateline in `reads_like_release` (Frontier's "Sudbury | November 26,
    2026 |": its 15 texts, and no other of 25,585, became releases).
  - **Browser:** a bot wall is asked again in the same session
    (`_browser_crawl`; Cloudflare shows it on the first load only, and
    crawl4ai reports it as a failure, which the old retry did not count); a
    page under 500 characters is read once more at network idle; an ASP.NET
    page is one `<form>` and `html_to_text` keeps a form that holds most of
    the page (Q4 sites came out as no text). A PDF behind a wall is fetched
    by the page itself (`fetch_bytes_browser`, same-origin `fetch` after the
    home page clears), with the browser's own user agent first: SiteGround
    answers 502 to a browser claiming another Chrome than it is. The
    residential proxy does not get past Cloudflare's challenge; the
    same-session retry does.
  - **Moved pages:** a URL that answers 404, redirects to a page without
    its slug (`landed_elsewhere`: discoverysilver.com to the home page of
    dsvmining.com), or loads empty is looked for at the same path on the
    new host, at the pages the stored address links under the headline
    (West Point's day archives), at `alternate_urls` (404 only) and on the
    company's listing (`listing_urls`); a page found by a link must state
    the headline (`carries_headline`: looser tests took another Westhaven
    release with a like headline) and the row is repointed. Read without the
    browser, only a text that reads like a release is taken at another
    address, as at the stored one (`_moved(strong_only=)`, 2026-11-23).
    A page found by a link must also be of the row's own day (2026-11-25,
    `day_gap` / `dated_otherwise`): its address's date or its dateline (the
    first full date past the headline that is not one it refers back to)
    within 14 days; one 4 to 14 days off is held while the other links are
    tried, and the link whose address states the row's day goes first
    (`_by_day`). Companies reuse headlines: 19 rows had been moved onto
    another release under the same words (Grizzly's five "Announces Private
    Placement", Lahontan's yearly drill-rig release). A move that keeps the
    stored slug (repaired url, same path on a new host) is not checked:
    Thunder Gold's rows carry the day each was posted, months after the
    dateline. The page a redirect lands on is taken for the release only
    when its source vouches for the text (the PDF under the headline, the
    site's own record of the post) or it is the release's own page under
    another slug (`landed_on_the_release`, 2026-12-03: not the site's root,
    the headline stated near the top, and no link under the headline to
    another page). Until then any text that read like a release was kept: a
    home page's news list has the symbol in brackets, "Announces" and a
    contact line, and Andina's R31505 (posted again under a new stamp, the
    old address 302 to `/`) stored the home page's 6,548 characters. Such a
    page's link under the headline is now followed and the row repointed.
    A move onto an address another row of the company holds is not made
    (2026-12-03, `set_release_url` returns False, `address_holder`): that
    row is the release and this one its copy. The fetch records `duplicate`,
    a paste is refused ('the address of release N'), `repair_release_urls`
    and `resync_company_releases` report and skip (a swap inside one resync
    batch still goes, `vacating`). That day seven addresses each held two
    rows (Honey Badger twice, Highland Copper, Red Metal, and three Scout
    PDFs a repair script had moved rows onto; all merged that evening); the
    store matches an exact address first, so a move is the one path to such
    a pair. Tests: `core/tests_release_address_holder.py`.
  - **A text that is not this row's (2026-12-03, `another_releases_text`,
    `pdf_is_the_release`).** Two refusals in the walk, both found by
    scanning the texts on file for rows that name other headlines or share
    a text. (1) A text another row of the company already holds under the
    same headline, datelined on that row's day and not on this one's (3
    days either way), is refused as 'same body as a different release'
    (`duplicate`, final; a pasted text meets the same test in
    `store_pasted_body`): a release the site posted again weeks later
    (NexGold's copies beyond the store's 3-day same-headline match), a
    day/month-swapped twin from a history crawl (Renegade, Tiernan), or an
    address that serves another release of the same name (Starcore's
    `/news/2025/starcore-reports-q3-results/` gives the 2026 release).
    Compared from the headline on, 1,500 normalised characters; two rows of
    one day (a page and its PDF) and a text with no dateline are left
    alone. Replayed over the 1,936 rows with a repeated headline: 21
    refused, each one of those three kinds. The row stays, text-less, for a
    person: a copy is deleted, a real release of the same name kept. Once
    an address has given another release's text the walk ends there: the
    PDF that page links is the same release in another layout (e2c06958).
    The other row may also carry another headline: a text that does not
    state this row's headline, and states near its top (3,000 characters)
    the headline (40 characters or more) of a row dated on the text's
    dateline, is that row's. Greenheart's seven addresses of 2024-25 serve
    its releases of 2026; replayed over 26,018 texts, 14 named, all wrong
    texts. Not for ASX companies: a form's own title is on every such form
    and its dates are no dateline (7 false hits before that guard). Since
    that afternoon "ASX company" is `news_bodies.files_exchange_forms`:
    stored with exchange `asx`, or `Company.files_exchange_forms` ticked
    (Django admin; migration 0160 ticks Mithril, Resouro, AuMEGA, Southern
    Cross and Orosur, which file ASX or AIM forms and are stored under
    their Canadian exchange). The dateline move asks the same function. (2) A
    linked PDF that calls itself a corporate / investor presentation or a
    fact sheet in its first 1,500 characters is not the release unless the
    headline names one or the PDF states the headline's first 25
    characters: the word test alone passed the company deck most release
    pages link (three years of "Latin Metals Reports AGM Results", Cassiar,
    Nobel, Wallbridge, Osisko Development's Q1 results: 10 of 515 texts
    taken from a linked PDF). `c:/tmp/decisions/same_text_pairs_scan_2026_12_03.py`
    and `listing_bodies_scan_2026_12_03.py` are the scans. (3) Since that
    evening an address that redirects to the site's root offers only a PDF
    linked under the headline (`landed_on_root`, `linked_pdf_urls(named_only=)`):
    Cassiar's "Intersects Significant Gold Mineralization at Taurus Deposit"
    lands on the home page, whose fact sheet names the company, the deposit
    and gold and never calls itself a fact sheet in its opening, so it passed
    (2) and was stored twice. Survey of the 505 texts on file from a linked
    PDF (one request each, `root_landing_pdf_survey_2026_12_03.py`): that row
    alone lands on a root. (4) A PDF whose link names a presentation, a fact
    sheet, a deck or an investor / media kit is not offered at all
    (`_DECK_LINK` in `linked_pdf_urls`), unless the link is the headline or
    the headline names one: Cerro de Pasco's release pages hold no release,
    only "View Presentation" and "View Factsheet", and the fact sheet passed
    the word test (a re-read that evening stored it before the rule; it was
    stopped). Survey of the same 505: 5 pages with such a link and a text
    that does not state its headline (two Cerro fact sheets, Sonoro's 2020
    New Year message holding its 2026 deck, DFR's research report, Silver
    Dollar's offering-document row), 8 where the text states it.
  - **Retries:** daily up to `MAX_ATTEMPTS` (3), weekly to 6, monthly to 9
    (`retry_due`); `not_found` on the weekly and monthly steps only. A read
    made without its browser slot, and a chat tool's quick read, is not an
    attempt and leaves no trace unless it stores a body
    (`fetch_and_store_body(count_attempt=False)`, `_record`'s `keep_row`;
    `_record(count_attempt=False)` alone still writes the outcome uncounted,
    as `repair_binary_bodies` needs; until 2026-11-23 it wrote its status and check
    date, which put the weekly step back each time). The task counts an
    attempt before the walk (`start_attempt`): a walk the hard time limit
    kills is an attempt all the same, and the soft limit is re-raised past
    the sources' broad excepts and recorded as `error`. The 2:15 AM sweep
    takes 300 due rows, newest first, of every year (the last 365 days
    only until 2026-11-22: 6,600 older releases had no body and most had
    never been tried), queued 12 s apart for the two browser slots.
    Until 2026-11-22 the third attempt was the last for good.
  - Fetches for one host are queued 5 s apart (`enqueue_body_fetch`, since
    2026-11-14; the command spaces 20 s); the soft-404 check reads past a
    cookie banner and counts a long page whose error is a line of its own.
  - A PDF release is read through its text layer (25 MB cap); until
    2026-11-14 it was stored as its raw bytes, 140,612 byte chunks and
    vectors cleared that day. `manage.py repair_binary_bodies [--apply]`
    re-reads byte bodies and removes byte chunks; its strict test spares the
    drill tables that `looks_binary`'s letter ratio flags at chunk size.
    pdfplumber writes `(cid:N)` for a glyph its font maps to no character
    (bullets in most releases, whole words in a PDF set in an embedded
    font); since 2026-11-30 `_GLYPH_CODE` takes them out in
    `_extract_pdf_text`, `_sanitize_text` and the "short" test of
    `_body_rejection` (16 texts carried them, 0.1% to 92%; rebuilt from their
    own text, `c:/tmp/decisions/glyph_texts_repair_2026_11_30.py`). Tests:
    `core/tests_pdf_glyph_codes.py`.
  - **Long runs:** never queue a fetch with a countdown past about 90
    minutes. The broker's `visibility_timeout` is 2 h, after which Redis
    hands a reserved task to the worker a second time, and a worker restart
    leaves reserved countdown tasks parked in the `unacked` hash until then.
    `fetch_release_bodies --drip` (under nohup, as the service user) sends
    each fetch when it is due; `--gap 15` suits the two browser slots (at 4 s
    a run of hundreds waits five minutes for a slot and reads without one);
    `--skip-days` leaves out the newest days, `--skip-checked-hours N` the
    rows a fetch has looked at in the last N hours (start a stopped run
    again with it; a reboot ends a `--drip`). A forced fetch of a row that
    has a body is skipped, and so is a second delivery of the same task
    (its id is kept in the cache for `TWIN_TTL`, 6 h, once it has run). Until
    2026-11-23 any forced fetch of a row checked in the last 30 minutes was
    taken for a second delivery, the admin's company retry included. The
    all-years backfill of 2026-11-22 (7,513 releases) ran this way:
    `/root/body_backfill.log`.
  - Known limits after the 2026-11-22 trial: pages that render on some
    reads only (Stallion, Green Bridge; the retry steps are for these),
    Golden Cariboo through the proxy (144-177 s a read), and releases whose
    page the site no longer has anywhere (Hi-View, Arya, First Canadian
    Graphite).
- **Full-text indexes:** GIN on `news_chunks.text`, `news_releases.search_vector`
  (a stored generated tsvector of `full_text`, migration 0125, deferred by
  the default manager; the expression index it replaced re-parsed every
  body on a sequential scan, 83 s; changing the expression is RemoveField +
  AddField and rewrites the table under a lock, and such a migration is
  deployed code-first: old code names the column in its INSERTs, which a
  generated column rejects)
  and `document_chunks.text` (migrations 0111/0112); the BM25 arm of the
  retrievers filters candidates through them (`_has_fts_index`).
- **Quality:** every turn stores `duration_ms`, `rounds`, tokens, `tool_log`
  and `negative` (migration 0113, `core/socrates_quality.py`); Monday 7:30 AM
  `tasks_socrates.socrates_quality_report_task` mails the superusers;
  `admin/socrates-quality/` returns the same numbers.
- **Financing hygiene:** 11:30 PM `tasks_financing_hygiene.financing_hygiene_task`
  runs `supersede_recorded_flags --apply`, `backfill_closing_flags --apply`,
  reopens confirmed flags that produced no record, and counts rounds with no
  close amendment or source flag (listed in the weekly quality mail). Since
  2026-12-08 (2aebc0f2, 30ca0adc) the supersede pass holds for the reviewer
  an unread flag (no `stage`: found late, or the auto-read off) whose first
  round to close was announced more than 30 days after the release, and a
  headline naming a loan, credit or financing facility, a term loan or a
  notes offering against an equity round: on 2026-12-06 it had linked 181
  found-late announcements of 2024-25 to rounds of 2025-26, the 2025 rounds
  not being on file yet. Replayed over the 1,922 links on file, both rules
  refuse only wrong ones. Since 2026-12-10 (a4aa7d5c) a flag read as a final
  closing is not taken for a copy of a closed round of the same amount whose
  prices are all other than the flag's (it is held, named): Athena closed a
  C$2M unit round at C$0.20 and, 16 days later, a C$2M flow-through round at
  C$0.26 that was still open on file. Dry-run the pass after recording
  rounds by hand and read what it would link.
- **Since 2026-11-03 (engagement overhaul):**
  - A signed-out visitor's question survives sign-up. `useSocrates` saves it
    (`lib/pendingAction.ts`, sessionStorage, 30 min) and fires
    `socrates_signin_prompt`. Registration then reloads the same page, or
    goes to `/dashboard` when nothing is pending. After the reload, the same
    surface (page, modal via `AssistantProvider`, a company's dock, the
    NI 43-101 embed) sends it, counted against the cap.
  - The account card and the sign-up form (2026-11-26, item 2 of the
    engagement plan): of the 38 visitors who pressed Ask signed out in the
    28 days to 2026-11-25, 27 left at a six-field form headed "Create
    Account".
    - The card opens "Your question is saved..." (`QUESTION_SAVED_LINE`).
      `questionSaved` from `useSocrates` is false after an expired session,
      where nothing was kept and the card keeps `SIGN_IN_LINE`. Its button
      reads "Create free account and get my answer", and it links the newest
      published answer, the scoped company's when one exists
      (`answer_click`, `via: account_card`).
    - `RegisterModal` reads the pending action itself (`peekPendingAction`),
      so every page that renders it gets the heading for a saved question or
      Watch, the question quoted, and one line from the offer payload. It
      asks for a full name, an email and a password, then the role as a 2x2
      grid: required and never preselected, because it is the audience count.
    - No username and no confirm-password. `register_user` builds the public
      @handle from the name (`_username_candidates` in `core/views/auth.py`:
      jane-doe, jane-doe-2; a number from the start for a reserved word or a
      name with no Latin letters), never from the email address, which forums
      and events do not show. A username that is sent is still used. No page
      lets a member change a name or a handle afterwards.
    - Tests: `core/tests_registration.py`; `tests/mobile/modals.spec.ts`
      measures the dialog at every width.
  - The home hero's question box and the phone header (2026-11-26, items 1
    and 6 of the engagement plan; the hero rebuilt on 2026-12-01).
    - `components/socrates/HeroAskBox.tsx` stands where the gold "See what
      Socrates can do!" pill stood: that pill typed "What are your
      capabilities?", which returned a 285-word feature list and spent one of
      a visitor's three questions. A question typed in the box opens the
      modal already sent (`open(text, "home_ask_box")`); the line under it
      reads the offer payload (`signupChatLimit`, fetched in `app/page.tsx`).
      Since 2026-12-01 (below 640px that morning, 3aa2617c; at every width
      that afternoon, 64186d0d) no Ask button stands beside the box: a 44px
      send icon sits inside its right end and is the form's only submit
      button, so Return submits. The grey hint names Socrates and is the
      first entry of a list that fits the box, measured by wording and font
      size, because a hint wider than the box ends in an ellipsis:
      `PHONE_HINTS` below 640px ("Ask Socrates about a company, a
      financing…" from 16px down to 13px, then "Ask Socrates about a
      company…"), `WIDE_HINTS` from 640px, which leads with "…, a drill
      result…" (about 440px, room from 768px). Before the box is measured
      (the server, the first paint) the middle wording at 16px.
    - Under the box, one row at every width: the "Try asking…" dropdown
      (`HeroExamplePicker`: a native select laid transparent over a
      chip-shaped label, 16px so iOS does not zoom; first "See what Socrates
      can do", which opens the pop-up on his capabilities as the header's
      button does (`openCapabilities`, `via: home_hero_capabilities`,
      nothing sent; the owner, 2026-12-01), then the three
      `HERO_QUESTIONS` and `HERO_MENU_EXTRA`'s "Best recent drill results",
      two consts because `tools/socrates-presets.mjs` names their places by
      them) and Recent Company News as a filled gold pill (slate 950 on gold
      500, 8.6:1). They replaced three chips and a slate news link, which
      took a phone four rows (about 200px) and a 640px screen as much. A
      pick does what a chip did (`lib/chipAsk.ts`): a member's fills the
      box, a signed-out visitor's is asked in the pop-up, GA4 `via:
home_hero_menu` (the chips' `home_hero` no longer fires). A closed
      select on Windows takes an arrow key or a typed letter as a pick with
      no list shown, and Tab then ArrowDown asked the first question at
      once: those keys (`PICK_KEYS`) call `showPicker()` instead. The hero
      is 378px tall from 768px (458 that morning), 426px at 640px (690),
      with the "Read an answer" row gone (below).
    - Below 640px (3aa2617c to a0abf8a7) the hero is a grid: Socrates (80px
      under 360px, 96px above) in a column his own width, the beta badge,
      its line and the headline beside him, the rest centred under both. An
      empty flexible column either side centres the pair, and for that the
      text's column must be as wide as its longest line (a column of wrapped
      text is as wide as its room, its lines ending short of it: the pair
      sat 17px from the left edge and 40px from the right at 440px). So
      below 480px the badge's line and the headline break where they are
      told to and do not wrap (`max-sm:whitespace-nowrap`), and the headline
      is 19px under 360px (at 20px `text-balance` put it on three lines).
      The three wrappers are `display: contents` from 640px. One beta
      message at a time (the owner, 2026-12-11): the badge's pill ("Open
      Beta · 100% Free") stands down while the site's dismissible banner
      shows and comes back when it is dismissed; its line stays. Both read
      `useBetaBannerShowing` (`lib/betaBanner.ts`, false on the server), so
      they change in one render; `tests/mobile/home-hero.spec.ts` holds it. Above the hero
      the JMI band's "What the JMI indexes measure" sits at the top of its
      44px target and the lower 12px hang into the hero's top padding
      (z-10), so that row is 32px; the offer line, the dropdown row and the
      Platform Map under the hero are spaced tighter (b942f356). The
      hero's last row was "Read an answer: <the newest published answer>"
      until 2026-12-01, when the owner had it taken off at every width
      (`fetchLatestAnswer` in `app/page.tsx` went with it); the dropdown row
      ends the hero now, 8px above the next block on a phone, 16px at
      640px, 24px from 768px. "Read published answers" stays under the map.
      The phone hero is 389px at 375 and 390px (776px before that day).
    - One sentence under the h1 says who Socrates is; its count is
      `stats.companies` floored to the nearest 50. The mascot is unchanged
      (the owner set its hint himself on 2026-11-22).
    - The hero's text column carries `min-w-0 max-w-full`. Without them it
      is as wide as its widest unbreakable child, then the "Read an answer"
      link (a label that does not shrink plus the whole title): with a
      54-character title that day the column was 434px in a 358px container
      and the chips and that link ran 22px past each edge of a 390px phone
      (57px at 320px), on the live site. The section's `overflow-hidden`
      cut them off, and the mobile suite's `findEscapees` does not report
      what an ancestor clips: measure such a column directly.
    - Below lg the header shows `AskAssistantButton phone` beside the menu
      trigger (`via: mobile_header`; since 2026-12-01 "See what / Socrates
      can do" on two lines of 11px from 360px, "What he / can do" below, one
      line from 440px), on every page but `/ask-socrates` itself. Until then Socrates
      was only inside the menu there, and phones bring 59% of ad clicks. The
      menu's own first row, "Ask Socrates", was dropped the same day (the
      owner's call): with the panel open it sat right under the header's
      button. On `/ask-socrates` a phone therefore has no launcher, which is
      the page itself.
    - Between lg and xl (1024-1279px) the desktop row makes room for the
      button's two lines (`DESKTOP_TIGHT` / `DESKTOP_GAP` in
      `SiteHeader.tsx`, 2026-12-01: 8px side padding on its buttons, a 48px
      logo, an 8px gap before the account controls), and a signed-in
      member's name shows from xl only: with a 15-letter name Logout ran
      41px past a 1024px screen.
    - The phone menu (`#site-menu`) hangs under the header
      (`absolute top-full`, out of the page's flow as the Tools dropdown is,
      so opening it moves nothing) and ends at the bottom of the screen wherever the
      header is: its height is the screen's less the header's own (`--nav-h`
      on the nav: 3.5rem below 640px since 2026-12-01, 4rem from 640px; keep
      it in step with the row's `h-14 sm:h-16`, and the company profile's
      sticky tab bar's `top-14 sm:top-16`) and the
      header's top edge on screen (`headerTop` in `SiteHeader.tsx`: the beta
      banner's 44px with the page at its top, 0 once the page has scrolled
      past it or the banner is dismissed), read as the menu button is
      pressed and again on scroll, resize and a change of the page's height.
      The list of links scrolls and, for a signed-out visitor, Login and
      Register are pinned under it. Before, they were the last row of a
      1,375px list in a panel that took only the header's 4rem off its
      height: with the banner up the panel ran 45px past the screen and the
      two buttons showed 15px of their 44 however far the list was scrolled
      (the owner found it on a phone). `.mobile-nav-overlay` is solid: out
      of the header's box the panel has no glass behind it, and at 95% the
      page's text read through the rows.
    - The menu's scroll lock is `overflow: hidden` on the root element,
      never on `<body>`. `<html>` has `overflow-x: hidden`, so body's
      overflow does not pass to the viewport: a body with `overflow: hidden`
      is a scroll container of its own and the sticky header sticks to it,
      at the top of the document. From 2026-08-24 to 2026-11-26 the lock was
      on body, and a menu opened part-way down a page was off screen above
      with its header (Chrome moved the page by the panel's height as well;
      Safari, which has no scroll anchoring, showed the panel's tail over
      the top of the page), in a narrow desktop window too, and the page
      behind still scrolled. No test opened the menu anywhere but at the top
      of a page; `tests/mobile/navigation.spec.ts` now opens it 600px down
      two pages and checks the header, the panel's ends, both buttons and
      that the page behind does not move. A classic scrollbar's width is
      padded back while the lock holds, so a narrow desktop window does not
      shift. Since 2026-11-28 the menu, `Modal` / `useDialog` and the
      property filters sheet share one counted lock, `lib/scrollLock.ts`
      (until then the other two locked body, with the same faults), so a
      dialog opened from the menu does not release the menu's lock.
    - `next dev` runs React StrictMode (`reactStrictMode` in
      `next.config.ts`), which mounts, unmounts and mounts again: the
      modal's first question is sent, aborted by the unmount, and not sent
      again (`firedInitial`), so a signed-in question opened with
      `open(question)` stays on "Thinking" in development only. Check that
      path against a production build.
  - The first question after sign-up (2026-11-26, item 3 of the engagement
    plan). Of the 35 accounts opened from 2026-11-03 to 2026-11-26, the 14
    that asked anything all did so within ten minutes of signing up, seven
    in the first minute; the other 21 never asked. 22 of the 26 sign-ups GA4
    recorded in the 28 days to 2026-11-25 reloaded the page they were on
    (/companies 8), where nothing mentioned Socrates.
    - `register()` leaves a mark (`markNewAccount`, sessionStorage
      `jmi_new_account`, good for 10 minutes) when the registration carried
      no saved question and no Watch (a question is sent as before; a Watch
      keeps its Saturday-email offer and gets no second prompt).
      `components/socrates/FirstQuestionOffer.tsx` (in `ClientLayout`) takes
      the mark on the page load that follows and opens the pop-up on the
      offer (`openWelcome` in `contexts/AssistantContext.tsx`;
      `SocratesWelcome` stands where the example chips do): "Your account is
      ready. Ask your first question.", one question written out, one
      button. One tap sends it and spends one of the three; the box under it
      takes a question of their own. Once: the mark is taken at the first
      look, offer or not, so a reload or the next page shows nothing.
    - The question is the landing page's (`lib/firstQuestion.ts`):
      /companies, a screen ("Which copper juniors in British Columbia ...
      under C$50 million?"); a company's profile, the dossier on it, sent
      under its scope (the dock publishes the company, `lib/pageCompany.ts`;
      a company sub-route has no dock and takes the default); a tool page,
      the tool's own sector question (`tools.ts`); everywhere else, "Which
      companies had the most net insider buying in the last 90 days?" (the
      owner's choice over the daily "Socrates asks today" question, whose
      answer nobody reads before a new member gets it). No offer on
      /ask-socrates, /pricing, /store, /account, /admin, /reset-password.
      Each fixed question was asked on production that day: 7 to 12 s, one
      or two tool calls, no web search. A new wording wants the same check
      (`c:/tmp/decisions/socrates_item3_live_2026_11_26.py`).
    - "Start here" on the dashboard has Socrates as step 1, with a button
      that sends in the pop-up (`open(question, "start_here", scope)`) and
      works with nothing watched; it was step 3 and only a sentence until a
      company was watched, and 31 of those 35 accounts watched none. The
      step ticks on `SOCRATES_ANSWERED_EVENT` (useSocrates, a saved answer).
    - GA4: `socrates_first_offer_shown` / `_sent` / `_closed` with `key`
      (companies, company, tool, default). The pop-up opening by itself is
      not a `socrates_open`.
    - The pop-up's list is what its header and composer leave: at 70dvh, 222px
      of a 375x667 phone, and the first build's button sat 46px below it
      (out of sight at 320px and on a phone held sideways). With the offer
      up the card is `max(70dvh, min(100dvh - 2rem, 36rem))` tall and the
      panel sheds lines by the screen's height, not its width. Two arbitrary
      media variants that set the same property have no order to rely on:
      their ranges must not overlap. `tests/mobile/first-question.spec.ts`
      holds the button on screen at every width, with the site's longest
      company name.
    - Two live faults found on the way and fixed with it. Cmd/Ctrl+K after
      a launcher's question (the hero box, a guide chip) had been sent
      reopened the pop-up with that question and sent it again, a second of
      the day's three: `close()` now clears the prompt. And the mascot
      beside every answer was a strip 28px wide and as tall as the answer
      (419px measured on production): Tailwind's preflight gives an `img`
      `height: auto`, which a flex row stretches, so `Avatar` sets its size
      as a style. After a question is sent the composer is disabled and
      focus drops to the page; until 2026-11-28 Escape then did nothing
      until something inside the pop-up was clicked. `useDialog` now also
      hears Escape on the document when the focus is outside every dialog
      panel, for the innermost open dialog only (`openDialogs` in
      `components/ui/Modal.tsx`).
  - Socrates in the emails (2026-11-26, item 4 of the engagement plan;
    `core/socrates_emails.py`). In the 28 days to 2026-11-25 every email
    together brought 19 visits from 12 people (Saturday briefing 13,
    welcome 3, Friday Snapshot 2 from about 600 sends) and one of the 12
    asked Socrates anything; 115 of 177 reader accounts had never asked.
    Email is a small channel: read results in single digits.
    - Every link is `/ask-socrates?q=...` (`ask_url`): the question typed
      in, never sent, so a link cannot spend a question. Each carries its
      own `utm_campaign` (`snapshot_socrates`, `welcome_socrates`,
      `first_question`), which `add_utm` leaves alone.
    - Friday Snapshot: one block under the summary, the page's full width,
      put in at send time where `weekly_industry.html` has the comment
      `<!-- socrates-block -->` (`inject_snapshot_block`), so the stored
      report, its PDF and the browser view are unchanged and a report
      stored before 2026-11-26 gets none. It was first built after Top
      Developments: the report is two columns, and on a 390px phone that
      put it 1,905px down in a column about 150px wide (406px down where
      it is now; the owner moved it). The question is about the first
      top development with a release, report or financing behind it, by
      name and by the week's end date ("in the week ending November 20",
      never "this week": Friday's email is opened on Monday), scoped to the
      company, and never quotes the price move (a week's biggest mover is
      sometimes an unrestated consolidation). No such development: the
      insider-buying question. Nobody reads that answer before it is
      mailed; the one for 2026-11-20 (Aurania) was asked on production:
      11.8 s, two releases read.
    - Welcome email: Socrates is the first box, above the watchlist, with
      three questions as links (`welcome_box_html`; the dossier link
      carries New Found Gold's id so the page scopes it). Built in Python
      and passed as `socrates_box_html`: the templates are auto-formatted,
      and a variable written inside their opening HTML comment is rendered
      into every email.
    - The first-question note: once per account, two days after sign-up,
      to a reader account that has never asked (lifetime counter, a saved
      dialogue or a ledger row) and whose Friday email is still on. From
      info@, one question, one button. Daily 10:15 AM ET
      (`tasks_socrates.send_first_question_notes_task`, `default`), for
      accounts opened on or after `NOTE_START` (2026-11-27), with a
      nine-day catch-up window. Older accounts are the owner's one send:
      `manage.py send_first_question_notes --existing [--send] [--limit N]`
      (a dry run by default; ids, never addresses). Logged as
      `WeeklyMailLog(kind='first_question')` (migration 0144, choices
      only), `week_ending` the day sent. That send went out on 2026-11-26:
      108 notes, none failed. User 24 (role label "admin", not staff) was
      left out on the owner's word, by a one-off script around the same
      run, and is the one account still on the `--existing` list: do not
      run `--existing --send` again as it stands.
    - Its unsubscribe link stops every email
      (`email/unsubscribe/`, `all_email_unsubscribe` in
      `views/dashboard.py`: the Friday, Saturday and alerts flags), and
      the send is refused without `OUTREACH_POSTAL_ADDRESS` (CASL), as the
      Friday report's is.
    - A reader who follows an email link is usually signed out (the
      session lasts three days). `lib/emailVisit.ts` notes
      `utm_source=email` at page load, in sessionStorage because
      /ask-socrates strips its query string, and the account card then
      leads with "Sign in and get my answer"; creating an account is the
      small link. Every other visitor sees the card as before.
    - Not built: a one-tap sign-in link in emails (wants a security
      review). Tests: `core/tests_socrates_emails.py`,
      `tests/unit/emailVisit.test.mjs`.
  - Question boxes where visitors land (2026-11-26, item 7 of the
    engagement plan). In the 28 days to 2026-11-25: /companies 159 visitors
    (54% of views on phones), the guides 220 (78% desktop), company profiles
    190 (81% desktop), and 5 to 7 pressed Ask on each; /companies named
    Socrates nowhere but the header.
    - `components/socrates/AskBox.tsx` is the box: an input and its button
      on one row at every width, optionally chips (`chipMode` "fill" puts
      the question in the box for a member and asks at once for a visitor
      with no session, "send" asks at once for everyone). A typed question
      opens the pop-up already sent. GA4: `socrates_box_ask` and
      `socrates_box_prefill`, with `via` (`companies_ask_box`,
      `guide_ask_box`, `profile_ask_box`) on those and on `socrates_open`.
      The home page's `HeroAskBox` stays its own component.
    - /companies: in the hero, under the description, with two screening
      chips that fill the box (a member's). A chip goes there only after its question
      has been asked on production: "which gold juniors closed a financing
      in the last 30 days" gave a correct answer in 103 s, 19 tool calls
      and US$0.43, and was left out.
    - Guides: `components/guides/GuideAskRow.tsx`, one row at the end of
      each guide's header (15 pages; `topic` finishes "Ask Socrates about
      …"). The full `AskSocratesBlock` stays after section 1: the owner
      left it there on 2026-11-04 and again that day. Measured, it sits
      1.5 to 3.2 screens down on a desktop and 2.4 to 5 on a phone, and
      moving it above section 1 would gain about one screen, the
      introductions being long. The guides hub's "Try AI Chat" (it went
      to the home page) is "Ask Socrates" to /ask-socrates.
    - Company profile: `CompanyAskBox` at the top of the Overview tab,
      with four of the dock's questions (`companyPrompts` in
      `lib/socrates.ts`, shared with the dock). A typed question or a chip
      goes to the dock through `lib/companyDock.ts` (a window event), which
      opens and sends it under the company.
    - The grey hint is the longest of three that fits the box, measured
      (`useFittingHint`): the same box is 494px wide in a guide's header
      and 399px in a profile's card at one screen width, so a hint chosen
      by breakpoint was cut in nine of twenty-two places measured. For a
      text input Chrome's `clientWidth` already leaves the padding out;
      take the room from the border box.
    - Not built, the owner's call: chip rows on /insiders, /metals,
      /open-financings and the Weekly Snapshot (36 visitors between them
      in 28 days), and a bar fixed to the bottom of guides on phones (the
      header has "Ask Socrates" there, and the corner is the editor
      launcher's).
  - One click to the account card (2026-11-26, item 8 of the engagement
    plan). Measured on production that day, signed out, at every chip
    place (the home hero's three, a /news row, an /open-financings row,
    /indexes and an index page, an insider row, a tool page, a profile's
    News and Financings rows and a report on file, a published answer's
    "Socrates asks", the full page's examples and "Socrates asks today",
    /companies' two): the first click gave a filled box and nothing about
    an account, and the card came on the second.
    - `lib/chipAsk.ts` is the rule. `chipAsksAtOnce(authLoading, signedIn)`
      is true only once the session has been looked for and there is none;
      a member's click fills the box everywhere, as before, because a send
      spends one of the day's three. `isPlainClick` leaves Ctrl / Cmd /
      Shift / middle clicks to the browser: the chip's address is still the
      `?q=` prefill, which never sends (new tabs, crawlers, no script).
    - `AskQuestionLink` (in `AskSocratesLink.tsx`; the chip is that link
      plus its look) asks in the pop-up where the visitor is:
      `open(question, via, scope)`. The scope wants the company's name, so
      every call site that passes `companyId` passes `companyName`; without
      it the question is asked unscoped. The saved question is the
      pop-up's (`surface: "modal"`, the page's path), so sign-up reloads
      that page and `AssistantProvider` sends it there.
    - On a company's profile a chip about that company asks in the page's
      dock, as the Overview box does (`chipAsksInDock`: the company the
      dock published in `lib/pageCompany.ts` is the chip's; then
      `askCompanyDock`, saved as `surface: "dock"`). One conversation a
      page, and the row that was clicked stays in view beside it. The
      owner left the choice open on 2026-11-26 ("do what you think is
      best"); the first build used the pop-up there. A profile sub-route
      has no dock and uses the pop-up.
    - On /ask-socrates the examples, "Socrates asks today" and the Agora
      rows call `send` (`pickSends` in `SocratesConversation`); /companies'
      two chips (`AskBox`, `chipMode` "fill") ask in the pop-up. The
      published answer's "Socrates asks" link is an `AskQuestionLink`
      (`via: answer_follow_up`).
    - /closed-financings lists nothing without a session, so its chip is a
      member's only. The Agora was empty that day (`{"results":[]}`); its
      row was tried with a stand-in.
    - GA4: a signed-out chip sends `socrates_open` with its own `via` and
      `surface: modal` (or `socrates_box_ask` on /companies), then
      `socrates_signin_prompt`. On the full page: `socrates_chip_ask` with
      `via` `page_example` (and `label`), `page_qotd` or `page_agora`. The
      page's six example chips sent nothing at all before; a member's pick
      is now `socrates_example_prefill`.
    - The account card's button was not on screen (found while measuring,
      live since the guides' chips of October). The list is what the
      panel's header and composer leave: in the pop-up 314px of a 390x844
      phone (button cut), 190px at 375x667 (button out of view; with a
      news row's question only the question showed), under 70px at 320x568
      and on a phone held sideways; in a company's dock the button was cut
      at 1366x900. Eight of twenty-five places measured showed the button
      (the pop-up 2 of 10, the full page 6 of 10, the dock 0 of 5); all
      twenty-five do now. While the card shows: the composer is hidden
      in the pop-up and the dock (`composerHidden`; nothing can be asked
      without a session, and its two-line hint cost 120 to 180px on a
      phone), the panel takes the height a short screen has
      (`ChatInterface`, up to the height the first-question offer uses;
      `CompanyChatbot`), and the list, or the window on the page below lg,
      scrolls the button's lower edge into view, again whenever the card
      changes height: the offer line is the fallback until the server's
      arrives, a line or two longer, and a single scroll at the first
      frame left the button 13 to 36px short on three phones.
    - The pop-up ends where the account card ends (`frame` in
      `ChatInterface`: no fixed height while the card shows, only the cap).
      At a fixed 70dvh, with the composer gone, a 1366x900 screen showed
      about 220px of blank panel under the card; the owner: "get rid of
      the empty space". 13px now (the list's padding). On a phone the card
      is taller than the cap, so nothing changes there. Two things keep a
      frame of that kind from moving after it opens, both checked by
      sampling its height every animation frame:
      - the question a launcher opened with is sent from a layout effect,
        so the first frame painted holds the question and the card, never
        the example chips or the composer;
      - what the card shows from the server (the offer line, one published
        answer to link) lives in `lib/accountCardData.ts`, kept for the
        page load and asked for before the card exists: when a visitor's
        pointer, finger or focus first reaches a launcher
        (`useAssistant().warm`, on `AskQuestionLink`, `AskBox`,
        `HeroAskBox`, the guides' block and /platform's presets; nothing
        for a member) and again at the click, where a chip's company is
        known. Fetched after the card drew, the pop-up grew twice in its
        first third of a second (367, 390, 455px). Asked for at the click
        alone, on a connection not yet open, the link still came late in
        three openings of four; with a pointer resting on the chip first,
        eleven of eleven opened at one height. A scoped card links the
        newest answer until the company's own list is in. `useSocrates`
        reads the offer through the same module, so it is fetched once a
        page load, not once per conversation mounted.
    - A pop-up opened by a question no longer focuses its box (a phone's
      keyboard would cover the card; a member's box is disabled while he
      reads), so the panel holds the focus and its outline is off for
      every pop-up, not only the offer.
    - `next dev` cannot show the answer after sign-in (StrictMode, above):
      the reload reopened the pop-up and made one request to
      `/companies/1/chat/stream/` with the saved question, and the dock
      one to `/companies/38/chat/stream/`. Check the answer on production
      with the harness.
    - Tests: `tests/unit/chipAsk.test.mjs`,
      `tests/mobile/chip-ask.spec.ts` (home chip, a full-page chip and the
      dock's card at every width, the button measured against the list
      that shows).
  - Preset check (2026-11-27, item 9 of the engagement plan;
    `core/socrates_presets.py`, `manage.py check_socrates_presets`). A chip
    is a promise that its question gets a good answer quickly, and most had
    never been asked: one on the NI 43-101 guide took 90 s and a web
    search, one written for /companies 103 s, 19 tool calls and US$0.43,
    and 4 of readers' first 24 answers found nothing.
    - The list is `backend/core/test_data/socrates_presets.json`, generated
      from the sources that hold each chip by
      `frontend/tools/socrates-presets.mjs` (`npm run presets`); the
      emails' question links are added from `core/socrates_emails.py`. 130
      presets that day: 88 places with a question written out (80
      distinct), 29 wordings with a `{company}` in them (the company
      panel's 7, the 21 tool pages' company wordings, the first-question
      dossier), 9 row chips, 4 from the emails. `tests/unit/
socratesPresets.test.mjs` fails when a chip is added or reworded and
      the list is not regenerated; a row chip's words are built in JSX, so
      they are written again in the script's `ROW_TEMPLATES`, each with
      the fragments of source it must still match. A guide declares its
      three as `const SOCRATES_PROMPTS`.
    - Each distinct question is asked once (the same words in two places
      are one; under a company and not, two), as the first superuser,
      unsaved, through `answer_question`, under the company where the site
      asks it under one. Wordings with a blank are asked about
      `SAMPLE_COMPANY_ID` (38, New Found Gold) and its newest release,
      round, insider filing and technical report, and the JMI Gold index;
      a blank with no row behind it is reported, not asked. Since
      2026-11-28 a chip about something New Found Gold does not have is
      asked about a company that has it (`SAMPLE_COMPANY_FOR`: the MD&A
      row chip and the panel's "Against its index" chip, 1911 Gold, id 2).
    - The rule is the plan's: answered from the library (no web search or
      fetch), with a source, in 30 seconds or less. Otherwise the record
      carries its reasons: `slow`, `web`, `nothing_found`, `empty`,
      `cut_off`, `no_sources`, `error`. `nothing_found` is the quality
      report's phrase match and catches a good answer that mentions one
      thing it lacked: read an answer before rewording its chip.
    - A source is a release, a report, a company, index or SEDI page, a
      guide, a web page, or (the owner's rule, 2026-11-27) a link to an
      investor tool's page opened on the answer's company or filters: for a
      figure the platform computes from its own tables that page is where it
      can be checked. Not sources: the `checked` trail and the Watch button
      (`NOT_A_SOURCE`). Five answers of the first run failed on a tool-page
      link alone.
    - The first run (2026-11-27, 116 questions, US$9.90): 53 passed. Read in
      full, the 63 others were 19 chips whose words had to change (no
      company named, or a ranking no tool has), 9 right and quick with no
      source counted, 35 right and over 30 seconds. One pass was not an
      answer. Seconds follow the tokens the model writes (correlation 0.97,
      about 87 a second), so the wait is the model's thinking, not the
      tools. A sample company must have what the chip is about: New Found
      Gold has no MD&A processed and is in no index, so two chips were
      asked about a company whose profile never shows them.
    - The effort test (2026-11-27, the 34 slow and right questions asked
      once each at `medium` and at `low`, US$7.52): at `medium` 26 were
      inside 30 seconds (median 21 s against 46 s) and the answer held in
      24; at `low` 31 and 12. Lower effort stops at the first table that
      says "nothing on file" and does not go on to the releases or the
      report. The owner kept `high` and the chips were changed instead: 20
      reworded that day (the analyzer's five examples each name a company
      and its report, six tool pages' sector questions, nine guide chips),
      each to one thing asked, a named company or a shorter window.
    - A pass is not a right answer: the rule times an answer and counts a
      source. Read the answers, and check a figure one answer gives against
      another's. Found that way on 2026-11-27, none a failure by the rule
      and each a tool's fault: the dossier and the screener handed the
      US-dollar market cap over as Canadian, `indexes_levels` handed a
      change as a ratio (printed "-0.19%" for -18.7%), and the financing
      list could not be asked for a period (6 of a week's 13 placements).
      Fixed the same day (below, "Three tool faults").
    - Twelve more chips were narrowed on 2026-11-27 after each new wording
      was asked once (6 to 25 s; one or two tool calls, four for the one
      dossier): a 30-day window
      for "this year", one named company for a ranking no tool has, one
      thing asked where a chip asked two ("the biggest movers", not "and
      what news was behind each"). Three stayed slow at the narrower words
      and were left as they were (a flow-through list, a ranking by grade,
      a dossier on a company with a long record: a dossier's time is the
      company's).
    - Five more waited on the tools and were asked again once the fixes
      were live (2026-11-27): the home hero's second chip and /platform's
      preset (placements of the past 7 days: 9 s, 13 of the 13 on file),
      the flow-through guide's two (14 of 14 closings in 30 days, 13 s
      where it had taken 43 to 89; 16 of 16 open rounds with a flow-through
      class), "Who is raising right now?" and the Sector Pulse question.
      Each financing answer was one call to `financial_list_financings` and
      was checked row by row against the table. After the deploy the
      command's own `--new --ask` on the 31 questions changed that day
      passed 29; the two over 30 seconds were a `{company}` wording asked
      about the sample company, which has two projects, and a four-search
      question at 34 s. A data line in BACKLOG.md written from an answer's
      own explanation was wrong (New Found Gold's insider "placements"):
      take such a line from the rows, never from the answer.
    - Billable: about 115 questions were estimated at US$9 to US$25 and 40
      to 60 minutes. A dry run by default (`--list` prints every
      question); `--ask` asks; `--new` only questions with no result on
      file, `--failed` only those that did not pass last time,
      `--surface` / `--id` / `--limit`; `--report` prints the newest run
      again. It stops at `--max-cost` (US$25), at the first out-of-credit
      error, and after three failures in a row. Results are one JSON file
      a run in `~/socrates_preset_checks` (the service user's home on the
      server), written after every answer, with the answers' text.
    - Its ledger rows carry `source='preset_check'`
      (`socrates_costs.PRESET_SOURCE`) and are left out of `web_spend`, so
      out of the governor and its alerts: production's daily web budget
      was US$3 that day with web answers averaging US$0.13, and a full run
      counted there would have switched the web off for every reader until
      midnight and then been asked without it itself. They stay in the
      ledger's totals, have their own line on `/admin/socrates-costs` and
      in the Monday mail, and are out of the per-answer averages and of
      the month-end pace. The check asks with the web tools only when a
      free reader has them (`reader_gets_web`: the master switch on and
      `web_access` everyone), and refuses to start while the governor has
      the readers' web reduced or off (`--allow-reduced-web`).
    - Monthly, by hand, on the owner's word (his choice; a line in
      BACKLOG.md), and after a tool change. Run as the service user at a
      quiet hour (readers ask almost nothing from 18:00 to 06:00 Toronto):
      `runuser -u goldventure -- venv/bin/python manage.py
check_socrates_presets --ask`. A new chip: `npm run presets`, then
      `--new --ask` on the server before it ships.
    - Tests: `core/tests_socrates_presets.py`.
  - The reader at the cap (2026-11-27, item 10 of the engagement plan;
    `core/socrates_cap.py`, `lib/capCopy.ts`, `lib/quota.ts`). Measured that
    day: 10 readers had used all three questions in a day (13 days), 7 of
    them on the day they signed up and in a median of 8 minutes, and 2 of the
    10 asked again on a later day. On 3 of the 7 cap days in two weeks of
    nginx logs the reader sent a fourth question and got the red "Socrates
    has been handed the hemlock. Try again in a moment." bubble: the count
    reached a page only with an answer, so a reload, or the pop-up after the
    page, opened with the box enabled and "3 questions a day". One reader
    capped at 00:37 Toronto, read "He returns after midnight" and came back
    at 06:34. A tab left open did the opposite: its box stayed disabled past
    midnight until the page was reloaded.
    - The count is one store for the page load (`lib/quota.ts`, read by
      `useSocrates` through `useSyncExternalStore`), so the page, the pop-up
      and a dock cannot disagree. It is asked for when a surface mounts with
      a session (`GET socrates/usage/`) and, for a member, when a launcher is
      reached or pressed (`warm` / `open` in `AssistantContext`); replaced by
      every answer and every refusal (`usage_remaining` rides on the 429
      too); dropped at the reset, when the store asks again.
    - `usage_remaining` carries `resets_at` (Toronto's coming midnight, ISO)
      and `resets_in` (seconds, by the server's clock). The countdown and the
      unlock go by `resets_in`: read by the timestamp alone, a device whose
      clock is set ahead would take the day as turned, open the box and send
      every question into a refusal with nothing said. `resets_at` only says
      what time that is where the reader is.
    - At the cap `CapPanel` stands where the question box and the gold strip
      were (about 200px of a phone's pop-up, with nothing to do): the
      headline, the reset line ("Three more at midnight Toronto time: 10:00
      p.m. where you are, in 4 h 20 min."; "midnight" alone for a reader on
      Toronto's time), the kept question, and "Email me when I can ask
      again". No surface has a box at the cap: a question put through a
      launcher, an example chip or `send` with none left is kept, not sent
      (`cap_kept`). A refusal the page did not expect (the count used in
      another tab) takes the question's bubble away, keeps the question and
      shows the panel (`cap_refused`): no red bubble, and the server's
      "Daily message limit reached" text is no longer printed.
    - The kept question (`KeptQuestion`, localStorage `jmi_socrates_kept`,
      three days, under its account's id): the reader's own words (typed,
      picked or refused with none left), else the "Next" question under the
      day's last answer, which the page used to withhold at the cap.
      Socrates' proposal never replaces the reader's words. With the count
      back it is a "Kept" chip over the box (not when the "Next" chip shows
      the same words): a tap opens the dialogue it belongs to (`takeKept`: a
      follow-up means nothing outside its conversation) and fills the box,
      never sends. Any question sent clears a kept proposal. A dock shows
      only a question kept under its own company.
    - Under the day's last answer (`CapActions`): "Ask this every Saturday"
      names the dialogue's first question, which is what the re-ask asks,
      and says the answer comes by email; one tap PATCHes `recurring_weekly`
      with `saturday_email: true`, which switches `email_briefing_enabled` on
      in the same transaction, the button's words being the consent. The
      answer is mailed only with that email on (6 of 179 accounts), and
      nobody had ever switched the re-ask on from the page's menu, whose own
      switch still leaves the email alone. "Watch {company}" shows when the
      answer is about one company (`companyOfAnswer`: the scope, else a
      dossier's Watch row, else the single company its rows link; a person's
      row links a company but does not name it).
    - The reminder: `SocratesReminder` (migration 0146), one row a reader and
      day; `POST socrates/reminder/` is a 400 unless the caller is at the
      cap, a second POST the same day replaces the question, DELETE takes it
      back. Daily at 7:30 AM ET (`tasks_socrates.send_cap_reminders_task`,
      `default`; `socrates_cap.REMINDER_TIME` is what the page and the email
      state, keep the beat entry in step): one email, "Your three questions
      for Socrates are back", with the kept question and a link to
      `/ask-socrates?dialogue=<id>&q=...`, which types it in (the page keeps
      `q` with `dialogue` through sign-in since that day). Not mailed: a
      reader who has already asked that day (`back`), a row found two days
      late (`expired`). A row is claimed before its send and a failed send is
      not tried again. Asked for by the reader, so it waits on none of the
      three email switches; it carries the unsubscribe-all link and is
      refused without `OUTREACH_POSTAL_ADDRESS`. That link
      (`all_email_unsubscribe`), pressed in any email, also takes back a
      reminder not yet sent: "stop all email" said after asking for it is
      the later word. `manage.py
send_cap_reminders [--send | --preview FILE]` is a dry run by default.
    - The pop-up and a dock take the height a short screen has while the
      panel shows, as for the first-question offer: at 70dvh a 320x568 phone
      cut the panel by 21px and left the answer no room.
    - Chrome's time-zone data keeps Vancouver at UTC-7 all year (British
      Columbia's permanent daylight time); Node 22's (2025b) does not. The
      panel uses the browser's, so a harness that works out "9:00 PM" in Node
      disagrees with the page, and the page is the reader's own clock.
    - A chat answer that `page.route` fulfils in one piece does not scroll
      the list as a streamed one does (`isLoading` flips in the same commit
      and the pin is dropped): a harness has to stream it, from a wrapped
      `fetch` in an init script.
    - GA4: `socrates_cap_shown`, `_cap_kept`, `_cap_refused`,
      `_cap_reminder`, `_cap_reminder_cancel`, `_cap_saturday` (`on`) and
      `socrates_kept_use`; the Watch button sends `watch_*` with surface
      `socrates_cap`; the email's campaign is `cap_reminder`.
    - Not changed: the cap itself, and the count line before the day's first
      question ("3 questions a day").
    - Tests: `core/tests_socrates_cap.py`, `tests/unit/capCopy.test.mjs`,
      `tests/mobile/cap.spec.ts`.
  - One description, one speed line, one cap line (2026-11-27, item 11 of
    the engagement plan; the owner's four choices that day).
    - Where a page introduces him, it says: "Ask Socrates is the site's
      research assistant. Ask about any junior miner and he answers from the
      releases, filings and insider reports, with his sources listed." About
      (the bullet and the card), the guides' block default intro
      (`AskSocratesBlock`; five guides pass a topical intro of their own),
      the /platform card's paragraph (`PlatformMap`) and Start here. The
      home hero's sentence (item 1) is its own.
    - An answer time is stated only as "usually 10 to 40 seconds" (reader
      answers: median 16 s, p90 35 s, Oct 29 to Nov 25), and only on the
      guides' block and the /platform card. "In seconds", "instant" and
      "about half a minute" are gone. "Lightning fast" about data and prices
      is the owner's wording (2026-11-03) and stays.
    - The free cap is 3 (`CHAT_LIMITS['explorer']`); paid tiers have none,
      so Prospector's "unlimited" is true. /pricing's search description
      said "5 AI research questions a day" and the trial-end email "AI chat
      drops to 5 messages a day"; the first now reads
      `SIGNUP_OFFER_FALLBACK.fallback_chat_limit`, the second
      `CHAT_LIMITS['explorer']` (`free_chat_limit` in the template; the
      email is skipped during the beta). "The AI" and "AI chat" in copy
      about him read "Socrates" or "Ask Socrates" (About, FreeAccountCTA,
      pricing).
    - Counts in prose are typed floors: "400+" companies (423 that day; it
      was "390+" in about 40 places), and `PLATFORM_STATS_FALLBACK.companies`
      is 400. About's metadata had "3,200+ NI 43-101 documents" with 478
      technical reports on file; it now says "5,000+ reports and filings"
      (5,422 documents of every kind) and "25,000+ news releases", and its
      hero reads `stats.documents`. Pages that fetch the stats (home,
      /platform, About's hero) print the live figure. Since 2026-12-11
      platform-stats' `companies` is `company_scope.live_companies()`, the
      count /companies lists (it had counted inactive companies too: 432 on
      the homepage and /about beside the directory's 416); `check_counts`
      compares both with it. `tests/unit/countFloors.test.mjs` also refuses a
      typed index level (the guides hub said "a level of 726" with the JMI at
      572.6).
    - `components/Testimonials.tsx`, an unrendered invented customer quote,
      was deleted.
    - Test: `core/tests_grant_expiry_notice.py`.
  - Published answers placed beyond their own page (2026-11-27, item 14 of
    the engagement plan; nothing here publishes: it places what the editor
    published). `components/socrates/AnswerExcerpt.tsx` is the card (the
    question, the day asked, the opening of the answer, "Read the full
    answer", GA4 `answer_click` with `via`).
    - The API gives each published answer an `excerpt`
      (`publishing.answer_excerpt`: the first answer's opening, 60 words of
      prose; headings, bold-only lines and tables left out, lines joined with
      a semicolon where one does not end a sentence) and the list gives
      `company_ids` (`publishing.about_company_ids`: the dialogue's own
      company, else the one company its question names by
      `socrates_context.find_companies`; none when it names two). `?company=`
      filters on `company_ids`: 16 of the 18 published answers had no
      company on record though 12 of their questions name one. The record
      itself is unchanged.
    - Guides: the full `AskSocratesBlock` takes `answer` (a `GuideAnswer`,
      a server component that fetches by slug, so the text is in the HTML;
      "One he has answered:" above it and "Ask your own:" under it, both
      gone when the answer is no longer public). Eight guides carry one,
      each squarely on its subject: drill results (Red Canyon), uranium
      (Premier American Uranium), NI 43-101 (Koryx's PFS assumptions),
      inferred / indicated / measured (Silver X's resource update), private
      placements (Athena Gold's raise and insiders), raising money
      (Salazar), gold grade (GoldMining's YAR-45), critical minerals (Storm
      Copper's PFS). Not placed: the Saskatchewan list (it counts two
      uranium companies as gold) and the takeover shortlist.
    - /ask-socrates: three answers (`INTRO_ANSWERS` in `page.tsx`: Koryx,
      Athena, Red Canyon) in the server-rendered introduction, which is the
      Suspense fallback: what a crawler reads.
    - Company profile: "Answers about {company}" under the Overview tab's
      question box (`CompanyAnswers`, three shown, a link to
      `/ask-socrates/answers?company=` past that). The server page passes
      the list in for the HTML; the browser asks again, because the profile
      is cached an hour and a taken-down answer must leave at once.
    - Server fetches (`lib/publicAnswers.ts`) revalidate every 5 minutes on
      the guides and /ask-socrates: an answer taken down leaves them within
      that time of the next visit.
    - Tests: `core/tests_socrates_public_answers.py`.
  - Socrates for search engines (2026-11-27, item 15 of the engagement
    plan). /ask-socrates is titled "Junior Mining Research Assistant: Ask
    Socrates" ("Ask Socrates" as a search belongs to another product: 137
    impressions in 90 days, no click) and carries WebApplication JSON-LD
    (`SOCRATES_JSON_LD`: the one description, `SOCRATES_DESCRIPTION` in
    `lib/socrates.ts`, a free Offer, publisher = the Organization node). The
    Organization's offer catalogue in `app/layout.tsx` lists "Ask Socrates"
    first, and the site description names a research assistant. The home
    footer links /ask-socrates as a plain link (the header's "Ask Socrates"
    is a button, and no page linked the route in a form a crawler follows);
    /platform was already linked there ("Platform Map" in `TOOLS_MENU`).
    Requesting indexing of /platform in Search Console is the owner's.
  - While he reads (2026-11-27, item 16 of the engagement plan). The typing
    bubble's second line is `READING_TIME_LINE` ("Usually 10 to 40 seconds:
    he reads the filings first.") and, once any arrive, "N sources so far"
    (`sourcesSoFar`: the streamed sources less the `checked` trail, tool
    links and the Watch button, as the server's citation count). A step the
    model starts after its first words (a preamble, then a tool round) shows
    its label under the answer as it streams (`data-testid="socrates-step"`)
    with the same count: `lib/chatStream.ts` used to clear the label at the
    first words only and the page drew none after them, so the answer looked
    stalled for the round; now each run of words after a label clears it.
    Every surface (page, pop-up, dock) has it, which is how a phone, with no
    Evidence panel in view, sees how far he has got.
  - Examples by role, and the weekly question in view (2026-11-27, item 17
    of the engagement plan). The empty state's chips follow the role chosen
    at sign-up (`examplePromptsFor(user_type)`, `ROLE_EXAMPLE_PROMPTS` in
    `lib/socrates.ts`): prospector, mining_company and broker have their own
    six; investors (131 of 176 accounts), other roles and visitors keep
    `EXAMPLE_PROMPTS`. Every role chip is a wording that had already passed
    the preset check; `tools/socrates-presets.mjs` lists them
    (`page.example.<role>.<n>`), so a reworded one goes through `npm run
presets` and `check_socrates_presets --new --ask` like any chip. Under
    the latest answer of a saved conversation, before the cap too, the
    Saturday tap of `CapActions` (without Watch) names the first question it
    re-asks; one tap also switches the Saturday email on, as at the cap. Its
    GA4 event is still `socrates_cap_saturday`, now with `at_cap` (1 at the
    cap, 0 before). The full page's dialogue menu keeps its own switch.
  - "What he can do" (2026-11-27, the rest of item 1 of the engagement
    plan): on /ask-socrates the example row (a disclosure, open by default)
    is titled "What he can do" and lists each chip with its `does` line
    (`ExamplePrompt.does` in `lib/socrates.ts`, written for every chip of
    `EXAMPLE_PROMPTS` and `ROLE_EXAMPLE_PROMPTS`), so his range reads without
    spending a question on "What are your capabilities?". The pop-up, the
    dock and a company's own row keep plain chips. The mascot's hint is the
    owner's own (2026-11-22) and was left as it is.
  - `/ask-socrates/answers` lists published answers (`socrates/public/`,
    `?company=` filter). It is linked from the empty state, the dock, under
    the homepage's platform map, the map's Ask Socrates card (shown on
    /platform only since 2026-11-09, `socratesCard` on `PlatformMap`) and
    the sitemap.
  - `components/socrates/AskSocratesLink.tsx` is the contextual "Ask
    Socrates" chip, tagged `via`: for a member a `?q=` prefill that never
    sends, for a visitor with no session a question asked in the pop-up
    (below, "One click to the account card"). It sits on news, financing,
    insider, index, tool, report, MD&A and briefing rows.
  - Sources gain kind `tool`: links to the investor tool filtered to the
    company (`tool_links()` in `claude_integration/socrates.py`). Since
    2026-11-07 also with the answer's filters (Stock Comparator, Portfolio
    X-Ray, Financing Flow, `/insiders` read them from the URL), every link
    tagged `via=socrates` (recorded on `tool_view`), and a kind `action`
    Watch button under a dossier (`action_rows()`).
  - Evidence rows added 2026-11-27 (`_extract` in `claude_integration/socrates.py`),
    for four tools whose tables came with nothing to open: a list of
    financings links the release of each round (`press_release_url` on
    `financial_list_financings` rows, eight at most; a row the tier gate cut
    carries none), peer valuation links each company ranked, price movers
    link the top four of each list, and a person known only from SEDI links
    the insiders tab of each company they file at. Peer valuation also ranks
    active companies only since that day: Dolly Varden Silver, inactive, on a
    stored 16,000,000 shares, was shown as the fifth-cheapest gold junior.
  - Three tool faults fixed 2026-11-27, each found by checking one answer's
    figures against another's (above, "A pass is not a right answer").
    - A market cap names its currency. `market_cap_usd` (Company,
      MarketData) is US dollars: shares x close x the day's rate. The
      dossier and the question card (`socrates_context.company_card`)
      handed it over under the listing's currency (Banyan "CAD $448.5M" for
      C$639.0M), and the screener compared its Canadian-dollar bounds with
      it: "under C$50 million", which five chips ask for, cut at C$71.2M.
      `company_dossier` now gives `market_cap` as price x shares with
      `market_cap_currency`, as the profile page shows it, and
      `market_cap_usd` beside it; `screen_companies` rows carry
      `market_cap_cad` and `market_cap_usd`, and `min_market_cap` /
      `max_market_cap` are put into US dollars before they meet the column.
      No rate is stored: `core.money.usd_per_cad()` reads it back from the
      price fetch's own stamps (the median of cap / (shares x price) over
      the Canadian listings, so the rate the column was written at). With
      no rate to read, the screener says its bounds were compared in US
      dollars.
    - So does a study's NPV and capex (2026-11-29, migration 0150).
      `EconomicStudy.npv_5_usd` / `initial_capex_usd` hold the figures as
      the report states them, and `currency` says in what: `CAD`, `USD`, or
      blank when not recorded (read as US$, as before). The Peer Comparison
      tool converts a C$ NPV with `usd_per_cad()` before its P/NAV
      (`usd_millions()`); the project page, the weekly report, the
      Bullboard post and Socrates' dossier, project and rerate tools name
      the currency; the data export has a Study Currency column. AISC and
      the metal-price assumption stay per ounce in US$. Since 2026-11-29
      `extract_resources` asks for the currency the report writes beside the
      figures and records CAD or USD (`Command._currency`); a study whose
      report does not say stays blank, and one in another currency (A$)
      keeps no NPV or capex (`Command._other_currency`): blank reads as US$.
    - `indexes_levels` hands `day_change_pct`, `change_7d_pct`,
      `month_change_pct` and `since_base_pct`, percentages as
      `core/index_briefing.py` gives them. As ratios under names with no
      unit, a month's -18.7% was printed "-0.19%" on all five indexes. The
      7-day figure came a few hours later: asked how the indexes had moved
      in the past 7 days, an answer gave the day and the month and said no
      7-day figure exists (an earlier one had worked it out from five
      history calls). It is the briefing strip's reading of the same
      window (`_change_over`: the level on or before seven days earlier).
    - `industry_get_metal_prices` had the same gap and got the same
      figure the same day: with the index's 7 days in hand, the answer to
      "the indexes and the metals in the past 7 days" gave the metals over
      a day. Each metal now carries `change_7d_percent`, `bid_7d_ago` and
      `change_7d_from`: the latest bid against the last price stored on or
      before the Toronto day seven days before the latest (three days'
      slack for a day with no price, `CHANGE_7D_SLACK_DAYS`; past that no
      figure). A metal not quoted lately is measured to its own last
      price, and `as_of` says how old that is: on 2026-11-27 nickel,
      lithium, cobalt, rare earths and uranium had no price after
      2026-11-12, the Trading Economics fetch having failed every day
      since ("row not found", BACKLOG). Tests:
      `core/tests_metal_prices_tool.py`. `indexes_company_benchmark` gives each
      window's `company_pct` and `index_pct` the same way (the three
      answers read had printed its ratios right; the owner had it converted
      with the rest). The pages' own endpoints (`indexes/`,
      `companies/<id>/benchmark/`) read `index_calc` themselves and still
      carry ratios.
    - `financial_list_financings` takes `status` (open: not closed and not
      cancelled; closed; all), `announced_since` / `announced_until`,
      `closed_since` / `closed_until` (YYYY-MM-DD), `sort` (announced,
      closed, amount) and `limit` (30, at most 100), newest announced
      first. A window on closings reads closed rounds only: `closing_date`
      on an open round is the day it expects to close. Its one date
      argument had been `recent_only`, a closing date in the last year,
      which dropped every open round with no expected closing date; rows
      came in closing-date order and the result filter cut 50 of them to
      about 30 (31 of 542 handed over, 6 of a week's 13 placements
      listed). The result gives `total_count`, `returned` and how many more
      match, and its summary `by_type` (rounds and total for each type,
      since 2026-11-28: "40 open financings, roughly $988 million" was 31
      placements of C$292.1M beside debt, a shelf and royalties). The chat client's filter keeps a list to 30 rows unless the
      call's own `limit` asks for more, hence the default. `recent_only`
      now means announced or closed in the last 12 months, and the schema's
      `financing_type` values are the model's own (it had listed
      `public_offering` and `royalty`, which no round has).
    - Tests: `MarketCapCurrencyTests` in `core/tests_socrates_tools.py`,
      `FinancingListWindowTests` in `core/tests_site_content.py` (one of
      them through `_route_tool_call`), the two tool tests in
      `IndexBriefingTests` (`core/tests_indexes.py`).
  - "Ask this every Saturday": `SocratesDialogue.recurring_weekly`, at most 3
    per user.
    - `tasks_socrates.run_recurring_socrates_questions_task` runs Saturdays at
      6:00 AM ET on the **`scrape`** queue (the RAG manager does not fit
      celery-worker's memory cap). The re-ask turn is saved with
      `mode='recurring'`, counts against that day's cap, and is idempotent
      per Toronto week. It stops at 7:50 AM whenever it started (the scrape
      queue can be busy at 6:00). An answer the task's soft limit cuts keeps
      the week's claim (2026-11-28): its requests are billed, and a manual
      run the same week would have asked and billed it again.
    - `recurring_answers(user)` feeds the 8:00 AM Saturday email, reading
      answers since 00:00 on the most recent Saturday.
    - `manage.py run_recurring_socrates` is a dry run by default.
    - Shared pipeline: `views/ai_chat.answer_question`.

---

## Reader questions, company requests and Reader Needs (2026-12-07)

The owner asked where a superuser sees every question and answer. Nowhere in
the site's admin: `/admin/socrates-answers` is the publishing queue and lists
only what may be published; the Django admin has a raw list. Measured that
day on the 118 reader questions on file (43 of 192 reader accounts, about 24
a week): 78% typed; 20 were only a company's name or ticker and 12 of those
came back without the company; 29 names had failed a look-up since October
(13 companies not on file, three on file under another spelling or as a
ticker with ".TO") and nobody was told; 5 of 43 askers asked on a second day;
one reader dialogue of 90 was offered for publication. Migration 0173.
Deployed 2026-12-07 (213b7dd0); the backfill and the trial import were run
that day (below).

- **A reader is "Reader <account id> · role, joined <day>"** on every surface
  here, never a name or an address (the owner's choice;
  `company_requests.reader_label`). Readers are active accounts that are
  neither staff nor superuser; the owner's own questions are left out
  everywhere. The privacy policy says the editor may read questions and that
  they are sent to Anthropic to be grouped by subject (2026-12-07).
- **Company requests** (`core/company_requests.py`). The client's
  `_finish_spend` calls `record_from_answer` once per answer: every "No
  company matched 'X'" in the tool log becomes a `CompanyLookupMiss` under a
  `CompanyRequest`; a name and a ticker missed in one answer are one request
  (`CompanyRequestSpelling`, one key each, `name_key`). Two names with
  words of their own are two companies and two requests (`group_names`;
  until a review the same day every miss of an answer went under one). The first reader miss
  of a new name mails the report recipients once
  (`tasks_reader_questions.notify_company_request_task`); repeats raise the
  count. The owner's own misses are recorded and never mailed; a preset
  check or the Saturday re-ask records nothing. It never raises. A miss
  that offered candidates ("Did you mean: A; B?", an ambiguous name on file;
  `offered_candidates`, `missed_label`) is not a miss for any of this, nor
  for the question refund, and the Monday mail's tool table counts it in a
  column of its own (2026-12-08; none of the 45 misses on file had offered
  any).
  - On the Gaps tab the owner settles a request: **Same as…** (`alias`),
    found on file after onboarding (`onboarded`, also set by `refresh_open`,
    nightly and when the tab loads, once a spelling names a company, legal
    form aside),
    or **Not for us**. `rag_utils.resolve_company` asks
    `company_requests.company_for(term)` before giving up, so every spelling
    of a settled request resolves from then on; it also takes a ticker
    without its exchange suffix, on that suffix's market only
    (`ticker_listing` / `one_listed`: ".TO", ".V", ".CN" and the like the
    three Canadian markets together, ".AX" the ASX; "SXG.AX" is never a
    Canadian SXG).
  - A name typed with its listing in brackets ("Aston Bay Holdings (BAY)",
    "Collective Mining (TSXV: CNL)"; `bracket_parts` gives name, ticker and
    the market the bracket names; "(TSX-V)" or "(OTC Pink)" is no ticker,
    "(WGX.AX)" is WGX on the ASX, "(TECK.B)" keeps its class, an "FSE:"
    code matches nothing) is looked up as the full term first (a bracket
    can be part of a company's own name), then the name alone, then by the
    ticker inside on that market, taken only when that company's name
    agrees with the one typed (`listing_agrees`, the share count check's
    `names_agree`, refusing a name with no word in it: a listing after
    another issuer's name is how Karus Mining was filed as Vizsla Copper).
    Until 2026-12-07 "Aston Bay Holdings (BAY)" found nothing while "Aston
    Bay Holdings" and "BAY" each found the company.
  - **Only the owner makes an alias.** `refresh_open` settles a request by
    itself only as `onboarded`: the name it was asked as is a company's
    name, legal form aside (`full_key`: "Thesis Gold" is "Thesis Gold
    Inc.", "Xyz Resources (Canada)" is not "Xyz Resources Ltd."), with a
    bracketed ticker that must be the company's unless it names another
    market ("(OTCQX: ARMN)" beside a TSX company); or a plain ticker whose
    company's name agrees with the request's names (a ticker alone when the
    request has none). The settle is a conditional UPDATE (`only_if_open`),
    so a decision the owner makes while a refresh runs stands. What the
    look-up now finds for any other form (a suffixed ticker, a bracket, the
    look-ups' own wording, which keeps a bracket the spelling key drops) is
    the card's hint, `hint_kind` `resolves_now`: "To confirm with Same as…:
    Socrates now finds this as X"; a hint that stops holding goes back to
    the spelling hint. 271e28b9 had settled those forms as `alias` by
    itself; its code review showed an alias made by code outranks the right
    company in `resolve_company` (`company_for` runs before the loose match)
    once that company is onboarded under a near spelling. LAM.TO (21) and
    Aston Bay (2) were settled in that window, both right, and stay. A
    request the owner reopened (`decided_at` set while `new`, note
    "Reopened") is left to the owner, and a merge carries that hold to the
    request it joins.
  - The hint pass imports `rag_utils` (tiktoken, the Anthropic client, the
    embedding and reranking modules): the nightly `reader_cases_task` runs
    `refresh_open(hints=False)` on the default worker (850 MB cap), and the
    Gaps tab's load computes hints at most once in ten minutes
    (`HINT_PASS_KEY` in `core/views/reader_questions.py`). `_record` takes a
    Postgres advisory lock per name key, so two answers missing one new
    name at once make one request and one notice.
  - **Same request as…** (`merge`, action `merge` with `into_id`): two
    requests that are one company under spellings no rule joins ("Barrick
    Gold", "American Barrick") become one; the source's spellings, look-ups
    and readers waiting move, a reader waiting on both keeps one row, the
    source is deleted, and the target keeps its status. Only a waiting
    source is merged (a decided one is refused: reopen it first). Into a
    settled request the moved spellings resolve to its company and anyone
    waiting is mailed once; a source the owner was already mailed about
    leaves the target marked as mailed. The spellings are locked before the
    requests, in `merge` and in `_record`, so a look-up recorded during a
    merge lands on the target.
  - Nothing is corrected by spelling alone. `closest_on_file` is a hint for
    the owner (difflib, 0.82): "Lucas Mining" is Luca Mining, but the closest
    name to "Aris Mining" is Karus Mining and to "Aguia Resources" Aurania.
  - `not_on_file` (the missed names) rides on the answer's `done` event and
    the blocking response. Under that answer a reader can ask "Email me when
    it is added" (`socrates/company-request/watch/`, `CompanyRequestWatcher`);
    settling the request as a company mails each watcher once
    (`notify_watchers`: asked for by the reader, unsubscribe-all link and
    postal address required, campaign `company_added`).
- **The page** `/admin/socrates-questions` (`core/reader_questions.py`,
  `core/views/reader_questions.py`), superusers only, read-only: **nothing
  there publishes**. Tabs Questions (every reader question with origin, the
  companies it is about, outcome tags, the transcript), Interests (companies
  by distinct readers with watchers beside, topics by the tools answers
  used, metals, weeks, roles), Gaps (company requests; dead ends), Ideas
  (Reader Needs).
  - `origin`: `chip` (a wording of the presets manifest, the question of the
    day's three templates, the Cross-examine button), `next` (Socrates' own
    follow-up), else `typed`.
  - Tags from the stored turn: `not_on_file`, `nothing_found`, `cut_off`,
    `slow` (45 s), `no_source`, `web`, `repeat` (the same reader, half the
    words in common, within 15 minutes, across dialogues), `not_saved` (in
    the cost ledger only: the reader left or the answer failed).
  - "Ask it myself" is a link to `/ask-socrates?q=`, which types and never
    sends: the answer is then the owner's own dialogue, publishable through
    the queue. **Ask to publish**
    (`SocratesDialogue.publish_requested_at`) shows the reader a request on
    that dialogue in the app, no email; Allow is the existing
    `publish_consent`, "No thanks" (`publish_request: "declined"`) is final.
- **"He has answered this"** (`socrates/related/`,
  `reader_questions.related_answers`): a published answer on the subject
  being typed, under the box, costing no question. Replayed over the 118
  questions: the first matcher showed 12, ten of them wrong (matched on the
  company's own name, or on "gold"); with the companies' name words and the
  metals left out and two content words required, 2 of 118, both a chip
  whose words are a published answer's. It will rarely show until more
  answers are published. Its link is a 44px target on a phone since
  2026-12-08, grown downward only (padding taken back by a negative
  margin, over the plain-text quota line), so the line keeps its height and
  never lies over the question box. The endpoint is public and asked at
  every pause in typing: since 2026-12-08 (23c1b476) sixty a minute per
  account or address (`core.throttling.TypingLookupThrottle`, scope
  `socrates_typing`; our own server not counted, the page swallows a 429)
  and each result kept five minutes (`cached_related_answers`, keyed with a
  digest of the published index, so a result never outlives a takedown).
- **"Not on file" gives the question back** (2026-12-08, the owner's
  decision): an answer whose only finding is a company not on file
  (`company_requests.only_not_on_file`: a look-up missed, and no tool call
  found anything but a description search's candidates, `LOOKUP_AIDS`) does
  not count against the cap, on both chat paths, beside the unwritten answer
  of 2026-12-02 (`_given_back` in `core/views/ai_chat.py`; `given_back`
  'unwritten' / 'not_on_file' on the final payload; GA4
  `socrates_question_returned` with `kind`). The page's "This one did not
  count against your three." shows under it. Replayed over the 26 stored
  answers with a missed look-up: 9 readers' answers qualify; one that read
  web results, or found the company on a second try ("lucas mining"), still
  counts. Tests: `core/tests_not_on_file_refund.py`.
- **The company under the box** (2026-12-08, Reader Needs proposal 1,
  need:1): while the box holds six words or fewer and no "?",
  `GET socrates/company-match/` (`core/company_match.py`, public) names up to
  five companies on file: what `rag_utils.resolve_company` resolves the text
  to (or offers), a ticker typed in capitals, a name, legal or former name
  that starts with the text, also without spaces ("Starcopper" is Star
  Copper). Each is a link to the profile, in a new tab (`CompanyMatchLine`,
  `hooks/useCompanyMatch.ts`). When the text reads as a bare name
  (`reads_as_name`: ending in a legal form or a mining word, a suffixed
  ticker, a bracketed listing, one capitalised word of letters that is not a
  topic) and the resolver finds nothing at all, the line is "No company by
  that name is covered on this site." with the closest name on file
  (`closest_on_file`: "lucas mining" gives Luca Mining). Nothing is said of a
  bare ticker in capitals ("NFG" is New Found Gold's NYSE ticker; the file
  has NFGC) or a topic word ("uranium"), and the dialogue's own company is
  never offered. It takes the place of "He has answered this" when both
  apply. Replayed over the reader questions of six words or fewer on file:
  every "not covered" was a company not on file. Answers are cached five
  minutes under `RESULT_KEY` (bump it with a rule change), and since
  2026-12-09 throttled sixty a minute per account or address in a bucket of
  its own (`core.throttling.CompanyMatchThrottle`, scope
  `socrates_company_match`: the page asks it and `related/` at the same
  pause). GA4 `socrates_company_match_shown` / `_click`, `socrates_not_covered_shown`
  (`surface` only). Tests: `core/tests_company_match.py`,
  `tests/unit/companyMatch.test.mjs`.
- **Reader Needs** (`core/reader_needs.py`): what readers wanted, whether
  they got it, what to change. Claude Opus 5.5, three strict tool calls, as
  `financing_extraction.py` calls it (not `claude-sonnet-5`: the bill check
  compares that model with the Socrates ledger alone).
  - A `ReaderCase` per question (`label_case`, effort low): `want` in a
    neutral phrase with no company or person named, `intent`, `served`
    (yes / partly / no), `reason`, `disputes_data`, `language`, beside the
    stored facts.
  - `cluster` (effort medium) files every case, served ones too, under a
    `ReaderNeed` on file or a new one; assignments naming a case or need
    that does not exist are dropped.
  - `propose` (effort high), Mondays: at most three `ReaderProposal` rows for
    needs with unserved **typed** questions from two distinct readers
    (`qualifies`; a chip weighs 0.5 in the ranking). The model is given the
    tool catalogue, the site's pages, the open lines of BACKLOG.md and what
    was proposed or declined before. Code supplies every count and drops a
    proposal citing no case of its need.
  - BACKLOG.md stays the only list: each proposal carries a ready line tagged
    `need:<id>`; `backlog_status` reads the deployed file (planned / done). A
    need first seen done is stamped `shipped_at` and scored from then on
    ("since shipped: 6 asked, 5 served; before: 1 of 7"). A declined need is
    proposed again only when its readers have doubled.
  - Beat: `reader_cases_task` 3:20 AM ET daily, `reader_proposals_task`
    Monday 6:45 AM ET (both `default`; the imports take about 200 MB);
    `READER_NEEDS_AUTO=0` in `.env` stops the two billed runs.
    `manage.py reader_needs [--apply | --weekly [--apply] | --board |
--import-trial FILE]` is a dry run by default. Each run's usage is a
    `ReaderNeedsRun` row.
  - The trial of 2026-12-07 (approved, US$1.25, nothing written): 118
    questions labelled in 43 s (63 served, 34 partly, 21 not), 30 needs, 4
    qualifying, 3 proposals (a company's profile offered as its name is
    typed; a Socrates tool over the Grade Ranker's table; a sourced list
    where he declines to pick "the best"). Its results are
    `/var/lib/goldventure/reader_needs_trial_2026_12_07.json` on the server:
    after the deploy, `--import-trial` stores them so the same questions are
    not billed twice. The scripts are in
    `c:/tmp/decisions/reader_questions_2026_12_07/`.
- The Monday quality mail gains "What readers asked" (the week's questions in
  full, by reader number), "Asked for, not on file" and "Reader needs"
  (`socrates_quality.render_reader_lines`, each section fenced).
- After the first deploy: `manage.py company_requests --backfill --apply`
  rebuilds the requests from the stored answers with their own dates and
  mails nothing (it refuses to run twice), then `reader_needs --import-trial`.
  Both done 2026-12-07: 22 requests from 29 failed look-ups (Mineral Road
  Discovery, on file since, settled by `--refresh`), and 118 cases, 30 needs
  and 3 proposals imported.
  A reader who switches consent off after the editor asked has answered the
  request: it is stamped declined and not shown again.
- Frontend: `app/admin/socrates-questions/`, `components/admin/reader-questions/`,
  `lib/readerQuestionsApi.ts`; for readers `NotOnFileNotice`,
  `RelatedAnswerLine` + `hooks/useRelatedAnswer.ts` (not in the pop-up or a
  dock on a screen 600px tall or less; while a new look-up is pending the
  line that was showing stays, or the box hopped at every pause), and the
  publish-request banner in `AskSocratesClient.tsx`. The admin page was
  loaded on production at 1366 and 390 px on 2026-12-07 (every tab, no API
  error, no page overflow). The three reader pieces are held by
  `tests/mobile/reader-pieces.spec.ts` (2026-12-07; every width and 1366px,
  against production with a stand-in session and stream: inside the screen,
  Email me / Cancel and Allow writing what they say). The Monday mail's
  question list marks a question Reader Needs read as disputing a figure
  ("disputes a figure", with a count line).
- Tests: `core/tests_reader_questions.py` (50, passing 2026-12-07, with the
  full `core` and `mcp_servers` suite at the first deploy and the 321 tests
  of the modules that resolve companies after the second review's fixes).

---

## Watchlist, dashboard and return emails (2026-11-03)

The engagement layer on top of the company watchlist (`Watchlist`, one
default list per user).

- **Watch anywhere:** `components/WatchButton.tsx` (`variant` link/star)
  over `hooks/useWatch.ts`. The watchlist is fetched once per tab and the
  state is shared, so every star agrees.
  - Stars are on the profile, `/companies`, `/insiders`, financing rows,
    `/news`, the tools (`CompanyActions`) and the Core Shack card.
  - A signed-out Watch is saved and added after sign-in, wherever the page
    is (`components/PendingActions.tsx`, in `ClientLayout`).
  - The first Watch offers the emails that are off
    (`components/WatchEmailPrompt.tsx`). Both watchlist emails are ON by
    default since 2026-12-08 (the owner's decision, below, "Watchlist emails
    on by default"); the prompt reaches only an account with one off.
  - `contexts/AuthModalContext.tsx` (`useAuthModal()`) opens sign-in or
    registration from anywhere.
- **Dashboard:**
  - "Start here" for new accounts: a first Socrates question, sent in the
    pop-up with one tap (step 1 since 2026-11-26, see "The first question
    after sign-up"), metals → watch suggestions (`dashboard/suggestions/`),
    Saturday email. It is derived from the briefing's `onboarding` block,
    so it needs no new fields.
  - Role-aware order by `user_type`; `broker` was added to sign-up.
  - The property-exchange block shows only for sellers.
  - The briefing carries release summaries and insider conviction.
  - Watchlist movers (ranked by the last session's move, below), and staged
    hints (index comparison, Portfolio X-Ray on the watchlist, per-card
    Socrates).
  - The header's Dashboard link shows a count from
    `dashboard/since-last-visit/` (never moves `last_briefing_seen`).
- **Briefing prices (2026-11-24, `core/briefing_prices.py`):** every price
  on the dashboard briefing, in the Saturday email and in Socrates'
  watchlist briefing is read at one day, the last completed session, and
  each company carries two figures: the session's move (against its close
  before it) and the change over the window ending there. On Tuesday the
  24th the briefing called 1911 Gold "down 15.4% this week" the morning
  after it closed up 4.8%: it carried the 7-day change alone, and Haiku was
  given it as "1 week".
  - The session (`session_date`) is the newest day the JMI master was
    calculated from a full day's closes (`index_session`: any master row
    but a `carried` one, which is written on a day under 90% of the weight
    has a close), or a watched close on an earlier trading day. A close
    stamped today counts only once the index has the day: the fetch writes
    for about a minute, and onboarding stamps a quote with today's date
    mid-session. Weekend and holiday rows are not sessions.
  - The window runs from the last close on or before `session - 7 days`,
    as the index strip's does, so a card, its "vs" line and the strip cover
    the same dates. It used to run from each company's first close inside
    the window: the Saturday email measured Monday's close to Friday's, and
    one page quoted JMI Gold over three spans. A base older than the 30
    days read is fetched for the companies that need one
    (`add_carried_bases`).
  - No row for the session is "no close on file", never "did not trade": a
    no-trade day and a close the feed missed look the same. A move outside
    the feed's 5x band is no move.
  - `build_briefing(user, weekly=True)` is the Saturday email's: its
    headline keeps the week, and a session move does not count as activity
    there. The dashboard's headline (Haiku, with the template as fallback)
    opens on the session by its weekday and gives the rest as "over the
    past seven days"; every fact handed to Haiku names its period and each
    release its date. When the strip's level is another day's than the
    session, the index is given under its own date and the "vs" line is
    dropped; a company with no close inside the window gets no "vs" line.
  - Card: the large number is the session's move with "7 days" under it,
    or "No close" and the last close's date. The mover chips rank by the
    session, the index strip shows the day and the 7-day change (its chips
    wrap inside the strip: at 320px two of them ran 8px past it), the
    up / down pills count the session. The cache key is
    `daily_briefing_v2_<user id>`.
  - Wording, for anything built on this window: it is "the past 7 days",
    never "this week" (on a Monday or Tuesday that is no session or one).
    The suggested Socrates questions across the site follow it.
  - Tests: `core/tests_briefing_prices.py`, the index-briefing classes of
    `core/tests_indexes.py`.
- **Settings:** `/account/notifications` ↔ `GET/PATCH account/notifications/`
  covers the Saturday briefing, the Friday Weekly Snapshot and the daily
  alerts digest with `alert_preferences` (news, financings, insiders,
  `price_move_pct`); all three on by default since 2026-12-08.
- **Alerts digest:** `tasks_alerts.send_watchlist_alerts_task` runs daily at
  6:15 PM ET on `default`.
  - It goes only to `email_alerts_enabled` users (on by default since
    2026-12-08) and covers since the previous digest (24 hours for a
    reader's first).
  - De-duplicated with `WeeklyMailLog(kind='alerts')`.
  - One-click unsubscribe; it refuses to send without `OUTREACH_POSTAL_ADDRESS`.
  - `manage.py send_watchlist_alerts` is a dry run by default.
- **Email links** to the site carry `utm_source=email&utm_medium=email&utm_campaign=…`
  (`email_service.add_utm`).
- **GA4 events:** `watch_*`, `dashboard_*`, `tool_*` (view/run/chip/related/
  ask_socrates), `map_click`, `tools_menu_click`, `notifications_*`, and
  `sign_up` with `user_type`.
- **Financing page names:** Open Financings, Placement Portal
  (`/financial-hub`), Closed Financings, Weekly Financing Roundup
  (`/reports/financings`), Financing Flow Tracker (tool). Routes are unchanged.

---

## Community forums index (/forums, 2026-12-01)

Every company has one real-time forum, the Community Forum tab on its
profile (`ForumDiscussion` / `ForumMessage`, `core/consumers.py`); any
signed-in user posts in any of them. `/forums` is their index, reached from
the Platform Map's Connect column ("Community Forum", first there).

- **Usage when built:** 372 discussions (one is created the first time a
  signed-in reader opens a company's forum tab), 12 messages ever, all from
  one staff account, none in the 7 days before. So the most-active list is
  usually short or empty, and the first page carries `suggestions` beside
  it: the companies with the most press releases in the same window ("Start
  the conversation", the owner's choice), never mixed into the ranking.
- **Rules:** `core/forum_activity.py`. Windows 24h / 3d / 7d (default 7d).
  Per company over the window, counting only what the forum tab can show
  (not deleted, in a discussion neither archived nor inactive:
  `LIVE_MESSAGES`, also for "last message"): posts (a message with
  no `reply_to`), comments (replies), participants (distinct authors);
  score = posts x 1 + comments x 0.5 + participants x 2
  (`ACTIVITY_WEIGHTS`, the one place to change them). Sorts: active,
  members, recent (newest message). Only the directory's companies
  (active, not deleted, approved unless a superuser asks). 20 a page; the
  user-independent rows are cached 60 s under a version a join or leave
  bumps.
- **Join = follow** (the owner): `ForumMembership` (user, company,
  `joined_at`; unique; migration 0155). It puts the forum on "My forums";
  posting needs no join. Keyed by company, not discussion, so it outlives
  an archived thread. No notifications yet.
- **API** (`core/views/forums.py`): `GET forums/active/?window&sort&page[&mine=1]`
  (public; `mine` needs a session, 401 otherwise), `GET forums/search/?q=`
  (public; name, former name or ticker, case-insensitive and partial;
  exact ticker, ticker prefix, name prefix, a word of the name, contains,
  ordered in the database before the `SEARCH_CANDIDATES` (200) cut so a
  short query cannot lose an exact ticker; 10 results; the query is
  cleaned, a leading "$" dropped, and capped at 50 characters),
  `POST` / `DELETE forums/<company_id>/membership/` (idempotent; 404 for a
  company the directory does not show).
- **Page:** `app/forums/ForumsClient.tsx`. Tabs Most active / My forums
  (arrow keys move between them), the window toggle, a sort select (16px),
  rows with logo (initials when there is none or it fails), ticker,
  the window's counts, members, last message, and Join / Joined (reads
  "Leave" under the pointer or focus, not straight after the click that
  joined). Search takes the list's place while the box has words in it:
  250 ms debounce, each request aborted when the words change, results as
  rows, "Forums worth a look" under a search that found nothing. Loading
  skeletons, an error with Retry, Load more. Request state is held by the
  key it answers, so no effect sets state before its request returns.
  Join is optimistic (`lib/forumMembership.ts`) and rolls back on failure,
  announced in a polite live region. A signed-out Join is a pending action
  (`forum_join` in `lib/pendingAction.ts`), joined after sign-up by
  `components/PendingActions.tsx`, which fires `jmi:forum-joined`; an open
  page patches the row and asks for its list again (its first request may
  have read the memberships before the join was saved). A cache clear
  bumps a generation, so a request already on its way cannot refill the
  cache with the old page. Such a sign-up still gets the first-question
  offer (only a kept question or Watch skips it). A search that finds
  nothing suggests forums on the Most active tab only. noindex and out of
  the sitemap while the forums are this quiet.
- GA4: `forums_join`, `forums_leave` (`company_id`, `list`),
  `forums_signin_prompt`, `forums_pending_joined`, `forums_search`
  (`results`, never the words typed); the map card is `map_click` key
  `forums`.
- Left out on purpose: a trending badge (no activity to rise from),
  per-forum notifications (want the email pipeline), recently viewed, a
  report button (nothing receives a report).
- Tests: `core/tests_forums.py` (24), `tests/unit/forumMembership.test.mjs`;
  `/forums` is in the mobile suite's overflow and touch-target routes.

---

## Growth and retention changes (2026-12-02)

From the growth review of that day (the owner took every recommendation).
The thesis: a first session should end in a watchlist and an email consent,
and the platform's own findings should reach people outside it. Measured
before: 14 of 35 new accounts (Nov 3-26) asked Socrates something, 4
watched a company, 6 of 179 accounts had the Saturday email on.

- **Unwritten answers are free.** `answer_question` and the stream
  (`views/ai_chat.py`) give the reserved question back when the answer is
  blank or the client's `RAN_OUT_TEXT` / `NO_ANSWER_TEXT` stand-in marked
  partial (`socrates_publishing.text_unwritten`), and when a stream fails
  after a tool round with no answer text. A reader who leaves before any
  text is still charged. The cost stays in `SocratesSpend`.
- **Visits:** `User.last_seen_at`, stamped once a Toronto day by
  `core/authentication.SeenJWTAuthentication` (the DRF default class; cache
  key per account and day, a cache error skips the stamp). Not
  `last_login`: Django's password-reset token hashes it. The Monday quality
  mail counts accounts seen.
- **Demand for more than three:** the cap panel's "Tell me when unlimited
  is available" (beta only) stamps `User.socrates_unlimited_interest_at`
  (`socrates/unlimited-interest/`, flag in `socrates/usage/`), counted in
  the Monday quality mail. Comp grants keep unlimited Socrates outside the
  beta (the owner, BETA_MODE.md).
- **First session to watchlist.** Under the latest answer before the cap,
  `AnswerNextSteps` offers Watch {company} or "Watch these N" (companies the
  answer links by name, `capCopy.companiesOfAnswer`, max 8) while the
  reader watches fewer than 5; where none applies, a one-time publish-consent
  prompt (localStorage `jmi_publish_consent_asked`). `useWatchMany` adds
  several. `MetalWatchPicker` (Start here's step 2, "Watch all N" per
  metal) also opens as `WatchlistNudge` when the first-question pop-up
  closes (`FIRST_OFFER_CLOSED_EVENT`) for a member with nothing watched,
  once per browser, not on /dashboard. The first-Watch email offer (two
  separate choices since 2026-12-08, below) is not drawn while a
  dialog is open (`useAnyDialogOpen` in `components/ui/Modal.tsx`, the
  owner's choice that day): from the Socrates pop-up or the watchlist
  picker it had sat blurred under their overlay; it now appears, on top,
  the moment they close.
- **Return channel.** The alerts digest has a `documents` kind
  (`tasks_alerts.DOCUMENT_LABELS`: NI 43-101 / PEA / technical report,
  statements, MD&A, annual report; dated within 120 days, or a technical
  report with no date yet; decks, fact sheets, circulars left out), a
  switch on /account/notifications. The Friday Snapshot opens with the
  reader's own week at watched companies (`core/snapshot_watchlist.py`,
  campaign `snapshot_watchlist`, before the Socrates block). The homepage
  shows members one line (`components/home/MemberBriefingLine.tsx`: what is
  new since the last briefing, or "Pick your metals"); the header pill and
  it share `lib/sinceLastVisit.ts`.
- **Public sample briefing** on /daily-briefing: `dashboard/sample-briefing/`
  (`build_briefing(None, companies=..., use_ai=False)`: the five largest
  open JMI Gold members, template headline reworded by `_sample_wording`,
  insider money redacted, cached an hour per day), rendered with the
  dashboard's `CompanyCard`. Cards carry a "why it mattered" line
  (`lib/briefingWhy.whyLine`: a 5%+ move beside the window's release,
  "a window that includes", never a cause; no model call) and, on the
  dashboard, "Discuss this release" (`lib/forums.discussHref`: the forum tab
  with `?discuss=` in the reader's message box, never sent by itself).
  The Platform Map's Daily Briefing card is for visitors only
  (`visitorsOnly`, 35b32149): a member's Stay Current column had it beside
  Dashboard, both to /dashboard. The map's live line shows the date until
  hydration and "Today" / "Yesterday" after it (`fmtRefresh(relative)`,
  `useHydrated`), so the server's HTML and the first render agree around
  Toronto midnight.
- **Sharing.** Published answers have their own card
  (`app/og/answer/[slug]/route.tsx`; the page set `openGraph` without an
  image and inherited the root's generic `twitter`), a share row
  (`AnswerShareRow`: copy link, copy takeaway, X intent, the phone's
  sheet), and "Post on X" on /admin/socrates-answers
  (`admin/socrates-answers/<id>/post-x/`: GET previews, POST posts once,
  `SocratesDialogue.x_post_id`; about US$0.20 a post, the editor's click
  each time). /daily-briefing has og:image and its own twitter block.
- **Findings in the HTML.** Tool pages take a `findings` block
  (`app/investor-tools/ToolFindings.tsx`), read from the anonymous teaser's
  aggregates (the tier gate cuts rows, not summaries): liquidity screener
  and warrant radar; signal-to-noise, insider placements and financing flow
  later that day. Financing flow states equity rounds and loan facilities
  apart: 12 loans (C$2.8B) outweighed 187 equity rounds (C$2.5B) in six
  months, so one total would read as money raised from investors. The
  dilution tracker and resource growth answer one company at a time; since
  2026-12-02 their no-company response carries a `sector` line
  (`core/tool_sector.py`, cached per Toronto day) that their blocks read:
  the median share of today's count sold in rounds closed in 12 months
  (the tracker's own reading, consolidations restated), and each gold
  project's first estimate on file against its latest (Inferred +
  Indicated + Measured). A ratio that cannot be right (more shares sold in
  a year than exist today; a resource moved more than 20x) is left out and
  counted (`left_out_inconsistent`). The liquidity page's prose was rewritten that day: it
  said the median listing turns over "a few thousand dollars a day" when the
  data said C$42,114 (404 listings, 17% under $5,000). Prose states the
  shape, the block states the figures.
- **What moved the JMI.** `index_calc.contributions(index, since, until)`:
  each member's market-value change over that day's divisor, summed day by
  day (so the points equal the level's change on a day without a divisor
  event; spells carry today's share counts, so a member restated since is
  approximate). `indexes/<code>/movers/?span=day|week`, "What moved it" on
  /indexes/<code> (`IndexMovers`), and the Friday report's index rows
  (`movers`, two each way; the email shows the master's).
- **Saved views:** `SavedView` (20 a user), `account/saved-views/`
  (`views/saved_views.clean_path`: our tool, insider, financing, company,
  index and news paths only, never a full address), "Save this view" on
  every tool page (kept through sign-up: pending kind `save_view`), listed
  on the dashboard. A view is the address, so a tool's state has to be in
  it: the ten tools that read their state from the address on arrival
  (`company_id`: catalyst impact, dilution tracker, due diligence, peer
  comparison, resource growth, unusual activity, warrant radar; financing
  flow `months`/`commodity`/`type`; stock comparator `company_ids`/`days`;
  Portfolio X-Ray `company_ids`) write it back with `useToolView`
  (`lib/savedViews.ts`: history.replaceState, other parameters kept, only
  once the tool has read the address) and name it, so the saved title reads
  "Dilution Tracker: New Found Gold Corp" or "Financing Flow Tracker: Gold,
  12 months". The five company pickers read the address once (`adopted`):
  re-read whenever the picker emptied, "Change" would bring the company
  back. Later the same day the eight filter-only tools (liquidity,
  signal-to-noise, insider placements, grade ranker, drill scanner,
  catalyst calendar, metal correlation, property valuation) joined them:
  each reads its filters once on mount (`useAdoptFromAddress`; a value is
  taken only when it is one of the tool's own options, `oneOf`, or plain
  text, `plainText`), writes back only the ones that differ from its
  default, and names them ("Insider Placement Tracker: 24 months, TSX-V,
  Majority insider"). Metal correlation, which runs on a button, writes the
  analysis that ran, as the stock comparator does. The drill scanner page,
  which does not use ToolPageLayout, got the button that day. Every tool
  page now saves its own view.
- **Issuer claim outreach:** `manage.py send_claim_outreach` (dry run by
  default; companies with a round announced in 120 days and not closed, no
  pending or approved access request, not mailed by the IR campaign in 30
  days; its own log `backend/outreach/claim_outreach_log.csv`, CASL footer).
  Signed "The Editor", From "Junior Mining Intelligence" (the owner,
  2026-12-02, as the directory outreach): no person's name on it, and
  `OUTREACH_FROM_NAME` is not read. It quotes only a round an outside
  investor can join (`Financing.EQUITY_TYPES`, not a top-up: `joinable`) and
  not one that has most likely closed unrecorded (`stale`: over 14 days past
  its expected close, or undated and over 60 days old); a company with no
  such round is left out and listed with its reason in the dry run. A deck
  is named only when under a year old. Sending is the owner's call.
- Financing-row stars say what watching brings (`WatchButton.watchNote`).
- GA4 added: `socrates_cap_upgrade_interest`, `socrates_answer_share`,
  `socrates_consent_prompt`, `watch_nudge_shown` / `_closed`,
  `sign_up_form_shown` / `_error` / `_closed` (`trigger`, `reason`),
  `tool_save_view`; dashboard `hint_click` hints `home_member_line`,
  `home_member_line_pick`, `discuss_release`; `panel_click` `saved_view`.
- Migrations 0156 (User fields), 0157 (x_post_id with `db_default`), 0158
  (SavedView); all additive.
- Tests: `core/tests_growth_2026_12_02.py`, `tests/unit/briefingWhy.test.mjs`;
  /daily-briefing, /indexes/jmi and the liquidity screener are in the mobile
  suite's routes, and so is the newest published answer (with its share
  row): the overflow and touch-target specs list `NEWEST_ANSWER`, which
  `resolveRoute` in `tests/mobile/helpers.ts` reads at run time from
  /ask-socrates/answers (its server HTML, newest first; the test skips when
  nothing is published).

---

## Growth plan, Dec 7 to Jan 17 (2026-12-04)

The plan is the doc claude.ai/artifact/F9d3GrXRVWqB5cJdZBp6hE (handoff
`c:/tmp/decisions/handoff_growth_plan_2026_12_04.md`): measure what shipped
on 2026-12-02 in week 1, then distribution, led by the JMI as something
others cite (the December index review, a year-end recap, a weekly "What
moved the JMI" post, an embed). The owner's standing rules bind it: no
LinkedIn, answers published one by one, the cap of three, email opt-in, no
link on CEO.ca. About ten accounts open a week, so nothing is A/B tested:
cohorts are compared in sequence and a move of 15 points is noise.

- **Sign-up cohorts** (`core/growth_cohorts.py`): the Monday quality mail
  carries a "Growth plan" section, from the database only. Per sign-up week
  (Toronto Mondays, eight weeks), of the readers (active, not staff, not
  superuser): asked, asked within 24 hours, watching 1+ and 5+ companies,
  an email switched on (Saturday or alerts), and last seen 7 / 30 days or
  more after sign-up, of the accounts that old. Two more rows compare the
  accounts opened Nov 3 to Dec 1 with those opened from Dec 2
  (`CHANGES_LIVE`). Its first line is the plan's one number, the
  **returning watchers**: readers watching 5+ and seen in the past 7 days.
  `last_seen_at` keeps the latest day only, so that count cannot be worked
  out later: since 2026-12-08 the Monday task stores each reading
  (`GrowthSnapshot`, migration 0175, `growth_cohorts.record`, one row a
  Toronto day, read-only in the Django admin) and the mail prints the weeks
  before ("Returning watchers, weeks before: ..."); a run with `send=False`
  stores nothing. The first row is 2026-12-08's (6). The section also counts
  readers with each watchlist email switched off, and says that "email yes"
  counts readers who kept one on from 2026-12-08 (both on by default since).
  `admin/socrates-quality/` returns the same under `growth`. Tests:
  `core/tests_growth_cohorts.py`.
- **Links the site posts on X are tagged** (`utm_source=x`,
  `utm_medium=social`; campaign `weekly_report` in
  `core/social/weekly_post.py`, `socrates_answer` in
  `views/socrates_answers.py`): X's app opens a link with no referrer and
  the visit read as direct. The Reddit draft and the Stockhouse snippets
  stay untagged (the owner: their referrer names them, and a tagged raw
  address reads as marketing there). Email links were tagged already.
- **jmi.rocks is counted** in its own nginx log (the nginx section above).
- **The embeds** (week 2, `frontend/app/embed/`, `lib/indexEmbed.ts`):
  `/embed/chart/<code>` is an index as a 1200x630 PNG that updates itself
  (level, day / 7 days / since base, the year's line with the reconstructed
  stretch shaded), and `/embed/member/<company id>` the badge a constituent
  shows on its own site ("INDEX MEMBER", the index from the company's
  benchmark; a transparent pixel with a 200 for a company in no index, so a
  badge goes blank when a membership ends). Pictures, not iframes: nginx
  sends `X-Frame-Options: DENY` and the CSP `frame-ancestors 'none'`
  everywhere, and site builders and newsletters keep an `<img>` where they
  drop an iframe. The level only, never a member's quote. No extension in
  the addresses: `next.config.ts` gives every `*.png` a week of browser
  cache. Each route keeps its PNG ten minutes per pm2 instance and serves
  the last one when the API fails. The snippet to paste (`chartSnippet`,
  `badgeSnippet`: an `<a>` to the index's page on the full address with
  `utm_source=embed`, around the `<img>`) is in a closed box under the chart
  on /indexes/<code> and under "Against its index" on a member's profile
  (`components/indexes/EmbedSnippet.tsx`; GA4 `indexes_embed_open` /
  `_copy`). Loads are logged in `/var/log/jmi-embed.access.log`, whose
  Referer is the site showing the picture (`nginx/README.md`). Satori (the
  renderer behind `next/og`) wants `display: flex` on any element with two
  children and draws a marker cut at the SVG's edge: the plot stops 14px
  short of it. Tests: `tests/unit/indexEmbed.test.mjs`.
- **The chart on the site's own pages** (2026-12-04, the owner: "wherever
  you think the chart would be helpful to users, it should be tried").
  `IndexContextCard` draws its first index over the past year under its
  table, with the metal rebased beside a sub-index (`IndexChart`, a link to
  the index's page; `chart={false}` leaves it out). That put it on the four
  guides and the commodity pages that had the card, and the card went onto
  the homepage (under the Platform Map, master index, GA4 placement `home`)
  and /metals (under the price chart, following the metal picked: gold,
  silver, copper and lithium show their sub-index, any other metal the
  master; placement `metals`). `IndexChart` takes `width` (its viewBox, in
  the units its 11-unit words are sized in) and `svgClassName`: the card
  shows a 420x260 drawing below 640px and the 800x300 one above, because
  the wide drawing on a 316px card put the axis words at 4px (8px now).
  The index pages' own chart is unchanged and has the same small words on
  a phone (BACKLOG). The index pages' share picture (`og:image`,
  `twitter:image`) is the embed, `/embed/chart/<code>?d=<the close>` on
  /indexes/<code> and `/embed/chart/jmi` on /indexes: a link posted
  anywhere, the Monday post's among them, shows the level and the line.
  Not placed, by judgement: the dashboard and the Weekly Snapshot page
  (their own index rows and sparklines), a member's profile (the index's
  line without the company's says little there), and the emails (held
  until the 2026-12-04 send's deliverability is read).
- **The Monday post** (`core/social/index_post.py`,
  `tasks_indexes.post_index_week_to_x_task`, Mondays 8:30 AM ET): what moved
  the master index over the seven days to its last close, on X: the level
  and its change, gold beside it, the two tickers that added and the two
  that took the most index points (`index_calc.contributions`), the tagged
  link and "Data only, not investment advice." Figures only, never a
  reason; no member held for review; nothing when the last value was
  carried or held, or is over five days old. One post per close: the guard
  is an `XPost` row (kind `jmi_week`, key the close; migration 0161), taken
  under a row lock. **On since 2026-12-04, 11:01 ET, on the owner's word**
  (`X_INDEX_AUTOPOST_ENABLED=true` in the server `.env`; the file before it
  is `/root/env-before-x-index-autopost-20261204`): the first post is
  Monday 2026-12-07 (it failed at 8:30 on `post_to_x`'s own length guard,
  which counted the link's raw 130 characters; X counts any link as 23, and
  `x_client.x_length` does since 4ab371c0; posted by hand at 14:44). To
  pause, set it false and restart the four Celery
  units. `manage.py post_index_week_to_x` prints the text (`--post` sends
  it, about US$0.20). With the Friday post that is two billed posts a week
  from X's prepaid credit, which does not reload itself. Tests:
  `core/tests_index_post.py`. The link carries the close it covers
  (`utm_content=<close>`, `index_url`, 2026-12-04): X keeps a link's card
  about a week by its address, and the same address every Monday could
  show the week before's chart. /indexes' own share picture has `?d=` too.
- **The year in review** (week 3, 2026-12-04; `core/index_year_review.py`,
  `IndexYearReview`, migration 0162): /indexes/<year> (a static folder,
  `app/indexes/2026/`, which wins over `[code]`) shows a frozen snapshot,
  never the live tables: the five indexes' levels with the change live
  since `live_from` and the stretch from the base reconstructed and given
  apart; the members that moved the master since it went live (since the
  base the members' points explained -443.81 of -396.97, so not given);
  rounds closed in the year by the index's metal rule, equity apart from
  debt, streams and warrant exercises (`status` closed only: an open
  round's `closing_date` is its expected close); NI 43-101 reports by the
  date they carry, a copy (same company and date, chunk counts within 2)
  counted once. `manage.py index_year_review --year Y` is the dry run
  (`--checks F` writes each figure recomputed another way, the 15 largest
  rounds and every report); `--apply` stores it (refused over a published
  one without `--force`); `--publish` / `--unpublish` is the owner's
  switch: until then the page is noindex, unlinked and out of the sitemap,
  with a draft line; publishing adds the /indexes link and the sitemap
  entry. Each write drops the cached pages. The 2026 draft is stored
  through 2026-12-03; publication is planned for Dec 30 on the owner's
  word, rebuilt through Dec 29's close. Tests:
  `core/tests_index_year_review.py`.
- **The badge email** (2026-12-08, for links: Bing's Webmaster Tools
  counted no site linking here, and no site but this one had shown an
  embed). `manage.py send_badge_outreach [--status | --company ID |
--send --limit N]`, a dry run by default, gives each JMI member's
  published contact address its own badge snippet (the `badgeSnippet` HTML;
  a test compares the two), so a badge on a company's investor page is a
  link from its own domain. Around a quarterly review it reads the stored
  proposal (`IndexEvent` kind `proposal`, second Friday): a company it adds
  is told it "joins the Junior Mining Index at the open on Monday,
  December 21"; a member it drops, or moves to another sub-index, is left
  out (its badge would go blank or change name within days); and `--send`
  is refused in the 14 days before a proposal not stored yet. Rails of
  `send_claim_outreach`: CASL footer, "The Editor" from "Junior Mining
  Intelligence", one email per company (`outreach/badge_outreach_log.csv`),
  none within 30 days of the IR or claim email. Send as root (`outreach/` is
  root's; the command refuses a log it cannot write). Dry run that day: 295
  members, 244 to write, 35 with no address, 16 written to in the last 30
  days. Sending is the owner's call. Tests: `core/tests_badge_outreach.py`.
- **Do not contact** (2026-12-08): every outreach email says 'Reply "no
  thanks" and I will not write again', and nothing recorded who had.
  `outreach/do_not_contact.csv` on the server (one company id or one
  address per line, a note after a comma, # for comments; not in git) is
  read by the IR, claim, directory (addresses only: its ids are firms') and
  badge emails through `send_ir_outreach.do_not_contact()`. Add a line for
  every "no thanks" reply.

---

## A/B tests (2026-12-11)

The A/B roadmap of 2026-12-11 (a pasted brief answered in chat; the owner's
"go for it", with B′ for the hero). Handoff and decisions:
`c:/tmp/decisions/ab_roadmap_2026_12_11/handoff.md`. About ten accounts open
a week, so only a large swing can show.

- **Tests** (`frontend/lib/experiments.ts` is the source; `core/ab_tests.py`
  repeats the ids and dates and `core/tests_ab_tests.py` fails when they
  differ): `prof1` (the profile's catalyst strip above the tabs), `guide1`
  (the record's three newest rows, each with an Ask, in the Socrates block of
  the NI 43-101, LIFE and flow-through guides), `home1` (B′: a signed-out
  visitor's pick in the hero's dropdown opens the answer the editor
  published to it; the account wall stays). All three assign new visitors
  from Monday **2026-12-21** and stop at their cap on **2027-02-01**
  (Toronto days; from the cap everyone sees A and a cookie is ignored).
- **Rule, fixed before the first visitor:** P(B > A) on Beta(1 + x,
  1 + n - x) (a flat prior). B ships at 0.90 or more with the guardrails
  held, is dropped at 0.10 or less, and a tie at the cap keeps A. Nothing is
  read before ten trading days. Experiment 2 (homepage layout) waits until
  home1 is decided; Experiment 5 (onboarding) is a sequential cohort read.
- **Assignment:** one cookie a test, `jmi_ab_<id>` = a / b, 90 days; never
  from the user agent; a visitor with a GA4 `_ga` id gets the arm its hash
  gives (a page and a prefetch agree), else a random one. A cookie set by
  hand is honoured before the start, so a variant can be looked at on
  production, and nothing is sent then. The privacy page says so (December
  11).
- **prof1 is chosen on the server:** `proxy.ts` rewrites a profile in arm B
  to `/companies/<id>-<slug>/ab-b` (`(profile)/ab-b/page.tsx`; both routes
  render `renderProfile.tsx`), so neither arm flashes the other; the address,
  canonical, metadata and headers stay the profile's. Asked for by its own
  address, `/ab-b` is a 404. Behind nginx, `next start` hands the rewritten
  request to the proxy a second time, so the rewrite carries
  `x-jmi-ab-internal` (a value from `REVALIDATE_SECRET`) and the proxy lets
  a marked `/ab-b` request through: without it every arm-B profile was a 404
  on production (found live 2026-12-11; `next dev` does not show it).
  `frontend_cache` revalidates the `/ab-b` route with the profile. The strip
  (`lib/catalystStrip.ts` makes every word, `components/company/CatalystStrip.tsx`
  draws) uses anonymous data only: the insider summary's 90-day conviction
  label and score (the dollar figures are gated), `financings/?company=`, the
  drill row or newest report, and "How has {name} been funding itself, and on
  what terms?" (a preset already checked; `fundingPrompt` in `lib/socrates.ts`
  is its one home, which the dock's chip and the strip both use).
- **guide1 and home1 are chosen in the browser after mount**
  (`components/ab/useAbTest.ts`): the feed is below the fold and B′ is behind
  a click. home1 runs only while every dropdown question has a published
  answer whose first question has the same words (`matchPublishedAnswers`;
  the public list's `question` is the first question as the public page shows
  it: the editor's wording, and nothing for a thesis with private reasons),
  and members are never in it.
- **Measures:** GA4 events carry the test and the arm in the event NAME
  (`ab_exposure_prof1_b`, `ab_goal_prof1_b`; `trackAb`, not sent from a
  browser flagged internal): the GA4 service account is a viewer and cannot
  register custom dimensions, and event names are reported without one.
  prof1's goal is the first click on a tab, a strip card or a link in the
  page; guide1's the first click into a tool, a company, an index, the
  financings, the insider board or Socrates; home1 sends none, its measure is
  sign-ups. Sign-ups are counted from the database: `register_user` copies
  the browser's `jmi_ab_*` cookies onto `User.ab_arms` (migration 0185; known
  tests and arms only; the page and the API share a host, so the cookies come
  with the request).
- **Readout:** `manage.py ab_readout [--test ID] [--today DATE]` (read-only,
  as the service user; it reads `/etc/goldventure/ga4.env` itself): per arm the
  exposed and goal users from GA4 (crawler countries and screens left out,
  and GA4's thresholding flag printed), the readers who signed up by the arm
  on their account, P(B > A) for each rate, the trading days against ten and
  the days to the cap.
- No new Socrates wording: the feed's chips are `row.report` and
  `row.financing`, anchored in `tools/socrates-presets.mjs`.
- Tests: `core/tests_ab_tests.py`, `tests/unit/experiments.test.mjs`,
  `tests/unit/catalystStrip.test.mjs`, the A/B cases of
  `tests/unit/proxy.test.mjs`, `tests/mobile/ab-variants.spec.ts` (sets the
  cookies by hand; skips a test past its cap). home1 cannot switch on against
  production until its four answers are published: it was checked on
  2026-12-12 with `next dev` against a stand-in API serving four
  (`c:/tmp/decisions/ab_roadmap_2026_12_11/mock_home1_api.mjs` and
  `home1_check.mjs`, 50 of 50 at 320, 390 and 1366px: the sheet, a removed
  answer falling back to the pop-up, arm A, no cookie, a member, three of four
  published). Run it again after a change to the hero or the sheet.
- **End to end before the start (2026-12-12, the owner's word):** a real
  sign-up on production with the cookies set (`signup_check.mjs`; GA4 and
  Ads blocked in that browser) sent all four `jmi_ab_` cookies and the
  account recorded `{'prof1': 'b', 'guide1': 'a', 'home1': 'b'}`, the
  junk cookie left out; account deleted (`signup_cleanup.py`). The GA4
  events, from a local production build with the starts moved to Dec 1
  (`ga4_events_check.mjs`, 9 of 9), reached the production property under
  their names, read back with `ga4_realtime_ab.py` (Realtime API): each
  arm's exposure, prof1's and guide1's goals, the proxy's and the browser's
  assignment of a new visitor. Two traps: GA4 drops hits from a browser
  that calls itself `HeadlessChrome` (bot filtering; the first run reached
  nothing), so such a check sets a normal user agent; and a local build has
  no GA4 tag, `NEXT_PUBLIC_GA_MEASUREMENT_ID` being empty in `.env.local`
  (pass the live page's ID at build time). Those test events are dated
  Dec 12, outside every readout. Scripts in
  `c:/tmp/decisions/ab_roadmap_2026_12_11/`.

---
## Watchlist emails on by default (2026-12-08)

The owner's decision that day, after the growth brief's reading: since the
first-session changes of 12-02, 5 of 10 new accounts watched 5+ companies
and 1 switched an email on; the alerts digest was on for 0 of 193 readers,
the Saturday email for 10; 18 of 193 had been seen in 7 days. Both
watchlist emails had been opt-in (CASL); he chose "Both" and "New accounts
too" over the CASL note (no express consent: a complaint is the risk;
every send carries the unsubscribe-all link and the postal address).

- **Existing accounts:** switched on 2026-12-08 13:20 ET by
  `c:/tmp/decisions/emails_on_for_all_2026_12_08.py` (dry run by default,
  `APPLY=1`, as root: it reads `/var/log/nginx`): Saturday 173, alerts 183.
  Left out of both, 11: the 10 with the Friday email off (3 had opened an
  unsubscribe link in the 14 days of nginx logs) and user 24 (left out of
  the 2026-11-26 note on the owner's word). Also left out by rule, none
  that day: a reader who had received a Saturday email or a digest and had
  it off. Backup `/root/emails_on_backup_20261208-182032.json`
  (`saturday_switched`, `alerts_switched`, the flags before). Only readers
  with a watchlist get mail (13 Saturday, 20 alerts that day); the first
  digest run that evening had 10 to send.
- **New accounts:** both fields default True (migration 0174, defaults
  only). The sign-up form says so under its button
  (`data-testid="register-email-note"`).
- **The offer** (`components/WatchEmailPrompt.tsx`, for an account with one
  or both off): opens on the past seven days at the reader's watched
  companies (`components/EmailWeekPreview.tsx`, from
  `GET account/notifications/preview/`, `snapshot_watchlist.preview`:
  counts per company, three rows, busiest first), then "Send me this on
  Saturdays" and "Evening alerts" as two one-click choices; taking one
  offers the other as its own click. A "Watch all" burst makes one offer
  (700 ms debounce). Until then the digest was an unticked box under the
  Saturday button and could not be had alone. GA4: `watch_email_prompt_shown`
  (counted when drawn, not when decided; `added`, `active`, `offer`),
  `_accept` and `_second` (`email`), `_dismiss` (`stage`).
- **Start here** step 3 is "Choose how you hear about them": the same
  preview, the Saturday switch and an alerts switch; done with either on
  (`onboarding.email_alerts_enabled`).
- **First-email notice** (the owner took the recommendation the same day,
  over a separate note to every account): a reader's first evening digest
  and first Saturday email (no `WeeklyMailLog` row of that kind yet,
  `EmailService.is_first_email`) open with why it came, "This is your
  first.", and a one-click switch-off (`FIRST_EMAIL_NOTICE`,
  `_first_email_notice_html`). Both footers say the email is on "by default
  since December 8, 2026" (they said the reader had switched it on). The
  first-Watch offer is not made to an account with the Friday email off.
- To undo for the accounts switched that day: the backup's id lists,
  `update(email_briefing_enabled=False)` / `update(email_alerts_enabled=False)`;
  the defaults by a migration back to False.
- Read after: unsubscribe clicks in nginx (`/api/*email/unsubscribe/`),
  SendGrid's spam reports and bounces for the Saturday 12-12 send and the
  evening digests, and the cohort table's "email yes" column.
- **An empty watchlist's Saturday email** (2026-12-08, the owner's yes,
  after the 2026-12-12 send's complaint reading): the Saturday task skips a
  reader with no watchlist and no Saturday question (about 170 accounts
  with the email on that day). While `SATURDAY_SAMPLE_FOR_EMPTY_WATCHLIST`
  is true in the server `.env` (off until then; restart the four Celery
  units after changing it) such a reader gets the week at the sample list
  (`dashboard.saturday_sample_briefing`: the five largest JMI Gold members,
  as /daily-briefing shows them, insider money redacted), with a line on
  why and "Pick your metals →" to /dashboard, subject "Your Saturday
  briefing: five gold juniors, until you pick your own", campaign
  `saturday_sample`, and the first-email notice's `briefing_sample` text.
  Logged as a `briefing` WeeklyMailLog like any Saturday email. Switch it
  on only when the Dec 12 send's complaints are under 0.1%. Tests:
  `core/tests_saturday_sample.py`.
- Tests: `core/tests_email_offer.py`.

---

## Socrates personality layer (2026-12-04)

The plan is the doc claude.ai/artifact/1NQ9tW7oi5SEHNcRKsHrHb ("Socrates
Personality Layer"; handoff
`c:/tmp/decisions/handoff_personality_layer_2026_12_04.md`). Its rule for
everything: the personality goes in labels, frames and empty states, never
inside a claim about an issuer; a data line with personality is a fixed
template filled with verified numbers, never free text from a model; figures,
never reasons; periods are named. BACKLOG.md has the rollout, one line an
item. Shipped that day: rollouts 1 to 5.

- **The "What moved the JMI" card** (rollout 1, doc section 4;
  `core/index_card.py`, `GET indexes/<code>/moved/`): the seven days to the
  last PUBLISHED close (a carried or held day gets no card of its own; the
  card stays on the close before), the level, its change in points and
  percent, the metal beside it, the three members by absolute index points
  with their own price change (`index_calc.contributions`, the Monday
  post's numbers), one note and the disclaimer. Points print to one decimal
  and "x of the y points" adds the printed figures, so a reader's own sum
  checks out.
  - Notes are three fixed templates, each with a precondition
    (`_notes`): `three_of` ("Three of 295 members: 5.2 of the 42.1 points":
    three rows, their net in the index's direction and no more than its
    change, no divisor gap), `index_vs_metal` (a metal price inside the
    slack) and `breadth` ("186 members up, 64 down, 42 unchanged, 3 with no
    close on file": no held or restated member in the basket, the counts
    adding up). `pick_note` takes one by a hash of the index and the close,
    so every reload and both pm2 instances show the same; none eligible is
    no note. Not built: the doc's fourth ("{ticker} alone added more points
    than the {k} smallest members combined": smallest by what is not said).
  - A member whose price is held, or with a `share_change` or `correction`
    event dated after the window opened, is left out of the three and named
    in a footnote, only when it would have been one of them. A change the
    members' points do not explain by 0.5 or more (a review, a deletion) is
    a footnote too.
  - `/embed/moved/<code>` (`frontend/app/embed/moved/`) draws it: the chart
    embed's 1200x630 frame, ten minutes per pm2 instance, the last picture
    when the API fails, 404 with no card. It only draws what the endpoint
    gives. A ticker over five letters is set smaller; a footnote wraps.
  - Neither the picture's API call nor the page goes through a Next cache
    (`cache: "no-store"`, the page `force-dynamic`; 56fbf9bc): an ISR page
    and a time-cached fetch are each served stale once and refreshed behind
    that request, and the first reader after a new close is often a preview
    fetcher (X's, for the Monday post), which would get the close before.
    The API's own ten-minute cache is bumped by every index run.
  - `/indexes/<code>/moved` is the card's page (noindex, out of the
    sitemap: the same figures are on /indexes/<code>): its share picture is
    the card, the figures stand as text, a share row sends GA4
    `jmi_card_share` (`method`, `code`; `components/indexes/CardShareRow.tsx`),
    and an embed box gives the snippet (`movedSnippet`). "What moved it" on
    /indexes/<code> links it when the week has a card.
  - The Monday post links the card's page when the week has this close's
    card (`index_post.has_card`, `post_url`; never raises, the index's page
    otherwise), so the post's link card is the picture. Preview fetchers of
    the picture are in `/var/log/jmi-embed.access.log` (`nginx/README.md`).
  - Tests: `core/tests_index_card.py`, `core/tests_index_post.py`,
    `tests/unit/indexEmbed.test.mjs`; `/indexes/jmi/moved` is in the mobile
    suite's routes.
- **The Dilution Receipt** (rollout 3, doc section 4; 280d5891 the data,
  the picture and page the same evening; `core/dilution_receipt.py`,
  `GET companies/<id>/dilution-receipt/`, public as `financings/?company=`
  is): a company's closed rounds oldest first, `securities_issued` restated
  through `share_terms`, the price in today's shares, consolidations as
  lines of their own, rounds past 16 folded into one line, and the totals
  (shares from the rounds on file, today's count with its source, the
  rounds as a percent of it, live warrants, gross raised). A round with no
  release or source flag, no count, or a count that fails the Warrant
  Radar's sanity check is printed with its reason and left out of every
  total. There is no "shares then" or "Other" line, because no history of
  share counts is stored; the receipt is held instead (`reason`) when the
  rounds exceed today's count or a release names a consolidation that is
  not on record.
  - Every printed word is made in Python: `header`, each line's `*_text`,
    `totals_lines`, `notes`, `summary` (the page's lead), `caption` (the
    share text), `card_line`. The frontend only draws
    (`frontend/lib/dilutionReceipt.ts`), so the picture, the page and a
    share cannot disagree. A round sold in the new shares before a
    consolidation took effect is starred and not restated (Strike Point's
    C$190M of subscription receipts, a month before its 10:1); an average
    price over a round's classes is marked "~"; each has its note.
  - `/embed/receipt/<company id>` draws two shapes. The receipt itself is
    1200 px wide and as tall as its lines (`receiptHeight`: every row has a
    fixed height, so the size is known before drawing). `?shape=wide` is
    the 1200x630 card a link shows, the header and the totals: a network
    crops a tall picture to its middle. Paper and flex columns, since Geist
    is the only font in the build (bold does not render). Ten minutes per
    company, shape and pm2 instance, 240 pictures kept, the last one served
    when the API fails; 404 with no receipt.
  - `/investor-tools/dilution-tracker/receipt/<id>` is its page (noindex,
    out of the sitemap, rendered on every request): the picture, the share
    row (`CardShareRow kind="receipt"`: GA4 `receipt_share` with `method`
    and `company_id`, campaign `receipt`), each round as text with a link
    to its release, the totals, how to read it, the embed box. The Dilution
    Tracker links it when its own response says `receipt: true`
    (`dilution_tracker` in `core/views/investor_tools.py`).
  - Read before it shipped, the five highest rounds-to-count ratios: Strike
    Point (97.8%) agrees with its releases, Targa, Renegade and Centurion
    with the share count their latest MD&A states plus the rounds since,
    and Nickel North's 80.4% was one C$3M placement recorded twice (#82, made
    from the announcement with a closing date no release states, removed;
    54.9%). The highest ratios are where a duplicate round shows, as well
    as a missing consolidation.
  - A local check of a page that calls a mock API on another port needs
    `bypassCSP: true` on the Playwright context (the site's CSP allows its
    own API hosts only) and a mock that answers the CORS preflight.
  - Tests: `core/tests_dilution_receipt.py` (14),
    `tests/unit/dilutionReceipt.test.mjs`;
    `/investor-tools/dilution-tracker/receipt/1` is in the mobile suite's
    routes.
- **Loading, empty and error states, and the glossary's dry lines**
  (rollout 4, doc sections 5 and 8). A line with personality still has to
  be true, so each one is shown only where its fact is known.
  - Loading: `_TOOL_STATUS_LABELS` in `client_optimized.py`, picked by
    `_status_label(name, tool_input)`; the page adds the ellipsis. A
    document search is named by what it reads (`kind` financial: "Turning
    to the MD&A, where the cash is"; technical: "Consulting the 43-101s",
    or "Finding the assumptions table" when the query names a study's
    economics). "Reading SEDI, each trade counted once" is on the three
    insider tools whose sums count a trade once, not on
    `insiders_search_insider` (a person's page lists every filing). The
    same label is the subtitle of the Evidence panel's `checked` row.
  - Errors: the chat stream's `done` and `error` events and the blocking
    responses carry `counted` (false when the question was given back:
    `_stream_error` in `core/views/ai_chat.py`), and an error event
    `after_tools`. `errorLine()` in `frontend/lib/socrates.ts` says "This
    one did not count against your three; ask again in a minute." only on
    the server's word and only to a reader with a cap; it opens "Socrates
    lost his train of thought." after a tool round and with the hemlock
    line otherwise. A dropped connection says nothing about the charge and
    keeps "Try again in a moment."; the billing pause gets no retry
    advice. An answer that was never written shows the same note under it
    (`notCountedNote`).
  - "No company by that name on file. Try the ticker, or the name it had
    before its last rename." is a line of Socrates' prompt (the look-up
    matches tickers and former names, so the advice holds).
  - `company_web_read` on a 401 / 403 / 406 / 429 / 451, or a bot check
    where the text should be, returns `refused` and a `hint` with "The
    company's website declined to show Socrates that page."; "The copy on
    file is from {date}, and the answer uses it." is added only when a
    processed copy exists at that address (a PDF: no HTML page is stored)
    and is to be said only if the model then reads that copy.
  - The briefing carries `closes_pending` (`core/views/dashboard.py`: a
    trading day, 4 PM Toronto or later, the session read still before
    today) and is cached five minutes while it is true; the dashboard then
    prints "Today's closes are not in yet. Figures below are from
    {day}'s close; the price fetch runs at 4:30 p.m. Toronto time."
  - The 404 names the company list and its search box: the doc's line
    ends "Try the search", and the site has no search page.
  - Empty states: `frontend/lib/emptyStates.ts` holds the six lines and
    their conditions. Insiders tab (SEDI coverage in place, the 90-day
    window on the response, no open-market buy and no placement take-up
    in it); empty watchlist (with "Pick your metals", which opens the
    picker); a company's news tab with nothing on file in 90 days, plus
    "The next MD&A is due by {date}" where the year-end is known
    (`quiet_block` / `next_mda_due` in `core/views/company_news.py`: the
    regulatory deadline, 60 / 120 days for a venture issuer and 45 / 90 on
    the TSX, without the hunt's ten days of grace, and skipping a period
    whose filing is already in the catalogue); no financings "since" the
    first release on file; an empty forum; no live warrants.
  - Glossary: `GlossaryTerm.dry_line` (migration 0163, which also seeds
    Fully Funded, Up To (Placement) and Strategic Investor), written as
    `dryLine` in `frontend/lib/glossaryTermExtras.ts`, copied by
    `import_guides`, printed under the definition by
    `components/glossary/DryLine.tsx` on the term's page, its category page
    and the list, and handed to Socrates by `glossary_search` under its own
    key. A dry line alone does not give a term a page. "Fully funded" has
    the doc's Medium sentence only: the seed's "usually expires shortly"
    was measured and does not hold (of 368 such releases in 2025, 69% were
    followed by an equity round within 12 months, the rate of all releases
    of the same days).
  - Tests: `core/tests_personality_states.py` (24),
    `core/tests_site_content.py`, `tests/unit/personalityStates.test.mjs`.
- **The briefing's opening line** (2026-12-08, the growth brief;
  `core/briefing_opener.py`): one italic line over the dashboard briefing's
  headline (`data-testid="briefing-opener"`), the response's `opener`
  (`{key, text}` or null), outside the briefing cache. Five fixed
  templates, each offered only when its condition holds on that briefing's
  own counts: `quiet` (nothing filed in the window: "Nobody is obliged to
  have news."), `releases_no_financing` ("Read the tables before the
  headlines."), `financing` (companies with a financing: "The terms are
  below; the adjectives stayed in the release."), `insiders` (companies
  with insider buys and sales, "none" for zero: "Filings, not feelings."),
  `tape` (the session's up and down with no release in the window: "The
  tape has spoken; the filings have not."). One a day, picked by a hash of
  the reader and the Toronto day. Counts only, no company named. Members'
  dashboard only (not the sample briefing or the emails). Four more the
  same evening (the growth plan doc's "Copy adopted"): `insider_sales`
  (sales and no buys: "The form has no field for reasons."),
  `many_releases` (five or more of the releases listed, at most four a
  company: "Start with the ones that have tables."), `documents` (a
  technical report or financial filing, `LONG_DOCUMENTS`, counted by the
  `document_type` each briefing item now carries: "They are where the
  numbers live.") and `quiet_weekend` (a Monday with no release or
  financing dated the weekend: "It usually doesn't."). The doc's "up to"
  opener is not built: the briefing does not carry how a round was
  announced. Tests: `core/tests_briefing_opener.py`.
- **Tool renames** (rollout 2, doc section 2;
  `frontend/app/investor-tools/tools.ts`): eight tools go by a question or
  a plain phrase the page answers, and keep the literal name they had as
  `literal` plus a one-line `descriptor`: Can I Actually Sell? (Liquidity &
  Days to Exit), Shares That Don't Exist Yet (Warrant Overhang Radar),
  Results or Just Releases? (Signal-to-Noise Ratio), Compared to What?
  (Peer Comparison Engine), Did They Find More Rock? (Resource Growth
  Tracker), Skin in the Round (Insider Placement Tracker), Who Bought, Who
  Sold (Insider Activity Dashboard, the /insiders board), Grade, With the
  Fine Print (Resource Grade Ranker). Slugs, routes and GA4 events did not
  change. Two more on 2026-12-08 (the growth plan doc's "Copy adopted"):
  Where Did All These Shares Come From? (Dilution Tracker, "Closed rounds,
  restated to today's share count") and Who Raised, and How? (Financing
  Flow Tracker, "Equity rounds and loan facilities, counted apart"); their
  rows in Socrates' Evidence panel are `_TOOL_PAGES["dilution"]` and
  `FINANCING_FLOW_PAGE`, and the sentences that named them drop the article
  before the question-form name, as for the first eight.
  - A tool page's h1 is the new name with the literal name as its second
    line and the descriptor under it (`ToolPageLayout` reads the catalogue).
    `<title>` stays the literal one, so searches for it keep their page;
    the share titles (openGraph, twitter) carry both; the breadcrumb and a
    saved view's name keep the literal.
  - A card shows the literal name under the new one (the grid, related
    tools). A sentence or a link names a tool both ways from the catalogue:
    `toolTitle(slug)` for the link's words and `toolLiteralNote(slug)`
    after it, or `toolNameBothWays(slug)`; never type a tool's name into a
    page.
  - Two descriptors differ from the doc's, because the page must show what
    the line says: Resource Growth has no cut-off column ("contained metal,
    grade, tonnes"), and the Grade Ranker ranks "by metal and stage" until
    the doc's Measured-and-Indicated toggle is built.
  - Left literal, for the owner to say: the Tools menu's "Insider Activity"
    and the Platform Map's card (nav labels), and the short chips on a
    company's profile and in the tools (`CompanyToolsRow`, `CompanyActions`).
  - The three promotional descriptions were rewritten ("Find mispriced
    opportunities", "Spot smart money before the crowd", "the risk no other
    screener shows"), with their echoes in two meta descriptions and the
    liquidity page's introduction; `tests/unit/toolNames.test.mjs` keeps
    them out.
  - Socrates: the Evidence panel's tool rows take the new name with the
    literal one at the head of the subtitle (`_TOOL_PAGES`,
    `LIQUIDITY_PAGE`, `INSIDER_BOARD_TITLE` in
    `claude_integration/socrates.py`; a name that is a question takes the
    company after it with no colon), and his prompt lists the eight both
    ways. `deploy.sh` runs `import_guides`: a renamed tool page's guide is
    titled "Name (Literal Name)" (an h1 whose second line is the layout's
    block span), and a changed title re-embeds the guide, since each chunk
    carries the title a search result shows (the first import after the
    rename updated the table and left the chunks under the old names). The
    presets manifest carries each tool's label: after a rename run
    `npm run presets` (the questions are unchanged, so nothing is asked
    again). Asked live after the deploy, Socrates wrote "Can I Actually
    Sell? (the Liquidity & Days to Exit screener)" and "Shares That Don't
    Exist Yet (the Warrant Overhang Radar)".
- **Closing lines and counter-questions** (rollout 5, doc section 1;
  `core/socrates_wit.py`, migration 0164). Code decides when either may end
  an answer; the model never decides alone.
  - A closing line is one of the doc's nine sentences (`CLOSING_LINES`,
    pinned word for word by a test), the last paragraph before the follow-up
    chip. Four more since 2026-12-08, each on a topic of its own so no
    earlier offer changed: "'Up to' is a ceiling, not a forecast."
    (`placement`), the core-length / true-width line (`drill`), "The form
    says what was bought. It never says why." (`insiders`) and the resource
    / reserve line (`reserve`). The lines are NOT in the system prompt. A turn that is allowed one
    gets the eligible lines in its turn context (`Turn.offer`, the
    `closing_offer` argument of `socrates_turn_context`), each with its
    condition (the doc's "use after"), and the model uses one word for word
    or none.
  - The rate is `UserAIUsage.wit_answers_since_line` (starts at 4): a slot
    is taken with a conditional UPDATE before the model is called (at least
    four answers since the last line, and never a reader's first answer), so
    two requests cannot both take it, and goes back when the answer used no
    line. At most one answer in five.
  - Offered only when the question's words are on one of the line's topics
    (`_TOPIC_PATTERNS`: release, PEA, study, funding, dilution, warrants,
    "fully funded", resource categories, a request for a recommendation).
    The two Bold lines (warrant schedule, fully funded) only when neither
    the question, the scope nor the conversation's earlier questions name a
    company (the doc's tone key). A line already used in the conversation is
    not offered again. "Up to" is a placement's word only before an amount
    in a currency, a count of units or shares, or in quotes ("the most up
    to date resource category" offered the 'up_to' line); investment funds,
    "raises questions" and a "proven track record" are not funding or a
    reserve (23c1b476; no stored question or preset changed topic).
  - A line in an earlier answer is taken out of the history the model is
    sent (`strip_history`, in place, in `begin()`), so a turn with no offer
    has no line to copy; the reader's saved dialogue keeps what was shown.
    A line found in an answer that was offered none is logged
    (`[SOCRATES WIT] closing line with no offer`) and resets the counter.
  - The offer block ends "The reader's question follows." Without that
    sentence, on a question that names no company (nothing between the note
    and the question), the model took the note for the whole message and
    answered that it saw no question, in 3 of 4 live trials; with it, 5 of 5
    answered (3 before the deploy, 2 through the deployed pipeline). Any new
    block added to the turn context wants the same trial on a question with
    no company in it.
  - Asked live after the deploy (`wit_after.py`, both chat paths, the real
    counters): an offered answer ended on its line word for word; the next
    on-topic answer, not offered, carried none; a streamed answer in a
    conversation whose last answer ended on a line, on topic and not
    offered, carried none; a hyped question about Strike Point got the
    insider question (C$416,350 of C$2.0M, four filings of the closing day)
    and the same question again got the model's own follow-up. Offered a
    line, the model took one in 13 of 14 answers: the rate in practice is
    the cap.
  - A counter-question takes the place of the model's follow-up after a
    hyped question about exactly one company (`counter_question`): a hype
    marker (`core_shack.BANNED_PHRASES` plus "how high", "undervalued",
    "next big", "ten-bagger"; the company's own name and ticker are taken
    out first, "Blue Moon Metals" is not "moon"), the scope and the
    question's names coming to one company, and a template that fills. The
    rate is `wit_qualifying_since_counter` (starts at 3): at most one
    qualifying answer in four, never a first question, never beside a
    closing line. No model writes any of it; it is put on the blocking
    result and the stream's done event before the turn is saved.
  - Three of the doc's six templates are built, each naming the company
    (the doc's warrant and insider wordings did not, and the chip is also
    shown on a published answer's page, where no conversation carries the
    company): the largest live class of warrants with a strike above the
    last close (`warrant_question`: Canadian listings, a close within 7
    days, rounds the Dilution Receipt counts with the ratio on file and no
    consolidation since, nothing while the receipt is held, no strike of
    more than three decimals, which is another currency's converted);
    insiders' take-up of the last closed placement (`insider_question`:
    `participation_by_financing`, a Prospector reader only, closed 10 days
    to 24 months ago with no newer placement open, all filings in C$);
    the Inferred share of a gold company's resource (`inferred_question`:
    the newest estimate of each active project through
    `summarize_resources`, the dossier's own total, from 10% Inferred).
    Not built, no field: cash and quarterly spend, a share-count history,
    the headline intercept.
  - Read-only replay before the deploy (`wit_trial.py replay` in
    `c:/tmp/decisions/personality_layer_2026_12_04/`): of 263 questions on
    file 64 were on a closing-line topic and 2 carried a hype marker,
    neither about one company on file; of 416 active companies 238 fill at
    least one template (warrants 186, insiders 92, Inferred 27).
  - A cross-examination and the Saturday re-ask get neither, and move no
    counter. `begin()` and `Turn.finish()` never raise.
  - The "Next" chip shows a follow-up of more than 120 characters whole, on
    as many lines as it takes (`LONG_FOLLOW_UP` in `frontend/lib/socrates.ts`):
    a tap sends it, and cut at one line a counter-question showed its figure
    and lost its question. `tests/mobile/follow-up.spec.ts`.
  - The answer's room in the pop-up and a company's dock (2026-12-04,
    evening). Their list is what the frame leaves under the header and over
    the chip, the box and the line under it. Measured on production with an
    answer on screen: on a 320x568 phone and on a phone held sideways the
    pop-up's list was 24px, all of it padding, with any chip; a
    counter-question's chip (five or six lines on a phone) pushed the box
    61px past the pop-up's frame at 320x568 and left none of the answer in
    view at 375x667, and the dock's list was 34px at 320x568. Four changes:
    - the pop-up's frame is `max(70dvh, min(100dvh - 2rem, 36rem))` for every
      conversation, as it was for the first-question offer and the cap panel
      (70dvh from a screen 823px tall; `frame` in `ChatInterface`); the dock
      takes its taller height once a question is asked (`CompanyChatbot`);
    - during a conversation the empty box's hint in those two is one line
      (`FOLLOW_UP_HINT`, "Ask a follow-up…"): the box is as tall as its hint,
      and the first-question hint is four lines there on a 320px phone;
    - the box can shrink. It could not: it carried `transition: all`, so the
      height read back right after the auto-size reset it to 0 was the
      transition's first frame, the old height, and a box that had held a
      four-line hint or question stayed that tall (124px over a one-line
      hint). Its transition is on colours only. This was so on the full page
      too;
    - on a screen 600px tall or less the chip (any length) stands under the
      answer, in the list; a taller screen keeps it over the box. Both are in
      the page and the screen's height shows one, so a test asks for
      `[data-testid="follow-up-chip"]:visible`.
      After: 78px (the dock on a phone held sideways) to 215px of the answer in
      view on those screens, the box inside the frame at every width. The
      spec's pop-up and dock cases stream their answer from a wrapped `fetch`
      (a saved dialogue opens on the full page only).
  - Found on the way: the blocking client added a block's `text` to the
    answer whatever it was, and twice in the trials a block came back with
    `text` None (the web tools were on; which block was not traced), which
    raised TypeError on a finished answer; `_chat_impl` now joins text
    blocks only. Readers' answers are streamed and were not affected.
  - Tests: `core/tests_socrates_wit.py` (42).
- **Without the Inferred, and the liquidity notes** (after the first five,
  1 of 7; doc section 6; 2026-12-04, evening).
  - The Grade Ranker's switch "Without the Inferred" (`basis=mi` on
    `tools/grade-ranker/`, in the address through `useToolView`, so a saved
    view reads "Measured and Indicated only"): grade, tonnes and contained
    metal from the Measured and Indicated rows alone
    (`summarize_resources(include_inferred=False)`: the combined row when the
    report has one, never added to its parts), each row's place against the
    full list under the same filters and sort (`rank_all`, `rank_change`,
    drawn ▲3 / ▼12), and `left`, what the list lost, as sentences made in
    Python (`left_the_list`).
  - The doc's sentence, "{n} companies left the list: every ounce they
    report is Inferred.", is said only of a company whose every estimate on
    file is Inferred (`_companies_all_inferred`: each active project's
    newest estimate, any metal, no reserve). A project that left while its
    company reports Measured, Indicated or reserves somewhere is counted in
    a second sentence ("{m} other projects left it: no Measured or Indicated
    ounces on file for them."), and a row that falls under the reader's
    minimum without its Inferred in a third; a copper list says tonnes. Gold
    on 2026-12-04: 49 rows to 43, three companies and three other projects.
  - The cut-off column (both lists) is each counted estimate's
    `cutoff_grade` as stated, "0.5 / 2.5" where a project's estimates carry
    two. **No unit is stored**: gold's run 0.17 to 4, silver's 40 to 200
    beside gold-domain 0.17 and 0.35, copper's 0.05 to 0.4 beside 9 to 110
    (dollars a tonne). So the page claims none (`CUTOFF_NOTE` under the
    table). On file for 56 of the 75 gold, silver and copper rows.
  - The tool's catalogue descriptor is now the doc's ("ranked, by
    category"), and a copper list heads its size column "Tonnes" (the API
    ranks tonnes there; it read "Ounces").
  - The liquidity note (`core/liquidity_notes.py`): the doc's five templates
    by days to exit, word for word, on every row of the Liquidity Screener's
    endpoint (`note`, `note_small`; `annotate` in the view, so Socrates'
    `insights_liquidity` rows carry none). The page opens a row's note from
    its days-to-exit figure; a list of five rows or fewer shows them open.
    Its conditions:
    - the symbol is the listing's own (C$, A$, US$), from the currency of
      the sampled bars (`currency` on each row), and only when that is the
      currency its exchange trades in;
    - only at the 20% planning rate ("a fifth of each day's trading");
    - a session is a session with a trade. `sessions_in_span` is the
      sessions the stock's exchange held from its oldest sampled bar on, as
      the bars on file show them. The small print counts both where they
      differ ("Median of 39 sessions with a trade, of the last 48."),
      "about N weeks" is worked out at the stock's own rate (CUEX: 37
      sessions, about 23 weeks), and "Liquidity is not the constraint at
      this size" is said only of a stock that traded on nine sessions in
      ten. Of the 56 companies 20 to 63 days from an exit that day, 24 had;
    - a figure between 63 and 64 sessions is rounded up, so 63 sessions are
      never "longer than a quarter".
      The brief's "Plan accordingly." closes the 20-to-63 row only, as the doc
      allows. Every distinct note of that day's 404 rows was read (98 texts),
      and the A$ and US$ rows at three position sizes.
  - Volume has been stored since 2026-09-29, so most samples hold 48
    sessions, not the lookback's 60; the page's "Sessions sampled" tile is
    the lookback.
  - Tests: `core/tests_grade_ranker.py` (12), `core/tests_liquidity_notes.py`
    (19), `tests/mobile/tool-fine-print.spec.ts`. A trial of an edited view
    beside the deployed code imports `core.views` first, then loads the
    edited modules over it by name (`r5_trial.py`): loaded cold, the view's
    relative imports pull in the package, which imports the half-loaded
    module back.
- **Show me the receipts** (after the first five, 2 of 7; doc section 7;
  2026-12-05; `claude_integration/receipts.py`, migration 0165): a numbered
  marker after a cited claim of an answer, and the receipt it opens. Not the
  Dilution Receipt (rollout 3), which is a picture of a company's rounds.
  - Built on the Claude API's own citations, not on markers the model
    writes: a tool result goes to the model as `search_result` blocks with
    citations on (each quoted passage, a `<source>` string of 200 characters
    or more, its own result split into paragraph blocks; the rest of the
    result one more, scalar fields first and every row of every list a
    block of its own), and a text block of the answer that draws on them
    comes back with `search_result_location` citations, which can only
    point at what this answer's tools returned. Asked on production both
    ways before choosing (14 billed answers, US$1.31, no web): the same
    tools and time, about 1% more prompt tokens, no prompt change. Not
    cited: a markdown table, and the result of a tool that computes; the
    spans with a figure and no citation are counted (`uncited`).
  - A receipt (`build`): where the marker stands (`at`, a character offset
    in the text the reader was sent: the stream keeps `shown_parts`, the
    blocking path the message, both without the follow-up line), and up to
    three references of four kinds: `passage` (the cited paragraphs with a
    little before and after; kept only when a figure of the claim is in
    them, or the claim has none), `document` ("From this document": the
    figures are not in the paragraphs pointed at, no passage shown),
    `record` ("From the record": a row of the platform's tables, opening
    the row's own release or filing), `computed` ("Computed", opening the
    tool's page). 60 an answer at most. The answer's text holds no marker,
    so the Saturday email, an excerpt and the history sent back to the
    model are unchanged.
  - A PDF opens at the chunk's page (`#page=N`, "Open at this page") when the
    chunk has one, else at the document; an HTML page at the passage through
    a text fragment (`open_link`, "Open at this passage"). Until 2026-12-05
    no chunk had a page (0 of 456,399). Since then the GPU worker records
    one (`DocumentChunk.page_number`, in Chroma's metadata through
    `chroma_payload`): `gpu_worker.docling_page_anchors` takes each Docling
    item's opening text and `prov[0].page_no`, `markdown_line_pages` finds
    the items in the markdown export (letters and digits only; the longest
    chain of places that keeps their order, so one misplaced item costs only
    itself; a map that finds under half of them is not used) and gives each
    line the page of the first item that starts in it, and
    `assign_chunk_pages` gives a chunk the page of its first word (word
    chunker) or first own line (structured chunker, whose lines carry their
    index as `_Line`, a `str` subclass: the chunk texts are byte-identical,
    checked against the deployed chunker over 2,000 generated texts and
    241,058 chunks). A chunk that runs onto the next page opens at its first.
    Every step is fenced: a failure stores no page and the job goes on. The
    three passage search rows (`_format_visible_results`, the financial
    search, the circular search) carry `page_number` beside `text`
    (`data_filter.page_of`, no key when there is none), where the receipt
    book reads it. Tried locally on a real conversion (OCR off) under the
    droplet's docling-core 2.104.0: MMG Silver's 56-slide deck, 484 of 486
    items found, 17 of 17 chunks paged; Bluejay's Q1 2025 statements, 87 of
    87, 33 of 33 paged, 32 of the 32 with text to compare on the same page
    in pypdf's reading. A forward cursor was tried first and lost the deck
    from slide 22 on (a table's cells longer than its markdown; a footer on
    every slide). Chunks stored before 2026-12-07's batch keep no page (a
    page needs the GPU's reprocessing). The day's read-back:
    `c:/tmp/decisions/personality_layer_2026_12_04/r13_page_check.py`
    (server, as the service user, from /tmp). Tests:
    `core/tests_chunk_pages.py`.
  - Carried as `receipts` (and `receipt_stats`) on the stream's done event
    and the blocking response, stored on `SocratesTurn.receipts`
    (`{'items': [...], 'uncited': n}`, nullable: null before 2026-12-05 and
    with receipts off) and served on a dialogue's turns. The Monday quality
    mail has a "Receipts:" line (answers with a marker, markers by kind,
    uncited spans an answer). `SOCRATES_RECEIPTS=0` in `.env` serves tool
    results as the JSON string again (reload gunicorn; restart Celery for
    the Saturday re-ask).
  - Frontend: `lib/receipts.ts` sets each marker into the text as
    private-use characters just before drawing (`withMarkers`), moved out of
    a link, a code span and a pair of asterisks and kept inside a table
    row's last cell (`safePlace`); `SocratesMarkdown` draws each as a 24px
    button (`ReceiptMark`) only when given `onReceipt`, so the published
    page, rendered on the server, has none. `components/socrates/ReceiptCard.tsx`:
    the card, and `ReceiptSheet`, a dialog through a portal to `body`
    (z-60, above the pop-up and the dock, whose backdrop filters would
    otherwise contain it), a sheet from the bottom below 640px. On the full
    page from 1024px the card stands at the head of the Evidence panel
    instead, which scrolls back to its top. GA4 `socrates_receipt_open`
    (`surface`, `kind`).
  - Tests: `core/tests_socrates_receipts.py` (26),
    `tests/unit/receipts.test.mjs` (9), `tests/mobile/receipts.spec.ts`
    (the pop-up, a dock and the full page at every width: markers in a bold
    run, a table's last cell and list items, the table still a table, the
    sheet inside the screen and above its surface, closing on X, Escape and
    the backdrop with the surface left open; a saved dialogue; the Evidence
    panel at 1366px).
- **The Adjective Assay** (after the first five, 3 of 7; doc section 5;
  2026-12-05; `core/adjective_assay.py`, migration 0166): one score per
  release, 100 x P / (P + E), how much of its text is promotion against
  measured fact. The text's, never the company's.
  - P: lexicon hits (superlatives, certainty, comparison, value claims, and
    the Core Shack's `BANNED_PHRASES` less five), a headline hit counted
    twice, a hit within 12 words of a figure with a unit counted half. E:
    figures with a unit, table rows (a line of three or more numbers and no
    more words than numbers), a named Qualified Person with NI 43-101, a
    named assay lab (`LAB_NAMES` and the services directory's laboratories
    branch), a QA/QC paragraph.
  - The text: the stored body when it reads like a release and runs 300
    words, read line by line (most stored texts break paragraphs with one
    newline). Past 35% of it a line of the forward-looking statements, the
    About paragraph, the contact block or the exchange's disclaimer ends the
    release (later table rows and Qualified Person lines kept); earlier, that
    line alone goes (and the line after an About or forward-looking
    heading). The Qualified Person's lines are evidence only. The company's
    names, its short form, former names, projects and the short name the
    release defines for itself ("Tier One" or the "Company") are masked,
    offsets kept. Fewer than `MIN_POINTS` (5) things counted in all: no
    score (`thin`).
  - Three replays over the 25,929 stored texts before shipping
    (`r7_assay_replay*.py` in `c:/tmp/decisions/personality_layer_2026_12_04/`,
    outputs in `r6_out/`). The first read single-newline texts as one
    paragraph and dropped 8,548 whole releases as the disclaimer. Its
    contexts narrowed the lexicon: out of the Core Shack's list "guarantee"
    (1,171 hits, nearly all "not guarantees of future performance"),
    "risk-free" (Black-Scholes), "moon" (Blue Moon Metals), `\d+x` (hole
    numbers, a Frankfurt symbol) and "explosive" (breccia); "outstanding"
    only as praise (as a count it was most of 766 hits); "set to" and "will
    become" only with a claim after them; not "exceptional circumstances" or
    the exchange's Tier 1. The second showed a release with one superlative
    and no evidence scoring 100 (management releases had a 90th percentile
    of 50); the third, per release, set `MIN_POINTS` at 5 against 3 and 8.
    With it: 19,393 of 23,770 releases with anything counted get a score;
    74.6% have no promotional word, and the bands hold 74.6% Below
    detection limit, 5.5% Trace, 15.0% Anomalous, 4.9% Ore grade (cut-offs
    1.69 and 12.5). Management releases are 32% of their kind in the top
    band (biographies).
  - Stored on `NewsRelease.assay_score` / `assay_version` / `assay_scored_at`
    by `adjective_assay.score_rows`: the sweep
    `tasks_assay.score_releases_task` at :20 and :50 (`default`, 800 rows,
    regex only) takes rows new, read again since (`body_checked_at` after
    `assay_scored_at`) or of another `VERSION`; `ADJECTIVE_ASSAY_SWEEP=0`
    stops it. `manage.py adjective_assay [--apply | --release ID |
--cutoffs]` (a dry run by default). Bump `VERSION` after a rule change:
    the sweep rescores everything and the lists hide other versions' scores.
  - Bands: the 50th, 80th and 95th percentiles of every stored score of this
    `VERSION` (rejected rows aside), recomputed when the sweep writes, none
    under 1,000 scores. Labels are the doc's Medium pick: Below detection
    limit, Trace, Anomalous, Ore grade. The news tab (`news-releases/`), the
    archive (`news-archive/`) and /news (`news/releases/`) carry `assay`
    (score, band, label, `pos` on four equal segments) or null.
    `GET news-releases/<id>/assay/` (public, cached an hour) gives each hit
    with its sentence and place, the evidence counts, twelve figures and
    the method.
  - `components/news/AssayBar.tsx`: a bar of four segments, grey to amber
    (never red), the marker at `pos`, the band's word; a tap opens what was
    counted, one card per sentence with every hit marked
    (`lib/adjectiveAssay.ts`, `groupHits`). GA4 `assay_open` (`band`,
    `surface`). Not on the Core Shack card, in no email, not handed to
    Socrates.
  - Tests: `core/tests_adjective_assay.py` (19),
    `tests/unit/adjectiveAssay.test.mjs` (5), `tests/mobile/assay.spec.ts`
    (/news on a deploy: the bar, the sheet inside the screen).
- **Cross-Examine My Thesis** (after the first five, 4 of 7; doc section 7;
  2026-12-05; `core/socrates_thesis.py`, migration 0167): the reader says
  why they are looking at a company and Socrates answers with what the
  filings add to those reasons. "The Confession Booth" is a nickname for
  copy only.
  - A question is a thesis when it reads as one ("I'm thinking of buying /
    looking at / bullish on / I like X because" and three words of reasons
    after "because", or "my thesis") and names exactly one company with the
    scope (`mode_for`, `the_one_company`). The server decides; no request
    sends the mode. It is stored as `SocratesTurn.mode` `thesis`, rides on
    the done event and the blocking response as `mode`, and like a
    cross-examination gets no closing line and no counter-question (the wit
    layer leaves any non-empty mode alone). The Agora lists mode '' only. The
    Saturday re-ask of a dialogue that opened with a thesis carries the
    directive too (`mode` `recurring` and the text reads as one).
  - `THESIS_DIRECTIVE` in `claude_integration/socrates.py` (turn context,
    ends "The reader's thesis follows."): first line "What the filings add
    to your reasons:", one to three items each "Your reason: ..." or "Not in
    your reasons: ...", one or two sentences an item, no adjectives of his
    own, no verdict on the thesis, nothing about the reader's money, account
    or timing, a reason alleging wrongdoing left out; the follow-up line is
    the "one question back". `turn_notes` adds a line when the message holds
    an allegation or the reader's own money. Asked before the deploy through
    the deployed client (`r8_thesis_trial.py`): three theses took 50, 91 and
    33 s, followed the shape, and the third left out "the CEO is a crook"
    and "$20k in my TFSA"; with "one or two calls beyond the dossier" and the
    no-adjectives line the 91 s one took 51 s.
  - The three moderation flags (`privacy_flags`, regular expressions over
    every reader question of a dialogue, thesis or not): an allegation about
    a person (a wrongdoing word with a role, a pronoun or a given name in the
    sentence; "Is X a scam?" about a company and "insider trading" do not
    count), the reader's own money (`my RRSP`, a position, an amount held or
    put in), a named third party (a relation with a name, an @handle, "a guy
    named", or a given name and a verb of saying or holding, unless the name
    is a company or a person on the management table or in the SEDI filings).
    Each shows in the editor's queue with `blocks` and the publish is
    refused (`socrates_publishing.refusal`). Replayed over the 271 stored
    reader questions before the deploy (`r8_thesis_replay.py`): no hit, none
    of the 23 published dialogues' questions.
  - Public page: a dialogue that opens with a thesis is published as "A
    thesis on {company}, cross-examined" unless the editor types a heading,
    and its thesis turns carry no text and `reasons_hidden` unless the owner
    switched `thesis_reasons_public` on ("Show my reasons if published" in
    the dialogue menu on /ask-socrates). The queue's row heading is the same.
  - Frontend: "Cross-examine my thesis" under the Overview tab's question
    box (`CompanyAskBox`) opens the dock with "I'm looking at {company}
    because " in the box and the caret after it (`prefillCompanyDock` in
    `lib/companyDock.ts`); nothing is sent until the reader sends it. A
    thesis turn is labelled "Thesis, cross-examined", the chip reads "One
    question back" with its question whole, no Cross-examine button stands
    under the answer, and "Socrates cites. He does not recommend." stands
    under it on every surface. GA4 `socrates_thesis_open`, `_thesis_answer`,
    `_thesis_reasons_public`. The Monday quality mail has a "Theses
    cross-examined:" line.
  - Found on the way: a numbered list whose items a blank line separates is
    one list per item, and `SocratesMarkdown` drew each as "1."; an `ol` now
    starts at its first item's number.
  - Tests: `core/tests_socrates_thesis.py` (21), `tests/mobile/thesis.spec.ts`
    (a profile on a deploy: the button, the begun sentence, the answer).
- **Phrase of the Week** (after the first five, 5 of 7; doc section 7;
  2026-12-05; `core/phrase_of_the_week.py`, migration 0168): a practice from
  the week's releases and what the record shows about it, a fictional example
  and a closing line. The editor publishes it; nothing publishes it by itself.
  - The catalogue (`PRACTICES`), each a set of saved queries (functions run
    for a week, Saturday to the Friday, Toronto days), fixed sentences with
    `{figure}` tokens, a closing line, the post's line, a default example (the
    fictional Northern Bluff Resources) and a label per figure: "up to"
    (equity rounds whose announcing release, the source flag's or the
    company's financing headline within 3 days of the announced date, says
    "up to" an amount; the record: rounds closed in 90 days, below / at / above
    `first_announced` within 0.5%, and the median), "upsized"
    (`FinancingAmendment` upsizes; closed at or above the last upsized
    amount), "high-grade" (headlines only: a headline that says it, and
    whether it gives a grade), "district-scale" (a size in the same sentence:
    an area, or kilometres of strike, never a distance) and "near-surface" (a
    length with a word of depth). A round on file twice (company, announced
    day, amount, closing day) counts once (`_once`; Lafleur #636 / #957).
  - Measured before building (`r9_phrase_guards.py`, `r9_phrase_trial.py` in
    `c:/tmp/decisions/personality_layer_2026_12_04/`): the doc's sample ("26
    of 40 up-to rounds closed below the headline, median 64%") is not the
    record: of 47 closed in the 90 days to 2026-12-04, 9 closed below the
    amount first announced, 15 at it and 23 above it (median 100%), so the
    template states all three. "Fully funded" is left out (its 12-month raise
    rate equals every release's; the doc's risk review warns of implied
    hypocrisy). "high-grade" in body sentences is mostly geology ("the
    high-grade core"): only headlines are judged. A first size test took
    distances ("26 km from Hammond Reef") for sizes.
  - Guards (`guards`, shown to the editor, enforced at Publish): 3 rows from
    3 companies in the past 7 days (`MIN_ROWS`, `MIN_COMPANIES`), 10 rows
    behind the record figure (`MIN_RECORD_ROWS`), and an example that names
    no company on file (name, legal name, former names, each also without
    its trade words: "Kestrel Ridge Mining" is looked for as "Kestrel Ridge";
    one generic word is not) and no person on a management table. No quote
    is offered, so no real company is in the entry and the halt, insolvency,
    litigation and Core Shack exclusions have nothing to act on (an open
    choice). No query reads who pays.
  - The draft: Fridays 6:00 AM ET (`tasks_phrase.draft_phrase_of_the_week_task`,
    `default`), the practice due in rotation (`choose`: qualifying, least
    recently published, catalogue order; "up to" first), and one plain-text
    notice with the text and the checks to the Monday quality mail's
    recipients (`report_recipients`: `ADMIN_EMAIL` was the settings default,
    admin@example.com, on the server until 2026-12-05, when it was set to
    the same address in `backend/.env` and `gpu_orchestrator.env`; every
    `send_admin_notice` before then went nowhere). Publish
    (`publish(entry, seen_hash)`) runs every query again: a figure that moved
    is stored and refused (409) until the editor has read it; the refusal is
    raised after the transaction, or the new figures were rolled back (found
    by its test). A published entry is frozen (`rendered`); later changes are
    corrections (`PhraseCorrection`, printed with the date).
  - Out: the Snapshot email carries a published entry under the Socrates
    block (`email_block_html`, figures linked to their rows, campaign
    `phrase_week`); the Friday post on X gets it as a reply
    (`post_reply_to_weekly`, `x_client.post_to_x(reply_to=)`, about US$0.20,
    once: `x_post_id`) when it was published before the 5:30 PM report task;
    published later, the admin page's "Post on X" posts it (under the Friday
    post when that exists). The Weekly Snapshot page shows it under the
    report.
  - Pages: `/admin/phrase-of-the-week` (week by week, the practices with
    their counts, the figures and every row, the example, the checks,
    Publish, Withdraw, corrections, Post on X; sidebar and the dashboard's
    Admin Actions), `/phrase-of-the-week` (the latest entry, earlier weeks,
    how the column works) and `/phrase-of-the-week/<Friday>` (the entry and
    "The rows behind each figure", each section fetched when opened or named
    by the address, `#rows-<key>`); ISR 60 s, in the sitemap once published.
    API `core/views/phrase_week.py` (public list, entry, a figure's rows;
    superuser draft, PATCH, publish, withdraw, corrections, post-x). GA4
    `phrase_rows_open` (`figure`).
  - Drawn locally before the deploy against a stand-in API filled from
    production's rows (`r9_mock_payloads.py`, `mock_phrase_api.mjs`,
    `phrase_shots.mjs`): the entry, its rows (9 behind "below", 23 behind
    "above", by address and by click) and the Snapshot block at 320, 390 and
    1366 px, no overflow. The admin page was drawn on 2026-12-05 (run 11,
    shots in `shots_run11/`), against the deployed views' own payloads
    (`r11_admin_payloads.py`: called in process as a superuser, the week's
    draft made in a rolled-back transaction) served by `mock_admin_api.mjs`.
    Why the stand-in had ended on the login dialog: it passed `/watchlist/`
    to production with no token (401), and the app's refresh (POST
    `/token/refresh/`) went on as a GET (405), which the app reads as an
    expired session. The stand-in now answers both. Fixed after drawing: the
    X line states the rounds closed at the amount as well, the history list
    names the phrase (it printed `up_to`), and the X text wraps at 390 px.
  - Tests: `core/tests_phrase_of_the_week.py` (18); `/phrase-of-the-week` is
    in the mobile suite's overflow and touch-target routes.
- **The Release and the Record** ("Socrates and the Press Release"; after
  the first five, 6 of 7; doc section 4; 2026-12-05;
  `core/release_record.py`, migration 0169): a release's claims quoted word
  for word on the left, the figures that bear on each on the right with
  their sources, no verdict, no score, a fixed footer ("Quotes are verbatim.
  Each figure links to its page. Not advice."). Built by code, no model.
  - Quotes: a claim pattern (`CLAIMS`: results, "high-grade",
    "exceptional ... results", "bonanza"; funding, "fully funded" unless
    scoped to a program within eight words, "well funded", "strong
    treasury"; scale, "world-class", "tier one" but not "Tier 1 of" the
    exchange, "district-scale") in the headline or the first three
    paragraphs of the stored text (the Assay's cleaner, lines of 8 words or
    more), the sentence when it has 28 words or fewer, else its clause;
    `verbatim` checks it against the stored text when built and again at
    publish. One quote per kind, three at most. The card prints "…" where
    words of the quote's sentence are left out (`cuts`, 2026-12-05 run 11):
    inside its place by the words around it; at a headline's edges never;
    at an opening line's start when it opens in lower case, at its end when
    the next line goes on with the sentence (`_goes_on`: it opens in lower
    case, this one ends on "the" / "of" / "from" ..., both are in capitals,
    or the next is a stray superscript). Until then "…" followed any quote
    not ending in a full stop: 95 whole headlines and 26 whole subtitle
    lines of the 241 quotes in 90 days. Replay: `r11_cuts_replay.py` in
    `c:/tmp/decisions/personality_layer_2026_12_04/`.
  - Facts (templates over rows, or figures read from the release's own
    text): results, "Highest grade stated, historical and previously
    released intervals left out" and "Highest grade times width among them"
    (both: one alone misleads), from `drill_results.new_intervals` (an
    earlier release's interval and old work left out; a sampling release's
    own surface samples count) of the unit and metal `drill_results.claim_group`
    gives: the quote's own interval with its metal; else the metal the quote
    names, as the headline's interval of it when the headline states one
    (Panoro's "Cu/Au/Ag Project" quote takes its headline's CuEq); else the
    headline's, the drill row's rule. A metal the quote names that the text
    gives no interval of is no figure. Until 611d04b9 (2026-12-10 evening,
    before any card was opened or published) the card took gold whenever the
    quote named it, counted the company's own name and set restated holes
    beside claims; card and drill row now agree on 1,003 of the 1,018
    releases with both (340 differed). Since 2026-12-10 (the owner's choice)
    the intervals stand only beside a release Jev has read as reporting the
    company's own results (`drill_results.results_gate`, the drill rows'
    gate: `jev_reports_result` at the materiality threshold, not another
    company's news); the resource on file still may. In the replay 162 of
    2,455 results quotes lost their intervals, nearly all commencements,
    budgets and programme updates (Northstar's "Commences Drilling at
    Historic High-Grade Cam Copper Mine"). The reader is `intercepts`
    (length-and-grade in either order, a bracketed
    equivalent grade read, a length after "at / from / to" taken for a depth
    and skipped, a percentage only with its metal); then the resource on
    file for the project the release is about (its own project, else one its
    headline or opening names; `release_projects`). Funding: equity rounds
    closed in the 12 months to the release and open on its date, and an
    MD&A on file within 270 days before it; nothing after the release.
    Scale: the resource on file. A quote with no fact beside it is dropped.
  - Left out on the evidence of three read-only replays over the 2,033
    releases of 90 days (`r10_record_replay.py`, `r10_intercept_check.py`):
    stage claims ("toward production"; `STAGE_CLAIM` kept, unused), because
    the study table is incomplete and the project stage carries no date
    (NexGold's Goldboro, which has a feasibility study, read "no study on
    file"; Bunker Hill, ramping up, read "PFS Completed"); every "nothing on
    file" line, for the same reason; "significant ..." (Aldebaran's "where
    significant mineralization was not expected" read as a claim). After
    them: 144 cards (7%), 141 results, 3 funding, 2 scale, every quote
    verbatim.
  - Since 2026-12-11 (before any card was published): a quote holding two
    kinds of claim is one pair with the facts of both, a resource line with
    ounces taking the place of the same line without (`merged_facts`; Epic
    Gold's and Equinox's headline lines and Mithril R6676 stood twice); a
    scale or results quote about a person's past work is not taken
    (`PERSON_WORK`: experience, expertise, track record, career, "served
    as", "in that role", "contributed to"; Alaska Silver's "led by a team
    with a proven track record of large-scale mine discoveries" had Illinois
    Creek's resource beside it, Erdene's lender "experience in large scale
    mining" Bayan Khundii's), and a later line may give that kind. Counted
    over 400 days first: 2 of 581 cards quoted one line twice; 16 quotes
    about people, one on a card. A resource of another project beside a
    results claim was counted and not built: a clause test flagged 22 of 96
    pairs, 20 of them right (Keats Zone at Queensway, Powerline at AurMac).
  - Who sees what: any member opens a card (`news-releases/<id>/record/`,
    private, built when asked; the row counts the requests); the editor
    publishes it on `/admin/release-record`, one at a time (rebuilt first:
    a changed card is stored and refused, 409; a quote no longer in the
    stored text refuses it, 400), withdraws it, prints corrections. Only a
    published card has a public page (`/release-record/<release id>`, in the
    sitemap, ISR 60 s), the picture (`/embed/release-record/<release id>`,
    1200x630, two quotes and two figures each at most; 404 unpublished) and
    a share row (GA4 `record_share`, campaign `release_record`). An
    unpublished card's page is noindex and shows a visitor the sign-up
    panel. The entry point is the Adjective Assay's sheet ("The release and
    the record"); `/release-record` lists the published. No X post button.
  - Drawn locally against a stand-in API filled from production's rows
    (`r10_mock_payloads.py`, `mock_record_api.mjs`, `record_shots.mjs`,
    shots in `shots_run10/`) at 320, 390 and 1366 px; one fault fixed (the
    funding facts linked `/companies/<id>/financings`, which is
    `/financing`). The member's private view and the admin page were drawn
    on 2026-12-05 (run 11, as for Phrase of the Week's admin page) at 320,
    390 and 1366 px, no overflow; the "…" fault above was found there.
  - Drawn again on 2026-12-10 with 611d04b9's longer fact wording, before
    any card was published (`c:/tmp/decisions/backlog_run_2026_12_10/card11/`:
    `c11_pick.py` picks the cards, `c11_payloads.py` takes the deployed
    views' payloads in a rolled-back transaction without calling a cached
    view, `mock_c11_api.mjs`, `c11_shots.mjs`). Four faults, fixed: the
    picture cut each figure at 120 characters, which printed Alaska Silver's
    resource line (147, with ounces) as "... Inferred 6.4 Mt at…"; it now
    chooses figures and their size by an estimate of their lines
    (`recordPictureLayout` in `lib/releaseRecord.ts`: every figure at 21 px,
    then 19; then the second figure of a pair that is not a results claim
    left to the page; a results claim's two interval lines stay together;
    no figure is ever cut). A quote ended on the bracket or mark that opens
    a defined term ('high-grade gold (“', 'Argentina (the “'), printed
    '(“…”' (`without_open_end`; 18 of 1,198 quotes of 400 days changed,
    each such an end). The editor's page printed `published_at[:10]` in UTC,
    so an evening publish read as the next day (the views serve instants on
    Toronto's clock). And the ticker wrapped after its colon at 320 px.
  - Tests: `core/tests_release_record.py` (30),
    `tests/unit/releaseRecord.test.mjs`; `/release-record` is in the mobile
    suite's overflow routes.
- **The Unimpressed mark** (after the first five, 7 of 7, last; doc
  section 1; 2026-12-05; `core/terms_mark.py`, migration 0170): a grey mark
  on ONE financing's terms, never on a company, when two or more published
  triggers hold for the same round; it states what fired and links the
  release. The owner's decision that day: the same triggers for every
  company, paid or not (a Core Shack or company-plan company is read like
  any other; the code never reads who pays).
  - The triggers, each from the round's terms on file: (1) a private
    placement priced at the maximum discount, TSX-V Policy 1.1's
    "Discounted Market Price" (as at March 31, 2026) and CSE Policy 6,
    6.2(2)(a) (as of July 30, 2026), the same table: 25% under a close to
    C$0.50, 20% to C$2.00, 15% above, never under C$0.05; read on the
    hard-dollar price against the last close on file before the
    announcement, TSX-V and CSE only (the TSX Company Manual's host refused
    the fetch), within 2% or a half cent above the floor and no more than a
    point of discount past it, not where the C$0.05 minimum sets the price,
    not for a bought deal or prospectus offering (priced by its
    underwriters: Mayfair's marketed offering had read as one), and only
    when the announcement is on file (announced before it closed, or open:
    a round recorded from its closing release carries the closing day, and
    the close before it is the wrong close: Targa's round of 2026-02-19 was
    announced 2026-01-30); (2) a full warrant per unit with a strike under
    25% over the unit price (a flow-through unit on the hard-dollar price
    beside it; a strike under the unit price reads as an error); (3) the
    third or later equity raise in 12 months, rounds within 7 days one
    raise; (4) a closed round adding more than 30% to the count before it:
    the exchange's latest count less this round's and later rounds'
    restated shares, an upper bound (options, warrants, acquisitions not
    subtracted), so the text says "or more"; a round closed within
    `COUNT_LAG_DAYS` (30) of the count's date is neither read nor
    subtracted (TMX lags a closing: Legacy Gold's round of 2026-12-03
    against a count of 2026-12-05), and nothing is read where the Dilution
    Receipt would be held or the count has no date. Not read: the doc's
    broker warrants above 8% (no field; the 38 release texts that state a
    percentage give 6% to 8%) and the signal-to-noise ratio. A round needs a
    release behind it and counts that agree with its amount and price.
  - Measured first (`r12_mark_guards.py`, `r12_mark_trial.py`,
    `r12_mark_read.py` in `c:/tmp/decisions/personality_layer_2026_12_04/`):
    596 live equity rounds; every mark read against its rows and release
    text. Two of the first twelve rested on rows recorded wrong, fixed that
    day (`r12_fin_fixes.py`, backup `terms_mark_fixes-20261205-125140.json`):
    Axo's bought deal twice (#959 soft-deleted, its flag linked to #823) and
    Niobay #81 recorded as one class of 60,699,929 units at C$0.14 with a
    warrant at C$0.16 (three classes and a concurrent placement, 53,594,930
    units, every warrant at C$0.20 to 2028-12-18, C$8,865,390.20). After
    them and the rules above: 9 marks, none open, none at a paid company.
    A mark repeats the row: the Monday quality mail lists every mark first
    shown in the period (`new_marks`, `since` kept on the mark) to be read
    against its release.
  - Stored on the round (`Financing.terms_mark`, `terms_mark_version`,
    `terms_mark_checked_at`) by `terms_mark.refresh`: hourly at :40
    (`tasks_terms_mark.refresh_terms_marks_task`, `default`, about 10 s,
    a queryset update so `updated_at` stays the round's;
    `TERMS_MARK_SWEEP=0` stops it); a deleted or cancelled round loses its
    mark; a mark of another `VERSION` is not served. `manage.py terms_marks
[--apply | --financing ID]` is the dry run. Every word is made in
    Python (`label`, `round`, each trigger's `text` and `detail`, `release`,
    `tooltip`, `aria`, `method`); `FinancingSerializer.terms_mark`, null on
    a locked row (`LOCKED_FIELDS`).
  - Frontend: `components/financing/TermsMark.tsx`, the face in grey line
    art (one brow raised), 16 px on a neutral chip (44 px target on a
    phone), on the round's badge row of /open-financings and
    /closed-financings and beside the selected round's type on
    `/companies/<id>/financing`; hover gives the doc's tooltip (label, the
    facts, "[Release, Nov 18]"), a tap a sheet with the figures, the
    release and "How the mark works" (the method). Label: the doc's Medium
    pick, "Socrates has read these terms before." GA4 `terms_mark_open`
    (`surface`, `triggers`). Not in an email, not on the Core Shack card,
    not handed to Socrates.
  - Tests: `core/tests_terms_mark.py` (16), `tests/mobile/terms-mark.spec.ts`.

---

## US trading symbol and US dollars (2026-12-09)

SEO plan of 2026-12-09 (claude.ai/artifact/NCXUiWZmWDv7NxwsqyGchJ): the US saw
the site at a better position than Canada and clicked a quarter as often.

- `core/us_listing.py` reads a company's US symbol (OTCQX, OTCQB, OTCID
  since 2026-12-10, OTC Pink, plain OTC, NYSE American, NYSE, NASDAQ) from
  its own stored releases,
  nothing fetched. A listing is a token (label, colon, symbol, or the
  reverse: "HVG:TSX.V"); tokens with only separators between them are one
  line of listings; a US symbol counts only from a line that holds the
  company's home ticker, so a partner's or a director's past employer's
  listings are never taken. Two releases of the last 24 months must state
  it, the newest inside the last year of the company's listing lines; the
  tier is the newest release's. A five-letter OTC symbol ending in "D" (the
  twenty days after a consolidation) is never taken. Trial and apply that
  day: 332 of 407 listed companies; the 34 with a second symbol read were
  renames, tier moves and "D" symbols.
- `Company.us_symbol` / `us_market` / `us_symbol_source` ('release' or
  'admin') / `us_symbol_seen_on` / `us_symbol_checked_at` (migration 0181).
  A symbol typed in the Django admin is the editor's and the weekly read
  leaves it; emptying it hands the company back. `manage.py
refresh_us_symbols [--company ID] [--apply] [--no-revalidate]` (a dry run
  by default); weekly Sundays 5:55 AM ET (`tasks_us_listing`, `default`, log
  tag `[US SYMBOLS]`).
- Frontend: `usListingLine` / `usTickerSymbol` in `lib/companySeo.ts`
  (which must import nothing: its unit tests load it from a data URL) and
  `lib/usDollars.ts`. The profile's header chip, summary sentence, "US
  trading symbol" fact, meta description ("(TSXV: AUMB; OTCQX: AUMBF)"; the
  projects go to ". Projects: A, B." before the symbol is given up) and
  `Corporation.tickerSymbol` as a pair; the title keeps the home ticker.
  US dollars: `usdCapOf(cap, company)` multiplies the listing-currency cap
  the page prints by the rate the company's own stored figures give
  (`market_cap_usd` over close x shares: 0.7015 on every Canadian listing
  that day), so the two figures move together; nothing for a US listing.
  The commodity tables carry the US symbol and a market cap column.
- Not read by the rule (set by hand or wait): a symbol written in a long
  form of its own (Globex), named only in a headline (Axo), or stated in one
  release.
- The tier is the newest statement's, unless that is the plain "OTC" and
  one of the symbol's last three statements names a tier (`_tier`,
  `TIER_STATEMENTS`; the newest named tier, not the best, so a move down
  is still read). A statement is a release, not a day. Six statements
  until the evening of 2026-12-09: the section "US tiers, the link
  check's two new reads" has why.
- Tests: `core/tests_us_listing.py`, `tests/unit/usListing.test.mjs`.

---

## Monthly financing report (2026-12-09)

`/reports/financings/<YYYY-MM>`: a dated, citable count of what junior
miners raised in a month (the SEO plan's first linkable report). November
2026 was stored that day as the first; December's is due on 2027-01-04.

- `core/financing_month.py` (the module docstring is the spec): "raised" is
  closed in the month; equity (`Financing.EQUITY_TYPES`) is the headline and
  loans, royalty and stream sales and warrant exercises stand apart, never
  added; a round on file twice counts once; by metal (the index's rule; a
  company with none reads "Not classified" and is listed in the checks),
  exchange, kind and size; flow-through rounds with their classes' dollars;
  LIFE rounds; the "up to" outcome against the amount first announced
  (Phrase of the Week's functions); rounds announced; the ten largest;
  twelve months of totals. The title, the summary sentences, the CSV rows
  and the trade-press note are made there, so the page, the picture and the
  note agree.
- `MonthlyFinancingReport` (migration 0182): the snapshot (`data`) and what
  to read before quoting it (`checks`). Frozen when stored: a round recorded
  late does not move it; `--force` counts again and stamps `revised_at`.
- API (`core/views/reports.py`, routed before the weekly
  `<str:week_ending>` pattern): `reports/financings/monthly/`,
  `monthly/<YYYY-MM | latest>/`, `monthly/<...>/csv/` (the CSV opens with
  its source and CC BY 4.0).
- `tasks_financing_month.monthly_financing_report_task`: 6:20 AM ET on days
  1 to 7, acting only on the month's first trading day (`month_due`); it
  stores the month before and mails ADMIN_EMAIL the figures, the checks and
  the press note as a draft. **Nothing sends the note outside: that is the
  owner's.** Log tag `[FINANCING MONTH]`.
- `manage.py financing_month_report [--month YYYY-MM] [--apply] [--force]
[--unpublish] [--json]` (a dry run by default; run `--apply` as the
  service user).
- Frontend: the weekly roundup's dynamic segment serves a month as well as
  a week (`MONTH_RE` in `lib/financingMonth.ts`; Next allows one dynamic
  segment a level); `components/reports/MonthlyFinancingReport.tsx` (a
  server component: Article, Dataset with the CSV as its distribution, and
  BreadcrumbList markup; a 380-unit chart below 640px and a 760-unit one
  above); `/embed/financings/<YYYY-MM | latest>` (1200x630); the hub's
  monthly block; the sitemap. `EmbedSnippet` takes `tone="light"` on light
  pages.
- Tests: `core/tests_financing_month.py`, `tests/unit/financingMonth.test.mjs`;
  the November page is in the mobile suite's routes.

---

## Guides, methods page, index data and two SEO tests (2026-12-09)

The rest of the SEO plan's 30-90 day builds (items g to k and the
published answers' markup; plan doc claude.ai/artifact/NCXUiWZmWDv7NxwsqyGchJ).

- **Three guides**, each with Article markup, its questions on the page and
  no FAQPage markup (the plan: add no more), and no technical-review line
  until the geologist has read it. Every rule was read in its source that
  day and each file's opening comment names the sources; all three say
  "as in force in December 2026" (BACKLOG has a dated check, 2027-03-01).
  - `/guides/life-offerings-explained`: the limits in force are the blanket
    order's (C$25M or 20% of market value, to C$50M; OSC Rule 45-513 in
    Ontario), not the instrument's own text. Its record section is
    `components/guides/LifeRecord.tsx` from `financing-stats/life/`
    (`core/life_stats.py`: `Financing.is_life` rounds closed in 12 months;
    a round's amount is the whole round, a concurrent placement recorded
    with it included; an open LIFE round older than 60 days is a closing
    nobody recorded and is not listed). The mark itself is read from the
    releases: the section "LIFE marks, the link check and the title rule".
  - `/guides/jorc-vs-ni-43-101`: lists the companies whose home listing is
    the ASX (`AsxCompaniesList`, `listing-stats/asx/`).
  - `/guides/how-canadian-mining-stocks-trade-in-the-us`: facts only, nothing
    on whether to buy. `UsListingRecord` from `listing-stats/us/`
    (`core/listing_stats.py`): Canadian-listed companies by the US market
    they name. The tiers are the companies' own words, so "OTC Pink" stands
    though OTC Markets split that market into OTCID and Pink Limited on
    2025-07-01.
  - Their chips reuse wordings already checked on other guides (the same
    words in two places are one preset): a new wording wants
    `check_socrates_presets --new --ask`.
- **`/methods`** (data sources and methods): one block per dataset with its
  source, how and how often it is read, what a person checks and the known
  limits. Insider trades are named as SEDI filings read through a
  market-data feed, SEDAR+ only as not crawled, and no data vendor is named
  (the owner's decisions of 2026-12-09). Linked from /about and from the
  line under every page (`components/SiteDisclaimer.tsx`). When a
  pipeline's source, schedule or review step changes, read its block again
  and move `/methods` in `lib/routeLastModified.ts`.
- **Index data**: `/indexes/<code>` carries Dataset markup (CC BY 4.0 on the
  levels, not the closing prices) with `indexes/<code>/csv/` as its
  distribution, and a "Use the data" section with a cite line. A CSV's note
  lines are written as plain lines: through `csv.writer` a note with a
  comma is quoted and no longer starts with `#` (fixed that day in this
  download and the monthly report's).
- **News archive title test** (`lib/newsArchiveTitle.ts`): companies with
  an even id carry "{Name} News & Press Releases, {Month YYYY} ({listing})"
  (the month the newest release's, never a future one), odd ids the old
  "{Name} ({listing}) News Releases & Press Releases". Only the title
  differs. Baseline and the judging rule are in the file's comment: 28 and
  56 days, then one title for every archive.
- **Commodity x exchange pages** (`lib/commodityExchange.ts`), a test of
  three: gold on the TSX-V, gold on the TSX, copper on the TSX-V. A pair is
  a page only while it is in `EXCHANGE_PAGES` and lists ten companies;
  under that it is a 404 and out of the sitemap, never a noindex page
  (`dynamicParams` is off on the route). Its figures are the group's own,
  through `commodity-stats/?exchange=`. The company table is one component
  for the commodity page and these (`components/commodity/FacetCompanyTable.tsx`).
- **Published answers** carry Article markup, not QAPage (a site-written
  answer chosen by the editor; the reader's question is not in the markup).
- The company profile is in the mobile suite's touch-target routes: its
  header links, Watch and two list links were 16 to 38px tall on phones.
  The pattern for a text link outside a sentence is
  `inline-flex min-h-11 items-center md:min-h-6 lg:min-h-0` (44px below
  md, the 24px floor on the 820px tablet, unchanged from lg).
- Tests: `core/tests_life_stats.py`, `core/tests_listing_stats.py`,
  `core/tests_index_csv.py`, the exchange case in
  `core/tests_commodity_stats.py`; `tests/unit/newsArchiveTitle.test.mjs`,
  `tests/unit/commodityExchange.test.mjs`.

---

## LIFE marks, the link check and the title rule (2026-12-09, part 4)

The part 3 session review's five items. Every call is on BACKLOG lines of
that day.

- **LIFE marks are read from the releases** (`core/life_flags.py`, whose
  docstring is the story). `Financing.is_life` feeds the LIFE guide, the
  monthly report and the weekly roundups. The old `backfill_life_flag`
  matched a round's notes: 81 of its 82 hits said "LIFE is not mentioned"
  or "separate from the LIFE offering", and its --apply would have marked
  about 80 wrong rounds. Of the 51 unmarked equity rounds with a tied
  release whose text names the exemption, 32 were LIFE rounds (the guide's
  12 months went from 50 rounds and C$902M to 78 of 442 and C$1.40B;
  November's report was revised to 5) and 19 were not: another round's
  exemption, a footer, a plan dropped before closing, a prospectus
  offering. So a hit is a round to READ. `manage.py backfill_life_flag`
  lists them with the sentence, marks only `--ids`, settles the rest with
  `--not-life IDS --reason "..."` (a `LIFE read <day>` line in the notes,
  after which the round is not listed) and refuses a bare `--apply`. The
  nightly financing hygiene counts what waits (`life_marks_to_read`, log
  tag `[FIN HYGIENE]`) and the Monday quality mail prints a line when it
  is not zero. A batch script that records a round through the lifecycle
  must pass `is_life` itself. Tests: `core/tests_life_flags.py`.
- **The link check** (`core/link_check.py`): four glossary links typed
  into two guides answered 404 for two hours that day and nothing read a
  page's links. It reads the sitemap, opens the pages a person wrote
  (every address outside the data families, of which two a family are
  sampled; `DATA_FAMILIES`) and asks for each internal link once: more
  than 25 links into one family on a page is a list and its first three
  are asked for, fewer are written links and all are. A redirect is listed
  and is not a fault. The command is
  `manage.py check_page_links [PATHS] [--base URL] [--max-seconds N] [--pages]`
  and exits 1 on a broken link (in Git Bash give the paths without their
  leading slash, or it rewrites them); `deploy.sh`
  runs it after every deploy as a warning, never a rollback (about 75 s:
  158 pages, 435 links); `tasks_link_check.check_page_links_task` runs
  Sundays 6:05 AM ET and mails ADMIN_EMAIL only when something is broken
  (`LINK_CHECK_WEEKLY=0` stops it; log tag `[LINK CHECK]`). It reads the
  public site, so nginx's log shows the server's own address with the
  agent `JMI-link-check/1.0`. A new data family (one template, many rows)
  goes into `DATA_FAMILIES`, or every member is opened. Its first run
  found a published answer whose source row linked a company deactivated
  since: a public answer now leaves out the source rows of companies the
  site no longer shows (`socrates_publishing.without_dead_company_rows`;
  the stored turn is unchanged). Tests: `core/tests_link_check.py`.
- **The guides' second read.** Twelve statements in the three guides of
  that day were read in their primary sources by one research agent a
  guide (reports kept as `guide_check_{life,jorc,us}_2026_12_09.md` in
  `c:/tmp/decisions/seo_plan_2026_12_09/part4/`) and nine sentences were
  corrected; each file's opening comment says which. Not settled: which
  exchanges are on OTC Markets' list of qualified foreign exchanges (its
  page is drawn by script; the US guide says what the record shows), and
  whether Quebec's two-day right reaches a LIFE purchase. A statement of
  frequency in a guide ("often", "usually", "many") wants a count from the
  record or a source's own words: "often a 60-day warrant" was 13 of 92.
- **Project names and titles** (`projectDisplayName`, `nameHasPlace` and
  `projectTitle` in `lib/metaDescription.ts`): a name that says Project,
  Property, Mine or Deposit before a closing bracket or part-way through
  is left alone ("Savant Gold Project Ontario Project" was a title); words
  inside a bracket say nothing about the name; a title does not repeat a
  place the name states; "BC" is tried where no form with "British
  Columbia" fits (searchers type it; no short form for other provinces).
  29 names stored in capitals and four with a scraped heading's trailing
  word were renamed on production, the old name kept in `Project.aliases`
  where words came off. Replay a change to the rule over every project
  first (`titles_replay.mjs` beside the reports above: 47 of 1,326 titles
  changed, none past 70).
- **The same day's smaller rules.** A profile description keeps the US
  symbol with a shorter tail ("News, financings & NI 43-101 reports.")
  before it gives the symbol up (eight profiles had lost it by one to six
  characters). The US tier: when a symbol's newest statement is the plain
  "OTC", the tier is the newest named one among its last statements
  (`us_listing._tier`; 8 of 407 moved; six statements then, three since
  that evening, below). Socrates' dossier carries
  `identity.us_listing`; the company snapshot export ends with US Symbol
  and US Market. The monthly financing reports are listed read-only in the
  Django admin, and the hub offers the snippet for
  `/embed/financings/latest`.
- A script that edits source with regular expressions in it is written
  with the Write tool and run by path: a heredoc turned four `\b` into
  backspace bytes in `lib/metaDescription.ts` that day (the control-byte
  hook caught it).

---

## US tiers, the link check's two new reads (2026-12-09, part 5)

The part 4 review's points 1, 2 and 5, the LIFE offerings found on no
round and the project names left. BACKLOG has each call.

- **US tiers against a second reading.** otcmarkets.com answers a fetch
  with an empty page and drops a headless browser's connection: its pages
  are for a person in a browser. Yahoo's chart endpoint (the price fetch's
  own source for US listings) names an OTC symbol's market in
  `exchangeName`: OQX, OQB, OID (OTCID), PNK. Read for all 332 stored
  symbols, spaced 2 s (`yahoo_tier_all.py` in
  `c:/tmp/decisions/seo_plan_2026_12_09/part5/`, read-only): 15 of 15
  companies that state one tier in every release agreed, and 310 of the
  323 stored tiers. Yahoo lags too (Goliath's last four releases say
  OTCQB, Yahoo OQX), so it is a second reading and never the source: the
  tier printed is still the company's own word. What it changed: the
  look-back behind a plain "OTC" is three statements, one a release
  (`TIER_STATEMENTS`, `_tier`; it was six, and counted days, so two
  releases of one day were one). Prismo Metals and San Lorenzo, whose last
  three releases write the plain label and whose symbols Yahoo names Pink,
  read plain "OTC"; the five companies that alternate keep their tier.
  Replay a change with `us_tier_trial.py` (the edited module beside the
  deployed one, every company).
- **The link check reads anchors and local addresses**
  (`core/link_check.py`). A link ending in `#section`, to its own page or
  another, wants an element with that id in the target's HTML as served
  (`page_fragments`, `page_anchors`; a target the run does not open is
  opened for its ids, `FRAGMENT_PAGES` 25 at most); a link to localhost, a
  loopback or a private address is a fault and is never asked for
  (`local_address`). Both make the report not ok (lines `ANCHOR` and
  `LOCAL`, named in the mail's subject). Counted before building: 356
  distinct anchors on the 158 pages, two missing; 31 links to
  `localhost:8000`. Not built, and why: the 1,031 addresses that leave the
  site are the companies' own release pages (490 on /news), which the
  crawl reads daily, and the pages a person wrote link out three times; a
  dead company link inside a published answer's text is already reported
  as a broken link, since answers are pages the check opens; an old
  company slug answers 308 in one hop and is listed, not a fault; emails
  build their links in Python.
- **An address the API builds is not a link.** `request.build_absolute_uri`
  gives the host that asked, and a server-rendered page asks at
  `localhost:8000`: the Weekly Snapshot list and every report's page
  printed `pdf_url` as its "PDF" link, `http://localhost:8000/...` for
  every reader (no PDF request in 14 days of nginx logs).
  `lib/weeklyReportLinks.ts` builds the path (`/api/...`, which nginx
  routes); `tests/unit/weeklyReportLinks.test.mjs` keeps `pdf_url` and
  `html_url` out of any href. A new page that links a file the API serves
  builds the path itself.
- **A stored instant is served on Toronto's clock** where a page prints
  its day (`financing_month.toronto_iso`): the monthly report's page reads
  the day from the string's first ten characters, and a report revised at
  7:24 PM said "revised December 10".
- **`projectTitle`**: a name that states its place only inside a bracket
  ("Yankee-Dundee Project (British Columbia)") gets the place back after
  the name when the bracket has to go (replayed: 1 of 1,326 titles).
  Sixteen verified projects still lose the province to the 70
  characters, six of them in "Newfoundland and Labrador" (25 characters;
  a short form cannot tell the island from Labrador): left.
- **A project name with two words glued** ("Queensway GoldProject") is not
  read as saying Project, and the page printed "GoldProject Project": five
  renamed on production, with eight other rows renamed or made inactive
  (`project_names2.py`, backup `project_names2_2026_12_09-*.json`). A
  duplicate row with nothing attached is made inactive and its name
  becomes the kept row's alias; `find_existing_project` reads active rows
  first, so an inactive twin may hold the same name.
- **Recorded from flags the owner had dismissed**, on his word in that
  run's prompt: Galway's C$11.5M LIFE offering (#1971) and 1911 Gold's two
  of 2025 (#1972, #1973), through `financing_lifecycle` with each flag
  reset to pending first and its old verdict kept in its review notes
  (`life_rounds_apply.py`, backup `life_rounds_2026_12_09-*.json`). An
  offering the exchange refused and that never closed is not a round
  (1911 Gold's C$17M of September 2025: its three flags stay dismissed,
  with the reason). A round recorded late into a month the stored monthly
  report charts wants `financing_month_report --month M --apply --force`
  (November's December 2025 bar was 75 rounds, 77 after).
- Tests: `core/tests_link_check.py`, `core/tests_us_listing.py`,
  `core/tests_financing_month.py`, `tests/unit/weeklyReportLinks.test.mjs`,
  `tests/unit/metaDescription.test.mjs`.

---

## OTCID, unit classes and their warrants (2026-12-10, parts 6 and 7)

The part 5 review's leads. BACKLOG has each call (Done lines of 2026-12-10).

- **OTCID** (25ddac4d): an `otcid` market in `US_MARKETS` (between OTCQB and
  OTC Pink) and `OTC_MARKETS`, the label `OTCID(?: Basic(?: Market)?)?`
  read before the plain OTC, and `otcid: "OTCID"` in `lib/companySeo.ts`;
  `listing_stats`, the export, the dossier and the US guide follow
  `US_MARKETS`. Releases write it `OTCID: SYMBL`; "Pink Limited" and
  "OTCID Basic Market" stand only in OTC Markets' own boilerplate. Within
  one release that names two tiers for the symbol, the label `US_MARKETS`
  names first stands (Strike Point: OTCQB in the heading, OTCID in the
  dateline, reads OTCQB; a test holds it). Not built: the reader questions'
  bracket reader (`core/company_requests.py`) does not know "(OTCID: X)",
  and the commodity x exchange pages count OTCID under "another US market".
- **A unit class's warrant ratio is read from every release of its round**,
  reached through the round's flags as well as its address: on 2026-12-10
  33 classes had gone unread because the company's site had moved its
  releases (1911 Gold #281 among them). 41 classes stored with a full
  warrant where the release says one-half were corrected that day; the
  reverse check (half on file, one in the release) found none of 415.
- **A round created "from news flag" at its closing is often ONE class
  where the closing release sold several** (T2 #108, SLAM #174, RPX #207
  now five classes, Harfang #286, Yukon Metals #317, Capacitor #104):
  reading a ratio means reading the release's class list. A share class
  whose release sells it as units carries its warrants on no row (Nord
  #222, Bold #383, Toogood #506, Metallic #292: kind changed, ratio,
  strike and expiry set); a flow-through "unit" of one share and no warrant
  (Torr #1665) is right as a share class.
- **One expiry a class.** `FinancingStructure` is unique per (financing,
  kind), so a class closed in tranches whose warrants run to different days
  holds the expiry of the tranche that holds most of the class, the earlier
  when the releases give no sizes, and the round's notes name the others
  (2026-12-10 part 7: Altiplano #802, Metals Creek #922 and #1801, Bluejay
  #1321, Cascadia #1333, Torr #1665, whose 4,010,000 units' warrants run to
  2026-12-19 and 1,382,500 to 2027-02-05). Until then a class with tranche
  expiries was left blank and so was on no Warrant Radar row. An open
  round's expiry waits for its closing (Standard Uranium #330, Emerita
  #928, Sranan #1740).
- **A round recorded from its closing release took the closing day as its
  announced date** and the closing amount as its first amount, even where
  a flag of its announcement was linked: 63 closed rounds were moved on
  2026-12-10 (part 7, `plan_p7_02.json`) to the announcement on file or
  named in their releases (else the earliest release on file), with the
  first amount where the announcement states one (47). Moving an announced
  date changes what the Unimpressed mark reads (the close before the
  announcement, the raises in 12 months): run `marks_diff7.py` or
  `terms_mark.refresh(apply=False)` after such an edit (that day: three
  marks' raise dates changed, none appeared or went). Two closings were
  wrong too (WHY #63, Juggernaut #304's warrant exercise), and Midland
  #457 held its second tranche alone. Since then
  `financing_lifecycle.date_from_linked_announcement` does it at the
  link: `_link_flag`, the review page's two link actions and
  `supersede_recorded_flags --apply` (once per round, after all its links)
  call it. A round still at its closing default (closed, announced date =
  closing date) takes the date of its earliest linked flag 1 to 120 days
  before the closing, read as an announcement, upsize or first tranche or
  not read at all (never a `final_closing` flag or the round's own source
  flag), and the first amount from that flag's `total_amount` only when it
  was read as the announcement, in C$, and the round has no amendment and
  its first amount still equals its amount (35 of 35 such totals matched a
  reading of the 63). On one day an announcement comes before an upsize. A
  date anyone set stays; a round dated by one link is not moved by a later,
  earlier one. It never raises (a savepoint of its own). Replayed on
  production with the 63 put back at their defaults (rolled back,
  `announced_trial.py` in `c:/tmp/decisions/seo_plan_2026_12_09/part7/`):
  dates as read by hand on 57 (the six others an upsize whose announcement
  is not linked, or a closing flag left alone), first amounts on 47, none
  wrong (the rest keep the closing amount, or take the headline's rounded
  figure: Western C$8.0M for C$8,004,000). Tests:
  `core/tests_financing_announced_from_flag.py`.
- **A unit of several shares is stored per share.** `securities_issued`
  counts a unit as one share, so SLAM #499's C$0.40 unit (four flow-through
  shares, one share and 2.5 warrants) is 9,000,000 flow-through and
  2,250,000 non-flow-through at C$0.08 with one-half warrant each (the
  release does not price the two kinds apart): the round issued 11,250,000
  shares, not the 2,250,000 on file, and the Unimpressed mark compares a
  per-share price with the close.
- **The review form's count** (`calcSecurities` in
  `frontend/lib/financing.ts`, 1117d36d) floored amount / price in floating
  point (902,916 / 0.28 is 3,224,699.9999999995), so counts were one short;
  it is integer arithmetic now, with a unit test.
- **The weekly report's `pdf_url` and `html_url`** are built from
  `settings.SITE_URL` (`_public_url` in `core/views/reports.py`, e8e5203a),
  not the asking host; the pages build the path as well (part 5). Not
  surveyed: other addresses the API builds from the asking host (DRF file
  and image fields, the company portal's upload answer).
- The appliers are `apply_on_file_p6.py` / `apply_on_file_p7.py` in
  `c:/tmp/decisions/seo_plan_2026_12_09/part6/` and `part7/` (an entry's
  `now` and `expect` guards: the class as it stands on file, and words its
  release must hold).
- Tests: `core/tests_us_listing.py`, `core/tests_listing_stats.py`,
  `core/tests_weekly_report_urls.py`, `tests/unit/securitiesCount.test.mjs`,
  `tests/unit/usListing.test.mjs`.

---

## Addresses and citations from the second SEO audit (2026-12-11)

An outside "six areas" SEO brief, checked against the live site first: most
of it was live, and its 403s never reached nginx (none in 15 days of logs).
Five builds, plus the company count of 0a04b368:

- **Ticker and slug company addresses:** `/companies/atx`, `/companies/ATX`
  and `/companies/atex-resources` 308 to `/companies/31-atex-resources`.
  `frontend/proxy.ts` sends a non-numeric company segment (not `new` or
  `commodity`; letters, digits, dots and hyphens only) to
  `GET companies/resolve/<ref>/` (`CompanyViewSet.resolve`: the slug exactly,
  then the ticker in any case, visible companies only; a ticker two
  companies hold names neither), cached like the slugs. A miss is the page's
  404, as before.
- **`/answers` and `/data-sources`** 308 to `/ask-socrates/answers` and
  `/methods` (`next.config.ts`; `tests/unit/redirects.test.mjs` also checks
  that every redirect's destination has a page).
- **Answer addresses by id:** the proxy's matcher includes
  `/ask-socrates/q/:slug`; `answerProxy` asks `socrates/public-slug/<ref>/`
  (the slug, or any address ending in the answer's id; public answers only)
  and 308s an outdated slug, cached a minute. New slugs end at a whole word
  (`socrates_publishing.slug_base`, 100 characters); stored slugs keep their
  address.
- **The answer page:** a "Sources" h2 over each answer's evidence, and "More
  on this": the profile link (`about_company`, the one live company the
  answer is about, its own or the one its question names) and "Related
  answers" (`reader_questions.answers_related_to`: the same company's first,
  newest question first, then the same subject by `related_score` at
  `RELATED_MIN_SCORE`; three at most). The Article markup's `about` reads
  `about_company`.
- **Weekly Snapshot "Use these figures":** each report page states the
  licence as /terms does, offers a citation and an HTML link to copy
  (`weeklyCiteLine`, `weeklyLinkSnippet` in `lib/weeklyReportLinks.ts`;
  `components/reports/CopyText.tsx`, GA4 `indexes_embed_copy` with `kind`
  weekly_cite / weekly_link) and the JMI chart's embed box (the live chart,
  not frozen at the week). The Friday email carries the same citation over
  its unsubscribe line, with a link to that block (`snapshot_cite_line`,
  `snapshot_attribution_html` in `core/email_service.py`, 4ea5faff; email
  only, so the stored report, its PDF and the browser view are unchanged; a
  test holds the citation to `weeklyCiteLine` word for word).
- **AI crawlers stay allowed** (the owner, 2026-12-11): robots.txt keeps one
  `User-Agent: *` group.
- **The plan in the brief's own form** (the same evening: the brief asks
  for a plan, and the sessions before had built from it without writing
  one; the owner called that drift). Verified against production, its
  roadmap and status are in `c:/tmp/decisions/seo_audit_plan_2026_12_11.md`;
  a session named after this audit advances that table. Built from it on
  his word: B1, the crawler ranges cut out of the country block
  (a62e8a58; the nginx section), and B2, the sitemap index (1ebc0dd9).
- **The sitemap is an index** (B2): `/sitemap.xml` (`app/sitemap.xml/route.ts`)
  lists twelve children at `/sitemaps/sitemap/<group>.xml`
  (`app/sitemaps/sitemap.ts`, `generateSitemaps`) with each one's newest
  lastmod, so Search Console and Bing report indexed pages per template.
  `lib/sitemapGroups.ts` puts every address in exactly one group ("pages"
  takes the rest; a new template wants its group there), and the entries
  and their rules are unchanged in `lib/sitemapEntries.ts` (it was
  `app/sitemap.ts`), built once a minute per process for the index and
  its children. Read it from Python with `core/sitemap_read.expand` (the
  link check, IndexNow and `import_guides` do), never by regex on
  `/sitemap.xml` alone: an index's `<loc>`s are the children. A
  revalidation that changes an entry revalidates its child too (the year
  review: `/sitemaps/sitemap/indexes.xml`). After the deploy the children
  held production's 2,668 addresses, none twice, none missing, no lastmod
  changed, and the deploy's link check read its 157 pages through them.
- Tests: `core/tests_public_addresses.py`, `core/tests_platform_stats.py`,
  `tests/unit/proxy.test.mjs`, `tests/unit/redirects.test.mjs`,
  `tests/unit/weeklyReportLinks.test.mjs`. The report page's older phone
  faults were fixed the same evening (40b31066): its grids have one
  column below lg, the metal and index rows drop the sparkline below
  400px, its controls are 44px below md, and
  `/reports/weekly/2026-12-04` is in the overflow and touch-target lists.
  A Socrates source's date is a bare day: `EvidencePanel` prints it with
  `lib/format` `fmtDate` (UTC), the same on the server and in every
  reader's zone (it threw React #418 outside UTC until then).

---

## Drill results on file (2026-12-10)

The SEO plan's first 90+ day build (the doc's "[company] drill results: No
page ... A section, not a new URL"): a server-rendered section of the company
profile, in `CompanyProfileContent` after the resource estimates
(`components/company/DrillResultsOnFile.tsx`, `#drill-results`). The
company's releases of the past four years that report drill results, newest
first, twelve at most, each with the interval of the highest grade times
width it states, the release's own figures; then one line on widths and a
link to the drill guide ("how to read drill results"). Titles and meta
descriptions unchanged. Every word is made in `core/drill_results.py` (its
docstring is the spec, with the replay's counts); API
`companies/<id>/drill-results/` (public, cached per company and Toronto day;
`rows` empty draws nothing). Not the Drill Scanner, which filters headlines.

- Which releases: Jev's type `drill_results` with `jev_reports_result` at the
  materiality threshold (plans, commencements, quarterlies and acquisitions
  quoting old holes fall out), less surface work, surveys and texts that
  never name drilling. A release Jev has not read waits for the nightly
  catch-up. Since 2026-12-11 a drill-typed release under the threshold
  passes when Jev, reading the headline and the first 1,500 characters of
  the stored text, reads it as reporting new results of its own drilling
  (`core/drill_opening.py`, `NewsRelease.jev_drill_opening`, migration
  0184; 5:50 AM ET `drill_opening_catchup_task`, 300 a night, about
  US$0.00004 each). The headline question reads "Continues to Expand" as
  no outcome: of the window's 478 results releases with no interval in
  the headline, 116 pass; of 160 plans, 3, each reporting new holes
  (Volta's "Completes Inaugural Drill Program"). Asked for the 3,412 due
  (US$0.12) and written that day: 119 rows added (3,249 to 3,368), every
  one read (`jev_opening_replay.py`, `jev_opening_all.py`,
  `rows_replay_jev.py`). `is_material` is untouched.
- Which interval (`lead_group`): the headline's first interval that names its
  metal (of a run, the metal the headline names before it, past the first
  two words where a company's own or former name stands: Equity's "High-Grade
  Silver, Including 0.3 Metres of 0.1g/t Au, 1,462g/t Ag" is silver,
  "Hercules Silver Drills ... 0.45% Cu" copper); else the first metal the
  headline names (by word or symbol, the company's own name taken out; "Ni"
  beside another symbol is nickel), a later named metal only when the text
  states no grade without its metal (A2's "Antimony-Gold" gives gold;
  Benton's metal-less gold gives no row, not its copper); else the one stated
  most, a run counted by the grade it leads with (`stated_most`). Left out:
  an interval an earlier release stated; one a sentence calls historical,
  previously released or a surface sample (a line break before the interval
  keeps its lead-in); an interval one sentence calls historical work
  (`OLD_HISTORIC`: "historic(al) ... drill", "historically" of old work only,
  "previous operator") or a surface sample, wherever the text repeats it,
  unless the headline states it; one the text also gives under another
  metal. No metal named, or a headline metal the text gives no interval of:
  no row. No hole id.
- The interval reader is The Release and the Record's
  (`release_record.intercepts`): a run of grades with their metals shares its
  width ("1.36% Cu and 3.10 g/t Ag over 36.30m"; "+" and "with" join a run),
  equivalents written "Ag equivalent", "Gold Eq" or "Ag.Eq" are equivalents,
  tin is read, a grade after ">" or "<" and a length "of strike" are no
  interval (Southern Cross's row had been "15 g/t Au over 400 m"), intervals
  come in the order written with their `start`. Since 611d04b9 (2026-12-10
  evening) the card chooses its figure by the same rule (`claim_group`,
  below).
- Replayed read-only over every active company that day
  (`c:/tmp/decisions/seo_plan_2026_12_09/drill10/`: `drill_replay10*.py`,
  `drill_trial10*.py`, run as the service user from `/tmp`, outputs not
  kept): 316 of 416 companies with a row, 232 with three or more, 3,039
  rows; samples of 30 read at each step. Deployed 1277e23e (API) and
  aa24ce7e (page); gunicorn only, no Celery task imports either module.
  The evening's reader and choice changes (611d04b9, gunicorn reloaded, the
  `drill_results:v1:*` keys cleared) were replayed in five passes with every
  changed row and card read (`c:/tmp/decisions/seo_plan_2026_12_09/reader11/`:
  `fix_replay3.py`, `compare_v2_v3.py`, `probe_v2.py`, `probe_v3diff.py`):
  rows 3,039 to 3,085, 127 changed.
- The backlog run of 2026-12-10 (`c:/tmp/decisions/backlog_run_2026_12_10/`:
  `count_reader.py` counted each form first, `replay.py` twice and
  `why_changed.py`, every changed row read): the reader takes a metal inside
  its unit ("6.55 g Au/t", "g Ag eq/t"), the platinum group (Pt, Pd, Rh, PGE,
  "3E", "Pt.eq"), gallium, germanium, tantalum, niobium, cesium, scandium and
  rare-earth or gallium oxides written out, and a singular "metre"; a grade
  with no metal takes the release's one element (`sole_metal`: headline and
  text name one, no equivalent; earlier texts are still compared as written,
  `stated_before`) or, for a bare headline interval, the metal the text
  states it with (Fortune Bay); `reason` adds `another_company` (Jev item
  kind 'unrelated' as its choice or at 0.5: neighbours congratulating
  another company on its discovery) and `historical_headline` (`OLD_HISTORIC`
  in the headline with no new-work verb before it, `NEW_WORK`); a list goes
  on in its historical lead-in across a line break. Rows 3,087 to 3,109, 87
  changed. Since 2026-12-11 an oxide whose subscripts the stored text moved
  or split is the oxide (`_LOOSE_OXIDES` in `release_record.py`, one builder
  for Li2O, U3O8, eU3O8, WO3, Ga2O3, Ta2O5, Nb2O5, Cs2O, Sc2O3): a PDF layer's
  "77g/t Ga O ... \n2 3" (Volta: it had read as gallium since 0daf4b97), an
  HTML `<sub>` on its own line ("2.40% Li\n2\nO", PMET; "U\n3\nO\n8"; "WO\n3"),
  and Li₂O, U₃O₈, WO₃; case-sensitive ("Eu O" is europium). Counted first
  over 25,567 texts (`count_oxides.py` in
  `c:/tmp/decisions/backlog_run_2026_12_11/`), replayed: rows 3,109 to 3,169,
  74 changed, nearly all lithium, uranium, tungsten and caesium releases with
  no row before. The same day, widths in feet (`_width`): a feet length is
  kept as written for the row ("1.9 g/t Au over 135 ft") and in metres for
  every comparison and key; the metres a bracket gives are taken ("Over
  74.5ft (22.7m)", "11.2 m (36.8 ft) grading"); and lithium as the element
  ("ppm Li", "ppm Lithium": Nevada Lithium's clays, never Li2O, and a ppm
  grade with no metal in a lithium release is filled as Li); and a bracket
  that closes on the line after a grade ("0.309% W (0.389% WO\n3\n) over
  0.98 m", Apex; "W" alone stays unread). Rows 3,169 to 3,217, 55 changed,
  every one read (American Tungsten, Premier American Uranium, Nevada
  Lithium, Nevada Sunrise, North Peak, Legacy Gold gained rows; Eloro's
  "(111.14g Ag eq/t) over 289.13m" is read as its AgEq). Later that day a
  grade with no metal: "diamond drilling" (and diamond core, holes, bits)
  no longer counts as the mineral in `sole_metal` (it had kept Dynasty's,
  Mayfair's and Talisker's gold releases from their one metal), and when
  the release names more than one element, the one metal its tables head a
  grade column with (`table_metal`: "Au" alone on a line, "(g/t)" a few
  short lines below; Discovery Mining) fills it. Rows 3,217 to 3,233, 25
  changed, every one read (Discovery 8, Dynasty 6, Talisker 3 gained).
  2026-12-11, part 3 (`c:/tmp/decisions/backlog_run_2026_12_11_p3/`): a
  later release's headline in an older text (a "Next" link, a recent-news
  sidebar: 828 in 704 texts) is blanked before the text's intervals are
  read (`without_later_headlines`), unless the release's own headline holds
  it (the same release again); rows 3,233 to 3,251, 156 changed (Radisson
  R22063's 68.24 g/t Au over 6.2 m). Then an equivalent grade before a
  bracket of its components, or a grade before "(plus ...)", takes the
  bracket's width (`_BRACKET_LEAD`: Eloro, Volta, Goliath; not a metal
  before a bracketed equivalent, Selkirk's run); a number with a thousands
  comma and a decimal is read whole ("1,342.5 m", "1,128.7 g/t": until then
  the thousands were dropped, 342.5 m and 128.7 g/t); a lead-in that dates
  the result to an earlier release ("reported in January, 2023", "see news
  release dated") is historical; a metal word before "Mine" is a name (Honey
  Badger's "PC Silver Mine"); a trench or channel headline whose only drill
  words are intersects / intercepts is surface work, and the company's own
  name is no surface word (Outcrop Silver); a tie in `stated_most` goes to
  the group that names its metal. Rows 3,251 to 3,247, 61 changed, every one
  read. The card drops a quote that is another release's headline
  (`is_other_headline`, West Point Gold's previous / next links). Part 4
  (the same day): metals before a bracketed equivalent share its width,
  the run's first grade leading ("3.44% Cu, 1.80 g/t Au, and 25.5 g/t Ag
  (4.86% CuEq) over 3.3 m", Selkirk; `_RUN_BEFORE_PAREN`; 66 texts gain
  intervals, none lose any), and an equivalent a sentence prices at spot
  gives way to the study's figure of the same width wherever the text
  states it (`spot_repriced`, the sentence bounded at a full stop: Abitibi's
  three releases, the only ones on file). Rows 20 changed (Selkirk, Aztec,
  Eloro, Outcrop to the metal their headline names first; Abitibi's three),
  cards 14, every one read. Part 5 (the same evening,
  `c:/tmp/decisions/backlog_run_2026_12_11_p5/`): a figure the text cites
  as an earlier release's is old wherever it is stated
  (`cited_as_earlier`: the interval a "(see ... press / news release ...)"
  follows, unless "previously / earlier / prior" or a verb of drilling
  stands between them, as in Emperor's "hole DQ26-52 ... is in close
  proximity to the previously reported DQ26-33 (see ...)"; the list the
  citation closes, back across list words; any interval inside such a
  citation; never one the headline states, its metal aside); "previously
  returned / intersected ..." in a lead-in is old (`PREVIOUS_RESULT`)
  unless another hole and its verb follow ("previously intersected in
  holes EPUG26030 ..., hole EPUG26083 returned"); and a single line break
  ends a sentence unless the line ends on a word that cannot end one or
  the next opens with a comma, a bracket or a lowercase word, a one-letter
  bullet ("o CP-040") and a line opening "within" aside (Brixton's "As
  reported on \nNovember 16, 2026\n, discovery hole ... returned"). Each
  rule counted alone first and every changed row read (a break ending a
  sentence only after punctuation lost Snowline's headline result and was
  not built). Together: rows 3,368 to 3,348, 65 changed (56 to the
  release's own result or to none, 8 from one old or sampled figure to
  another, Gladiator R12302 from a misprinted 16% Cu to a smaller real
  interval; none from right to wrong); cards 66 changed and 7 dropped,
  every one read, Pelangio R19063's the one wrong (a BACKLOG line). The
  API's cache key is `drill_results:v9`: bump it with any rule change, or
  the day's cached rows stay. A replay of the card must load
  the edited modules in a process of their own (`card_dump.py` twice,
  `card_compare.py`): the deployed `results_facts` imports `drill_results`
  when called, so one process compares the edited reader with itself (the
  12-10 harness's section B). Known gaps are BACKLOG lines.
- Tests: `core/tests_drill_results.py`; the 1911 Gold profile (18 rows) is in
  the mobile suite's overflow and touch-target routes.

---

## Insider Activity (SEDI via TMX Money)

Prospector feature (free in beta): insider buys/sells per company on the
profile's Insiders tab and the `/insiders` board. Source is TMX Money's
anonymous GraphQL `getInsiderTransactions`, chosen 2026-09-24 knowing its
terms are non-commercial; the licence-clean routes (ASC reseller feed, TMX
Datalinx) are in `docs/INSIDER_ACTIVITY.md`. TMX is symbol-keyed and misses
renamed / graduated issuers — `/admin/insider-coverage` and
`manage.py insider_coverage` list those with their market; fix with
`symbol_override`. Models `core/models/insiders.py`, task
`core/tasks_insiders.py`, client `mcp_servers/tmx_insider_client.py`.

Since 2026-11-28 (`PRIVATE_TRADE`, `PLAUSIBLE_PRICE` in
`core/models/insiders.py`): a trade "carried out privately" (TMX code 5,
category `private` like the placements of codes 2 and 7) is a purchase from
another holder, not a placement, unless it falls in one of the company's
rounds at its price (`private_trades_matching_rounds`, the Insider Placement
Tracker's match); the company summary and Socrates' `insiders_company_summary`
give it as `private_purchases`. And a filed unit price over 1,000x the
company's `current_price` is a typo kept out of every sum (`signal()`,
`placements()` and the direct sums): 40 rows that day, most the share count
typed as the price (2,000,000 @ C$2,000,000), which had made the 12-month
placement total C$313.3 billion (C$459M without them and the private trades).
Filing lists (the Insiders tab, a person's page, the tools' filings) show
such a row as filed with no value (`with_price_ok()`, 2026-11-29).

One trade is often filed by several insiders: a 10% holder (Direct) and
whoever controls it (Indirect / Combo: 2176423 Ontario Ltd. and Eric Sprott
on 77 rounds), or the holder and each of its directors and officers
(Pan American Silver's C$7.0M of Galleon Gold, filed twelve times, read as
C$84.1M and "100% of the round"). `core/insider_duplicates.py` (2026-11-29,
migration 0149) marks the extra filings `duplicate_report`, and
`signal()`, `placements()` and `private_purchases()` leave them out through
`distinct_trades()`, so every sum across insiders counts the trade once; a
person's own page and the filing lists show every filing. The rule and
what it leaves alone are in the module docstring. `manage.py
mark_duplicate_insider_reports [--company ID] [--apply]` is the backfill and
the replay after a rule change (dry run by default); the nightly fetch
marks each company it visits once `INSIDER_MARK_DUPLICATES=1` is in `.env`.
Applied 2026-11-29 on the owner's word: 598 of 43,388 filings marked, the
365-day placement take-up C$454.8M to C$288.7M; `INSIDER_MARK_DUPLICATES=1`
has been in the server `.env` since. A second pass of the same module
(`repeat_ids`, 2026-11-29) marks one insider's own report listed more than
once: same company, day, amount, price, ownership, security and TMX type
code, with the same balance after (Gandel's -6,000,000 Alkane shares listed
four times) unless the previous balance shows them to be that many trades
(previous + n x amount = K: the day's closing balance put on each of n
lots, which then all stand), or with no balance beside one balance K that the arithmetic
proves on both sides of the day: the insider's previous balance plus the
amount is K, and the next filing after the day starts from K (its balance
less its own amount). The first version tested the previous balance alone,
which a second trade made after the one showing K also passes (it marked 88
blank copies that way). Balances that differ, two type codes in one group,
no earlier or no later balance to test, groups with every copy blank, and
filings with no insider number are left alone by that pass. A third pass
(2026-11-30, the owner's choice of three rules after reading every group a
dry run would mark) marks blank copies it cannot prove: (A) a day whose
balance-bearing filings chain from the balance before it, every blank being
one of those trades (Gayton at Amerigo, 4 sells filed 14 times, C$1.37M off
the 365-day sells); (B) a blank copy of an insider's first trade in a
holding, the balance shown being the amount; (C) a blank open-market filing
of shares also filed with a balance under an exercise, placement or plan
code (Discovery's William John, C$1.03M off the buys). It never marks a
filing that shows a balance. Dry run that day: 61 filings, 0 to clear.
A filing the owner has read on SEDI and called a copy is named in
`insider_duplicates.OWNER_CONFIRMED_COPIES` by (company id, TMX transaction),
since `mark()` recomputes the flag on every nightly visit and clears one set
by hand (2026-12-06: Nemesia's second Faraday Copper filing of 2026-08-31,
26768). A general rule for a blank filing beside one that shows its balance
was replayed over every filing and would have marked 60 more, most of them
separate trades, so it is a list. The people ranking (`/insiders/people`)
counts a trade once (`_person_rows(once=True)`: the buy and sell counts and
dollars leave out `duplicate_report` filings, the `filings` column does not);
a person's own page keeps every filing they made. The Insiders tab shows the
window's `private_purchases` (shares bought from another holder, not a
placement) under its tiles.

---

## Management Tab (management / board from company websites)

Profile tab listing each company's management team, board and advisors.
Full doc: `docs/MANAGEMENT_DATA.md`. Prospector feature, free in beta.

- `mcp_servers/management_scraper.py` finds and renders the team pages;
  `core/management_extraction.py` asks Claude Sonnet 5.5 for the people
  (structured output, server-side refusal fallback) and keeps only what the
  page text supports (name on the page as whole words, a bio whose first 80
  folded characters are on the page, photo/LinkedIn among the page's own);
  `core/tasks_management.py` schedules it. A full answer cut off at
  max_tokens (or a full-length attempt that timed out) is asked again
  without bios. Verified bios on record are kept; after a cut-off the
  company is read that way until its team shrinks (`read_without_bios`). A
  read has a 720 s Claude budget. The news trigger's question ("does the
  headline announce someone joining or leaving the team?") is answered by
  Jev on the same call that types each release
  (`NewsRelease.jev_management_change`, `MANAGEMENT_CHANGE_INSTRUCTIONS` in
  `release_type_decisions.py`); the title regex in `is_management_news` is
  only the fallback for rows Jev has not answered, judged by
  `core/test_data/management_news_cases.json` (2,588 cases with why; the
  `real` group is last year's titles on which the fallback decides as Jev's
  answer would, `fallback_differs` the 16 on which it does not, pinned at
  the fallback's answer). Do not add
  more title-shape rules for firms, advisers or elections to it (the
  positive election shapes it has are the last): fourteen rounds showed
  they flip. Put a boundary ruling into the Jev rubric instead. The
  board-chair rule has a test too: `cd frontend && npm run test:unit`.
- Rows live in `CompanyPerson`. **Only `last_seen_at IS NOT NULL AND
is_current` rows are shown** (`CompanyPerson.displayed()`); the onboarding
  heuristic's rows are never displayed (half of them were headlines/nav text).
  A person counts as gone only when the page they were on was read without
  them, or after 75 days unseen; a page that failed to load is evidence of
  nothing. Someone new or gone applies only when two reads agree (status
  `held`, `pending_change`, confirmed 2 days later with a Claude call); then
  they are retired (`is_current=False`, never deleted). An admin edit to a
  person sets `admin_locked`, which reads respect.
- Nightly 1:30 AM ET on `scrape`, 40 companies a run, each rechecked ~monthly
  from last time's team pages; the page hash is letters-only (share-price
  widgets change daily) and stored with what Claude answered
  (`content_outcome`), so an unchanged page = no Claude call even after a
  night the site did not load. Team links must be a page's label, and the
  company's own release URLs or a page marked up as a post are never a team
  page. Visits fall due at midnight Eastern of their day. One Chromium per run,
  replaced every 5 min (the 15-min browser cleanup kills any older than 10).
  ~$0.03 a company measured; first pass 2026-10-01: 390 companies, 3,425
  people, $11.35.
- News trigger: each run first sweeps 14 days of `NewsRelease` with
  `is_management_news()` (a stored `management` type counts only from Jev or a
  person; the keyword fallback types market-maker and director's-interest
  notices `management`); a hit is read that night, then every 2 days for 14
  days until the page shows the change. Same test feeds the tab's "Recent
  management news". Onboarding queues `scrape_company_management_task` +60 s
  on the `scrape` queue. One run at a time (`mgmt-run-lock`); a held change is
  confirmed only by a read at least 12 h after the one that saw it.
- Sites that block datacenter IPs (SiteGround's `sg-captcha` stub, pair
  Networks dropping the connection): since 2026-10-31 the reads can go
  through a paid residential proxy. `SCRAPER_EGRESS_PROXY_URL` in the server
  `.env` (`http://user:pass@host:port`) plus `Company.use_egress_proxy` in the
  Django admin; `mcp_servers/egress_proxy.py` is the decision point, the
  proxy rides on the per-read `CrawlerRunConfig` (own Playwright context, so
  it never leaks to the next company) and on the company news crawl's own
  browser and aiohttp session. One INFO `[EGRESS]` line per proxied fetch,
  never the credentials. Doc: `docs/MANAGEMENT_DATA.md` §6.
  Live since 2026-11-14: DataImpulse residential (Canada, sticky ports
  10000-20000, one exit address per port; a `sid.` in the login is ignored)
  for Golden Cariboo, Gold X2, Lafleur, Liberty Gold, Solitario and
  Tartisan; TomaGold since 2026-11-17 (its host answers the droplet 403). `SCRAPER_EGRESS_PROXY_PORT_SPREAD=1000` puts each company on its
  own port per Toronto day (`egress_proxy.spread_port`), so one site's ban
  stays with that company for a day. The release-body fetch goes through it
  too (`news_bodies.fetch_release_body`); service onboarding does not.
  SiteGround drops a plain request that claims Chrome or names itself a bot
  through any address; the browser path passes. Solitario's host bans an
  address that probes many URLs: never run a full pattern crawl against it.
- `ManagementScrapeState.enabled` is the admin's switch (no read writes it);
  `status` is the last read's outcome. Reads take a per-company cache lock.
- `manage.py scrape_management --status | --company X [--preview | --apply]
| --due | --all --apply`. The default is a free dry run (pages + cost
  estimate); `--preview` is billed and writes nothing. Wrong/missing page:
  `team_url_override` in admin, then the "Read on the next run" action.
- Financial Statements tab: filings are free at every tier (public PDFs, and
  `/api/financial-documents/` lists them); only the balance-sheet figures are
  Prospector-gated.

---

## Company Onboarding & Verification

Single button click: scrape website → save to DB → scrape news → Claude-powered verification.

**Verification** (`claude_validator.py`): Checks description, projects, ticker, news. Auto-fixes missing data. Scores: `complete` (90-100), `incomplete` (50-89), `needs_review` (<50).

**Logo** (2026-12-01): written only at onboarding, by `pick_logo` in
`mcp_servers/company_scraper.py`: `LOGO_SELECTORS` in order, the first image
in each that `is_not_a_logo` lets through (no image on an ad, analytics or
consent-vendor host, in a consent plugin's folder (`/plugins/gdpr-...`,
`/plugins/cookie-...`), named `pixel`, a `data:` placeholder or inside a
cookie banner; judged on host and path, so a company domain or folder
with "cookie" or "consent" in it passes; a lazy image is read from
`data-src`). `[class*="logo"] img` had stored the
GDPR Cookie Compliance plugin's `gdpr-logo.png` for 11 companies, plus a
doubleclick pixel and a cookie "revisit" icon; the 13 were cleared that
day (backup `/root/gdpr_logos_backup_2026_12_01.json`). Tests:
`core/tests_scraper_logo.py`.

**Ticker and identity** (2026-12-03): Karus Mining (karusmining.ca, CSE:
KARU) onboarded three times as Vizsla Copper. Its CEO's bio reads "Past CEO
of Vizsla Copper Corp. (TSXV: VCU)", the whole-page ticker search tried TSXV
before CSE, and `_create_or_update_company` returned the company holding VCU,
so Karus's 23 filings, its processed deck and a project landed on Vizsla
(removed that day, backup `vizsla_karus_cleanup-20261203-104306-643008.json`,
with the verifier's two duplicate Vizsla projects). The homepage now reads
the ticker from the page's `<title>` / og:title first, and every page-text
search passes over a listing written right after another issuer's name
(`listing_owner` / `other_issuers_listing` in `company_scraper.py`, judged by
`tasks_share_counts.names_agree`). A company holding the scraped ticker on the
same exchange is returned only when its website host or one of its names
agrees; otherwise the job fails with `CompanyIdentityConflict` naming the
holder, and no fallback stub is made. The form's address gets `https://` when
typed without one (`normalize_site_url`): two such tries had a fallback host of
'', which matched every company and linked the jobs to 1911 Gold. Tests:
`core/tests_onboarding_identity.py`. Three follow-ups the same afternoon:
the homepage's ticker is read from the page title, then the site's own
TradingView widget, then the rest (the widget's symbol had been stored and
then overwritten by whatever the page text gave); `_save_documents` counts a
GPU job at a document's address only when it is this company's or names no
company (Karus's deck, processed as Vizsla Copper's, had blocked its own
job); and the verifier's auto-add leaves out a project that repeats one on
file with a deposit type added or dropped (`find_project_under_deposit_type`:
"Palmer VMS Project" beside Palmer Project; a type standing last or just
before the closing "Project" only, and `find_existing_project` stays exact).
Tests: `VerifierAutoAddTests` in `core/tests_fix_g1.py`.

**Backfill** (`core/tasks_onboarding.py`, since 2026-10-24): two minutes
after the save, `backfill_company_task` runs every other per-company
pipeline, waiting for the news crawl first: share count (TMX), Yahoo price
history + today's quote (market cap), insider fetch, financing flags over 12
months (Jev, auto-fill follows), report flags over 48 months + the hunt for
them, the financial-filings hunt, release-to-project links, project
countries (gazetteer only), duplicate releases, Haiku summaries (Batches
API, applied by the daily task), CEO/CFO from the team page, the profile
vector. The report of the last run is cached a week.
`/admin/companies` shows it as a checklist after onboarding (and for any
existing id), with a ticker/exchange box and "Run backfill" for a company
the scraper found no symbol for; `admin/companies/<id>/backfill/` (GET
status, POST run); `manage.py backfill_company --company ID [--steps a,b]`.
Since 2026-11-23 the POST answers 409 while a run is waiting or running
(`tasks_onboarding.busy`: the run's lock, or a waiting mark under 30
minutes old, taken with `cache.add`); Canuc got six full runs in 40 s on
2026-11-20. Onboarding queues the full news scrape once: the verification
is told it was queued (`verify_onboarded_company(news_scrape_queued=True)`)
and until then queued a second on both `interactive` slots.

**New company 404s:** the company routes render ids outside the build's
`generateStaticParams` on demand (`dynamicParams = true` since 2026-10-24;
`false` 404'd every company onboarded after the last frontend build).
`frontend/proxy.ts` asks the API before the route runs and answers a real
404 for an unknown id (rewrite to `/_company-not-found`), which is what keeps
`/companies/<anything>` from being a soft 404.

**News archive noindex (2026-11-17):** `/companies/<id>/news` with fewer than
`MIN_INDEXABLE_NEWS` (5) releases is noindexed by an `X-Robots-Tag` header
that `frontend/proxy.ts` sets per request from the company's `news_count`
(looked up again every 5 minutes while under the bar); the page's own
metadata always says index. As a meta tag the rule was cached by ISR, and an
archive that had crossed the bar served noindex to its first visitor, often
Googlebot from the sitemap, which then held it for months. Check with
`curl -sI`, not the HTML. The sitemap applies the same bar.

---

## Celery Beat Schedule

| Task                                                    | Schedule                                |
| ------------------------------------------------------- | --------------------------------------- |
| `scrape_all_companies_news_task`                        | 7 AM ET                                 |
| `scrape_mining_news_task`                               | 8 AM (`interactive`), 1 PM, 6 PM ET     |
| `scrape_metals_prices_task`                             | 9 AM, 4 PM ET                           |
| `fetch_stock_prices_task`                               | 4:30 PM ET (weekdays)                   |
| `cleanup_stuck_jobs_task`                               | Every 30 min                            |
| `auto_discover_and_process_documents_task`              | Monday 2 AM                             |
| `hunt_technical_reports_task`                           | 4 AM ET (chains discovery)              |
| `tasks_financials.hunt_financial_documents_task`        | 4:05 AM ET (shares the GPU droplet)     |
| `tasks_financials.finalize_financial_documents_task`    | Every 30 min                            |
| `tasks_circulars.hunt_information_circulars_task`       | 4:10 AM ET (`scrape` queue)             |
| `tasks_circulars.finalize_information_circulars_task`   | :15 and :45 (`scrape` queue)            |
| `tasks_insiders.fetch_insider_filings_task`             | 9:30 PM ET (`default` queue)            |
| `tasks_share_counts.refresh_share_counts_task`          | Saturday 7 AM ET (`default` queue)      |
| `tasks_management.refresh_management_task`              | 1:30 AM ET (`scrape` queue)             |
| `flush_expired_tokens_task` (JWT blacklist tables)      | Sunday 5:10 AM ET (`default` queue)     |
| `tasks_socrates.run_recurring_socrates_questions_task`  | Saturday 6:00 AM ET (`scrape` queue)    |
| `send_weekly_briefings_task` (watchlist briefing email) | Saturday 8:00 AM ET (`default` queue)   |
| `tasks_alerts.send_watchlist_alerts_task`               | 6:15 PM ET daily (`default` queue)      |
| `tasks_services.extract_service_mentions_task`          | 2:50 AM ET daily (`default` queue)      |
| `tasks_services.refresh_service_releases_task`          | Sunday 6:30 AM ET (`scrape` queue)      |
| `tasks_advertising.refresh_audience_snapshot_task`      | 1st of the month 5:20 AM ET (`default`) |
| `tasks_news_bodies.fetch_missing_release_bodies_task`   | 2:15 AM ET (`scrape` queue)             |
| `tasks_news_bodies.embed_stored_bodies_task`            | 3:50 AM ET (`scrape` queue)             |
| `tasks_news_health.check_news_crawl_health_task`        | 10:30 AM ET daily (`scrape` queue)      |
| `tasks_socrates.send_first_question_notes_task`         | 10:15 AM ET daily (`default` queue)     |
| `tasks_socrates.send_cap_reminders_task`                | 7:30 AM ET daily (`default` queue)      |
| `tasks_wire_watch.wire_watch_weekly_task`               | Monday 6:30 AM ET (`scrape` queue)      |
| `tasks_indexes.post_index_week_to_x_task` (its flag on) | Monday 8:30 AM ET (`default` queue)     |
| `tasks_assay.score_releases_task` (Adjective Assay)     | :20 and :50 (`default` queue)           |
| `tasks_phrase.draft_phrase_of_the_week_task`            | Friday 6:00 AM ET (`default` queue)     |
| `tasks_indexnow.indexnow_sitemap_changes_task`          | Hourly at :35 (`default` queue)         |
| `tasks_us_listing.refresh_us_symbols_task`              | Sunday 5:55 AM ET (`default` queue)     |
| `tasks_financing_month.monthly_financing_report_task`   | 6:20 AM ET, days 1-7 (`default` queue)  |
| `tasks_link_check.check_page_links_task`                | Sunday 6:05 AM ET (`default` queue)     |
| `drill_opening_catchup_task` (Jev's drill opening read) | 5:50 AM ET (`default` queue)            |

### Celery Workers — three queues, one worker each

Everything used to share a single queue, so the 7 AM batch (~400 scrape tasks,
concurrency 2) starved everything behind it — health checks and onboarding sat
for hours. `CELERY_TASK_ROUTES` in `config/settings.py` splits the work:

| Queue         | Unit                         | Concurrency | MemoryMax | Carries                                                                                                                         |
| ------------- | ---------------------------- | ----------- | --------- | ------------------------------------------------------------------------------------------------------------------------------- |
| `scrape`      | `celery-scrape.service`      | 4           | 4800M     | Bulk crawling. Browser-heavy; ~1 GB and ~1.4 cores per slot. Raised from 2/2400M on 2026-09-16 after the 8 vCPU / 16 GB resize. |
| `interactive` | `celery-interactive.service` | 2           | 1200M     | User-triggered onboarding/manual scrapes.                                                                                       |
| `default`     | `celery-worker.service`      | 2           | 850M      | Health checks, cleanups, prices, emails, reports.                                                                               |

```bash
systemctl status celery-worker celery-scrape celery-interactive celery-beat
journalctl -u celery-scrape -n 50 --no-pager     # output goes to journald
```

> **CRITICAL:** A task routed to a queue with no consumer is silently swallowed
> — no error, it just never runs. If you add a queue to `CELERY_TASK_ROUTES`,
> create its worker FIRST. Re-provision all three workers and beat with
> `bash backend/deploy/setup-celery-queues.sh` (idempotent; it writes the four
> unit files, reloads systemd, and prints which queues have live consumers;
> beat's unit has `EnvironmentFile=-` so a missing ga4.env cannot stop it).
>
> **CRITICAL:** A task in a new `core/tasks_*.py` is known to the workers only
> once that module is imported at the end of `core/tasks.py` (autodiscovery
> imports `core.tasks` alone). Otherwise beat sends it and it is dropped with
> no line in the journal: the nightly resource extraction (`tasks_resources`)
> ran nowhere from 2026-12-06 to 12-07. `core/tests_beat_registered.py` fails
> for any beat entry or routed task no worker knows.
>
> **NOTE:** A task module takes `log_task_failure` from `core.task_failures`
> (2026-12-08), never from `core.tasks`, when another task module imports it
> at module level: `core.tasks` imports every `tasks_*.py` at its end, and
> `tasks_financials` -> `core.tasks` -> `tasks_circulars` -> `tasks_financials`
> made any process that imported `tasks_financials` first fail on a circular
> import (`apply_financial_decisions`, `reclassify_financial_documents`, from
> 2026-11-29). Workers start from `core.tasks` and were unaffected.
> `core/tests_task_import_order.py` imports each entry point in a fresh
> process.
>
> **CRITICAL:** Each worker needs a DISTINCT `-n` node name. Two sharing one
> produces `DuplicateNodenameWarning` and silently breaks `celery inspect`
> (that bug cost a day on 2026-08-14).
>
> **NOTE:** No worker consumes the legacy `celery` queue any more (dropped from
> `celery-scrape` on 2026-09-28 once it drained). Unrouted tasks go to
> `default` (`CELERY_TASK_DEFAULT_QUEUE`), so a non-zero `llen celery` means
> something is publishing there explicitly — find it, don't re-add a consumer.
>
> **NOTE:** `CELERY_TASK_ACKS_LATE = True`, so a task killed by a restart is
> redelivered rather than lost. Restarting mid-batch is safe.
>
> **NOTE:** `/var/log/celery-worker.log` is misnamed — `settings.py` LOGGING
> defines a `celery_file` FileHandler there, and Django builds its dictConfig in
> every process, so gunicorn and daphne hold write descriptors on it too. It hit
> 2.7 GB unrotated before `/etc/logrotate.d/goldventure` was added
> (`backend/deploy/logrotate-goldventure`). That config MUST keep
> `copytruncate` — a rename-and-create rotation would leave those long-lived
> processes writing to the orphaned inode and never reclaim the space.
> Day-to-day worker output goes to journald, not these files:
> `journalctl -u celery-scrape -n 50 --no-pager`.

---

## Key Models

| Model                                    | Purpose                                                      |
| ---------------------------------------- | ------------------------------------------------------------ |
| `Company`                                | Mining company profiles                                      |
| `NewsRelease`                            | Company news/press releases (`CompanyNews` dropped, 0159)    |
| `NewsReleaseFlag` / `DismissedNewsURL`   | Financing flags & dismissed false positives                  |
| `Financing`                              | Investment rounds                                            |
| `ScrapingJob` / `DocumentProcessingJob`  | Job tracking                                                 |
| `NewsArticle` / `NewsScrapeJob`          | Industry news (homepage)                                     |
| `InsiderFiling` / `InsiderCoverageState` | SEDI insider trades via TMX Money; coverage gaps per company |

---

## Common Operations

```bash
# SSH to server
ssh root@137.184.168.166
cd /var/www/goldventure/backend && source venv/bin/activate

# Django shell
DJANGO_SETTINGS_MODULE=config.settings python -c "import django; django.setup(); from core.models import *; ..."

# Check Celery (three workers — see the Celery Workers section)
systemctl status celery-worker celery-scrape celery-interactive celery-beat
journalctl -u celery-scrape -n 50 --no-pager

# Confirm every queue has a live consumer (a queue without one eats tasks)
cd /var/www/goldventure/backend && source venv/bin/activate
celery -A config inspect active_queues --timeout 45
for q in celery default scrape interactive; do echo "$q $(redis-cli llen $q)"; done

# Manual news scrape
curl -X POST "https://juniorminingintelligence.com/api/companies/{id}/scrape-news/" -H "Authorization: Token $ADMIN_API_TOKEN"
```

---

## File Quick Reference

| Need to...                  | Look at...                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| --------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Add news scraping strategy  | `mcp_servers/website_crawler.py` ~line 1640                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| Modify Celery schedule      | `config/settings.py` CELERY_BEAT_SCHEDULE                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| Add API endpoint            | `core/urls.py` + `core/views/<domain>.py`                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| Add database model          | `core/models/<domain>.py` + `core/models/__init__.py` (re-export)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| Add serializer              | `core/serializers/<domain>.py` + `core/serializers/__init__.py` (re-export)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| Fix financing detection     | `core/tasks.py` ~lines 384, 810                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| Financing forms / lifecycle | `core/financing_lifecycle.py` (announce → upsize → close, one transaction each), `frontend/components/financing/FinancingWizard.tsx` (both review forms, `mode` announce/close). Structures in `FinancingStructure`, history in `FinancingAmendment` (upsize / tranche / close); flat per-share columns mirror the primary structure via `sync_legacy_columns()`. Auto-fill from the release text: `core/financing_extraction.py` (Claude, cached on `NewsReleaseFlag.extracted_terms`); a new flag is read automatically by `core/tasks_financing.py` on the interactive queue (browser fallback for JS shells / challenge pages; `FINANCING_EXTRACTION_AUTO=0` turns it off); bulk via `manage.py extract_financing_terms` (billable, `--title-only --browser` to re-read unreadable ones). Backlog tools: `supersede_recorded_flags` (early-step flags of rounds already on file, and exact-duplicate closings, get linked and marked reviewed), `backfill_closing_flags` (flags the unflagged closing release of a queued announcement). Both dry-run by default. A closing date after today (Toronto) is refused by `close()`, `record_tranche()` and the edit endpoint (`refuse_future_closing`, 2026-11-28: American Eagle Gold's #600 was recorded closed from its announcement under the expected closing date and sat on /closed-financings for 12 days); the wizard checks it before submit and shows an amber line when the closing form opens on a release the extraction reads as an announcement. `close()` adds the closing note under the round's own notes (`merge_notes`, 2026-12-03), and the form's default note reads 'Closed from news flag: ...' when it closes a round on file ('Created from news flag: ...' when it makes one). |

---

## Troubleshooting

- **News not on homepage**: Check Celery running → `NewsScrapeJob` table → `NewsArticle` table
- **Company news missing**: Check `website` field set → check URL patterns in `website_crawler.py` → add strategy if needed
- **Onboarding stuck**: Check `ScrapingJob` table → Celery worker running → worker logs
- **404s on `<page>/null`** (and `/lazy`, `/async`): Meta's crawlers (meta-webindexer, meta-externalagent) resolve JS tokens as relative links, under every section: 4,082 in the 15 days to 2026-12-11, 1,043 of them `/companies/null`. No page links them (server HTML and the hydrated page checked that day); the 404 is the right answer
- **Financing flags missing**: a newly stored release is put to the flagger when it is dated within 90 days of today (`NEWS_FLAG_DAYS_ONBOARDING` in `_maybe_flag_financing`, `tasks.py`), for every company since 2026-11-28; existing companies had 7 days, so a release a crawler fix or a 48-month scrape stored late was never asked (80 since March 2026, Galleon Gold's C$30M bought deal among them). Only a row just stored is flagged, so nothing is flagged twice. Since 2026-11-29 an existing company's release stored later than that (to 48 months, `FOUND_LATE_MAX_DAYS`) is flagged too, with a `Found late:` review note, no automatic Claude read (`tasks_financing.FOUND_LATE_PREFIX`) and no flag email; a company's first scrape keeps the 90 days (its backfill flags 12 months). A release older than 48 months needs a flag raised by hand

---

## API Authentication

> **NEVER** hardcode tokens — use `$ADMIN_API_TOKEN` env var on server.

---

## Security Summary

- JWT: 1hr access, 3-day refresh, blacklist after rotation
- Rate limiting: 100/hr anon, 1000/hr auth
- SSRF protection via `security_utils.py` (`is_safe_url()`, `validate_redirect_url()`)
- ViewSets: read=AllowAny, write=IsAuthenticated
- Password minimum: 12 chars (NIST 800-63B)
- WebSocket auth checks `is_active`; origins: production only

---

## Key Lessons (Patterns to Remember)

### Scraping Patterns

- The nightly discovery merges two crawls of a company site
  (`crawl_company_website`): the main crawl's copy of an address both found
  wins, except that a report the technical page names (43-101, PEA,
  feasibility, resource estimate in its link or file name) over a main-crawl
  'other' or 'financial_statement' takes the technical type (0317c78f). The
  technical page's generic 'technical_report' fallback is not trusted: on
  the 20 companies of the 12-08 run it typed statements ("FS",
  "Financials", "États financiers"), job ads, releases and decks as reports
  (141 of 147 set-aside copies; `c:/tmp/decisions/jev_audit_2026_12_08/tech_merge_trial.py`).
  Since 2026-12-11 the fallback leaves out statements ("FS", "Download FS",
  "États financiers"), written-out MD&As, job postings, "FRENCH" copies and
  `newsrelease` files (`_TECH_PAGE_NOT_A_REPORT` in `report_hunter.py`; a
  name saying technical report or S-K 1300 keeps it first): 100 of the 129
  fallback links on the 20 companies, no real report among them. And the
  main crawl types a link on a news page whose own words name a deck as a
  deck (West Red Lake's PFS slides had been a release), and reads
  "technical report" with a space, `techrpt` and S-K 1300 as `ni43101`
  (10 links typed otherwise on the same companies, every one right;
  `c:/tmp/decisions/backlog_run_2026_12_11_p5/typing_trial.py`,
  `tech_page_trial.py`)

- Many sites organize news by year (`/news/YYYY/`). Always add year-based URL patterns including current and previous 2 years
- Multilingual sites combine prefixes: `/en/investors/news/YYYY/`
- Companies with custom news URLs: use `news_url` field on Company model
- WordPress sites often have REST API at `/wp-json/wp/v2/posts` — check before HTML scraping
- Wix has 3+ layout patterns (WIX-HTML, WIX-BUTTON, WIX-RICHTEXT)
- JS-rendered sites (Strapi, BrighterIR, Beaver Builder): check for API endpoints
- When slug deduplication fails: exclude generic filenames (default.aspx, index.html)
- A listing item's date may sit in a bare text node with no "date" class (Q2 Metals: `<strong>10 November 2026</strong>` under "Published :"); `_extract_news_from_element` takes a short node that is a whole date by itself when its other steps find none (2026-11-22), with `_row_date`'s guards since 2026-11-23 (`_standalone_date_node`: it must stand alone, so a bold date in the excerpt's sentence is the story's, and not sit in a link to another address or in script text). A release read without a date is logged `| None` and not stored
- A row's date may not be beside its link at all (seven sites, 2026-11-22; every release was read undated and none stored). The link pass and the Elementor pass looked in the anchor, its first block parent and "date" classes only. `_row_date` climbs to the largest block that is that row alone (no second headline, at most 1,500 characters, never a `ul` / `table` / `body`) and takes a date that stands alone in it: a sibling column levels up (Adnet: Talisker, Silver Hammer), a Wix repeater's other rich-text block (Arya), a `.date` split into day / month / year (Eloro), an Elementor heading widget (Epic Gold). A date element just before the row counts only where the container runs date, release, date, release (Juggernaut's `<h3>Sept 10,2026</h3>` before each `<p>`). Westward prints no dates: its hydration script holds `{slug:..., publishedAt:...}`, which the rendered page has dropped, so a page with three or more undated links is asked for once more, plainly (twice a crawl at most), and matched by slug (`_script_slug_dates`; the instant is read as a Toronto day, and only at the record's own level: a nested category or related post has a publishedAt of its own, taken for the release's until 2026-11-23). Tests: `core/tests_crawler_item_dates.py`
- A crawl over more than six months (the 48-month scrape, the health check's 12) reads the older pages its known listing links to (2026-11-23, `_ArchiveWalk` in `website_crawler.py`). The sweep ends on the known page once that page is current and nothing followed the page's own links: after a 48-month scrape Talisker (25 numbered pages) had its ten newest releases on file, Silver Hammer one year of six. Followed: the listing's own address with a year (`/news/2025`, `/news-2025`, `?year=2025`, a year menu whose values are addresses) or a page number (`/page/2`, `/page2`, `?page=2`, the Webflow / Elementor / WordPress page keys, `?start=10`), and the numbered page a `rel="next"` names (K2 Gold's `/investors/news` continues at `/news/page/2/`). Numbered pages first, each read while the one before added a release inside the window; then the window's years; 40 pages a crawl at most; the sweep's time limit still applies. Only a known listing is followed, never a page the sweep guessed: `Company.news_url`, or the cached URL where the caller passes it (the health check and `scrape_company_news_task`); since 2026-11-23 a first history scrape that knows no address at all takes the first page that gave dated releases as its listing (`_ArchiveWalk.adopt`). The 48-month task asks for a `thorough` crawl: nobody chose the cached page, so its older pages are read on their own time (300 s at most, not counted against the sweep's five minutes) and the sweep then runs in full, the cached page and a WordPress API answer ending nothing. Ending the sweep there once the page was current and its older pages were read was tried on 26 companies and lost Garibaldi two dated PDFs that only other pages of the site link; with the full sweep kept, ten companies run both ways lost nothing and eight gained history (New Found Gold 32 to 159, Dryden 16 to 115). The daily crawl is unchanged. Until 2026-11-23 a listing whose first page a feed or the WordPress API had already supplied added nothing and was not followed; the first page is now judged on the dated releases it lists, new or not (older pages still on what they add, so a year that repeats the numbered run ends there), and an older page that failed with a 5xx, 408 or no status is asked once more. On 2026-11-23 a single read of 353 listings found links to older pages on 132, 20 of them with `news_url` set. Tests: `core/tests_crawler_archive_pages.py`
- The address a crawl hands back (stored as `last_working_news_url`) since 2026-11-23: a cached listing that still lists a release of the last 90 days is kept (`CACHED_FRESH_DAYS`), whatever a feed or the WordPress API supplied first, and otherwise only a page that added dated releases names it (until then the first page to add anything won: Erdene's became its home page, Fitzroy's and Legacy's a `/news/all` that 404s). A known address that names a year before the current one (`/news/2025`, `news-2026`, `?current_year=2026`) has the same listing's newer year asked first (`_newer_year_pages`), so January does not end the sweep on last year's page; "the company's own news address" is `_same_listing` (host, path, other query), no longer a string prefix. An ambiguous numeric date whose other reading is inside the window is kept until `resolve_ambiguous_dates` has the site's order, then dropped if still outside (`drop_ambiguous_past_cutoff`). Headlines lose a leading "Read:" label and a leading month-and-day equal to the listing date (Lode Gold, Omai). Trialled beside the deployed crawler on 26 companies that day (`/root/crawler_trial_2026_11_23.log`): no date changed. Tests: `core/tests_crawler_cached_address.py`, `core/tests_crawler_ambiguous_cutoff.py`
- A UIkit row (date column, headline column, links column) whose only link is its PDF is the release, where the same list has three or more rows with a page link in the same column layout (2026-11-23, strategy 5b-UIKIT, log tag `UIKIT-PDF`). Azimut gives a page to its 33 newest releases and a PDF alone to the 464 before them; the reader skipped every row without a page link, so 32 releases were on file. A dated list of PDFs with no such rows beside it may be filings and is left alone. Tried over saved pages of the 13 sites that reader handles: Azimut 33 to 98 releases inside 48 months, the other twelve unchanged. Tests: `core/tests_crawler_uikit_pdf_rows.py`
- The daily crawl looks back 3 months (`NEWS_SCRAPE_MONTHS_DAILY`), so "0 new, 0 updated" and no item lines also describe a quiet company with a working crawl. To tell a blind crawl from a quiet one, call `crawl_news_releases(url, months=12, custom_news_url=...)` (it stores nothing) and compare with the rows on file. On 2026-11-22, 52 companies had logged no item in 18 days: Westhaven and Amarc had moved their news page (fix: `Company.news_url`), Q2 Metals had the undated cards above
- Before changing `Company.website` to a domain a site redirects to, run the crawler from the new address: from dsvmining.com it returned 0 releases where discoverysilver.com returned 7 (2026-11-22)
- WP Engine (141.193.213.x, 17 active companies on 2026-11-24) limits a burst per site: 14 of the 16 hosts that answered the daily crawl 429 were on it, each refused on the known page right after the crawl's dozen opening probes for other CMSs. Since 2026-11-24 a crawl whose host resolves there (`_on_wp_engine`) skips the ASPX, BrighterIR, Strapi and Wix probes and spaces every request 2 s (`_HostPacer`: aiohttp through a `TraceConfig`, the browser through `_PacedCrawler`); a known page with few recent items then sweeps its guesses to the 150 s TIME-EXIT. Every crawl now reads its known page first, the cached address as well as `news_url`. The user agent is not the cause: `NewsBot/1.0` and a Chrome agent got the same status on 40 of 40 requests. A probe skipped by raising `_SkippedOnWordPressHost` must not be what binds a name later code in `crawl_html_news_pages` reads (BrighterIR's `import re as regex` was; the trial crashed). Trial: 0 of 8 refused, the deployed crawler 2 of 2 the same hour. Tests: `core/tests_crawler_wp_engine.py`
- A bilingual WordPress site keeps its second language's REST API under that language's directory (2026-11-24): `midlandexploration.com/wp-json` lists the French posts, `/en/wp-json` the English ones. When one of the company's known addresses (`news_url`, the cached address, the website) sits under `/en/`, the crawl asks the root endpoint, then the same endpoint under `/en/`, and reads the directory's posts instead when they live under `/en/` and are not the root's posts again at a second address (`_wp_api_posts`, `_same_headlines` in `website_crawler.py`). Midland's English listing prints no dates, so its English archive before 2024 had never been read, and a history crawl that day stored ten French headlines. The REST list is also read past its first 100 posts while a full page ends inside the crawl's window (`WP_API_MAX_PAGES`, 5; the daily crawl's three months almost never reach a second page). `core/news_language.py` no longer takes "Gold", "Silver" or "Copper" as a sign of English (they are in the partner's name: "Midland et Probe Gold recommencent ..."), counts an elided article (l', d') as a French word and knows the verbs of the headlines it let through; replayed over the 24,803 distinct headlines on file, 13 more read as French and none the other way. Trial beside the deployed crawler on nine companies: no date changed; Midland 97 French items to 0 and 32 English releases of 2023-24 gained; Honey Badger read a second API page and ended on the same items; Wolfden, Niobay, Silver Storm, Globex, Silvercorp, Sirios and Puma unchanged. Tests: `core/tests_crawler_wp_language.py`
- An older page of a Webflow list (`?72ef64b7_page=2`, one key per list) is read as the server sends it, the browser only when the plain request gives nothing (2026-11-24, `_is_webflow_list_page`, `_SentPage`). Avino's news page holds three such lists and its own script draws the first page over whichever page was asked for: the rendered copy of every older page held the newest four releases, the walk added nothing and a 48-month scrape stored 12 releases. Compare `len(html)` and the links of the plain and the rendered copy before concluding a numbered page repeats. Trial: Avino 4 dated items to 75 (back to 2023), Churchill and Oreterra unchanged, no date changed. Tests: `core/tests_crawler_webflow_pages.py`
- A Next.js (App Router) site may keep its news in the page's flight payload (`self.__next_f.push(...)`), not its markup (2026-11-24, `mcp_servers/next_flight.py`): Nicola's `/news` carries 361 records (slug, headline, type, `dateISO`) while the page shows one year behind a script-run menu, and each release page carries its text there as an HTML block, with menu and ticker the only text in the markup. The crawl reads the records typed as releases with their dates (log tag `NEXT-DATA`) and stores no address the payload types as a video, an article or an interview, whatever strategy reads its link (`_is_named_non_release`); the body fetch's `page` source takes the payload's article block when it reads like a release and the markup does not (`_plain` in `core/news_bodies.py`). Trial: Nicola 11 dated items to 90 inside 48 months (84 not on file), the 8 lost all videos, articles and presentations; Westward, Churchill and Avino unchanged; no date changed. Tests: `core/tests_next_flight.py`
- A reader written for one site's markup goes blind when the site changes it, and the crawl still "works" from another address (2026-11-24). MetalSource's rows became a `<time datetime>` beside a heading that holds the link; the dated-slug reader (strategy 4d.7d) knew only the old one-anchor row, so `/news` and its year pages gave nothing and the list was stored from `/news-releases/`, where the site's bare hrefs resolve into a directory: 32 releases, all of 2026, while `news-2025` to `news-2022` were never followed. `_dated_slug_heading_row` reads the new shape (51 releases, back to 2023; the stored addresses moved to the site's root by `match_scraped`'s date-and-slug match, none twice). When a company's history stops at the current year, compare what the known page gives the crawler with a plain request of the same page before looking anywhere else. Tests: `core/tests_crawler_dated_slug_rows.py`
- An undated link that opens with a month and day, to a file whose own name carries that day with its year, takes that date and loses the lead (2026-11-24, `date_from_lead_and_url`, applied in `_add_news_item` when nothing else dated the item): Inventus writes "October 22 -Inventus to showcase ..." over `/s/IVS_PR_2026-10-22-Final.pdf`. Both signs are wanted: a file name's date alone may be a statement's period end, a month and day alone have no year. Most of Inventus's files are not named for their day, so most of its list stays undated. Tests: `core/tests_crawler_lead_date.py`
- Squarespace pages a list by a cursor, `?offset=<the last post's time in milliseconds>` under `rel="next"`, not by a page number (2026-11-24). `_archive_place` reads a 12 to 14 digit `offset` as its own run, numbered down from `SQUARESPACE_CURSOR_TOP` so that an older page has the larger number and the walk never turns back; until then the cursor read as part of another listing's address and the older pages of a Squarespace news list were not followed (Palamina: nothing on file before August 2024; 30 releases to 49). Volta and Inventus, also Squarespace, unchanged in the trial. Tests: `core/tests_crawler_squarespace_cursor.py`
- A page's relative links resolve against its `<base href>`, as a browser resolves them (2026-11-24, `_apply_base_href`, run once on each page's soup before any strategy; log tag `BASE-HREF`). Kobo's `/en/news` declares `<base href="https://www.koboresources.com">` and links each release as `en/news/press-releases/<slug>`: joined to the page's own address that was `/en/en/news/...`, a 404, and with a cached `/news/` that also answers 404 the company had no release on file (75 after `news_url` was set). Only a base on the page's own host, and only links written as a relative path. The same page files 30 pieces of media coverage under `/en/news/news/`: where a section called `news` holds three or more links in a releases directory, the links in its `news` directory are named as not releases for the crawl (`_name_media_siblings`, log tag `MEDIA-SIBLINGS`); Kuya files its releases under `/news/news/` with no releases directory beside them and is untouched. Trial: eleven companies unchanged. Tests: `core/tests_crawler_base_href.py`
- A history crawl reads a page's list to its 600th row, the daily crawl to its 50th (2026-11-25, `ROW_CAP_HISTORY` / `ROW_CAP_DAILY`, chosen on `months > 6`). Troilus keeps every year in one document behind year tabs (240 `a.news-item` rows, 2018 to 2026) and the structured-item reader stopped at the 50th, so its 48-month scrape stored nothing before 2024 (74 releases to 101). Tests: `core/tests_crawler_row_cap.py`
- A company's stored news address can die without anyone noticing: the crawl goes on reading the WordPress API or a guessed page, or reads nothing and logs a quiet day. On 2026-11-25 a plain request of every active company's known address (386) found 16 that no longer answer with a page; Endurance Gold and Faraday Copper had stored nothing since January and Hercules Metals nothing since August 2024. Find the page the home page links, try it with `crawl_news_releases(..., custom_news_url=...)` (stores nothing), set `Company.news_url`, run the 48-month scrape. The scripts are `c:/tmp/decisions/dead_listings_2026_11_25.py` and `set_news_url_2026_11_25.py`. Do not probe a host while the 7 AM crawl is on it: a read-only crawl of Carolina Rush at 07:19 ET met the daily crawl's own turn and the host answered 429
- Two list shapes no reader took, both found on 2026-11-25. Rows an Elementor page builds by hand, a headline text widget, a text widget that is only the date and a "Read More" button to the release at the company's newswire (`_elementor_button_row_items`, log tag `ELEMENTOR-BTN`; Omega Pacific, 38 rows and none on file): the row is the smallest block around the button that holds a date widget and no other release button. And headings linked to a WordPress day permalink on the company's own site, `/2026/10/06/<slug>/`, which is the post and its day (`_day_permalink_items`, log tag `DAY-PERMALINK`, after the other readers so an item one of them dated keeps that date; Carolina Rush shows the date as "06" and "Oct" with no year, and the link pass never considers an address with no "news" in it). Three such rows a page at least, for both. Trials: Omega Pacific 0 dated items to 29, Carolina Rush 0 to 60 in 28 s (171 s before); Epic Gold, Eloro, Juggernaut, Aldebaran, A2 Gold, Argenta and Abitibi unchanged. Tests: `core/tests_crawler_elementor_button_rows.py`, `core/tests_crawler_day_permalinks.py`
- A Squarespace list of PDF buttons may print the year once, as a heading over that year's buttons, and only a month and day on each ("Aug 18 - Inventus Selects SRK ..."; Inventus, 2026-11-25). The Squarespace PDF reader (strategy 5a) took headline and date from the file name alone: `IVS_PR_2026-10-28_Final.pdf` left the title "IVS PR" and was skipped, the link pass refuses a PDF address without "news", "nr", "release" or "press" in it, and so most new releases were never read at all (5 on file of 54 listed). `_lead_rows_under_year_headings` gives each such button the year of the year-only heading it sits under, its day from the button and its headline from the button's text (log tag `YEAR-HEADING`). On a Fluid Engine page a block's place is its grid row (`.fe-block-<id> { grid-area: row/... }` in the page's `<style>`, the desktop rule written second), not its place in the markup: Inventus's "Nov 25" button of 2024 comes before the "2024" heading in the document. A heading alone is not trusted: no button its own file name dates may sit under another year, and a second sign has to name a year (such a button under the same year, or the page's address naming its only year, `/news-2022`). All 54 dates equal the date the PDF opens with, the page's day where the file was named the day before; the five other companies on that reader (BWR, Scout, Almaden, Almadex, Volta) unchanged. Tests: `core/tests_crawler_year_headings.py`
- A Duda site may draw its news list from one of the site's collections after the page has loaded (2026-11-25, `mcp_servers/duda_collection.py`): Cosa's `/news-releases` sends no release in its markup, a widget asks Duda's runtime for the collection "News Releases" and the cards appear about four seconds in, usually after the crawler's browser read has returned (0 items on most crawls; four releases stored on one lucky read in October with the category label glued to the headline; the newest on file ten weeks old). The collection is one plain request on the site's own host, `/rts/collections/public/<SiteAlias>/runtime/collection/<name>/query-data?pageSize=25&pageNumber=N&query=(sortBy:...)`, and answers every release with its date and its page (`page_item_url`). The alias, the collection's name, the field it sorts on and the address a card links to are read from the page's own script, and a page that leaves one unsaid is not read (log tag `DUDA-COLLECTION`; 25 an answer because each carries the releases' whole text, 1.5 MB for 100, against the crawler's 3 MB cap; once a crawl). To find such a source, load the page in Playwright and list its XHR / fetch requests (`c:/tmp/decisions/network_capture_2026_11_25.py`). Trial: Cosa 0 items to 92 dated inside 48 months, the 12 on file matched on the same dates; Churchill, Nicola, Gold X2 and Volta unchanged. Tests: `core/tests_duda_collection.py`
- A list row may give its date as the link and no headline at all, only the release's opening lines (2026-11-25, strategy 4d.7b4, log tag `DATE-LINK-TEASER`): Metals Creek's `/news` (47 pages) writes `<article><p><a href="/november-16-2026">November 16, 2026</a></p><p>Metals Creek Reports Encouraging Visuals ... Thunder Bay Ontario, November 16, 2026 - Metals Creek Resources Corp. (the ...</p></article>`, the headline running into the dateline with nothing between them. No reader took the page; the crawl lived off the three rows of the home page ("11/16/2026 Metals Creek Reports ...", the numeric date glued to the stored headline, two of them stored with day and month swapped, two under the posting day) and only 2026 was on file. `_date_link_teaser_rows` reads address, date and teaser; the headline is on the release's own page, read plainly for rows inside the window (150 a crawl at most), and `headline_on_page` takes a heading only when the teaser opens with it: the longest of the page's headings, neighbouring headings joined (a headline set on two lines), paragraphs that are bold from end to end and the `<title>` past the site's name, less any that carries the row's own date, stops at a comma or has under five words. The `<h1>` alone is not it: on that site it is the page's name, a shorter wording or the teaser's first hundred characters. Check such a reader by what the teaser holds between the headline and the dateline's date: the place alone, or the release's highlight bullets (`c:/tmp/decisions/mek_headline_gaps_2026_11_25.py`; a bold run taken alone had given "Metals Creek Samples 2.3% Antimony" for "... at Careless Cove in Newfoundland"). Trial: Metals Creek 3 dated items to 98 inside 48 months, every row on file matched by address; Almadex, Silver X, Power Metallic, Omega Pacific and Troilus unchanged. Tests: `core/tests_crawler_date_link_teaser.py`
- A page that prints its releases in full (Athena's `/2026`, Newsfile's syndicated text) carries the links of their sentences, each through `api.newsfilecorp.com/redirect/<id>`: "see Company press release dated July 2, 2026", "www.kitco.com/charts/silver". The link pass takes a wire's address for a release and a date in the words for its date, so such sentences were stored as releases (11 rows at Athena, Ore Group, Libra Lithium, Tartisan and EraNova; ten deleted on 2026-11-25, backup `newsfile_redirect_rows-20261125-115841-458665.json`, EraNova 22935 left because it carries a flag). `is_valid_news_url` refuses that address since 2026-11-25; a release's own page on the wire (`/release/<id>/...`) still counts. Before a history scrape, the store dry run shows what would be new by the model's own matching (`c:/tmp/decisions/store_dry_run_2026_11_25.py`): that is where these showed. Since 2026-11-28 a Newsfile company page (`newsfilecorp.com/company/<id>/...`, the issuer's list of releases) is refused the same way: Omega Pacific's site linked its Aug 5 release's "Read More" there, and the row stored the list's excerpts as its text (repointed to `/release/308086`). Tests: `core/tests_crawler_wire_redirects.py`
- A listing may show a short form the site wrote for each release, not its headline (Power Metallic's `/news` cards, 2026-11-25): "Lion extends 25% deeper: 5.70 m @ 14.00% CuEq Rec in hole 26-125" for "Power Metallic Extends Lion 25% Deeper as Power Metallic Intercepts 5.70 Meters of 14.00% CuEqRec¹ in Hole 26-125". Sixteen stored headlines were replaced from the releases' texts on 2026-11-23 and the daily crawl wrote the short forms back over fourteen: a scrape rewrites the title of every unflagged row it returns, so a headline corrected by hand lasts until the next morning unless the crawler reads it right. For the rows of that reader (YEAR-GROUP-ROW) inside the window, when the address's own slug does not spell the card's words (`is_short_form_of_its_address`: under 80% of the slug's words in the title, in order; a slug needs five real words to spell anything), the release page is read plainly and `headline_spelled_by_address` takes the `<h1>` / `<h2>` / `og:title` that the slug does spell. Trial: nine of Power Metallic's 21 rows inside 12 months take their page's headline, no date changed, 34 of 34 matched by address over 48 months. Tests: `core/tests_crawler_spelled_headline.py`. Since 2026-12-03 the store itself keeps a row's headline when the row's stored text states it (`carries_headline`) and does not state the one the crawl now gives (`NewsRelease.keeps_headline`, called by `upsert_from_scrape`, log `[NEWS STORE] R<id> keeps`): a short form, a second headline a site links to the same PDF (Laurion's Vass engagement over Jan12.pdf) or a hand-corrected headline is no longer rewritten; a crawl's headline the text does state (glue taken off) still replaces it, and a row without a text is the crawl's as before. Crawl trial of 32 companies' daily crawl (17 named for their headline history, 15 at random; `c:/tmp/decisions/store_guard_trial_2026_12_03.py`): 142 dated items matched stored rows and none would take another headline (four flagged rows would, and are left alone either way), so the guard fires rarely. Tests: `core/tests_store_keeps_headline.py`. Headlines a listing cuts off with an ellipsis ("... Gross Proceeds of $4...", 194 rows that evening: Nord Precious Metals 75, Kuya 26, NiCan 25, Gunnison 18, Heliostar 15): the store keeps a whole headline against its cut-off form (`news_bodies.is_cut_off_form`, text or not), and a stored text completes a cut-off one before it is chunked (`whole_headline`, called by the fetch and the paste: the text's line that opens with the cut words, only when the next line opens the release, i.e. a blank line, a date, the listing, a distribution legend, a bullet or "NR-"; a subtitle line reads like more headline, and a PDF breaks headlines across lines, so those are left). Replayed over the 194: 144 completed, every one read. Tests: `core/tests_cut_off_headlines.py`
- A row's own button is not a second headline (2026-11-25). `_row_date` takes a block for a row only while no second headline sits in it, and any other link of fifteen characters counted as one: EraNova's newest release carries "Click here to watch webcast replay" beside its headline, so it alone on the page came back undated and was never stored. `_reads_as_headline`: words of twenty characters or more count only if `is_valid_news_title` passes them; shorter ones count as before. EraNova had one row on file, a link inside a release's text: its cached `/news/all` gives only images and the list is `/news/press-releases/2026` (set as `news_url`; the newer year is asked first in January). Trial: EraNova 52 dated items to 56 of 56; sixteen other companies unchanged. Tests: `core/tests_crawler_row_buttons.py`
- A site drawn in the browser by its own script may hold no release when the crawler's read returns (2026-11-25). Rocky Shore's (React, built with Lovable, on Vercel) sends every address the same 542-character page; its script then asks `rsg.investorspace.app/api/press_releases` for the list, and the crawler's read, which does not wait, came back with the page frame and no release: 0 items from every page, nothing stored after 2026-01-13. A known page (`news_url` or the cached address) that listed no dated release at any date, inside the window or before it, is now read once more, at the page's load event plus `LATE_LIST_DELAY_S` (4 s), before any guessed page (log tag `LATE-LIST`; a quiet company's page still lists older releases and is not read again). Not `wait_until="networkidle"`: Mayfair's cached page never goes quiet and that read failed at its 30 s timeout; with the delay it gave its five releases in 6 s and the sweep ended there. The cards, Rocky Shore's and Adyton's (also Lovable; its cached `/en/investors/news` now redirects to `/investors`, the list is `/news`), are a date (Rocky Shore's followed by "at 7:00 AM EDT", which `parse_date_standalone` does not read), an unlinked `<h3>` and a "Read Full Release" button in plain `<div>`s, which no reader took: `_button_card_items` (strategy 4d.7c3, log tag `BUTTON-CARD`). Rocky Shore files each release under its day and reuses headlines (`/news/2025-09-02/<slug>`, `/news/2026-02-20/<slug>`, `/news/2026-09-25/<slug>`): both slug de-duplications keep two addresses whose paths name different days (`_paths_name_other_days`); 9 of its 72 releases inside 48 months had been dropped as copies. Adyton's site takes its releases from Newsfile, whose company feed (`feeds.newsfilecorp.com/company/7416`) holds the newest 10 and does not page; its releases of 2026-01-21 to 2026-07-08 are on Newsfile's company page only. Trial: Rocky Shore 0 items to 72 of 72 inside 48 months (with `news_url` `/news`), Adyton 0 dated to 21 from `/news`; 31 other companies (the button readers, known pages with nothing new in 120 days, releases under day directories) no date changed and no item lost. Tests: `core/tests_crawler_button_cards.py`
- A `.news-link` row (strategy 4f, log tag `NEWS-LINK`) is dated by its own text, and by its parent's only when the parent holds no other row (2026-11-26, `_news_link_date`): Golconda's home page keeps three rows in one `#news-items`, and the parent's first date put its Q2 results of August 28 a second time under Nov 19 (28926, deleted). A trailing "READ MORE >>" comes off a headline too (`_TRAILING_LINK_RE` took one arrow; Kuya's three of that morning trimmed, backup `golconda_kuya_fix-20261126-123900-434180.json`). Tests: `core/tests_crawler_news_link_rows.py`, `TrailingReadMoreTests` in `core/tests_crawler_ambiguous_cutoff.py`
- A news list QuoteMedia's widget draws after the page loads is read from QuoteMedia itself (2026-11-29, `mcp_servers/quotemedia_news.py`, log tag `QMOD-NEWS`): Hercules' `/news/` and First Canadian Graphite's `/investor-info/news/` send no release in their markup, and Hercules had nothing on file after August 2024. The reader takes the widget's settings from the page (webmaster id, tool, symbol, language, newswires, the story page's address), asks a token (POST `.../authenticate/dataTool/v0/<wmid>/<sha256 of the tool's name>`) and then `getHeadlines.json`, newest first, an older page only while the window lasts, in the page's own language only. Each item is stored at its story page on the company's site (`qmodStoryID` and `storyID` are id parameters, so each keeps its own slug); a relative story address resolves against the page as a directory (FCG's `details-news?qmodStoryID=`). The regulator's halt and resumption notices in the feed are dropped (`HALT_RE`: "IIROC Trading Halt", "CIRO Trading Resumption", "Canadian Investment Regulatory Organization Trade Resumption"). A story page sends menus and an empty widget, so the body fetch's `page` source asks QuoteMedia for the story (`_quotemedia_story_text` in `core/news_bodies.py`: a "FullNewsStory" token kept ten minutes, then `getStory.json`) when the markup does not read like a release: Hercules' rows went from 189 to 8,277-10,581 characters. Trial: Hercules 35 to 109 dated items over 48 months, FCG 7 to 31. The feed also carries other issuers' articles that merely tag the company (Hercules': GoldHaven's exploration piece, a market report, two sector round-ups; FCG's: a conference line-up). Since 2026-11-30 an item whose `topic` names another issuer's listing (Frankfurt lines aside: a junior's own changes code) is left out, and its story address named as not a release, unless its headline names the company as the feed's own releases open ("hercules metals", "bald eagle": a joint release carries both listings); a feed where such items are the majority is read whole (`split_other_issuers`). Trial over 48 months: Hercules lost exactly those four, FCG nothing. Tests: `core/tests_quotemedia_news.py`
- A Q4 site's press-release list is read from the site's own feed (2026-11-30, `mcp_servers/q4_press_releases.py`, log tag `Q4-FEED`): `{origin}/feed/PressRelease.svc/GetPressReleaseList` (all categories, pages of 50) gives each release's date, headline and its own page (`LinkToDetailPage`). Discovery Mining's old domain now redirects to dsvmining.com, whose list Q4's script draws after the page loads: the rendered-list reader (strategy 4d.12) had taken each item's PDF on q4cdn as its address and its headline wrapped as `(Headline)"(opens in new window)`, and missed the newest. Blog posts in the same feed (`/dsv-tv-blog/`; `Category` is empty on both) are left out by their page's path, and each release's PDF (`DocumentPath`) is named as not a release. Asked once a crawl, on any page whose files come from q4cdn.com. Cloudflare in front of dsvmining.com answers the droplet 429 after a burst (two crawls back to back): trial one crawl at a time there. Trial: Discovery 28 dated releases, all on file (14 by address, 8 the same release under an older address, 6 by headline), none new; Western Exploration unchanged. Discovery's `website` and `news_url` moved to dsvmining.com that day. Tests: `core/tests_q4_press_releases.py`. Since 2026-12-01 (`_name_q4_pdfs`, log tag `Q4-PDF`) the PDF of every Q4 `.module_item` that also links its own page is named as not a release before any reader runs, whatever the feed answers: the PDF rows came from the link readers taking the list's "Download PDF" buttons, not from 4d.12, which skipped the list (no `.module_date-text` there) and read only the home page's three items. 4d.12 now also reads the list's layout (the date in `.module_headline-text`, the headline in its `.module_date-time` span, the address the item's "Read more" page) and takes headlines without their `.sr-only` text. And a `YYYY-MM-DD` run in an address with a year right after it is not a date (`_URL_FULL_DATE_RE`): Q4 appends the posting time to a slug that would collide (`...-in-Q4-2025-02-19-2026-12-00-AM/default.aspx`), and the year reconciler read 2025-02-19 there and put two of Discovery's 2026 releases a year back, out of a 12-month crawl. Trial on 11 companies: no date changed, Discovery gained its two, with the feed refused 30 items at their own pages and no PDF. Tests: `core/tests_crawler_q4_list.py`
- A company whose own site the crawler cannot read can be read from ASX's announcements feed (2026-11-29, `mcp_servers/asx_announcements.py`, log tag `ASX-FEED`): set `news_url` to `https://asx.api.markitdigital.com/asx-research/1.0/companies/<code>/announcements` and the crawl reads the feed and nothing else. It gives the newest five whatever is asked (count, page and the markets search were tried): it keeps a company current and recovers no history. Each announcement is stored at the PDF address ASX's own site links (the file endpoint with its public token), dated on Sydney's calendar. Jindalee 347 (its InvestorHub site sits behind Vercel's challenge), Zeus 454 and Nex Metals 191 read it. A media page under any `-in-the-news/` path is not a release (`is_non_release_path`; it named `/brw-in-the-news/` only until then): FCG's 7 interviews and Nuvau's 22 articles had been stored as releases. Since 2026-11-29 (later the same day) ASX's own forms are not stored from the feed or from any list of ASX announcements (`asx_announcements.is_form`: substantial holder and director's interest notices, quotation, cessation, unquoted securities, a proposed issue, the statement of CDIs, buy-back and cleansing notices, Appendix 2A/3B/3C/3G/3H/3X/3Y/3Z/4G, and anything the feed types `SECURITY HOLDER DETAILS`); a placement, its closing, a meeting's results and the quarterlies stay. Since 2026-12-02 (the owner's word) also the register's distribution schedule and top-20 holders statement, the constitution (articles of incorporation, a replacement constitution; not "Constitutional Court"), and a form behind an ASX code ("SX2 - Becoming a substantial holder", "ARI-Becoming ..."), which the rule had read past; replayed over the 27,099 headlines on file it took 8 more and dropped none. Since
  2026-12-06 (the owner's word) the meeting papers too: a notice of meeting
  (annual, general, extraordinary, special, an addendum or amendment, a notice
  of access), a form of proxy or voting instruction form, a pro forma balance
  sheet, Form 604 and the notice of an initial substantial holder; the Investi
  widget reader applies the rule (it applied none). Annual and half-year reports
  stay, and so do a meeting's results; a deck lodged as an announcement
  (`DECK_TITLE_RE`: "Investor Presentation", "Corporate Presentation - March
  2026", any title of nine words or fewer with the word) is a form too, the owner's
  word that afternoon (decks have `company_decks`).
  Every row of that kind already stored at the companies that file ASX or AIM
  forms (47 meeting papers, then 548 older forms and decks; 3 tied to a
  financing flag or round left) was marked "not a release" in place (`news_bodies.reject_by_hand`). Since
  2026-12-09 the rule holds whichever strategy reads the link: `_add_news_item` refuses a form at an ASX
  announcement's address (`asx_announcements.is_announcement_url`: Investi's PDFs, ASX's file endpoint, an
  IRM newsroom's PDFs, ASX's asxpdf archive), after the link pass stored Mithril's and Waratah's forms from
  the Investi widget's own PDFs; and (the owner's word) ASX's trading notices, a trading halt or voluntary
  suspension, its request, a suspension from and a reinstatement to quotation, are forms; since 2026-12-11 (the owner's word) so is the notification of a consolidation or split (Appendix 3A.3: "Consolidation/Split - MTH", "Update - Consolidation/Split - BAT"; the three on file, Mithril's and Waratah's, marked not a release in place; the consolidation is still read from the kept title, `share_terms.unrecorded_consolidation_releases` reading every row), and an update of any listed form is that form ("Update - Proposed issue of securities - MTH"; the same day, the owner's word; AuMEGA R16226 and Mithril R6625 marked not a release in place). Tests: `core/tests_asx_announcements.py`
- An announcements list IRM's newsroom script draws is read on IRM's host (2026-11-29, `mcp_servers/irm_newsroom.py`, log tag `IRM-LIST`): Southern Cross Gold's `/investor/announcements` carries only `<div data-newsroomurl="https://SXG.live.irmau.com/ShowListPage.aspx?CategoryID=674">`, and nothing of the company was on file. The list is plain HTML at `ShowListPageXml.aspx?CategoryID=<id>&year=<YYYY>&Page=<n>` (ten rows a page, newest first; `div.list-item` with `.list-date` and the `.list-title` link to the PDF), read from the current year back to the window's first, a page only while the one before ended inside the window, 40 pages a crawl at most (the home page names two more lists, one the same announcements three a page). ASX's forms among them are named as not releases. Trial: Southern Cross Gold 0 to 151 dated over 48 months (back to 2023-01-23), every PDF's text reads as a release. Tests: `core/tests_irm_newsroom.py`
- A ProcessWire site's `<news-list>` component draws every release from `/webapi/news/list/` on the site's own host (2026-11-29, `mcp_servers/webapi_news.py`, log tag `WEBAPI-NEWS`): Altiplano Metals' older pages (/news/2025/, /news/page2) draw the same newest ten whatever their address names, so the archive walk read twenty. The answer holds every release (213, back to 2017, 78 KB, `publishFrom` "November 23, 2026"). In the browser's copy Vue has replaced the element, so `<body data-template="news-list">` is the sign as well (the first trial read nothing for that reason). Trial: Altiplano 20 to 79 dated over 48 months (back to 2022-12-29). Tests: `core/tests_webapi_news.py`. The body template alone is the agency's ProcessWire template name, on sites whose list the server sends whole: seventeen (Viva Gold, Velocity, Faraday, Aftermath ...) answered the probe 404 every morning. Since 2026-12-01 the template counts only in a history crawl (over six months, `template_counts`); the `<news-list>` element itself counts in every crawl. Altiplano's daily crawl reads the same ten from its rendered list without the API
- A Next.js payload's records may give their address as `url` with no `slug` (2026-11-29, Nex Metals' "AnnouncementTable": 80 ASX announcements, each a PDF under `/documents/asx/`, type under `category`): `next_flight.news_records` reads them in a second pass, images and records without a date left out, and ASX forms in a list typed as ASX announcements are named as not releases. Trial: Nex 0 to 65 dated over 48 months; Nicola, Westward, Churchill, Avino and Coyote unchanged, and the survey of 374 listings found no other page whose records changed. Nex's own list runs about seven weeks behind ASX, so its `news_url` stays the ASX feed. Tests: `AnnouncementTableTests` in `core/tests_next_flight.py`. A third shape since 2026-12-03 (`_id_records`): records with a number, a headline and a `publish_date` and no address (`{"id": 166167, "title", "publish_date": "2026-10-28T10:00:00+00:00", "summary"}`). Copper Fox's rebuilt site hands its list every release since 2019 that way (193 records) and shows the current year's cards, the other years behind buttons, so nothing of 2023 or early 2024 was on file. A number becomes an address the way the page's own links show: three or more of the records must be linked in the markup as one prefix and their number (`/news/166167`), and none under a second prefix. An instant with an offset is read as its Toronto day (the cards print the UTC day; the Toronto day is the dateline's in 190 of the 191 summaries that give one). Trial: 3 months unchanged (4 items); 48 months 26 dated items to 106, the 43 on file at the same addresses, dates and headlines, 63 new. Tests: `NumberedRecordTests`
- The Strapi reader (strategy STRAPI-API, `_strapi_news_items`) takes an item's address from `slug`, `Slug` or `unique` and asks `/api/news?pagination[pageSize]=100&pagination[page]=N` to the answer's `pageCount` (2026-11-29): Q-Gold names its UID `unique`, so every item had been skipped and the crawl saw the three its page draws, and the API answers 25 unless asked, in no date order. An item with no UID is still left out rather than given an address made from its title: 17 Q-Gold rows of February and April 2026 carried such a cut-off address, which the site answers with an empty app shell (none had text). Only Q-Gold's site answers the probe (the daily crawl's logs, 2026-11-21 to 29). Trial: Q-Gold 3 to 51 dated over 48 months. Tests: `core/tests_crawler_strapi.py`
- An Elementor loop item may hold its date in a text widget of its own (2026-11-29, strategy 5b-ELEMENTOR, `_elementor_widget_date`): Blue Lagoon's rows are a text-editor widget "Sep 8, 2026", a heading widget and a "PDF" button, and the loop reader took dates from a second heading or a `<time>` only, so every row was undated. A dated item replaces an undated one at the same address, and on 2026-11-13 a link that dated the Sep 8 PDF from its own words ("Blue Lagoon news release dated September 8, 2026") became release 21208's headline. A text widget whose whole text (30 characters at most) is one date now dates the row; two widgets with different dates say nothing. A dated PDF then merges with the WordPress post of the same headline and date, and rows older than the window drop out where they had come back undated (Searchlight's 126). Trial: 19 companies over 12 months, no date changed (Blue Lagoon's and Searchlight's PDFs gained theirs); a deployed-then-edited crawl of one site can trip its rate limit (Apollo Silver and American Lithium answered 429 to the second run, and were unchanged run alone). Tests: `core/tests_crawler_elementor_loop_dates.py`
- A listing's relative links resolve against the address the page was served from, not the one asked for (2026-11-30, `_apply_final_address`, log tag `FINAL-ADDRESS`, run after `_apply_base_href` on the same soup, from crawl4ai's `redirected_url`). 27 known listings redirect to another path (`/news` to `/news/`, Skyharbour's `/news` to `/news-media/news/`) and link each release as a bare slug: the crawler stored `/<slug>` where a browser goes to `/news/<slug>`. That stored form answered 404 at 17 companies (Aztec, Silverco, Kenorland, Emerita, Standard Uranium, Tectonic, White Gold ...), the site's news page with a 200 at Troilus, the release itself at six (Osisko Gold, 1911 Gold, Fortune, Trident, GoldMining, Tiernan). The daily crawl's upsert moved rows the body fetch had repointed back onto the dead form. The requested host is kept (a www-to-bare redirect changes no address); a redirect to another site, or a page with `<base>`, is left. Then readable, Skyharbour's rows (month and day only, each year in a tab, `<div id="tab-2026" data-id="2026" data-title="2026">`) read as this year's: 235 releases of 2002 to 2025 inside six months. `_apply_year_tabs` (log tag `YEAR-TAB`) writes the tab's year into a date element (a class holding "date", or `<time>`) whose whole text is a month and day; a tab is known by `data-year`, an id `tab-YYYY` / `year-YYYY`, or two of id, `data-id`, `data-title`, `data-tab` naming the same year (a lone `data-id="2026"` may be a post's number). Of 404 listings read that day only Skyharbour's and Relevant Gold's have such tabs; a stored row's date is create-only, so the misreading reached no row on file there. Trial on 36 companies (`c:/tmp/decisions/final_address_trial_2026_11_30.py`): no item lost, no date changed, no address moved but to the served path. Tests: `core/tests_crawler_final_address.py`, `core/tests_crawler_year_tabs.py`
- Three readers from the 2026-12-02 newswire check (W2), where a wire listed releases the company's own site carried and the crawl missed. A button card's date may sit beside the block that holds the heading (`_button_card_items`, `CARD_DATE_CLIMB`): Homeland Nickel's rows are `<span class="post_date">` next to `<div class="post_content">` with the `<h2>` and a "Read article" button to the PDF, and the link pass took "Read article" for every headline (nothing stored after 2026-08-27). A Wix rich-text block may link its date ("26.10.2026", to GlobeNewswire) and its headline (to the company's PDF under `/_files/ugd/`) to different places (`_wix_date_link_rows`, log tag `WIX-DATELINK`; Goldera, none of its 2026 releases on file); numeric dates take day/month order from the page's unambiguous rows. An RNS list drawn by irtools' news widget is read from its JSON (`mcp_servers/irtools_rns.py`, log tag `IRTOOLS-RNS`): the iframe `irtools.co.uk/tools/news/<uuid>` asks `irtools.co.uk/tools/rns/<uuid>` for every announcement (Orosur: 566), each stored at its PDF on `cdn.irtools.co.uk`; the regulator's forms (holdings in company, TR-1, total voting rights, block listing, director and PDMR dealings) are left out by analogy with ASX's. Orosur's releases came from a BrighterIR list until 2026-05-13 and nothing after; its `news_url` is the "Regulatory News & Alerts" page. Trinity One Metals publishes as Trinity Silver on trinitysilvercorp.com (`/news-media`, read by the existing Squarespace reader). Trial on nine companies over 12 months (`c:/tmp/decisions/w2_trial_2026_12_02.py`): no date changed; Homeland 9 to 21 items, Goldera 2 to 5, Orosur 4 to 19; Rocky Shore and Adyton (button cards), Greenheart (Wix rich text), Trinity, 1911 Gold and West Red Lake unchanged. Tests: `core/tests_crawler_button_cards.py`, `core/tests_crawler_wix_date_links.py`, `core/tests_irtools_rns.py`. A headline that opens "Video" and a separator (":", "-", "–", "|") is not a release (`is_video_title`, checked in `_add_news_item`, 2026-12-02): Trinity's list carries "Video: ..." posts, and four company video clips were on file (removed with a backup); no stored headline had "video" anywhere else. Tests: `core/tests_crawler_video_titles.py`. A newsletter's address is not a release's either (2026-12-04, a `newsletter(s)` path segment or slug word in `NON_RELEASE_PATH_PATTERNS`): Bold Ventures files a monthly "Investor's Brief" under `/newsletter/`, NexGold and Generation Mining name the newsletter in the slug; of the 26,986 rows on file the 7 whose address names one were all newsletters, or Gold Newsletter's interview at Nicola. Trial over 12 months beside the deployed crawler (`c:/tmp/decisions/newsletter_trial_2026_12_04.py`): Bold Ventures lost its 8 newsletters and Generation Mining its one, no date changed; NexGold, Nicola, Abitibi, Brixton and Fortune Bay unchanged. Tests: `core/tests_crawler_newsletters.py`
- Headlines, 2026-12-02 evening. `clean_news_title` took any title with more than two slashes for a URL and put its title-cased slug in its place, so three "g/t" grades lost their decimals and slashes ("Intersects 561 Gt Au Over 4115 M", Tectonic #22628) and the daily crawl wrote that back every morning; a title is a path now only when it starts with http or one word of it holds three slashes (`_looks_like_path`, 15f524a7). Strategy 4i (PDF-LIST) took a wordless PDF link's nearest `<div>` or `<td>` wherever it was, and SEGO's sidebar row was stored as the search box and the whole sidebar run together; `_pdf_row_title` takes the row's other link to the same file with words, else the nearest `<div>` / `<td>` inside the row, else the row's text. The store (`NewsRelease.upsert_from_scrape`) turns a whole written-out HTML entity into its character and drops tags from a headline (`unescape_headline`: "Anz&aacute;", "<strong>DLP ...</strong>"; "R&D" and "grades <0.5 g/t" stay; f557365b, 8d103c34). The same-headline match (`match_same_headline`, 3 days) also matches a headline that opens with the company's own name (name, legal name, former names, legal forms, then a separator) against the same words without it (`news_title_keys`, `strip_company_prefix`, 5c2c7023): Orosur's BrighterIR rows read "Orosur Mining Inc - ...", its irtools rows do not; address matching, the merge command and the crawl-health check keep the plain key. A German twin of a release is not stored, as a French one is not (`news_language.is_german_title`; `is_not_english_title` is what the store, the scrape tasks and the news guard ask; 42920de1). Tests: `core/tests_crawler_malformed_titles.py`, `core/tests_headline_entities.py`, `core/tests_store_company_prefix.py`, `core/tests_german_titles.py`
- Three crawler rules, 2026-12-03. A bare `>` closing a headline is a link arrow (`_TRAILING_LINK_RE`): Andina Copper's list ends every headline with one, glued or after a space, and all 57 of its rows carried it (no other stored headline ended in `>`). A dead link is tried under the listing it was read from (`_retry_dead_links_under_listing`, log tag `DEAD-LINK`, at the end of `crawl_news_releases`): Amerigo's `/investors/news/` links its three newest releases as `/news/<slug>` (404 in every form) and again relative to the page (`/investors/news/<slug>`, the release); the slug de-duplication kept the first, and the store moved the rows back onto it every morning after a hand repoint. Only an item on the listing's host whose directory is a shorter tail of the listing's path is checked (`_dropped_prefix_candidate`; never one at the site's root), at most `DEAD_LINK_CHECKS_MAX` (6) a crawl, one request when the link answers, two when it is dead; the candidate must answer 200 and name four in five of the headline's words. Three companies had the shape on 2026-12-03 (Amerigo; Sterling Metals and Westhaven, whose short forms answer 200 and stay). A WordPress post filed only under commentary categories is not a release (log tag `WP-COMMENTARY`): podcast, briefing, interview, webinar, webcast, Proactive, Crux, "in the news", media coverage, commentary (`_COMMENTARY_CATEGORY_RE`). The REST reader names a post's categories with one request (`_wp_commentary_categories`, only when the posts name two or more) and leaves such posts out; on every page read, an `<article>` whose categories (its `category-<slug>` classes, or its `rel="category tag"` links to `/category/<slug>/`, as Purepoint's Penci theme writes them) are all commentary has its links named as not releases (`_name_wp_commentary`), which is how Purepoint's weekly "Uranium Spotlight Podcast", its briefings and reposted interviews came in (WP-ENTRY, from its `/2026` year archive; 69 of its newest 100 posts). "Video", "Media" and "Blog" are not in the rule: the survey of the 93 WordPress APIs the crawl reads found Peruvian Metals' 2022 production releases, a Waratah acquisition and an Appia drill programme filed under "Videos" alone (`c:/tmp/decisions/wp_commentary_survey_2026_12_03.py`). Tests: `TrailingReadMoreTests` in `core/tests_crawler_ambiguous_cutoff.py`, `core/tests_crawler_dead_links.py`, `core/tests_crawler_wp_commentary.py`. The same day `core/news_language.py` learnt "intercepte", "interceptent", "mètre" and "jusqu": Niobay's "NioBay intercepte jusqu’à 1,03 % sur 1 mètre ..." was stored beside its English release (deleted); replayed over the 25,720 distinct headlines on file, only that one changed verdict
- An anchor built as a card with no heading tag gives its headline from its one long block (2026-12-03, `card_headline` in `website_crawler.py`, used by the link pass for the title only; the date is still read from the anchor's whole text). Karus Mining's featured card is one `<a>` holding a label span ("Latest · December 2, 2026"), the headline in a `<p>` and a button span ("Read release"); `link_headline` joined all three and the release was stored as "Latest · December 2, 2026Karus Hits ... ProjectRead release". Taken only when the anchor has no heading and no words of its own, and exactly one block is a headline's length (25 characters) while every other is a label's (40 at most and under half the long one); a long block built of blocks is looked into the same way (Strikepoint: headline and "Read the release" in one div), and a card with an excerpt beside its headline is left alone (Coyote Copper). Survey of every active company's known listing, one plain request each: the same glue at nine other sites (Radius Gold's "... View", Getchell's "Read more", Avino's "Arrow Right", Nevada King's "10 / 27 / 2026 ..." prefixes, Pacific Ridge's date tails, Strikepoint's "...Corporate"), which is where several of the same-day twins deleted that day came from: a glued headline does not match the clean one. Tests: `core/tests_crawler_card_headline.py`. The same afternoon `link_headline` stopped taking strings `get_text()` does not count (a comment, the text of a `<style>`, `<script>` or `<template>`) and anything inside an `<svg>`: Copper Quest's "Download PDF" buttons hold an SVG icon with a `<style>`, and each release's PDF was stored as a second row under ".cls-1 { fill: #fff; } .cls-2 { fill: #322d33; } Download News Release" (five deleted that morning; what is left, "Download PDF", is link furniture and dropped). Survey of 369 known listings (58,015 anchors): the link pass's outcome changed at BULGOLD alone, whose row anchors hold a commented-out excerpt and now come under the pass's 300 characters; its 12-month crawl was unchanged (80 items, no date moved), Copper Quest's lost exactly the CSS-titled PDF. The anchor's parts are still joined with no separator: `strip_title_furniture`'s glued forms ("FinancingCoyote Copper ...") depend on it. Tests: `core/tests_crawler_link_headline.py`
- A WordPress post published again under a `-N` slug is not another release (2026-12-03, `_wp_repost_copies` in `website_crawler.py`, log tag `WP-REPOST`): within one REST API list, posts with the same headline and the same body text (tags and entities aside, `WP_REPOST_MIN_CHARS` 200 at least) are one release, and the earliest-posted is kept; the others are named as not releases for the crawl. NexGold's site republished five releases 13 to 14 times each (July-August 2026; 71 of its API's newest 100 posts), and the daily crawl had stored eleven of the copies as they appeared, each a week or more after the last (deleted that day: `merge_duplicate_releases` for eight, a script for the three behind #463). NexGold's crawl does not read its API today (its listing gives the originals); a survey of the 93 APIs the daily crawl reads (`c:/tmp/decisions/wp_repost_survey_2026_12_03.py`) found 10 reposts at 8 other sites, all verbatim (Thunder Gold, Graycliff, Peruvian Metals and Puma had theirs stored twice; deleted, backup `wp_repost_rows-20261203-100630-970406.json`). A reused headline over another body stays (NexGold's own 'Announces Equity Grants' of four dates, Thunder Gold's three placements). `merge_duplicate_releases` matches by headline and date window only and keeps by its own rules (it would have kept Thunder Gold's later copy and paired Peruvian's August and November warrant extensions): read the texts before applying it with a wide `--days`. Tests: `core/tests_crawler_wp_reposts.py`

### Date Parsing

- Strip ordinal suffixes (st/nd/rd/th) early in `parse_date_standalone()`
- A short month with a slash before the year ("Nov. 09/ 2026", C3 Metals' links) is read by the link-text and the date-only parsers since 2026-11-29 (b254e769); they knew a full month with a comma, and a full month with a slash ("January 22 / 2026", GoldMining), so every C3 release after January was read undated and none stored. Tests: `core/tests_crawler_slash_dates.py`
- For ambiguous DD.MM vs MM.DD: check sibling dates on same page for context
- Regex with single-letter groups like `(M)?` need negative lookahead `(?![a-zA-Z])`
- A stored year its own dateline puts in another year is flagged since 2026-11-28 (`core/release_date_flags.py`, `ReleaseDateFlag`, migration 0148): after every stored body, when the stored date and the dateline (`news_bodies.text_dateline`) fall on the same day of the year (within 3 days) in different years, a flag opens for a person; Django admin "Release date flags" sets the date to the dateline (and drops the company's cached pages) or dismisses it. Nothing changes a date by itself. `manage.py flag_release_dates [--company ID] [--apply]` lists, and flags, the releases on file (67 at 47 companies on 2026-11-28)
- A listing dates a release by the day the site posted it, often a day or a week after the wire (Andina's addresses end in the posting time, `...-2026-02-17-030002` for a release datelined February 16; NexGold's site posted GlobeNewswire's release of March 25 on the 31st). Since 2026-12-03 (`news_bodies.set_off_dateline`, `dateline_correction`, `align_to_dateline`, log tag `[DATELINE]`) the first stored text of a row the crawl made in the last 7 days, dated by its listing (created within 3 days of its date), moves the row to its dateline when that is 1 to 7 days earlier, before the chunks are made. The dateline must be written as one: the opening's first date (a date the release refers back to aside; a first date equal to the stored one, a posting stamp printed over the release, lets the next be read) followed by a dash, slash, bar or wire name, or in brackets ("(February 27, 2026)", "--(Newsfile Corp. - December 2, 2026)"). `text_dateline` alone is not enough to change a date: it takes GoGold's quarter end, Azimut's meeting day and Prospector's "news releases dated ... August 28, 2026 (the". ASX rows keep Sydney's day; a row whose company has the same headline on the dateline keeps its date (a copy). Backfilled that day for the 62 rows on file it would have moved (48 by one day; backup `dateline_backfill-20261203-094344-163234.json`, `c:/tmp/decisions/dateline_backfill_2026_12_03.py`). History rows (made long after their date) are not touched: 185 more sit 2 to 14 days after a dateline `text_dateline` reads, many of them that reader's misreadings. Tests: `core/tests_release_dateline.py`
- A release's news chunks carry a copy of its date, headline, address and company (`NewsChunk.source_date` / `source_title` / `source_url` / `company`, the Chroma `date` / `title` / `url` / `company` metadata), written when they are made, and the headline again inside the embedded text (the `Title:` line before the first chunk). Socrates quotes a passage's date, headline and link from them. Since 2026-11-30 (`core/news_chunk_dates.py`) a change to any of them follows: a date is re-dated in place (`sync_chunk_dates`, Chroma first, then Postgres); a headline, address or company has the chunks rebuilt from the stored text (`refresh_chunk_sources`, through `_process_news_item` with `existing_text`; nothing fetched; the row's `body_status` and `body_checked_at` kept), but only where every chunk's text is in the stored text and the address is the same or the stored text states the headline near its top (`carries_headline`). Otherwise the release is listed for a fresh read, never rebuilt: a moved release whose text may be the old page's (Banyan 9173's chunks came from a /2025/ page), or a stored text replaced since the chunks were made. Callers: the release admin's edit of any of the four and the flag's "set to the dateline" action (`sync_after_commit`, after the commit; the admin is told what is left), `repair_release_titles_dates`, `resync_company_releases` and its `--url-only`, `repair_release_urls --recrawl` (`sync_chunks`), and the daily crawl: when `NewsRelease.upsert_from_scrape` gives a row with chunks another headline or address, `queue_refresh` sends `tasks_news_bodies.refresh_chunk_sources_task` to the scrape queue five minutes on. A one-off script's `.update()` reaches none of them: run `manage.py sync_news_chunk_dates [--release ID] [--apply] [--limit N]` (dry run by default, as the service user; it lists what it rebuilds, what wants a fresh read, and the dates, and backs up the chunk rows it replaces) after it. Until 2026-11-30 the seven releases re-dated on 2026-11-29 kept their old date on all 30 chunks, and 1,089 releases had chunks under another headline (482) or address (615)
- A listing that prints no year gets the most recent such day (`infer_year_for_month_day`). Right for the daily crawl; a history crawl reads releases of 2022 to 2024 the same way, and they are stored as this year's or last year's: 66 rows on 2026-11-25, Targa 38 and Kuya 18 of them, each with the true year in the dateline of its own text ("Vancouver, British Columbia (October 26, 2023)" under 2026-10-26). `c:/tmp/decisions/wrong_year_repair_2026_11_25.py` corrected 54 (backup `wrong_year_dates-20261125-122931-545497.json`) and is the scan to run after a history scrape of such a listing. A dateline is not always right either: the new year's typo. Nuvau's release of January 2026 is datelined "January 29, 2025", and Golconda's "Reviews 2022: A Transformative Year" (January 2023) "January 11, 2022". So the script corrects only a stored date that is exactly what the inference gives on the day the row was created, with an earlier dateline, leaving a January or February dateline one year back (a wire's dateline is typed by the issuer too: Sixty North's "(Newsfile Corp. – January 13, 2025)" opens the January 2026 announcement of a round that closed on 2026-01-27); or a dateline later than the stored date and within a week before the row was created. A file's own folder and name can settle a case the text cannot (Yukon Metals: `News/2026/26-03-02-...pdf`, datelined "March 2, 2025"). A row whose stored year is neither is a listing that printed one year and a text that prints another: read, not corrected. Flagged rows are left to the owner

### Deployment & Operations

- Always restart Celery after deploying — worker keeps OLD code in memory
- **Gunicorn is managed by systemd** — NEVER `pkill -f gunicorn` + `gunicorn --daemon`. This creates duplicate processes (systemd has `Restart=always`). Use `systemctl reload gunicorn` for code deploys (zero-downtime HUP via `ExecReload`, workers re-import new code); use `systemctl restart gunicorn` only when the master must restart (changed `ExecStart`/env). Reload depends on no `--preload` in `ExecStart`
- When splitting/refactoring Python files, verify ALL runtime imports are present — `import` at module level in the original file may not carry to split files, causing 500s only on code paths that hit the missing name
- Check if batch is already running before triggering manual scrapes (distributed lock exists)
- `company_scraper.py` has its OWN news extraction separate from `website_crawler.py` — fixes must go to the correct file
- `crawl4ai` has `page_timeout=60000` default — slow sites cause 60s blocks per URL pattern
- Skip content processing during daily scrapes (only during onboarding) to avoid 500s+ per company

### Code Quality Rules

- Investigate root cause before coding fixes
- Read actual code/data/database before making claims
- Test performance impact before deploying scheduled task changes
- Never use sed hacks on server files — use proper tools
- For optional string fields: use `blank=True, default=''` (NOT `null=True`)
- The sticky header's containing block is its parent element. A client
  component that renders `SiteHeader` inside its own outer `<div>`, on a
  route that renders more after that component (a server-rendered index or
  facts block, a layout's list), loses the header from the screen where the
  div ends: on 2026-12-03 /companies (6,229px of 8,734), the company profile,
  /open-financings, /closed-financings, /properties and the glossary's three
  routes. Those wrappers are `className="contents"` now; keep a new one the
  same, or put the header straight under the page's fragment as /news does.
  The tab bar on the profile is meant to leave with its tab section. A
  `contents` wrapper has no box, so such a route renders
  `<RouteScrollTarget />` (`components/RouteScrollTarget.tsx`) first: Next
  scrolls a client-side navigation to the route's topmost box, and until
  2026-12-11 /companies landed on its A-Z index, a profile on its facts,
  /open-financings on its explanation, a glossary term or category page
  near its bottom. `tests/mobile/route-landing.spec.ts` clicks through to
  each; a new route of this kind goes into its list.
- What a financing issued is `Financing.securities_issued` (every class of
  security the round sold) and the units that carry its warrants are
  `Financing.warrant_units` (unit classes only), never the flat
  `shares_issued`: that column mirrors the round's FIRST structure, whatever
  it is. Until 2026-11-27 the dilution tool, the Dilution Tracker, the
  Warrant Radar and the Weekly Snapshot all read it. 54 of the 542 live rounds
  are sold in two or more classes and every one was counted short (Aston
  Bay's dilution read 19.1% for 24.6%); the Warrant Radar's sanity check
  divided the whole amount by the first class's price, read each two-class
  round as a parse error and left 28 of the 274 live warrant rounds off the
  page; where shares came first the count was a class with no warrants
  (Japan Gold: 8,908,915 for 78,775,000 units). Prefetch `structures` when
  reading either for many rounds. Since 2026-11-28 the radar makes each unit
  class a tranche with its own `warrants_per_unit`, strike and expiry
  (`tranche_key`; the assumed coverage only where no ratio is stored): until
  then every round was half a warrant per unit at its first class's strike,
  and 222 of the 302 live classes carry a full warrant. The weekly report's
  warrant section (`get_warrant_radar`) reads the same classes through the
  radar's `_warrant_classes` and `_units_look_sane` since 2026-11-28, one
  row per class (`tranche_key`, `est_proceeds`); until then it assumed one
  warrant per unit at the first strike and called its proceeds a ceiling,
  and reports stored before keep `max_proceeds_usd`, which the page still
  reads
- A round before a consolidation is counted in today's shares
  (`core/share_terms.py`, the Dilution Tracker and Socrates' dilution
  history) from the 'split-adj' markers `adjust_price_history` writes and,
  since 2026-11-28, `ShareConsolidation` rows (migration 0147, Django admin):
  a history written already restated (`fix_listing`, `backfill_price_history`
  take Yahoo's split-adjusted series) leaves no marker, and Sunday Lake
  Gold's two Wallbridge rounds read 788.5% of today's shares. Never write a
  marker onto price rows to say so: the index then restates closed spells.
  A row is right only where the stored closes of the round's day are in new
  shares or absent (`priced_in_new_shares` compares the round's price with
  its day's close): a history still in old shares wants
  `adjust_price_history` instead (Nevada King, 2026-12-05). The receipt's
  hold reads release headlines (`consolidation_headlines`): a ratio is whole
  numbers ("0.85 Km2 To 1.17 Km2" read as "2 To 1"), and a later headline
  that calls the consolidation off ("Not To Proceed With Consolidation",
  "Consolidation Cancelled") settles the ones before it (Goliath's proposal
  of 2025-12-16 held its receipt and marks until 2026-12-05). Taking a
  company off hold lets its rounds be read for the Unimpressed mark for the
  first time: read any mark that appears against its release (VR Resources
  #387, that day). "Consolidation" without "share" counts after an effective
  date, a completion, an announcement or a proposal, unless "of" follows (a
  land package) (9f04cf53, 2026-12-08): Vizsla Copper's "Announces Effective
  Date for Consolidation" held nothing and its receipt read 95.4%. That day
  eight consolidations read from releases (Centurion, Mayfair, Tinka,
  Renegade, Goldgroup, Trident, FireFox, Vizsla Copper) went in as
  `ShareConsolidation` rows: every history there starts after them or runs
  continuously across them
- A round's live warrants are every unit class with an expiry still ahead
  (`warrant_radar.live_warrant_terms`), not the flat `has_warrants` /
  `warrant_expiry_date`, which are the first unit class: the Dilution
  Tracker's "active warrant tranches" and Socrates' dilution history counted
  a round of two classes once until 2026-12-05 (43 live rounds), where the
  Warrant Radar lists each class
- A warrant exercise carries no structure rows: its count is the flat
  `shares_issued` (what `securities_issued` reads for it) and, when every
  warrant had one strike, the strike in `price_per_share`. Recorded with an
  amount alone, the Dilution Receipt prints the round and leaves it out of
  the totals ("count not on file"; 13 rounds given their release's count on
  2026-12-05, `fix3_exercise_counts.py` in
  `c:/tmp/decisions/backlog_run_2026_12_05/`)
- Subscription receipts whose proceeds sit in escrow until a condition is
  met (an acquisition closing) are not shares: `Financing.receipts_in_escrow`
  (migration 0183, 2026-12-10, the owner's choice "mark and leave out"; set
  and cleared by hand in the Django admin, which filters on it). The
  Dilution Receipt prints such a round with "receipts in escrow" and counts
  none of it (a company with no other round has no receipt), and the
  Dilution Tracker, Socrates' dilution history, the tracker's sector line,
  the warrant counter-question and the Unimpressed mark's count trigger
  leave its shares out. Its dollars stay in the money figures (the monthly
  financing report, the tracker's total raised; not the receipt's gross,
  which counts only the rounds it counts): the proceeds were raised, into
  escrow. Luca #556 (C$211M for Cozamin; its receipt had read 76.4% of
  today's count) and Premier American Uranium #575 (DISA, refunded if not
  released by 2027-06-13) were set that day; clear the field when a release
  says the receipts converted (a BACKLOG line holds the check)
- Seven financing rows (ids 2 to 8: Aston Bay 3, 1911 Gold 4) were created
  on 2025-11-16 with no release behind them and were quoted by Socrates as
  those companies' history until 2026-11-27, when they were marked deleted
  (backup `data_backups/seed_financings-20261127-140839-775333.json`) and
  Aston Bay's two real rounds were recorded from its releases through
  `financing_lifecycle.close(None, ...)` (#642, October 2023; #643, April to
  June 2024). A financing with no `press_release_url` and no source flag is
  worth a look before it is quoted
- Code that runs in a gunicorn or Celery worker gets its Chroma client from
  `core.chroma_client.chroma_client()`, never `chromadb.HttpClient(...)`:
  chromadb 1.3.7 keeps every client it builds (a uuid identity, ~3 systems
  each) for the life of the process, so one per call grows the worker until
  it recycles. Management commands and the `chromadb_isolated` subprocess
  are short-lived and may build their own
- When `parse_date_standalone()` returns None for valid-looking dates: check for ordinal suffixes, unusual formats
