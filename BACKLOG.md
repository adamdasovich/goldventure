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

- [ ] financials -- `_scale_multiplier` ([financial_filings.py:112](backend/core/reports/financial_filings.py#L112)) lets thousands beat millions unconditionally, so a millions-scale producer whose window also says "shares (in thousands)" scales by 1,000 -- a 1000x understatement no later check catches <!-- 2026-09-28 -->
- [ ] financials -- the block walk reads `parts[2:]` straight from `_table_rows` with no repeated-Docling-label strip, so a Revival-Gold-style row sets `unreadable` ([financial_filings.py:488](backend/core/reports/financial_filings.py#L488)) and discards a subtotal the `_ROW_LABELS` path ([financial_filings.py:734](backend/core/reports/financial_filings.py#L734)) would have read <!-- 2026-09-28 -->
- [ ] financials -- GR Silver Mining and Fortuna Mining 403 the droplet at the edge (Kinsta `ki-edge` + Cloudflare), including the plain homepage. NOT a user-agent problem: curl with any UA, curl with full browser headers, and a real headless Chromium `page.goto` all 403, while WebFetch from another network loads the site fine. A header change is a no-op -- the routes are a different egress (proxy) or skipping these hosts. 6 GR Silver + 2 Fortuna rows `failed`, and their `discovered` MDA rows will fail the same way when queued <!-- 2026-09-28, measured -->- [ ] financials -- `latest_catalogued` ([financial_filings.py:850](backend/core/reports/financial_filings.py#L850)) pulls every non-rejected catalogue row (5,588 today) into memory for a per-company max; a grouped `Max()` does it in SQL. Pre-existing, grows with the backlog we are draining <!-- 2026-09-28 -->
- [ ] insiders -- 22 companies uncovered (16 `no_data`, 6 `no_symbol`) from the 2026-09-24 backfill; work the list with `manage.py insider_coverage` and `symbol_override` <!-- 2026-09-27 -->
- [ ] assistant -- confirm the 60-month news-embedding backfill actually finished (`/var/log/backfill_news_60m_20260914.log`); report final coverage <!-- 2026-09-27 -->
- [ ] seo -- mid-October: re-check GSC against the 2026-09-10 baseline and the 2026-09-14 news surface <!-- 2026-09-27 -->
- [ ] infra -- local `backend/venv` has been broken since 2026-09-16 (base interpreter gone); rebuild it or accept running all Django checks on the server <!-- 2026-09-27 -->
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

- [x] insiders -- Insider Activity end to end: TMX ingest, twelve integration points, conviction score, cluster-buy detector, placement tracker, insider pages, price overlay, Insider Hub
- [x] financings -- financing lifecycle refactor: one wizard, structures, LIFE, upsizes, tranches, close-in-place, Claude auto-fill
- [x] financials -- financial-documents pipeline: catalogue, GPU, sections, ChromaDB, quirk/replay loop
- [x] frontend -- weekly report as a native page off `data_snapshot` JSON
- [x] seo -- news surface: `/news`, commodity archives, per-company archives
