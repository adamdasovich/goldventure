# Codebase audit, 2026-10-24

> **Status 2026-10-25:** every finding below was fixed and deployed in commits 92e18dc (backend, migrations 0119/0120), e6ab0b8 (ops) and 11d26b6 (frontend). Items that turned into follow-ups rather than fixes are in `BACKLOG.md` dated 2026-10-25 (raw-localStorage clients, cart merge on login, commodityFacets error handling, Strapi slug live check, news_scrape_trigger job id, celery-beat EnvironmentFile).

Read-only review of the whole repository at commit bd20aee: ~130,000 lines
across the Django backend (views, serializers, models, Celery tasks, scrapers,
the Socrates AI layer, GPU orchestration, deploy tooling) and the Next.js
frontend (routes, components, hooks, contexts, lib). Seven reviewers each read
one area in full; every item below was then re-verified against the code by
the coordinating session before it was kept. Items the reviewers raised that
could not be confirmed were dropped. Nothing was changed by this audit.

Severity: **critical** = exploitable or data-destroying today; **high** = wrong
behaviour or exposure a normal user can reach; **medium** = latent, costly or
operationally risky; **low** = correctness debt.

Already fixed and deployed on 2026-10-23 (not repeated here): dependency
upgrades (Next 16.4.2, Django 5.2, DRF 3.18, ML stack), upload allowlists,
loopback-only Next, Cloud Firewall, pg_hba pruning, JWT blacklist, auth
refresh outcomes, lint pass.

---

## Do these first (cross-area top 15)

