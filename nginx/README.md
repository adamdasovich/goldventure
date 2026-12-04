# nginx — canonical configuration

These files are byte-for-byte the production configuration, reconciled from
the live server on 2026-09-06. **This directory is the source of truth**; the
four divergent `nginx*.conf` copies that used to sit at the repo root were
deleted the same day (three of them broke the Next.js `/admin/*` pages, the
fourth broke Django-admin login — none matched what was actually deployed).

## Mapping to the server

| Repo file                       | Server path                                           |
| ------------------------------- | ----------------------------------------------------- |
| `juniorminingintelligence.conf` | `/etc/nginx/sites-available/juniorminingintelligence` |
| `goldventure-redirect.conf`     | `/etc/nginx/sites-available/goldventure-redirect`     |
| `snippets/bot-mitigation.conf`  | `/etc/nginx/snippets/bot-mitigation.conf`             |
| `snippets/bot-ranges.conf`      | `/etc/nginx/snippets/bot-ranges.conf`                 |
| (not in the repo, generated)    | `/etc/nginx/snippets/country-ranges.conf`             |

`country-ranges.conf` is the country block list (~29,000 IPv4 ranges), written
on the server by `backend/deploy/build_country_blocklist.py` and rebuilt on the
2nd of each month by `/etc/cron.d/goldventure-country-blocklist`. The main conf
includes it, so **it must exist before `nginx -t`**: on a fresh server run
`python3 backend/deploy/build_country_blocklist.py --apply --no-reload` before
copying the conf files, then
`cp backend/deploy/cron-country-blocklist /etc/cron.d/goldventure-country-blocklist`.

Both site confs are enabled via symlinks in `/etc/nginx/sites-enabled/`.
`sites-available/goldventure` and `sites-available/default` also exist on the
server but are **not enabled** — inert leftovers, kept only to avoid touching
things that aren't broken.

## The jmi.rocks alias (2026-12-01)

`jmi.rocks` and `www.jmi.rocks` answer a 301 to
`https://juniorminingintelligence.com` with the path and query kept, on
ports 80 and 443. The two server blocks are the last ones in
`goldventure-redirect.conf`.

- **Certificate:** its own, cert name `jmi.rocks`, covering both names
  (`/etc/letsencrypt/live/jmi.rocks/`), first issued 2026-12-01, expires
  2027-03-01; `certbot renew --dry-run` passed that day. Certbot renews it
  with the others. Over ssh the dry run takes minutes.
- **DNS** is at GoDaddy (jmi.rocks → DNS): `@` A to the droplet
  (137.184.168.166, TTL 30 minutes), `www` CNAME to the apex. The `www`
  record must stay while the certificate names it, or the http-01 renewal
  fails for both names.
- **No HSTS** on the alias, on purpose: a lapsed certificate would then be
  a hard block in every browser that had seen it, where without HSTS it is
  only a warning before the redirect.
- The port-80 block carries no bot or country snippet, like the other
  hosts' port-80 blocks, so Let's Encrypt can validate from anywhere.
