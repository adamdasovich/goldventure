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

Both site confs are enabled via symlinks in `/etc/nginx/sites-enabled/`.
`sites-available/goldventure` and `sites-available/default` also exist on the
server but are **not enabled** — inert leftovers, kept only to avoid touching
things that aren't broken.

## Making a change

Edit here first, commit, then apply:

```bash
ssh root@137.184.168.166
cd /var/www/goldventure && git pull
cp nginx/juniorminingintelligence.conf /etc/nginx/sites-available/juniorminingintelligence
cp nginx/goldventure-redirect.conf     /etc/nginx/sites-available/goldventure-redirect
cp nginx/snippets/bot-mitigation.conf  /etc/nginx/snippets/bot-mitigation.conf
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
  Evidence for each rule is documented in the snippet itself.
- **WebSockets** proxy to daphne on `:8001` from both hosts; the API
  subdomain is kept alive for backward compatibility even though the app is
  same-origin (`/api/` on the main domain).