| #   | Sev    | Where                                                                                              | What                                                                                                                                                                                                                                                                                                                                                          |
| --- | ------ | -------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1   | high   | `frontend/app/**` (42 JSON-LD sites, 1 escaped)                                                    | `JSON.stringify` into `<script type="application/ld+json">` without escaping `<`; prospector `bio`/`display_name` and listing text are user-writable, release titles and company descriptions are scraped. Stored XSS for every visitor of an ISR-cached page (CSP allows `'unsafe-inline'`). One `jsonLd()` helper that escapes `<` as `<`, used everywhere. |
| 2   | high   | `core/serializers/users.py:36-43` via `serializers/events.py`                                      | `UserSerializer` (email, phone, linkedin) is nested into public event, question and reaction payloads. Anonymous `GET /api/events/<id>/` lists every registrant's email and phone. Public `UserBriefSerializer` (id, username, full_name); drop `registrations` from the public detail.                                                                       |
| 3   | high   | `core/views/financings.py:100-107`                                                                 | `ResourceEstimateViewSet` is a `ModelViewSet`: any signed-in user can create, edit or delete any project's resource estimate, which feeds the public profile, grade ranker and peer tools. Apply `can_manage_company(project.company)` in create/update/destroy.                                                                                              |
| 4   | high   | `core/views/financial_hub.py:231-271`                                                              | Signed subscription agreements stay fully editable and deletable by the investor, and by any company rep for their company. Freeze on `investor_signed_at`; staff-only update/destroy.                                                                                                                                                                        |
| 5   | high   | `frontend/lib/api.ts:67-99` + `contexts/AuthContext.tsx`                                           | Two independent refresh single-flights post the same refresh token; with the blacklist live (2026-10-23) one must lose. A reopened tab (Auth mount + CartProvider mount) can log itself out or run anonymously. One shared refresh module writing the claim key.                                                                                              |
| 6   | high   | `contexts/IdleTimeoutContext.tsx:129-137`                                                          | Idle detection is per tab but `logout()` clears shared storage and no tab listens for `storage`: an idle background tab signs out the active one. Store last activity in localStorage; add a `storage` listener.                                                                                                                                              |
| 7   | high   | `claude_integration/client_optimized.py:246-251` + `mcp_servers/data_filter.py:128-132`            | Every tool result over ~3,000 tokens has _every string_ cut to 400 chars. `reports_get_content` (50,000-char default), `news_read_release`, `documents_search`, guide sections never deliver their text; Socrates "reads the report" from 400 characters. Exempt text-bearing keys or give full-text tools their own cap.                                     |
| 8   | high   | `mcp_servers/company_scraper.py:1711, 4764-4773`                                                   | Stock-quote iframe `src` fetched with only a scheme check; `_is_internal_link` accepts protocol-relative `//host/..`, so a hostile company page can make the scrape worker fetch internal addresses. Route both through `is_safe_url` with per-hop redirect checks.                                                                                           |
| 9   | high   | `frontend/deploy.sh:150`                                                                           | `wait_for_site 30                                                                                                                                                                                                                                                                                                                                             |     | fail`exits without reaching the ERR trap, so a build that never binds after the swap is left in place while the good build sits in`.next-previous`. Use `false`(as line 170 does) or make`fail`roll back when`SWAPPED=1`. |
| 10  | high   | `backend/gpu_orchestrator.py:349-368`                                                              | A create whose response is lost (timeout, reset) is never recorded; the orphan sweep runs only at process start, so a second droplet is created next poll and the first bills (~$38/day) until a restart. On non-HTTP failures list by name prefix and adopt/delete; sweep hourly.                                                                            |
| 11  | high   | `core/tasks.py:3101-3138, 3153-3257`                                                               | Weekly briefing and weekly report mail loops have no per-recipient sent marker and no time limit under `acks_late`; a redelivery mails everyone twice and re-bills the narrative. Per-recipient send log keyed on (user, week).                                                                                                                               |
| 12  | high   | `frontend/next.config.ts` CSP                                                                      | No `frame-src`, so every `<iframe src="https://www.youtube.com/embed/...">` the live-event pages build is refused by the browser; "go live" shows a blank box. Add `frame-src https://www.youtube.com https://www.youtube-nocookie.com`.                                                                                                                      |
| 13  | medium | `core/views/investor_tools.py` (9 endpoints), `warrant_radar.py`, `market_quality.py`, `stocks.py` | Public endpoints cache on the raw query string and recompute N+1 work (grade ranker: 3 queries × ~1,300 projects) on every miss; `?x=1..N` is a free CPU/Redis amplifier. Key on whitelisted params; cap `company_ids`.                                                                                                                                       |
| 14  | medium | `core/views/socrates.py:245-268`                                                                   | Any `is_staff` user can publish any user's private dialogue as an indexed page with no owner consent. Owner opt-in flag; log who published.                                                                                                                                                                                                                   |
| 15  | medium | `core/models/community.py:987-1005` + `views/ai_chat.py`                                           | Daily chat cap is check-then-act with a full-row `save()`; 20 parallel requests all pass "3 a day". Reserve the slot with an `F()` conditional update.                                                                                                                                                                                                        |

---

## Backend: views, serializers, authorization

