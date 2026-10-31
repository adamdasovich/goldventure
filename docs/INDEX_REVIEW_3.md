# JMI indexes: third review findings and the fix plan

Written 2026-10-12 from the max-effort review of `6efb29e..HEAD` (six finder passes;
the verification pass may still trim this list). Grouped by what the fix is, not by
finder. Line numbers are approximate.

## A. Redesign: holds, freezes and restatements (`core/index_calc.py`)

The current mechanism (one-day hold for a 50% move, 5x freeze until a split marker,
release keyed on "marker applied today") has five confirmed holes:

1. A forced recompute of the release day re-freezes the name at the old frozen price
   against the already-divided share count (`adjusted` is empty on a re-run).
2. A frozen name with no fresh close on a day is skipped by the check and flows at the
   unrestated print times the old count (a 10x jump), with no `held_names` entry.
3. A 2x to 4.99x consolidation passes the feed's 5x gate, is held one day, then flows
   as a 100% to 400% gain; a later restatement then divides the count with no divisor
   absorption, so the level drops a second time and the day is held on reconciliation.
4. A frozen name carries its freeze across a review: cap factors are solved on the
   actual close while the rescale prices it at the frozen value; nothing releases it
   except a split marker, which is wrong for a genuine re-rate.
5. `calculate_day` writes spells, events and the value without a transaction, and the
   first write is idempotent by marker, so a crash between them is unrecoverable.

Replace with one explicit state:

- Add `IndexConstituent.held_price` (nullable Decimal) and `held_since` (date). A name
  is **priced at `held_price` whenever it is set**, fresh close or not, every day, in
  `calculate_day`, `_rescale`, `propose` (cap factors) and `verify`. No more
  `prev.held_names` carried by implication.
- Set it when the close dated today is 5x or more (either way) from the previous close
  in use. Clear it (a) when a split marker newer than the spell's is applied, with the
  divisor absorbing `(restated_prev x shares_after - held x shares_before)`, or (b) by
  an admin action that accepts the print (`IndexEvent` kind `accept`, divisor-neutral
  switch from `held_price` to the actual previous close). The 50% one-day hold goes
  away: between 1.5x and 5x the print flows, the large-move email already reports it,
  and the admin's accept/restate choice is the control.
- The feed's `MAX_PRICE_RATIO` and the index's `FREEZE_RATIO` become one constant in
  `core/trading_calendar.py` (or a new `core/price_rules.py`).
- Wrap `calculate_day` (adjustments, release, value) in `transaction.atomic()`.
- `apply_split_adjustments`: apply the divisor absorption whenever the previous close in
  use was not restated (prev close date > marker `through` date), not only for frozen
  names; keep a per-spell log of applied markers so an older `through` restatement is
  not missed.
- `verify` uses `held_price` history from events, not `held_names`.

## B. Confirmed bugs, each a small fix

