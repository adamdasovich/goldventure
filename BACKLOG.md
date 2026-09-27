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
- [?] billing -- Stripe `payouts_enabled=False` and no bank account attached; the balance just accumulates. Must be fixed before real customers arrive <!-- 2026-09-27 -->

## Next up

- [ ] insiders -- 22 companies uncovered (16 `no_data`, 6 `no_symbol`) from the 2026-09-24 backfill; work the list with `manage.py insider_coverage` and `symbol_override` <!-- 2026-09-27 -->
- [ ] assistant -- confirm the 60-month news-embedding backfill actually finished (`/var/log/backfill_news_60m_20260914.log`); report final coverage <!-- 2026-09-27 -->
- [ ] seo -- mid-October: re-check GSC against the 2026-09-10 baseline and the 2026-09-14 news surface <!-- 2026-09-27 -->
- [ ] infra -- local `backend/venv` has been broken since 2026-09-16 (base interpreter gone); rebuild it or accept running all Django checks on the server <!-- 2026-09-27 -->
- [ ] infra -- drop `,celery` from `celery-scrape`'s `-Q` once `redis-cli llen celery` reaches 0 <!-- 2026-09-27 -->
- [ ] infra -- drop the `baseline-browser-mapping` grep filter from `deploy.sh` after the next Next.js upgrade (on 16.0.10) <!-- 2026-09-27 -->

## Someday

- [~] insiders -- licence-clean replacement for TMX Money before any commercial launch: ASC reseller feed or TMX Datalinx (`docs/INSIDER_ACTIVITY.md`) <!-- 2026-09-27 -->
- [~] billing -- revive the retired Miner tier (restore its `TIER_PRICING` entry, un-archive in Stripe) if a middle tier is ever wanted <!-- 2026-09-27 -->
- [~] billing -- re-enable the launch promo by putting `STRIPE_LAUNCH_PROMO_CODE` back in prod `.env` (the `EARLYACCESS50` coupon is still active) <!-- 2026-09-27 -->

---

## Done

### 2026-09

- [x] insiders -- Insider Activity end to end: TMX ingest, twelve integration points, conviction score, cluster-buy detector, placement tracker, insider pages, price overlay, Insider Hub
- [x] financings -- financing lifecycle refactor: one wizard, structures, LIFE, upsizes, tranches, close-in-place, Claude auto-fill
- [x] financials -- financial-documents pipeline: catalogue, GPU, sections, ChromaDB, quirk/replay loop
- [x] frontend -- weekly report as a native page off `data_snapshot` JSON
- [x] seo -- news surface: `/news`, commodity archives, per-company archives