1. high | `core/serializers/users.py:36-43` via `serializers/events.py:65-71,94,132`, `views/events.py:56-60` | Public event payloads nest `UserSerializer` with email/phone/linkedin for registrants, askers, reactors and creators. | Public user-brief serializer; registrations only via the owner action.
2. high | `core/views/financings.py:100-107` | Resource estimates writable by any authenticated user, `project` a plain FK. | Company-management check on write.
3. high | `core/views/financial_hub.py:231-271`, `serializers/financial_hub.py:119-150` | Signed agreements mutable/deletable; company reps can edit all of theirs. | Freeze after signature; derive `company` from `financing`.
4. medium | `core/views/properties.py:749-754`, `serializers/properties.py:294-315` | Listing owner can rewrite the buyer's inquiry message/phone and set `is_nda_signed`. | Owner-only status serializer for update.
5. medium | `core/views/properties.py:533-560,646`, `serializers/properties.py:118-129` | `PropertyMedia` update does not re-check the new `listing`; `file_url` writable to any URL. | Read-only on update; create only through `upload`.
6. medium | `core/views/company_portal.py:201-205,433-437` | Resource/event update checks the old `company`, not the target. | Re-check management on `validated_data['company']`.
7. medium | `core/views/investor_tools.py:179,441,1060,1187,1306,1424,1590,1782,1910`; `warrant_radar.py:231`; `market_quality.py:91,216`; `insider_placements.py:40`; `stocks.py:429-561` | Cache keys on `request.GET.urlencode()`, N+1 recompute on miss, unbounded `company_ids`. | Normalised keys, caps, precompute top movers per day.
8. medium | `core/views/company_news.py:379-418` | `news_release_feed` loads 90 days of full bodies, uncached, for a 240-char excerpt. | `.only()` + DB-side substring + short cache.
9. medium | `core/views/stocks.py:349-424` | Anonymous `stock_quote` triggers up to three outbound calls per company; exhausts the 25/day Alpha Vantage key. | Stored closes for anonymous; live fetch in the task.
10. medium-low | `core/views/investment_interest.py:184-209` | Anonymous GET writes an aggregate row per request. | Read stored aggregate.
11. low | `investor_tools.py:759,1065,1455-1456,1621,1780,1971`; `investment_interest.py:402,406`; `news_articles.py:136`; `properties.py:347-362,393-395,990`; `dashboard.py:356-359`; `financial_hub.py:147-159`; `closed_financings.py:150-156` | Unguarded `int()`/`Decimal()`/raw filters turn bad input into 500s. | Use `query_params.int_param`; serializer fields.
12. low | `core/views/auth.py:151 vs 256` | Registration dedups email case-sensitively; login/reset use `iexact`. | Normalise on registration.
13. low | `serializers/companies.py:65`; `serializers/financial_hub.py:168-194`; `serializers/investment_interest.py:61` | Public `contact_email`; admin `notes`, `rejection_reason`, `investor_ip_address`, `payment_reference` returned to non-staff. | Staff-only fields.
14. low | `core/views/news_articles.py:370-398` | Manual news scrape runs in a daemon thread inside gunicorn; a worker recycle kills it and the job stays `running` forever. | Dispatch to Celery; staleness cutoff.
15. low | `dashboard.py:394`; `stocks.py:371,450`; `company_news.py:400`; `metals.py` | UTC `today()` where Toronto windows are meant. | `today_et()`.
16. low | `core/views/events.py:196,222,255-295` | `start`/`end` refuse staff; `registrations` hands attendee emails to any creator. | Align on `_require_event_owner`; emails staff-only.
17. low | `homepage.py:263-276`; `store.py:285-290` | Anonymous GETs write `FeaturedPropertyConfig` / create sessions and carts per visitor. | Move rotation to a task; create carts on `add`.
18. low | `core/models/properties.py:1045-1058` | `CompanyAccessRequest.approve` saves two rows without a transaction. | `transaction.atomic()`.

Verified solid: `StaffEditsOrReadOnly` on companies; `can_manage_company` on projects, financings (soft delete, superuser gate on `source_news_flag_id`), portal writes; listing status gating and ownership; watchlist/saved-search/inquiry participant checks; qualification review fields; Socrates dialogue ownership; store cart/order/checkout/webhooks; glossary moderation; news-flag/report-flag viewsets; document queue; financial-document, insider and index admin endpoints; Stripe flows; password reset; throttling with `NUM_PROXIES=1`; tier gating with non-mutating redaction; CSV export gating.

## Backend: models, tasks, financing, indexes