6. `claude_integration/client_optimized.py` `_get_server` has no `indexes` branch: the
   three Socrates tools are advertised and fail at call time. Add the branch (or fall
   back to the registry's server map).
7. `claude_integration/socrates.py` `sources_for_tool`: add an `indexes_` branch so the
   Evidence panel shows `/indexes/...` and profile links (rows live under `indexes`,
   `members`, `history`).
8. `core/reports/render.py`: the emailed HTML and PDF weekly report have no block for
   the new `indexes` snapshot key.
9. `components/reports/WeeklyReport.tsx`: add `indexes` to the sticky section nav.
10. Dates: every non-task reader uses `date.today()` (UTC on the droplet) while the
    tasks use the Toronto date. After 8 PM ET the admin command, `backfill(end=None)`,
    `company_index`, `next_reviews`, the views and `index_reconstitute` are a day
    ahead; `index_calculate` run in the evening writes a phantom day and can run
    month-end deletions early. One `today_et()` in the calendar module, used everywhere.
11. `propose_reconstitution_task` stamps `effective_date` with the raw third Friday;
    use `review_dates()` so a holiday roll-back matches the applied date.
12. `apply_reconstitution_task` and `index_reconstitute --apply` call
    `apply_reconstitution` without `RUN_LOCK`.
13. `IndexEvent` needs a unique constraint on `(index, date, kind)` for the kinds that
    use `update_or_create` (`hold`, `proposal`), or those calls must not be
    `update_or_create`.
14. `_start_index` anchors a restarting sub-index on partial 4:30 closes and the 6 PM
    recompute cannot refresh it (`calculate_day` returns None on an empty basket).
    Re-derive the anchor on a forced recompute, or anchor at the next day's first run.
15. `index_calculate --force` on a past day breaks the divisor chain downstream;
    refuse `--force` unless the day is the latest, or recompute forward.
16. A sub-index that falls under `min_members` writes no values, so every reader keeps
    serving the last value as published with a 0% week change. `index_summary` must
    report `not calculated since <date>` when the basket is empty.
17. Share-count sanity: a >2x change with no split row auto-drops the name (the comment
    says "held for review") and, because snapshots are written for members only, the
    baseline never refreshes, so the name is excluded at every later review. Also the
    split-row lookback starts at the earliest previous snapshot, so a correctly
    restated consolidation dated before it is flagged. Fix: snapshot every candidate
    at each review; look back to the previous snapshot of that company; make the flag
    a review-queue item with an admin "accept count" action instead of an auto-drop.
18. `assign_commodity` reads inactive projects (`projects.all()`); filter
    `is_active=True` like the rest of the platform.
19. `universe_queryset` ignores `approval_status`; pending or rejected user-submitted
    companies can enter and link to 404 profiles. Add `approval_status='approved'`.
20. `basket_weighting` mislabels an equal-weight basket when one factor is exactly 1.
    Store `weighting` on the spell (one more field) instead of inferring it.
21. `frontend/app/sitemap.ts` lists the five index URLs unconditionally; unpublished
    ones 404. Read the list from the API.
22. `IndexChart.tsx`: the rebasing anchor has no `price > 0` guard; a zero metal row
    poisons the scale for the whole chart.
23. Caches: `indexes:list` and `indexes:benchmark:*` are not cleared when
    `is_published` flips in the Django admin or when the daily run lands;
    `cache.delete_pattern` is a no-op on LocMem. Clear explicit keys from a
    `post_save` on `IndexDefinition` and at the end of `run_day`.
24. `core/views/stocks.py` `stock_quote` DB fallback looks up `MarketData` by
    `date == today`; with the holiday fetch skip it misses on holidays. Use
    on-or-before.
25. `STALE_PRICE_TRADING_DAYS = 3` was calibrated when holidays counted as trading
    days; the comment is stale and the alarm is a session later across holidays.
    Document, or lower to 2.
26. The second-Friday `proposal` event is stored but no public or admin surface shows
    it, while `/indexes` promises a Monday announcement. Expose it in
    `index_events` (public) and show the stored one on `/admin/indexes` with a
    "recompute" button instead of recomputing on every load.
27. `shares_as_of` ignores `day` whenever `Company.shares_outstanding` is set, and the
    third-Friday task recomputes the proposal from live data, so the "reference date"
    is a label. Snapshot every candidate's count on the reference date in
    `propose_reconstitution_task`; have `shares_as_of` read that snapshot for a past
    `day`; apply the stored proposal.
28. `Company.index_commodity` is not on the company serializers; the override is
    invisible to the company API. Add it (read-only for non-superusers).

## C. Deeper changes to decide on (not bugs, design)

29. **Trade-date stamping in the feed.** Stockwatch's `Last Tr` cell is parsed into
    `last_trade` and never used; stamping rows with the real trade date (as the Alpha
    Vantage branch does) would make the holiday skip, the index's holiday exclusions,
    the liquidity zero-day rule and the "halted names stop producing closes" premise
    all true at the source. Changes the feed's semantics for every consumer (a thin
    name would no longer get a row every day), so the coverage test and the stale
    alarm would need re-tuning. Worth a separate, owner-approved change.

    **Built 2026-10-31. Owner's decision the same evening on the coverage gate for equal-weighted baskets: N days (`FRESH_WINDOW_DAYS = 5`, a close inside the last five trading days counts as fresh, only on a day the master published), not a persisted quoted-through date.** `parse_last_trade` reads the `Last Tr` cell (a time of
    day = the fetch day; `Sep 28` / `May 07` = the most recent such date on or
    before today; ISO and month-day-year accepted too; anything else = None and
    the fetch day is stamped, logged) into `quote['trade_date']`. `save_price`
    writes a Stockwatch row only when the trade date is the fetch day; a last
    trade before it writes nothing (returns None, counted as `no_trade` by the
    fetch, never failed), and the past day is not written either: a stored row
    is Stockwatch's own print for that session, and the quote's volume / OHL
    are the fetch day's. A trade date after today or on a non-trading day is
    not stamped (warning). Yahoo / Alpha Vantage rows keep their own bar date.
    Readers: `closes_as_of` already took the latest close on or before the day,
    so a member with no row is priced exactly as its old copy was and the
    level is unchanged; it now counts as carried and not fresh. The stale
    alarm reads a cache marker the fetch sets for a name quoted two-sided but
    not traded (`record_price_quoted`) and waits `STALE_QUOTED_TRADING_DAYS`
    (10, the index's `STALE_REMOVE_DAYS`) for it; names with no quote keep
    the 3-day rule. Not changed, for the owner: `COVERAGE_MIN` 90% is a
    published rule and an equal-weighted sub-index (under 15 members) is now
    marked `carried` on any day one member does not trade (its level is
    right; `tests_indexes` pins it); the month-end removal of a name with no
    close for 10 trading days now applies to a thin name that simply did not
    trade; the continuity count mixes fetch-day rows and trade-day rows until
    30 trading days after the deploy; `backfill_price_history` would refill
    honest gaps with Yahoo's zero-volume copies if run on such a name.

30. **Rule-derived TSX holidays** instead of a hand-typed set (fixed dates with
    weekend observance, nth-Monday rules, Easter), so 2028 cannot silently be missed.
31. **Entry rules in the reconstructed period** scale with the feed's age; the
    methodology page discloses the history half but not the continuity half. Either
    disclose both or move the base date to where the real rule is satisfiable.
32. **Thresholds served by the API** (`rules` block from the `index_calc` constants)
    so the methodology page cannot drift; drop the dated "four days in August" sentence
    or compute it.

## Status (2026-10-12, same day)

A and B are built: `held_price` / `held_since` / `weighting` on the spell
(migration 0110), freeze on a 5x print against the previous close with no
one-day hold, divisor-neutral release on restatement or admin acceptance
(`accept_price`, `accept_count` on `/admin/indexes`), `calculate_day` in one
transaction, `today_et()` everywhere, the run lock on the apply paths, the
Socrates client and sources branches, the weekly HTML/PDF block, the
published-only sitemap, the cache version. C is in BACKLOG.md.

## Order

A first (it is where the money is), then 6 and 7 (the assistant is lying to users
today), 10 to 13 (operations on review days), then the rest of B. C items go to
BACKLOG.md for the owner.