- **Its visits are counted in `/var/log/jmi-rocks.access.log`** (since
  2026-12-04; they still reach GA4 as direct traffic unless the link
  carries UTM tags, as the X posts' links do). Both server blocks write
  there and to the shared `access.log`. The file is outside
  `/var/log/nginx` so that directory's 14-day rule does not apply;
  `backend/deploy/logrotate-goldventure` keeps it a year (monthly,
  `copytruncate`). It is made once by hand as `www-data:adm` 640. The
  count includes crawlers and X's own card fetch (Twitterbot), so read it
  by path with the bots left out:

  ```bash
  grep -v -i -E 'bot|crawl|spider|curl|python|scan|preview|monitor' /var/log/jmi-rocks.access.log \
    | awk '{print substr($4,2,11), $7}' | sed 's/?.*//' | sort | uniq -c | sort -k2,2 -k1,1nr
  ```

- The domain sends no mail: no MX, SPF `v=spf1 -all` and DMARC `p=reject`
  since 2026-12-04.

## The JMI embeds' log (2026-12-04)

Other sites show the index chart and the member badge as pictures served
from `/embed/chart/<code>` and `/embed/member/<company id>` (Next routes,
`frontend/app/embed/`). The main server block writes those requests to
`/var/log/jmi-embed.access.log` as well as the shared `access.log`
(`map $uri $jmi_embed` at the top of the main conf, then
`access_log ... combined if=$jmi_embed`), kept a year like the alias's log
and made once by hand as `www-data:adm` 640. The Referer is the page
showing the picture, usually cut to its origin by that site's referrer
policy. A browser keeps the picture ten minutes, so the lines count
loads, not readers. The sites, most loads first (our own pages left out):

```bash
awk -F'"' '$2 ~ /GET \/embed\// {print $4}' /var/log/jmi-embed.access.log \
  | grep -v -E '^-$|juniorminingintelligence\.com' | awk -F/ '{print $3}' | sort | uniq -c | sort -rn
```

The country and bot-range blocks apply to these requests as to any other:
a reader in a blocked country sees a broken picture on the embedding site.

Since 2026-12-04 the same log has the "What moved the JMI" card,
`/embed/moved/<code>`: it is the share picture of `/indexes/<code>/moved`,
so a line whose user agent is a preview fetcher (Twitterbot, Slackbot,
Discordbot, WhatsApp, facebookexternalhit) is one share of the card's link
being unfurled:

```bash
grep 'GET /embed/moved/' /var/log/jmi-embed.access.log \
  | grep -o -i -E 'twitterbot|slackbot|discordbot|whatsapp|facebookexternalhit' | sort | uniq -c
```

## Making a change

Edit here first, commit, then apply:

```bash
ssh root@137.184.168.166
cd /var/www/goldventure && git pull
cp nginx/juniorminingintelligence.conf /etc/nginx/sites-available/juniorminingintelligence
cp nginx/goldventure-redirect.conf     /etc/nginx/sites-available/goldventure-redirect
cp nginx/snippets/bot-mitigation.conf  /etc/nginx/snippets/bot-mitigation.conf
cp nginx/snippets/bot-ranges.conf      /etc/nginx/snippets/bot-ranges.conf
cp nginx/nginx.conf                    /etc/nginx/nginx.conf   # global: TLS 1.2/1.3 only since 2026-10-31
nginx -t && systemctl reload nginx
```

`nginx -t` before every reload — a bad conf reload fails closed, but don't
find out from the error page.

## Things the main conf gets right (do not regress)

- **The `/admin/` split.** Django-admin URLs (app labels + `login`, `logout`,
  `jsi18n`, `password_change`, `autocomplete`, `r`) proxy to Django; every
  other `/admin/*` path falls through to Next.js, which has ~15 real admin
  pages (news-flags, document-queue, store, …). A bare `location /admin/`
  prefix breaks the app pages; a regex without the auth URLs breaks Django
  login; the regex needs its `(/|$)` boundary or `core` swallows
  `/admin/core-shack`.
- **`Next-Action` header → 444, except on the pages that use Server
  Actions.** A `map` at the top of the main conf lists them (`/news`,
  `/ask-socrates`, `/admin/core-shack` as of 2026-10-12); every other
  request with the header is a CVE scanner (~86k pm2 log errors before the
  block). A new page that adopts an action must be added to the map or its
  actions are closed with 444 — that is how the `/news` refresh button was
  silently dead until the Socrates work found it.
- **Bot mitigation snippet** is included from inside each `server {}` block.
  Evidence for each rule is documented in the snippet itself. The address
  ranges it refuses are a `geo` in `snippets/bot-ranges.conf`, included once
  at http level from the top of the main conf (a `geo` cannot sit in
  `server {}`); they get 444 rather than `deny`, which wrote one error.log
  line per request (2026-11-03).
- **Three countries are refused by address** (2026-11-26, the owner's
  decision; Brazil was a fourth until he released it on 2026-12-04): China,
  Russia and Singapore get 444 on both 443 hosts
  through `$blocked_country`, a `geo` in the generated
  `snippets/country-ranges.conf`. The list of countries is `COUNTRIES` in
  `backend/deploy/build_country_blocklist.py`, the evidence is in that
  script's docstring, and `ALLOW` there keeps Meta's and LinkedIn's
  Singapore networks open (their link-preview fetchers). To block or release
  a country: edit `COUNTRIES`, commit, pull, run the script without flags
  (a dry run), then with `--apply`. The port-80 servers do not include the
  snippet, which is what keeps certbot's http-01 renewals working: Let's
  Encrypt validates from several countries.
- **WebSockets** proxy to daphne on `:8001` from both hosts; the API
  subdomain is kept alive for backward compatibility even though the app is
  same-origin (`/api/` on the main domain). Both `/ws/` locations have
  `access_log off` (2026-10-24): clients not yet updated still send the JWT
  as `?token=` in the URL, which the access log would keep in clear. New
  clients send it as the `['jwt', token]` subprotocol (`core/middleware.py`).
- **Security headers are nginx's.** `Strict-Transport-Security`,
  `X-Frame-Options: DENY`, `Referrer-Policy` and `nosniff` are set in both
  `server {}` blocks and repeated in `/media/` (2026-10-24; before that
  Next.js sent its own `X-Frame-Options`/`Referrer-Policy` with other values
  and HSTS came from Django alone, so only `/api/` carried it). Do not add
  them back to `next.config.ts`; Django's identical copies on API responses
  are left as they are. `X-XSS-Protection` was dropped deliberately on
  2026-10-31: no current browser implements it (Chrome removed the
  auditor in 2019, Firefox never had it) and Django's
  `SECURE_BROWSER_XSS_FILTER` went with it for the same reason. Do not add
  it back.
- **Next.js is proxied at `127.0.0.1:3000`, not `localhost`.** pm2 starts
  it with `-H 127.0.0.1` (ecosystem.config.js) because the droplet has no
  host firewall and `next start` otherwise binds every interface — until
  2026-10-23 port 3000 answered the internet directly, past TLS, the bot
  mitigation and the Server-Action block. `localhost` also resolves to `::1`
  in `/etc/hosts`, which nothing listens on, so nginx would 502 on half its
  upstream attempts. Apply the pm2 change with `pm2 delete` + `pm2 start
ecosystem.config.js` + `pm2 save`, then reload nginx.
- **`/media/` refuses active content.** Uploads are served from the site's
  own origin, so an `.html`/`.svg`/`.js`/`.xml` file there would be stored
  XSS with the site's cookies in scope. The nested location returns 404 for
  those extensions and the block sends `nosniff` (no CSP `sandbox`: Chrome's
  PDF viewer is a plugin and would not render under it, found the same day); the
  upload views enforce a document/image allowlist with magic-byte checks
  (`core/upload_validation.py`). Both layers are deliberate.