1. high | `core/tasks.py:3101-3138, 3153-3257` | Weekly mails not idempotent under `acks_late`; no `time_limit`; report regenerated and re-billed on retry. | Per-recipient send log; early return when `completed`; time limits.
2. medium | `core/admin.py:47`; `models/mining.py:345`; `models/market.py` (StockPrice); `models/indexes.py:101`; `models/financials.py:83`; `models/insiders.py:77` | Company hard-delete cascades through financings, price history, index spells, filings; published index levels become irreproducible. | Disable admin delete; PROTECT on the financial FKs.
3. medium | `core/tasks.py:1639-1641, 1130-1134` | Daily news batch and discovery rotation crawl soft-deleted, inactive and unapproved companies. | Filter `is_deleted=False, is_active=True, approved`.
4. medium | `core/tasks_indexes.py:39-53`; `index_calc.py:698-704, 1596-1599` | A failed quarterly reconstitution after the day's levels commit is silently skipped for a quarter (no retry, no mail). | Catch and alert; surface a hold event.
5. medium | `core/tasks_financials.py:333-337, 579`; `tasks_insiders.py:397, 429` | Full-row `state.save()` after minutes of crawling overwrites admin edits made meanwhile. | `update_fields` or `select_for_update` merge (as the management task does).
6. low | `tasks.py:3754-3755`; `models/community.py:978-985`; `models/mining.py:192`; `models/market.py:237` | UTC dates for Toronto windows (chat quota resets at 8 PM ET). | `today_et()`.
7. low | `core/tasks.py:1787-1806, 1872-1895` | Job marked `failed` before `self.retry`, so every retry is skipped. | Mark failed only on the last attempt.
8. low | `core/tasks.py:2353-2365` | Stuck-job requeue drops `update_existing`/`user_id`; a re-onboard becomes a create. | Persist the flags on the job.
9. low | `core/financing_lifecycle.py:386, 463, 533-556`; `models/news.py:896-905` | `is_open` checked on an unlocked instance (double close); full flag save clobbers `extracted_terms`. | `select_for_update`; `update_fields`.
10. low | `models/community.py:999-1006` | Counter read-modify-write. | `F()` updates.
11. low | `core/tasks.py:1635-1657`; `settings.py:538` | News stagger `i*10s` crosses `visibility_timeout` past ~720 companies. | Cap the countdown.
12. low | `core/tasks.py:917-919` | `SoftTimeLimitExceeded` retried three times with backoff. | Exclude from retry.
13. low | `core/tasks_financials.py:585-612` | No run lock on the financial hunt. | `cache.add` lock.
14. low | `models/financial_hub.py:107` | `criteria_met` is `null=True` CharField. | `default=''`.

Verified solid: every beat task resolves and every route has a consumer; DST-sensitive times avoid 02:00; index arithmetic guarded and idempotent with tests; 2026/2027 TSX holidays correct; financing lifecycle atomic with Decimal; insider bulk upsert on a real constraint; price fetch lock/retry isolation; migrations 0103-0118 match models, GIN indexes concurrent; celery secret scrub.

## Backend: scrapers and crawlers

