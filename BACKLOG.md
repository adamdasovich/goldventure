# Backlog

One line per item. Newest sections at top, `Done` at the bottom.

**Status:** `[ ]` not started | `[>]` in progress | `[?]` waiting on someone else | `[~]` parked | `[x]` done
**Areas:** scraping | financings | insiders | financials | assistant | frontend | seo | infra | billing | social
**Order = priority.** Top of a section is the next thing to pick up. There is no separate priority field.
**Dates** in `<!-- -->` are when the item was added, so stale ideas are visible.

---

## In progress

- [>] financials -- watch `mem_available_min_mb` / `resource_waits_seconds` for a week of nightly runs before raising `MAX_COMPANIES_PER_RUN` above 30 <!-- 2026-09-27, week started 2026-09-23 -->

## Waiting on someone else

- [?] social -- LinkedIn weekly autopost: Community Management API stuck on "Review in progress". On approval: `linkedin_auth --url`, approve, dry-run `post_weekly_to_linkedin`, post one with `--post`, set `LINKEDIN_AUTOPOST_ENABLED=true`, restart celery <!-- 2026-09-27, pending since 2026-09-13 -->

## Next up

- [ ] scraping -- Management tab: 18 company sites answer the server with a bot challenge (SiteGround "Robot Challenge Screen" sgcaptcha on Liberty Gold, Mayfair, Silver47, Gold X2, Radisson ...; Cloudflare on Fortuna, GR Silver; a loader on Fury Gold), so they are `unreachable` and retried on backoff. Decide whether they need another fetch route; an override cannot help while the challenge stands <!-- 2026-10-01 -->
- [ ] frontend -- Management tab: 14 `no_page` companies whose sites load (BNT Gold, Discovery Silver, Green Bridge, Kirkland Lake Discoveries, Rio Silver, Trinity One, Hi-View, Lightning, Chesapeake, Star Copper, FPX Nickel, Goldbank, Renforth ...): check each site by hand and set `team_url_override` where a team page exists <!-- 2026-10-01 -->
- [ ] jev -- approve or reject the two held report picks on /admin/document-queue: Mithril flag 262 and Gold Terra flag 129 (Approve queues with the 04:00 hunt, Process now starts a droplet) <!-- 2026-09-30 -->
- [ ] jev -- on or after 2026-10-08: re-run step 06's `purge_not_a_release_bodies --apply` and `audit_news_bodies --apply --ids` for the ids the p-news logs (`/root/decisions/p-news/`) list as inside the embed window <!-- 2026-09-30 -->
- [ ] jev -- review the 14 duplicate release groups where both copies carry the same kind of flag (left unmerged by the b154 merge) <!-- 2026-09-30 -->
- [ ] financing -- review Perseverance #425 upsize <!-- 2026-09-30 -->
- [ ] seo -- mid-October: re-check GSC against the 2026-09-10 baseline and the 2026-09-14 news surface <!-- 2026-09-27 -->
- [ ] infra -- drop the `baseline-browser-mapping` grep filter from `deploy.sh` after the next Next.js upgrade (on 16.0.10) <!-- 2026-09-27 -->

## Someday

- [ ] financials -- detect a year-end change from a transition cover at finalize ('fifteen months ended March 31, 2025', 'nine months ended December 31, 2025 and the year ended March 31, 2025') and fill `previous_fiscal_year_end_*` / `fiscal_year_end_changed_after` with a review flag, instead of a human entering it <!-- 2026-09-30 -->
- [~] financials -- `_first_number` returning the note on `| Cash | 5 | 84 |` was reviewed and rejected, not deferred: `| Prepaid | 45 | 60 |` is structurally identical and must return 45, and two figures on a balance sheet are almost always two periods. Do not re-open without a new case <!-- 2026-09-28 -->
- [~] insiders -- licence-clean replacement for TMX Money before any commercial launch: ASC reseller feed or TMX Datalinx (`docs/INSIDER_ACTIVITY.md`) <!-- 2026-09-27 -->
- [~] billing -- revive the retired Miner tier (restore its `TIER_PRICING` entry, un-archive in Stripe) if a middle tier is ever wanted <!-- 2026-09-27 -->
- [~] billing -- re-enable the launch promo by putting `STRIPE_LAUNCH_PROMO_CODE` back in prod `.env` (the `EARLYACCESS50` coupon is still active) <!-- 2026-09-27 -->

