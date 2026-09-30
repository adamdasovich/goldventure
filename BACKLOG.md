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

- [ ] seo -- mid-October: re-check GSC against the 2026-09-10 baseline and the 2026-09-14 news surface <!-- 2026-09-27 -->
- [ ] infra -- drop the `baseline-browser-mapping` grep filter from `deploy.sh` after the next Next.js upgrade (on 16.0.10) <!-- 2026-09-27 -->

## Someday

- [ ] financials -- a year-end change needs a second calendar segment (old year-end + the date it changed): one learned year-end cannot read both eras of Tudor, Heliostar (March to December 2025) or ATEX (September to December). Until then: no lock, hand-fix post-change rows (`docs/FINANCIAL_DOCUMENTS_PIPELINE.md` §9) <!-- 2026-09-29 -->
- [ ] financials -- section classifier misses a statement titled on the line under a repeated company heading (Pacifica 869/871 cash flow and equity) and an untitled income statement (Emerita 2912); both marked reviewed <!-- 2026-09-29 -->
- [ ] financials -- Perpetua's 10-Qs (5313-5315) are catalogued as `annual_report`; Grizzly's site links its FY2025 annual files under the Q2 FY2026 labels (941, 942), so the real Q2 FY2026 filings were never captured <!-- 2026-09-29 -->
- [ ] financials -- troilusmining.com serves a certificate that fails the hostname check, so all 25 of its downloads fail (6049, 6061, 6062 kept as `failed`) <!-- 2026-09-29 -->
- [~] financials -- `_first_number` returning the note on `| Cash | 5 | 84 |` was reviewed and rejected, not deferred: `| Prepaid | 45 | 60 |` is structurally identical and must return 45, and two figures on a balance sheet are almost always two periods. Do not re-open without a new case <!-- 2026-09-28 -->
- [~] insiders -- licence-clean replacement for TMX Money before any commercial launch: ASC reseller feed or TMX Datalinx (`docs/INSIDER_ACTIVITY.md`) <!-- 2026-09-27 -->
- [~] billing -- revive the retired Miner tier (restore its `TIER_PRICING` entry, un-archive in Stripe) if a middle tier is ever wanted <!-- 2026-09-27 -->
- [~] billing -- re-enable the launch promo by putting `STRIPE_LAUNCH_PROMO_CODE` back in prod `.env` (the `EARLYACCESS50` coupon is still active) <!-- 2026-09-27 -->

---

## Done

### 2026-09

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