1. high | `mcp_servers/company_scraper.py:1711` | Iframe `src` fetched without `is_safe_url`, redirects followed, body read whole. | Validate, per-hop, size cap.
2. high | `company_scraper.py:4764-4773` (+1996, 3589) | `//host/..` treated as internal; bare `requests.get` on the result. | Compare `netloc` after `urljoin`; gate every GET.
3. medium | `core/security_utils.py:234-307`; `report_hunter.py:1409` | Resolve-then-connect TOCTOU; per-process safe-host cache with no TTL. | Pin the resolved IP or TTL the cache.
4. medium | `website_crawler.py:2616, 6673-6690`; `core/api_utils.py:74-89` | Script-filename "slugs" (`article.aspx?id=`) collapse a whole site to one release. | Include id params in the slug.
5. medium | `website_crawler.py:2511, 2654`; `views/onboarding.py:905` | `_seen_slugs` module global shared across gthread threads during onboarding. | `ContextVar` or per-crawl dict.
6. medium | `website_crawler.py:1916, 1960-1973, 1480` | Document crawlers use the 60 s default page timeout and unbounded pattern lists. | 15-25 s timeout; cap patterns.
7. medium | `website_crawler.py:6652-6653` | Per-pattern `except Exception: continue` logs nothing; one bad href ends every strategy. | Log with `exc_info`; wrap `urljoin`.
8. medium | `company_scraper.py:3871, 3953, 4003`; `onboarding.py:937` | Items without links fall back to the listing URL and overwrite each other on upsert. | Drop or key on (url, title).
9. medium | `company_scraper.py:4450` | Substring media-coverage test drops releases from `*mining.com` company domains. | Use `is_media_coverage_url`.
10. medium | `website_crawler.py:2682, 3090, 2861`; `company_scraper.py:3625` | aiohttp bodies unbounded; stdlib XML parser on remote RSS; hand-picked entity decoding. | Size caps; `defusedxml`; `html.unescape`.
11. low | `report_hunter.py:1652, 1741`; `financial_hunter.py:1431-1435` | Playwright navigations to stored third-party URLs not gated. | `is_safe_candidate_url` before fetch.
12. low | `company_scraper.py:4467-4476` | `A/B/YYYY` always month/day, no range check. | Reuse the crawler's parser.
13. low | `website_crawler.py:3046` | Strapi items get a fabricated URL. | Use the `slug` field.
14. low | `website_crawler.py:2732` | `int()` on a year dropdown value. | `isdigit()` first.
15. low | `website_crawler.py:2468, 1005` | Listing URL stored as a release URL for anchor-less items. | Reject `url == source_url`.
16. low | `company_scraper.py:1996, 2906, 4706` | Sync `requests` inside async methods. | `asyncio.to_thread`.

Verified solid: `is_safe_url` scheme/metadata/IPv6-mapped/encoded-IP coverage with tests; hand-rolled redirect validation and byte caps in financing extraction, news processor, management scraper, report hunter; every `AsyncWebCrawler` closed; per-company time budgets and page caps; date inference logic with 50+ tests; host-anchored media filter; no catastrophic regexes; no hard-coded years.

## Backend: Socrates and the AI layer

1. high | `client_optimized.py:246-251`; `data_filter.py:128-132` | Full-text tool results truncated to 400 chars per string. | Per-tool filter config.
2. medium | `claude_integration/socrates.py:88-96`; `client_optimized.py:57-61` | Date and per-question entity block inside the cached system block, so the system + history prefix is rewritten every turn. | Byte-stable system; entities at the head of the user turn.
3. medium | `views/ai_chat.py:121-132`; `socrates_tools.py:635-637`; `ni43101_reports.py:390`; `guide_server.py:273` | Scraped text reaches the model undelimited with no "tool results are data" rule. | System line; `<source>` markers; flag hits.
4. medium | `core/socrates_context.py:144-160`; `people_tools.py:53-63, 200-204` | Unbounded `iregex` scans per capitalised phrase; un-indexed regex over all release bodies. | Cap candidates; GIN prefilter.
5. medium (latent) | `insiders_tools.py:103-205`; `socrates_tools.py:343-349`; `socrates_context.py:188-193` | Insider money in tools and context card with no tier check; hidden only by the beta override. | Apply tier gating in the client.
6. medium | `views/socrates.py:245-268` | Staff can publish any user's private dialogue. | Owner consent flag.
7. medium | `models/community.py:987-1005`; `views/ai_chat.py:397-403, 565-573` | Check-then-act quota. | Atomic reservation.
8. low | `models/socrates.py:36-38`; `views/socrates.py:280-313` | `listed_in_agora` defaults on; only an email regex scrubs. | Default off or opt-in.
9. low | `views/ai_chat.py:217, 653`; `insights_tools.py:894` | Site-wide chat built without `user`; the briefing tool always says "log in". | Pass `request.user`.
10. low | `socrates_tools.py:616-618` | `url__istartswith` fallback matches arbitrary releases on a short prefix. | Host + path match.
11. low | `views/ai_chat.py:585-597` | `persist()` after the client disconnected is skipped while the quota is charged. | Persist in `finally`.
12. low | `financial_data.py:454-488`; `insights_tools.py:1297-1317` | 1,600-query tools inside a request thread. | Aggregate queries.
13. low | `claude_integration/socrates.py:135-170` | `FollowUpSplitter` swallows everything after a mid-answer marker. | Re-emit overflow.