---

## Done

### 2026-10

- [x] frontend -- Management + Financial Statements tabs, tenth review's 15 findings: legacy rows kept until a team is read (the conviction fallback for 7 no-page companies), one filing chip per kind per period (182 duplicate rows), no C$ on a balance sheet with no currency line, a cut-off answer re-asked without bios (bios on record kept), matcher: AGM auditors / scrutineer / re-elections / trips / board lot / "elects to" struck, transitions and team advisers counted, Jev's outside-adviser engagements face the title test (2 of 1,197 titles over 180 days change), names on the page as whole words with a nickname or initial between, single-token CJK names and mononyms, bios cut at a real sentence end, narrower not-a-photo words and m.linkedin.com, vice / committee chairs not sorted as chair, admin-added people placed last, empty tab says what the last read found and still lists news, tab bar arrow keys + roving tabindex, doc corrections; 153 tests, 26 mutations caught <!-- 2026-10-02 -->
- [x] frontend -- Management tab, ninth review's 11 findings: the 75-day rule also runs on no-team nights (a vanished team page no longer keeps its team forever), a locked row answers to the admin's spelling (no duplicate card), Show on the tab makes a retired row current, a failed confirming read is tried once more then dropped, pending names kept only by reads that look at nothing, bilingual sites read in one language, wider release-id pattern, state loaded under the read lock, no "confirmed" date before any read, state's company read-only, panel schedule wording from `checks_enabled` / `news_watch`; 141 tests, 13 fixes mutation-checked <!-- 2026-10-02 -->
- [x] frontend -- Management tab, eighth review's 15 findings: a failed confirming read keeps the page's answer (no frozen tabs), pending names not seen again drop out on every path (no held/partial loop), admin "Show on the tab" for unverified rows and a re-onboard spares locked rows, run and read locks are django-redis locks (owner-only renew/release), the error path restores a snapshot, id-only query releases, last_checked counts every card, conviction ignores admin-hidden people; 13 companies with a stored release brought due for 2026-10-03; 130 tests, every fix mutation-checked <!-- 2026-10-02 -->
- [x] frontend -- Management tab, seventh review's 15 findings: editing an onboarding row no longer publishes it, run lock carries its holder's token and is renewed per company, query-string releases excluded again (207 on prod), each pending name keeps its own first-seen time (no dropped removals, no borrowed clock), `change_pending` only while `held`, admin form refuses duplicates and edits a read overtook, a raise is recorded by `refresh_company` itself with the memo put back, three cut pages fit, the tab hook keeps or clears data by sign-in state; 120 tests, every fix mutation-checked <!-- 2026-10-02 -->
- [x] frontend -- Management + Financial Statements tabs, sixth review's 15 findings: pages over the 120k budget keep their people (`overflow`), a held change needs a confirming read 12 h+ later and one run at a time (`mgmt-run-lock`), future-dated releases ignored, `change_pending` keeps the tab's note up, a read that raises backs off as `failed`, onboarding read on `scrape`, admin-added people shown, edge-blocked filings listed, empty year group, shared `useCompanyTab` hook keeps data on a failed refetch; 103 tests <!-- 2026-10-02 -->
- [x] frontend -- Management tab, fifth review's 15 findings: every known page failing is `partial` not `no_page`, people read from a refused release go (also on a no-page night), admin-locked rows never retired and renames keep the site spelling (migration 0102 backfills `read_name_key`), matcher false positives (Interim MD&A, New Executive Offices, a podcast) and misses (Adds Seasoned Mining Executive), release exclusion scheme-free and never the website, French release paths, Claude attempts fit before the soft limit, "Read on the next run" survives an in-flight read, dead-link filings only on a real certificate error; 94 tests <!-- 2026-10-02 -->
- [x] frontend -- Management + Financial Statements tabs, fourth review's 32 findings: a team change applies when two reads agree (`pending_change`, replaces the >50% hold), team links must be a label and releases are never team pages (the Military Metals case), shared Chromium replaced every 5 min (the browser cleanup was killing it at 01:45), memo outcome survives outages, `partial` retry, redirect/new-domain/changed-website discovery, 529 retried, matcher stems, midnight-Eastern scheduling, admin edits lock a person; 81 tests (migration 0101) <!-- 2026-10-01 -->
- [x] financials -- morning-after pass 2026-10-01: 23 flagged -> 9 (all queued for the GPU): Abitibi's June 30 year-end locked from its covers, dotted date forms ('31.12.19', '5.28.2018'), Alkane/Mandalay covers read, 25 dead Troilus www jobs cancelled so the cleanup retry stops <!-- 2026-10-01 -->

