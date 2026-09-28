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

- [ ] scraping -- 12 company records stale after renames / ticker changes, share price frozen since the change (Exploits since 2026-02, Romios and Happy Creek since 2026-04): New Found Gold NFGC (TSX), Osisko Dev -> Osisko Gold Group OGG, Scorpio SGLD, Goldgroup GORO, Tincorp -> Auro AURO, Trident ROCK (site now tridentresourcescorp.com), Romios -> Oreterra OTMC (10:1), Happy Creek -> Fox Tungsten FOXT, BeMetals -> Lightning LTNG, Exploits -> Epic Gold EPG (CSE), Troy -> Meta Critical Minerals MTTA (CSE), Omega Pacific ticker is OMGA not FSE. Also Western Uranium is CSE: WUC (record says OTC WSTRF), Silver Bow is NYSE American SBMT (record says `TO`/AIM), Red Paramount is private (record says public). Work each through the rename checklist (consolidation ratio + price split-adjust); then clear the matching `symbol_override` on its insider coverage row <!-- 2026-09-28 -->
- [ ] assistant -- confirm the 60-month news-embedding backfill actually finished (`/var/log/backfill_news_60m_20260914.log`); report final coverage <!-- 2026-09-27 -->
- [ ] seo -- mid-October: re-check GSC against the 2026-09-10 baseline and the 2026-09-14 news surface <!-- 2026-09-27 -->
- [ ] infra -- drop `,celery` from `celery-scrape`'s `-Q` once `redis-cli llen celery` reaches 0 <!-- 2026-09-27 -->
- [ ] infra -- drop the `baseline-browser-mapping` grep filter from `deploy.sh` after the next Next.js upgrade (on 16.0.10) <!-- 2026-09-27 -->

## Someday

- [~] financials -- `_first_number` returning the note on `| Cash | 5 | 84 |` was reviewed and rejected, not deferred: `| Prepaid | 45 | 60 |` is structurally identical and must return 45, and two figures on a balance sheet are almost always two periods. Do not re-open without a new case <!-- 2026-09-28 -->
- [~] insiders -- licence-clean replacement for TMX Money before any commercial launch: ASC reseller feed or TMX Datalinx (`docs/INSIDER_ACTIVITY.md`) <!-- 2026-09-27 -->
- [~] billing -- revive the retired Miner tier (restore its `TIER_PRICING` entry, un-archive in Stripe) if a middle tier is ever wanted <!-- 2026-09-27 -->
- [~] billing -- re-enable the launch promo by putting `STRIPE_LAUNCH_PROMO_CODE` back in prod `.env` (the `EARLYACCESS50` coupon is still active) <!-- 2026-09-27 -->

---

## Done

### 2026-09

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