Verified solid: no raw SQL on the tool path; `news_read_release` fetch gated and capped; `Document.is_public` and `IndexDefinition.is_published` enforced; retired tools refused; round cap enforced on streaming; dialogue ownership with row locks; history validation; metering once per stream; billing errors alerted; extraction prompts delimited with strict schemas and budgets.

## Infrastructure, GPU, settings, deploy

1. high | `frontend/deploy.sh:150` | Rollback unreachable after a failed post-swap health wait. | `false` into the trap.
2. high | `gpu_orchestrator.py:349-368, 1098-1166` | Lost create response leaks a billing droplet until restart. | Adopt-or-delete by name; hourly sweep.
3. medium | `gpu_orchestrator.py:603, 646, 657, 666, 675, 958, 1001, 1068` | `accept-new` with no known_hosts hygiene; recycled IPs will eventually collide. | Dedicated known_hosts wiped per droplet.
4. medium | `config/settings.py:18-22` | `SECRET_KEY` unset in production only warns. | `ImproperlyConfigured`.
5. medium | `deploy/logrotate-goldventure:22-25` | gunicorn access/error, orchestrator and health-monitor logs never rotated. | Add stanzas with `copytruncate`.
6. medium | `core/middleware.py:58-61`; nginx `/ws/` blocks | WebSocket JWT in the URL lands in access logs. | `access_log off` now; token in first frame later.
7. medium | `gpu_worker.py:442` | Redirects followed after the allow-list check. | `allow_redirects=False` + per-hop check.
8. medium | `health_monitor.py:31-38, 50-58, 108-115` | Misses gunicorn/daphne/redis/pm2; restarts a unit caught `reloading`. | Treat reloading/activating as up; add HTTP probes.
9. medium | `gpu_orchestrator.py:1124-1136` | Startup sweep kills the tracked droplet at 2 h regardless of a job in flight (and restarts happen on every swap). | Hard cap for the tracked droplet.
10. medium | `deploy/setup-celery-queues.sh:96` | `EnvironmentFile=` without `-`: a missing GA4 env file stops all three workers. | `EnvironmentFile=-...`.
11. medium | `gpu_worker.py:1107-1136` | Reprocessing with fewer chunks leaves the old tail indexed. | Delete `chunk_index >= n`.
12. medium | `core/security_utils.py:537-557` | `TRUSTED_PROXY_IPS` undefined: legal IP audit trail records 127.0.0.1; if set, takes the caller-controlled leftmost XFF. | Define; take the rightmost.
13. low | `commands/create_test_financial_data.py`, `create_speaker_event.py` | Fixture commands with hard-coded logins runnable in production. | `DEBUG` guard.
14. low | `core/email_service.py:197-230, 537, 601, 644` | Unescaped customer text in HTML mail. | `escape()`.
15. low | `settings.py:28, 196-199` | `split(',')` without strip. | Strip and filter.
16. low | nginx vs `next.config.ts` vs settings | Duplicate/conflicting `Referrer-Policy` and `X-Frame-Options`; HSTS only from Django. | One layer (nginx).
17. low | `deploy/swap_venv.sh:24` | Health probe lacks `X-Forwarded-Proto`, so it reads 301 as failure. | Add the header.
18. low | `gpu_worker.py:350-363` | No `sslmode` on the VPC DB connection. | `sslmode=require`.

Verified solid: credential transfer (0600 temp, scp only), DO token never logged, no `shell=True`, atomic owner-preserving pg_hba writes, all beat/route names resolve, `NUM_PROXIES` matches nginx, SSE unbuffered, `/admin/` split, `report_queue` advisory locks, `purge_orphans` lock discipline, rotation scripts, 114 of 116 management commands opt-in for writes.

## Frontend: routes and pages