- [x] frontend -- Management + Financial Statements tabs, third review's 32 findings: per-page retirement, letters-only page hash, run-start scheduling, admin `enabled` switch, read lock, WebForms/accordion/French/redirect/404 handling, matcher trusts only Jev/manual types, Financial Statements filings free (figures gated), free dry runs; 50 tests (6b13310, migration 0100). First pass 2026-10-01: 390 companies, 3,425 people, $11.35 <!-- 2026-10-01 -->
- [x] frontend -- Management tab news trigger: nightly sweep of 14 days of releases for management changes (classifier type or action+role title test); a hit is read that night, then every 2 days for 14 days until the page changes; "Recent management news" line on the tab (cf41d16, migration 0099) <!-- 2026-10-01 -->
- [x] frontend -- company profile Financial Statements + Management tabs, Prospector-gated (free in beta), hidden when empty; Management read from company sites by Sonnet 5.5 with page-text checks, nightly 1:30 AM ET, ~$0.03 a company; tab bar scrolls with edge fades (6a98410, 9851f79; `docs/MANAGEMENT_DATA.md`) <!-- 2026-10-01 -->

### 2026-09

- [x] jev -- third code review's 26 findings fixed: Approve now queues a held pick with the nightly hunt (Process now for a droplet at once), duplicate-URL and concurrent approvals, cancelled jobs, submit/dismiss races, rejection survives URL variants, 21-day hold expiry, 'manual' release-type source, catch-up time budget, aliases (company-named, separators, short stems, one place rule, accents), venue volume reference; migration 0097 <!-- 2026-09-30 -->
- [x] infra -- frontend deploys failed twice on `ECONNRESET` mid-prerender: a build's ~5k API calls push each gunicorn worker past `--max-requests 5000` and the ~4s recycle reset the single 2s retry. `fetchWithRetry` now retries at 2s and 5s (2fb91df); reload gunicorn before re-running a failed deploy <!-- 2026-09-30 -->
- [x] frontend -- company profile: market cap as price x shares in the listing currency (was the stored USD figure) in the header strip and Key facts; tab section and Overview-to-About spacing tightened, the rep card owns its own top margin (6197336, a28ff20, 6f85ed5) <!-- 2026-09-30 -->
- [x] frontend -- company profile header, stock row and projects compacted: text-link document row, `HeaderStat` strip (price, change, volume, 52-wk, market cap, shares out, insiders) in place of five glass cards, projects as a table with shared `lib/projectStages` labels; forum pill dropped, invented "Gold" defaults dropped, `multi_metal` de-snaked (952e996, 5e37f65, 51e1512) <!-- 2026-09-30 -->
- [x] frontend -- company profile: 52-week range tile (replaces the hardcoded Status tile) from Yahoo's chart meta; the Change tile was a 5-day move (`chartPreviousClose` with `range=5d`), now the session's own change (720a123) <!-- 2026-09-30 -->
- [x] financials -- a changed year-end is two calendars on the hunt state (`FiscalCalendar`); twelve changes recorded (Tudor, Heliostar, ATEX, South Pacific, Altius, Gold Terra, Cosa, Dakota, West Red Lake, Silver Storm, Blue Lagoon, Amerigo) and the catalogue replayed; a consistency scan (annual off its year-end, fiscal year / quarter off the calendar) is down to South Pacific's one transition quarter <!-- 2026-09-30 -->
- [x] financials -- follow-ups settled: Perpetua 10-Q/10-K forms, Grizzly's mislinked Q2 files rejected, Troilus moved to its bare host (cert lacks www.) and 21 downloads requeued, classifier reads long statement titles / bracketed row labels / 'Note N:' headings (569 chunks relabelled), `check_counts` cache key fixed; queue 0 <!-- 2026-09-30 -->
- [x] financials -- review queue 786 -> 2 (both queued for the GPU): parser fixes for 20+ filename shapes, queue = live rows only, Mark reviewed, year-end lock, `read_financial_covers`, `apply_financial_decisions` (three files in `c:/tmp/decisions/`); Apollo FYE Nov 30, Blue Lagoon and South Pacific Mar 31, Torr Apr 30 <!-- 2026-09-30 -->
- [x] infra -- legacy `celery` queue drained (llen 0); `celery-scrape` now consumes `scrape` only <!-- 2026-09-28 -->
- [x] assistant -- 60-month news-embedding backfill finished 2026-09-15 (the `_20260914` log was the run killed by the memory hang; the rerun is `backfill_news_60m_20260915_queued.log`): 3,356 items, 0 failed. Coverage now ~61% of both `NewsRelease` (11,282 / 18,570) and `CompanyNews` (9,530 / 15,706); only 47 unembedded rows hold a body, the rest never yielded text <!-- 2026-09-28 -->
- [x] scraping -- 15 stale company records fixed: 7 renames, 6 ticker/exchange corrections (NFGC, SGLD, GORO, ROCK, OMGA, WUC/CSE), Silver Bow -> SBMT/NYSE American, Red Paramount -> private. Frozen post-change price rows deleted; split-adjusted Goldgroup x4, BeMetals x10, Exploits x5 in StockPrice + MarketData; insider overrides cleared; Chroma profiles re-stored; frontend rebuilt <!-- 2026-09-28 -->
- [x] insiders -- 22 uncovered companies worked: 13 fixed with `symbol_override` (1,285 filings fetched), 5 with no Canadian listing `disabled`, 4 are TMX's own gaps (COPR, EXCL, MAX, MUN; noted on their rows). Coverage 368 / 377 <!-- 2026-09-28 -->
- [x] financials -- GR Silver / Fortuna edge 403s: skipped, not proxied. `EDGE_BLOCKED_HOSTS` in `tasks_financials.py`; hunt no longer crawls them, 21 `discovered` rows archived, 8 `failed` left as is. Remove a host + `reclassify --apply` to undo <!-- 2026-09-28 -->
- [x] billing -- Stripe payouts: live bank account attached <!-- 2026-09-28 -->
- [x] infra -- local `backend/venv` was never broken; VS Code had auto-selected a dead pipenv env (anaconda3 base gone) and put it first on PATH. Workspace now points at `backend/venv`, dead envs deleted <!-- 2026-09-28 -->
- [x] financials -- scale precedence: a dollar-bound phrase decides, share/unit counts never do, an unqualified tie publishes nothing (was: thousands always won, understating a millions producer 1000x) <!-- 2026-09-28 -->
- [x] financials -- block walk strips a label Docling repeated into the first cell (Revival Gold), same helper as the labelled-row path <!-- 2026-09-28 -->
- [x] financials -- `latest_catalogued` is one grouped `Max()` in SQL instead of loading every catalogue row <!-- 2026-09-28 -->
- [x] insiders -- Insider Activity end to end: TMX ingest, twelve integration points, conviction score, cluster-buy detector, placement tracker, insider pages, price overlay, Insider Hub
- [x] financings -- financing lifecycle refactor: one wizard, structures, LIFE, upsizes, tranches, close-in-place, Claude auto-fill
- [x] financials -- financial-documents pipeline: catalogue, GPU, sections, ChromaDB, quirk/replay loop
- [x] frontend -- weekly report as a native page off `data_snapshot` JSON
- [x] seo -- news surface: `/news`, commodity archives, per-company archives
