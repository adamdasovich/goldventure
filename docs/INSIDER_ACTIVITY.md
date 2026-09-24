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

## Coverage list

`/admin/insider-coverage` and `manage.py insider_coverage` show every listed
company TMX returned nothing for (`no_data`) or that has no TSX / TSX-V / CSE
ticker (`no_symbol`), **with its market**, the symbol tried and the last
result. Fix a `no_data` row by setting `symbol_override` (admin page "Symbol"
button, Django admin, or `POST /api/admin/insider-pipeline/state/`) to the
ticker TMX quotes it under, then "Fetch". `no_data` rows are re-asked weekly
anyway; `covered` rows nightly with a 3-month window; first contact asks for
36 months.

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