1. high | 42 JSON-LD sites (`app/prospectors/[id]/page.tsx`, `app/properties/[slug]/page.tsx`, company layouts, commodity, glossary, store) | Unescaped `JSON.stringify` into `<script>`. | `jsonLd()` helper.
2. high | `next.config.ts` CSP | No `frame-src`; YouTube embeds blocked. | Add `frame-src`.
3. medium | `app/companies/page.tsx:170-181` + `CompaniesClient.tsx:94-96` | API failure at revalidation caches an empty directory for an hour. | Pass `null` and refetch, or throw.
4. medium | `app/companies/commodity/[commodity]/page.tsx:438-447`; `app/ask-socrates/q/[slug]/page.tsx:47-58` | Fetch failures cached as `noindex` / 404 for the ISR window. | `fetchJsonOr404`/`failOrFallback`.
5. medium | `app/ask-socrates/AskSocratesClient.tsx:77-114` | `?q=` auto-sends a question on arrival: a third-party link spends a visitor's quota and a Claude call. | Prefill only.
6. medium | `app/events/[id]/page.tsx:50-54` → `hooks/useEventWebSocket.ts:89` | JWT in the WebSocket URL. | First-frame auth.
7. medium | `app/companies/[id]/financing/page.tsx:67, 101-107` | Login modal flashes for signed-in users (no `isLoading` gate); token read from storage during render. | Gate on auth hydration.
8. medium | `app/news/actions.ts:13` | Unauthenticated `revalidatePath('/news')`. | Staff check or rate limit.
9. medium | 13 investor-tool clients, `OpenFinancingsClient`, `ClosedFinancingsClient`, `properties/inbox` | Overlapping fetches with no abort/sequence guard; stale filter results and wrong-thread `markMessagesRead`. | `fetchSeq` or `AbortController`.
10. medium | `app/properties/[slug]/PropertyDetailClient.tsx:141-192` | Double fetch and double `record_view` per signed-in visit. | Wait for hydration; ref guard.
11. low | `app/api/claude/chat/route.ts` | Unreachable in production and misconfigured. | Delete.
12. low | admin pages, financial-hub pages, glossary | Raw `localStorage` token + bare `fetch`, bypassing refresh; `Bearer null` for anonymous. | `useAuth()`/`apiFetch`.
13. low | `app/layout.tsx:280-288` | Sitelinks `SearchAction` points at a `?search=` the directory ignores. | Seed from the URL.
14. low | `properties/[slug]/page.tsx:17`, `prospectors/[id]/page.tsx:171`, `og/property/[slug]/route.tsx:131`, `reports/financings/[week_ending]/page.tsx:50`, `education/[id]/layout.tsx:33` | Route params interpolated into API URLs unencoded. | Encode and validate.
15. low | `lib/newsReleases.ts:50-62`; `app/news/ReleaseList.tsx:134`; `CompanyProfileContent.tsx:863` | Scraped URLs become `href` without a scheme check. | Allow `https?:` only.
16. low | `lib/sanitize.ts:36-44` | `target` allowed without forcing `rel`. | `afterSanitizeAttributes` hook.
17. low | `app/sitemap.ts:580-590` → `lib/glossaryCategories.ts:265` | One glossary failure 500s the whole sitemap on a cold cache. | Catch and omit.
18. low | `app/pricing/page.tsx:217-255` | `?success=true` fires the Ads conversion before confirmation. | Fire after `confirmCheckout` returns active.

`proxy.ts`: no defects (bounded caches, API-down passthrough, correct rewrite scheme).

Verified solid: all `params`/`searchParams` awaited; both server actions that matter verify callers; 404-vs-throw discipline on most ISR pages; race guards in insiders/companies/properties clients; admin layouts gated with backend enforcement; double-submit guards on checkout and onboarding; `dangerouslyAllowSVG` off; no open redirects.

## Frontend: components, lib, hooks, contexts

