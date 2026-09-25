# Insider Activity (SEDI filings via TMX Money)

Insider trades — directors, officers and 10% holders buying or selling their
own company's securities — are filed on **SEDI** (System for Electronic
Disclosure by Insiders), run by the Alberta Securities Commission for the CSA.
This feature collects those filings per company, shows them on the company
profile and on `/insiders`, and is a **Prospector** feature (free while
`BETA_FREE_ACCESS` is on).

## Source and its terms

| Source                                                                                                          | Access                                                                                                                                                                                                                                 | Verdict (2026-09-24)                                            |
| --------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------- |
| sedi.ca                                                                                                         | Radware Bot Manager; blocks curl and headless Chrome. Terms forbid "any robot, spider or other automatic device" and commercial republication; they offer a data-reseller feed by written agreement (CSA Service Desk 1-800-219-5381). | Not scraped. The licence-clean route if ever needed.            |
| **TMX Money GraphQL** `POST https://app-money.tmx.com/graphql`, `getInsiderTransactions(symbol, monthDuration)` | Anonymous JSON, one row per SEDI transaction with issuer and insider numbers. CSE symbols take a `:CNX` suffix. Terms: personal / non-commercial use.                                                                                  | **In use.** Decision taken 2026-09-24 accepting the terms risk. |
| ceo.ca `new-api.ceo.ca/api/sedi/filings`                                                                        | Anonymous, complete mirror. Terms forbid commercial use and compiling into a database.                                                                                                                                                 | Not used.                                                       |
| TMX Datalinx "Insider Trades", INK Research, TSX Insider                                                        | Paid feeds.                                                                                                                                                                                                                            | To be priced (tmxwebstoresupport@tmx.com; INK 1-888-514-9991).  |

Known TMX gap, measured on 13 of our tickers against the ceo.ca mirror: three
returned nothing (NFG, BMET, NFLD) and two were months stale (PMET, CRI). TMX
keys on the current symbol, so renamed / graduated issuers drop out. Those
companies are the **coverage list** (below).

## Pieces

| Layer    | File                                                                                                                                                                                                                         |
| -------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Client   | `backend/mcp_servers/tmx_insider_client.py` — request, symbol candidates, `normalise_row`, `TMX_TYPE_CATEGORY` (TMX's own codes, not SEDI's)                                                                                 |
| Models   | `backend/core/models/insiders.py` — `InsiderFiling` (unique per company + `tmx_transaction_id`; `.signal()` / `.placements()` querysets), `InsiderCoverageState` (per company: `covered` / `no_data` / `no_symbol` / `error` / `disabled`, `symbol_override`), `InsiderFetchRun` |
| Task     | `backend/core/tasks_insiders.py` — `fetch_insider_filings_task`, beat `fetch-insider-filings-daily` at 21:30 ET on the `default` queue; read helpers `company_insider_summary`, `recent_insider_activity`, `coverage_report` |
| Config   | `INSIDER_PIPELINE` in `config/settings.py` (`INSIDER_PIPELINE_ENABLED`, `INSIDER_MAX_COMPANIES_PER_RUN`)                                                                                                                     |
| API      | `GET /api/companies/<id>/insider-activity/`, `GET /api/insiders/recent/?days=30`, `/api/admin/insider-pipeline/` (`coverage/`, `states/`, `runs/`, `fetch-now/`, `state/`) — `backend/core/views/insiders.py`                |
| Command  | `python manage.py insider_coverage [--all] [--runs N]`; `python manage.py reclassify_insider_filings [--apply]` after a change to `TMX_TYPE_CATEGORY`                                                                                                                                                                       |
| Frontend | `components/company/InsiderActivityPanel.tsx` (profile tab `?tab=insiders`), `app/insiders/`, `app/admin/insider-coverage/`, shared types in `lib/insiders.ts`                                                               |

## What the numbers mean

- **Signal = open-market trades of common shares** (TMX category
  `open_market`, "Acquisition or disposition in the public market"). Grants,
  exercises, plan purchases, buybacks and opening balances are stored and
  listed but excluded from buys / sells / net.
- **Placements** = category `private` (prospectus, prospectus exemption,
  carried out privately) with a positive amount — insiders taking up a
  financing.
- `amount` is signed (negative = disposition). `market_value` is a magnitude:
  TMX signs it like the amount, the client stores `abs()`, and the summaries
  add values. Falls back to `abs(amount) * unit_price` when TMX gives none.
- Dollar totals are **Canadian dollars only**. A filing priced in another
  currency (a US-listed line of a dual-listed issuer) is counted in rows
  and units and reported as `foreign_count`, never added to a CAD figure;
  there is no FX table to convert it. The board returns `buyers` and
  `sellers` as two lists so the tier gate stubs each side on its own.

## Gating

`@tier_gated(stub=('filings',))` / `stub=('buyers', 'sellers')` from
`core/entitlements.py`: below Prospector the first `FREE_PREVIEW_COUNT` rows
survive, the rest are reduced to identity fields with `is_locked`. The company
view also nulls the 90-day and 1-year windows and the values in the 30-day
window, keeping the counts as a teaser. `resolve_effective_tier` returns
`prospector` for everyone while `BETA_FREE_ACCESS` is on, so nothing is locked
during the beta and lifting it needs no code change. The frontend renders the
locked state from the payload (`UnlockBanner`, `LockedRow`) with the usual
`BETA_FREE_ACCESS ? "/" : "/pricing"` CTA.

## Superuser hub

`/admin/insiders` (sidebar "Insider Hub", and an "Insider Hub" button in the
superuser panel of `/dashboard`): pipeline tiles, this week's net buyers,
sellers and cluster buys, a finder over every listed company with coverage
status, conviction score, filings, latest trade and last fetch, links to the
profile's Insiders tab, the Django admin filings filtered to the company and
its coverage row, per-company Fetch, and the run history. Backed by
`GET /api/admin/insider-pipeline/companies/`.