1. high | `lib/api.ts:67-99` + `contexts/AuthContext.tsx:118-250` | Two refresh single-flights; one loses under the blacklist. | One shared refresh module.
2. high | `contexts/IdleTimeoutContext.tsx:129-137`; `AuthContext.tsx:79-96` | Per-tab idle, shared logout, no `storage` listener. | Shared activity + listener.
3. medium | `hooks/useForumWebSocket.ts:79`, `useInquiryWebSocket.ts:415`, `useEventWebSocket.ts:89`, `useEditorChat.ts:424` | Token in WS URL, mostly unencoded. | First-frame auth.
4. medium | `lib/chatStream.ts:237-241` | Blocking fallback re-POSTs after status events arrived: the model runs twice, quota charged twice. | `anyEventReceived` guard.
5. medium | `lib/chatStream.ts`, `hooks/useSocrates.ts` | No `AbortController`; closing the modal leaves generation running. | Thread an `AbortSignal`.
6. medium | three WebSocket hooks (cleanup blocks) | CONNECTING socket closed → 1006 → reconnect after unmount; flat 3 s retry forever. | `closingRef` + capped backoff (as `useEditorChat`).
7. medium | `contexts/CartContext.tsx:58-76`; `views/store.py:284-290` | Cart fetched on every page for every visitor, minting sessions and cart rows; guest-merge code is dead. | Lazy fetch; GET does not create; server-side merge.
8. medium | `contexts/AuthContext.tsx:98-115, 305-320` | Any non-OK `/auth/me/` treated as a dead token. | Only 401/403.
9. medium | `hooks/useSocrates.ts:113, 136-145` | Stale `isLoading` guard; snapshot `setMessages`: double send creates two dialogues. | `sendingRef`; functional updates.
10. medium | `lib/api.ts:125-136, 161-168` | Anonymous retry after failed refresh for any method; explicit `Authorization` callers (~60) skip refresh. | GET-only anonymous retry; refresh for explicit tokens.
11. medium | `components/store/ProductCard.tsx:233`, `CartSidebar.tsx:67`, `ShareToChat.tsx:126`; `CompactNewsFeed.tsx:79` | `next/image` on hosts outside `remotePatterns`. | `<img>` or `unoptimized`.
12. low-medium | `components/socrates/SocratesMarkdown.tsx:76,161`; `EvidencePanel.tsx:126`; `CoreShackCard.tsx:65` | `//evil` passes the internal-link test. | Compare origins.
13. low-medium | `lib/sanitize.ts:21-46` | Returns input untouched when there is no DOM. | Server guard.
14. low | `types/api.ts:2-33, 99-111`; `components/StructuredData.tsx:11` | Type drift vs serializers; unescaped JSON-LD in an unused component. | Fix or delete.
15. low | eleven hand-rolled modals; `PropertyCard.tsx:437-443` | No dialog role/focus trap/Esc; clickable `div` card. | Use `Modal`; `Link`.
16. low | misc | Beta CTA links to `/`; `Bearer null` in insidersAdmin; `router.replace` inside a state updater; `response.json()` on HTML errors; `limitReached` never resets; unencoded params in three API URLs. | Individual fixes.

Verified solid: DOMPurify URI regexp; markdown renderer emits no raw HTML; SSE parser split-frame handling; analytics events carry no PII; eleven components cancel stale responses; `Modal` scroll lock and focus trap; `useEditorChat` socket pattern; timezone-pinned formatting; CSV export; `useSyncExternalStore` snapshot stability.

## Repository hygiene

- Database dumps and `.env` files were never committed (GitHub history checked); local dumps and `Claude Conversations/` are gitignored.
- Tracked clutter: ~20 one-off debug scripts at `backend/` root and `backend/crawler_output.txt`.
- `claude_integration/client.py` (legacy, 304 lines) duplicates `client_optimized.py` and is still imported by `core/views/companies.py`.
- Tests: 47 backend test modules with 1,859 test functions; frontend has one unit test and the Playwright mobile suite. None were run for this audit.