## Coverage list

`/admin/insider-coverage` and `manage.py insider_coverage` show every listed
company TMX returned nothing for (`no_data`) or that has no TSX / TSX-V / CSE
ticker (`no_symbol`), **with its market**, the symbol tried and the last
result. Fix a `no_data` row by setting `symbol_override` (admin page "Symbol"
button, Django admin, or `POST /api/admin/insider-pipeline/state/`) to the
ticker TMX quotes it under, then "Fetch". `no_data` rows are re-asked weekly
anyway; `covered` rows nightly with a 3-month window; first contact asks for
36 months.

## Where the data surfaces

Every integration reads `core/insider_signals.py`: grouped queries over a set of
companies (`net_by_company`, `filings_in_window`, `participation_by_financing`,
`cluster_buys`, `top_movers`), never one query per company.

| Surface | What it shows | Where |
| --- | --- | --- |
| Company profile, Quick Stats | "Insiders" tile: 90-day net (entitled) or 30-day buys/sells; opens the Insiders tab | `components/company/InsiderQuickStat.tsx` |
| Company profile (SSR key facts) | "Insider trades (30 days)" row | `(profile)/page.tsx` fetches `?summary=1`; `CompanyProfileContent.tsx` |
| Company directory | "Insiders 90d" badge column and card row | `CompanySerializer.insider_activity` (attached per page in `CompanyViewSet.paginate_queryset`); `InsiderActivityBadge.tsx` |
| Daily briefing | Insider buy/sell/placement chips per watchlist company, stat strip, headline lead, AI facts | `views/dashboard.py build_briefing`; `DailyBriefing.tsx` |
| Weekly report | "Insider activity" section: net buyers, net sellers, cluster buys, placements; PDF and web; X post clause | `core/reports/insider_activity.py`, `render.py`, `WeeklyReport.tsx`, `social/weekly_post.py` |
| Unusual Activity Detector | Insider trades within ±5 days of a volume spike, counted as an explanation | `investor_tools.unusual_activity` `related_insiders` |
| Dilution Tracker, Warrant Overhang Radar | Insider take-up per round | `insider_participation` on rows / tranches |
| Peer Comparison | "Insider Net 90d" metric row | `insider_net_90d`, `insider_direction` |
| News Catalyst Calendar | "Insider trades" column with the events | `insider_trades`, `insider_events` |
| Open and closed financings | "Insiders took C$X (N% of the round, M insiders)" | `FinancingRowSerializer.insider_participation` (context map from the view) |
| CSV export | "Insider Net 90d (CAD)", "Last Insider Trade" | `views/exports.py` |
| Assistant | `insiders_company_summary`, `insiders_recent_buying`, `insiders_search_insider` | `mcp_servers/insiders_tools.py`, registry prefix `insiders_` |
| Guides | Newsletter guide links the SEDI mention to `/insiders` | |

**Cluster buys** (`cluster_buys` / `cluster_for_companies`): two or more
distinct insiders buying on the open market within ten days, ending inside
the window. Shown as a callout on the profile Insiders tab, a section on
`/insiders` (cached 15 min per window and market), a chip and headline lead
in the daily briefing, and a line in the weekly report. Below Prospector the
fact of a cluster is visible; dollars and names are not.

**Conviction score** (`core/insider_conviction.py`): 0–100 with 50 neutral,
six documented components (net flow vs the float ±30, CEO/CFO trading
+15/−10, repeat buyers +10/sellers −5, cluster +15, timing vs the 52-week
range +10/−5, breadth ±5) over 90 days; None without open-market trades.
Stored on `InsiderCoverageState` (migration 0089) by the nightly fetch and
`manage.py recompute_insider_conviction`; shown on the profile (breakdown
Prospector-only), the board (`?sort=conviction`), the directory badge
tooltip and the assistant. The CEO/CFO match is by name against the company
record; SEDI carries no titles.

**Insider profile pages** (`/insiders/people`, `/insiders/people/<insider_number>`):
public and indexable, one page per SEDI insider number across every
company; names, companies, roles and counts for everyone, dollars and the
filing list past the preview for Prospector. Sitemap entries come from
`GET /api/insiders/people/sitemap/`.

**Price overlay** (`?series=1` on the company endpoint,
`components/company/InsiderPriceChart.tsx`): a year of closes with the
open-market trades placed on the line and the volume-weighted average insider
purchase price as a reference; below Prospector the dots keep date and
direction only.

**Insider Placement Tracker** (`/investor-tools/insider-placements`,
`GET /api/tools/insider-placements/`): every round announced in the window
with the insider take-up matched to it, filterable by market and minimum
insider share; cached 15 min per filter set.

Placement take-up matches an insider's placement filing to a round by company,
a date window (a week before the announcement to 45 days after the closing,
capped at ~6 months) and, when both prices are known, a price within 15% of
the round's. It is an inference, labelled as such in the UI.

## Deploy

```bash
cd /var/www/goldventure && git pull
cd backend && source venv/bin/activate && python manage.py migrate   # 0087, 0088
systemctl restart celery-worker celery-scrape celery-interactive celery-beat   # all import core/tasks.py
systemctl reload gunicorn
python manage.py shell -c "from core.tasks_insiders import fetch_insider_filings_task as t; t.delay()"   # first backfill, ~5 min
python manage.py insider_coverage
cd ../frontend && ./deploy.sh
```

The first run asks 36 months for every listed company (~200 requests, one per
second). Nightly runs are the same count with a 3-month window.
