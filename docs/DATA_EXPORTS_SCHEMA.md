# Schema reference (generated 2026-11-04)

Every Django model: table, production row count and on-disk size (tables + indexes + TOAST) read on 2026-11-04, export class, and every concrete field. Reverse relations are omitted; M2M fields are listed on the side that declares them. Generated from model introspection and a read-only production probe; it is a snapshot, not maintained by hand. Classes are defined in [DATA_EXPORTS.md](DATA_EXPORTS.md) §1.4. A class in the Notes column overrides the table's class for that column.


## Companies and accounts (users.py)


### Company

`companies` · 398 rows · 1.2 MB · **Public** · Issuer profile: listing, HQ, officers, share count, price, market cap. Hub of the schema.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| name | CharField(200) |  |  |
| slug | SlugField(220) |  |  |
| legal_name | CharField(200) |  |  |
| former_names | TextField |  |  |
| ticker_symbol | CharField(10) |  |  |
| exchange | CharField(20) |  | choices: tsx, tsxv, cse, otc, asx, aim, nyse, nyse_american, nasdaq, other |
| status | CharField(20) |  | choices: private, public, public_cpc, subsidiary |
| incorporation_date | DateField | yes |  |
| jurisdiction | CharField(100) |  |  |
| website | CharField(200) |  |  |
| news_url | CharField(200) |  |  |
| last_working_news_url | CharField(200) |  | **Admin** |
| use_egress_proxy | BooleanField |  | **Admin** |
| last_discovered_at | DateTimeField | yes |  |
| headquarters_city | CharField(100) |  |  |
| headquarters_country | CharField(100) |  |  |
| ceo_name | CharField(200) |  |  |
| cfo_name | CharField(200) |  |  |
| ir_contact_name | CharField(200) |  | **Admin** |
| ir_contact_email | CharField(254) |  | **Admin** |
| ir_contact_phone | CharField(20) |  | **Admin** |
| market_cap_usd | DecimalField | yes |  |
| shares_outstanding | BigIntegerField | yes |  |
| shares_outstanding_source | CharField(20) |  |  |
| shares_outstanding_as_of | DateField | yes |  |
| current_price | DecimalField | yes |  |
| description | TextField |  |  |
| logo_url | CharField(200) |  |  |
| is_active | BooleanField |  |  |
| index_commodity | CharField(20) |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| is_deleted | BooleanField |  |  |
| deleted_at | DateTimeField | yes |  |
| deleted_by | ForeignKey | yes | → User (SET_NULL); **Admin** |
| tagline | CharField(500) |  |  |
| logo_file | FileField(100) | yes |  |
| source_website_url | CharField(200) |  |  |
| auto_populated | BooleanField |  | **Admin** |
| last_scraped_at | DateTimeField | yes |  |
| data_completeness_score | IntegerField |  | **Admin** |
| requires_manual_review | BooleanField |  | **Admin** |
| general_email | CharField(254) |  | **Admin** |
| media_email | CharField(254) |  | **Admin** |
| general_phone | CharField(30) |  | **Admin** |
| linkedin_url | CharField(200) |  |  |
| twitter_url | CharField(200) |  |  |
| facebook_url | CharField(200) |  |  |
| youtube_url | CharField(200) |  |  |
| street_address | CharField(300) |  |  |
| postal_code | CharField(20) |  |  |
| approval_status | CharField(20) |  | choices: pending_approval, approved, rejected; **Admin** |
| company_size | CharField(20) |  | choices: 1-10, 11-50, 51-200, 201-500, 501-1000, 1000+ |
| industry | CharField(100) |  |  |
| contact_email | CharField(254) |  | **Admin** |
| brief_description | CharField(2000) |  |  |
| presentation | TextField |  |  |
| rejection_reason | TextField |  | **Admin** |
| submitted_by | ForeignKey | yes | → User (SET_NULL); **Admin** |
| reviewed_by | ForeignKey | yes | → User (SET_NULL); **Admin** |
| reviewed_at | DateTimeField | yes | **Admin** |
| is_user_submitted | BooleanField |  |  |

### User

`users` · 144 rows · 0.1 MB · **Own rows** · Account. Own profile only; the password hash is X.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| password | CharField(128) |  | **Never** |
| last_login | DateTimeField | yes |  |
| is_superuser | BooleanField |  | **Admin** |
| username | CharField(150) |  | unique |
| first_name | CharField(150) |  |  |
| last_name | CharField(150) |  |  |
| email | CharField(254) |  |  |
| is_staff | BooleanField |  | **Admin** |
| is_active | BooleanField |  |  |
| date_joined | DateTimeField |  |  |
| user_type | CharField(20) |  | choices: admin, company, investor, analyst, mining_company, prospector, broker, student |
| company | ForeignKey | yes | → Company (SET_NULL) |
| phone | CharField(20) |  |  |
| linkedin_url | CharField(200) |  |  |
| bio | TextField |  |  |
| last_briefing_seen | DateTimeField | yes |  |
| email_briefing_enabled | BooleanField |  |  |
| email_weekly_industry_report_enabled | BooleanField |  |  |
| email_alerts_enabled | BooleanField |  |  |
| alert_preferences | JSONField |  |  |
| welcome_email_sent_at | DateTimeField | yes |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| groups | ManyToManyField |  | → Group |
| user_permissions | ManyToManyField |  | → Permission |

### WeeklyMailLog

`weekly_mail_logs` · 143 rows · 0.1 MB · **Admin** · One row per weekly email delivered (dedupe ledger).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey |  | → User (CASCADE) |
| kind | CharField(20) |  | choices: briefing, industry_report, alerts |
| week_ending | DateField |  |  |
| sent_at | DateTimeField |  |  |
| window_end | DateTimeField | yes |  |

## Projects, resources, studies, financings (mining.py)


### Project

`projects` · 1,374 rows · 0.7 MB · **Public** · Mineral project: stage, commodity, country, ownership, flagship (coordinates on 1 of 1,360).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (CASCADE) |
| name | CharField(200) |  |  |
| aliases | JSONField |  |  |
| project_stage | CharField(30) |  | choices: grassroots, early_exploration, advanced_exploration, resource, pea, pfs, fs, permitting, development, production, care_maintenance, closed |
| primary_commodity | CharField(20) |  | choices: gold, silver, platinum, palladium, lithium, cobalt, nickel, graphite, manganese, rare_earths, copper, zinc … |
| country | CharField(100) |  |  |
| province_state | CharField(100) |  |  |
| latitude | DecimalField | yes |  |
| longitude | DecimalField | yes |  |
| description | TextField |  |  |
| ownership_percentage | DecimalField |  |  |
| acquisition_date | DateField | yes |  |
| last_drill_program | DateField | yes |  |
| is_flagship | BooleanField |  |  |
| is_active | BooleanField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### FinancingStructure

`financing_structures` · 521 rows · 0.2 MB · **Subscriber** · One security class within a financing (units, FT shares...) with its own price and warrant terms.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| financing | ForeignKey |  | → Financing (CASCADE) |
| kind | CharField(20) |  | choices: wc_shares, wc_units, ft_shares, ft_units, ft_shares_s2, ft_units_s2 |
| amount | DecimalField |  |  |
| price | DecimalField | yes |  |
| securities_count | BigIntegerField | yes |  |
| warrants_per_unit | DecimalField | yes |  |
| warrant_strike_price | DecimalField | yes |  |
| warrant_expiry_date | DateField | yes |  |
| sort_order | PositiveSmallIntegerField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### Financing

`financings` · 513 rows · 0.6 MB · **Subscriber** · Capital raise: type, status, dates, amount (native currency, usually CAD), price, warrants, agent.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (PROTECT) |
| financing_type | CharField(30) |  | choices: private_placement, bought_deal, rights_offering, warrant_exercise, debt, royalty_stream, other |
| status | CharField(20) |  | choices: announced, closing, closed, cancelled |
| is_life | BooleanField |  |  |
| announced_date | DateField |  |  |
| closing_date | DateField | yes |  |
| amount_raised_usd | DecimalField |  |  |
| original_amount | DecimalField | yes |  |
| amount_closed_to_date | DecimalField | yes |  |
| price_per_share | DecimalField | yes |  |
| shares_issued | BigIntegerField | yes |  |
| has_warrants | BooleanField |  |  |
| warrant_strike_price | DecimalField | yes |  |
| warrant_expiry_date | DateField | yes |  |
| use_of_proceeds | TextField |  |  |
| lead_agent | CharField(200) |  |  |
| press_release_url | CharField(500) |  |  |
| notes | TextField |  | **Admin** |
| is_closed | BooleanField |  |  |
| closed_at | DateTimeField | yes |  |
| closed_by | ForeignKey | yes | → User (SET_NULL); **Admin** |
| source_news_flag | ForeignKey | yes | → NewsReleaseFlag (SET_NULL); **Admin** |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| is_deleted | BooleanField |  |  |
| deleted_at | DateTimeField | yes |  |
| deleted_by | ForeignKey | yes | → User (SET_NULL); **Admin** |

### ResourceEstimate

`resource_estimates` · 393 rows · 0.1 MB · **Public** · NI 43-101 / JORC estimate per project and category (Au/Ag/Cu columns only).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| project | ForeignKey |  | → Project (CASCADE) |
| category | CharField(20) |  | choices: inferred, indicated, measured, mni, proven, probable |
| standard | CharField(20) |  | choices: ni43101, jorc, samrec, other |
| tonnes | DecimalField |  |  |
| gold_grade_gpt | DecimalField | yes |  |
| gold_ounces | DecimalField | yes |  |
| silver_grade_gpt | DecimalField | yes |  |
| silver_ounces | DecimalField | yes |  |
| copper_grade_pct | DecimalField | yes |  |
| report_date | DateField |  |  |
| cutoff_grade | DecimalField | yes |  |
| effective_date | DateField |  |  |
| qualified_person | CharField(200) |  |  |
| report_url | CharField(200) |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### FinancingAmendment

`financing_amendments` · 72 rows · 0.1 MB · **Subscriber** · Dated change to a financing: upsize, tranche, close.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| financing | ForeignKey |  | → Financing (CASCADE) |
| kind | CharField(12) |  | choices: upsize, downsize, reprice, tranche, close, extend, supersede |
| previous_amount | DecimalField | yes |  |
| new_amount | DecimalField | yes |  |
| effective_date | DateField |  |  |
| source_news_flag | ForeignKey | yes | → NewsReleaseFlag (SET_NULL); **Admin** |
| press_release_url | CharField(500) |  |  |
| notes | TextField |  | **Admin** |
| created_by | ForeignKey | yes | → User (SET_NULL); **Admin** |
| created_at | DateTimeField |  |  |

### EconomicStudy

`economic_studies` · 57 rows · 0.0 MB · **Public** · PEA / PFS / FS headline economics per project (NPV, IRR, capex, AISC).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| project | ForeignKey |  | → Project (CASCADE) |
| study_type | CharField(20) |  | choices: pea, pfs, fs, updated_fs |
| release_date | DateField |  |  |
| npv_5_usd | DecimalField | yes |  |
| irr_percent | DecimalField | yes |  |
| payback_years | DecimalField | yes |  |
| annual_production_oz | IntegerField | yes |  |
| mine_life_years | DecimalField | yes |  |
| aisc_per_oz | DecimalField | yes |  |
| initial_capex_usd | DecimalField | yes |  |
| gold_price_assumption | DecimalField | yes |  |
| exchange_rate_assumption | DecimalField | yes |  |
| report_url | CharField(200) |  |  |
| qualified_person | CharField(200) |  |  |
| notes | TextField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

## Prices (market.py)


### MarketData

`market_data` · 78,693 rows · 27 MB · **Public · L** · Daily OHLCV per company from 2023 (one company back to 2005), plus that day's market cap in USD.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (CASCADE) |
| date | DateField |  |  |
| open_price | DecimalField |  |  |
| high_price | DecimalField |  |  |
| low_price | DecimalField |  |  |
| close_price | DecimalField |  |  |
| volume | BigIntegerField |  |  |
| change_amount | DecimalField |  |  |
| change_percent | DecimalField |  |  |
| currency | CharField(3) |  |  |
| source | CharField(50) |  |  |
| market_cap_usd | DecimalField | yes |  |
| created_at | DateTimeField |  |  |

### StockPrice

`stock_prices` · 73,773 rows · 31 MB · **Public · L** · Daily close/OHLC/volume per company since 2023-02. The index calculation reads this table.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (PROTECT) |
| close_price | DecimalField |  |  |
| volume | BigIntegerField |  |  |
| open_price | DecimalField | yes |  |
| high_price | DecimalField | yes |  |
| low_price | DecimalField | yes |  |
| change_amount | DecimalField |  |  |
| change_percent | DecimalField |  |  |
| currency | CharField(3) |  |  |
| source | CharField(50) |  |  |
| date | DateField |  |  |
| recorded_at | DateTimeField |  |  |

### MetalPrice

`metal_prices` · 4,903 rows · 1.1 MB · **Public · L** · Metal quote snapshots (bid/ask/change): precious twice daily since 2025-12-30, Cu since 2026-01-02, U/Li/Co since 2026-05-21, Ni/REE since 2026-09-22.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| metal | CharField(3) |  | choices: XAU, XAG, XPT, XPD, CU, NI, LI, CO, REE, U |
| bid_price | DecimalField |  |  |
| ask_price | DecimalField |  |  |
| change_amount | DecimalField |  |  |
| change_percent | DecimalField |  |  |
| high_price | DecimalField | yes |  |
| low_price | DecimalField | yes |  |
| unit | CharField(10) |  |  |
| source | CharField(50) |  |  |
| scraped_at | DateTimeField |  |  |

### CommodityPrice

`commodity_prices` · 0 rows · 0.0 MB · **Admin** · Unused (0 rows).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| commodity | CharField(20) |  | choices: gold, silver, copper, lithium, nickel, cobalt, zinc, lead, uranium, rare_earths |
| date | DateField |  |  |
| price | DecimalField |  |  |
| created_at | DateTimeField |  |  |

## JMI indexes (indexes.py)


### IndexConstituent

`market_index_constituents` · 2,012 rows · 1.1 MB · **Public** · Membership spells with share snapshot, cap factor, weight. held_price is A.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| index | ForeignKey |  | → IndexDefinition (CASCADE) |
| company | ForeignKey |  | → Company (PROTECT) |
| effective_from | DateField |  |  |
| effective_to | DateField | yes |  |
| shares | BigIntegerField |  |  |
| cap_factor | DecimalField |  |  |
| split_markers | JSONField |  | **Admin** |
| held_price | DecimalField | yes | **Admin** |
| held_since | DateField | yes | **Admin** |
| weighting | CharField(5) |  |  |
| weight | DecimalField | yes |  |
| commodity | CharField(20) |  |  |
| commodity_how | CharField(12) |  |  |
| entry_reason | CharField(20) |  | choices: base, reconstitution |
| exit_reason | CharField(20) |  | choices: reconstitution, acquired, stale, deactivated, delisted, share_count |
| created_at | DateTimeField |  |  |

### ShareCountSnapshot

`share_count_snapshots` · 1,407 rows · 0.4 MB · **Admin** · Share counts captured at each index review.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (PROTECT) |
| date | DateField |  |  |
| shares | BigIntegerField |  |  |
| source | CharField(40) |  |  |
| created_at | DateTimeField |  |  |

### IndexValue

`market_index_values` · 855 rows · 0.4 MB · **Public** · Daily level per index (divisor, return, coverage, status).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| index | ForeignKey |  | → IndexDefinition (CASCADE) |
| date | DateField |  |  |
| level | DecimalField |  |  |
| divisor | DecimalField |  |  |
| divisor_after | DecimalField |  |  |
| day_return | DecimalField | yes |  |
| constituents | PositiveIntegerField |  |  |
| fresh_weight | DecimalField |  |  |
| carried | PositiveIntegerField |  |  |
| held_names | JSONField |  |  |
| status | CharField(12) |  | choices: published, carried, held |
| note | CharField(200) |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### IndexEvent

`market_index_events` · 155 rows · 0.4 MB · **Public** · Every divisor change (entry, exit, correction, restatement).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| index | ForeignKey |  | → IndexDefinition (CASCADE) |
| date | DateField |  |  |
| kind | CharField(20) |  | choices: base, proposal, reconstitution, deletion, share_change, restatement, accept, hold, correction, review_failed |
| divisor_before | DecimalField | yes |  |
| divisor_after | DecimalField | yes |  |
| level | DecimalField | yes |  |
| detail | JSONField |  |  |
| created_at | DateTimeField |  |  |

### IndexDefinition

`market_indexes` · 5 rows · 0.1 MB · **Public** · The five JMI indexes: rules, base date, caps.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| code | SlugField(20) |  | unique |
| name | CharField(80) |  |  |
| commodity | CharField(20) |  |  |
| cap_weight | DecimalField |  |  |
| base_date | DateField |  |  |
| base_value | DecimalField |  |  |
| equal_weight_below | PositiveIntegerField |  |  |
| min_members | PositiveIntegerField |  |  |
| metal_symbol | CharField(3) |  |  |
| live_from | DateField | yes |  |
| is_published | BooleanField |  |  |
| created_at | DateTimeField |  |  |

## Insider activity (insiders.py)


### InsiderFiling

`insider_filings` · 41,129 rows · 48 MB · **Subscriber · L** · SEDI transaction via TMX Money: insider, relationship, type, amount, price, value, balance.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (PROTECT) |
| tmx_transaction_id | BigIntegerField |  |  |
| issuer_number | CharField(12) |  |  |
| insider_number | CharField(20) |  |  |
| insider_name | CharField(200) |  |  |
| relationship | CharField(120) |  |  |
| ownership_type | CharField(20) |  |  |
| transaction_date | DateField |  |  |
| filing_date | DateField | yes |  |
| tmx_type_code | PositiveSmallIntegerField |  |  |
| transaction_type | CharField(120) |  |  |
| category | CharField(16) |  | choices: open_market, private, plan, grant, exercise, expiry, conversion, compensation, buyback, corporate, transfer, other |
| security_designation | CharField(200) |  |  |
| underlying_security | CharField(200) |  |  |
| amount | DecimalField |  |  |
| unit_price | DecimalField | yes |  |
| price_currency | CharField(3) |  |  |
| market_value | DecimalField | yes |  |
| balance_after | DecimalField | yes |  |
| is_amendment | BooleanField |  |  |
| raw | JSONField |  | **Admin** |
| first_seen_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### InsiderCoverageState

`insider_coverage_states` · 387 rows · 0.6 MB · **Admin** · Per-company insider-fetch state and coverage verdict.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | OneToOneField |  | unique; → Company (CASCADE) |
| status | CharField(10) |  | choices: pending, covered, no_data, no_symbol, error, disabled |
| tmx_symbol | CharField(24) |  |  |
| symbol_override | CharField(24) |  |  |
| fetch_attempts | PositiveIntegerField |  |  |
| consecutive_empty | PositiveSmallIntegerField |  |  |
| last_fetch_at | DateTimeField | yes |  |
| next_fetch_at | DateTimeField | yes |  |
| last_window_months | PositiveSmallIntegerField |  |  |
| filings_count | PositiveIntegerField |  |  |
| latest_transaction_date | DateField | yes |  |
| latest_filing_date | DateField | yes |  |
| last_result | CharField(300) |  |  |
| last_error | TextField |  |  |
| notes | TextField |  |  |
| conviction_score | PositiveSmallIntegerField | yes |  |
| conviction | JSONField |  |  |
| conviction_at | DateTimeField | yes |  |
| updated_at | DateTimeField |  |  |

### InsiderFetchRun

`insider_fetch_runs` · 47 rows · 0.1 MB · **Admin** · Insider-fetch run log.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| started_at | DateTimeField |  |  |
| finished_at | DateTimeField | yes |  |
| status | CharField(12) |  | choices: running, completed, failed |
| dry_run | BooleanField |  |  |
| companies_selected | PositiveIntegerField |  |  |
| companies_fetched | PositiveIntegerField |  |  |
| requests_made | PositiveIntegerField |  |  |
| filings_new | PositiveIntegerField |  |  |
| filings_updated | PositiveIntegerField |  |  |
| companies_covered | PositiveIntegerField |  |  |
| companies_no_data | PositiveIntegerField |  |  |
| companies_no_symbol | PositiveIntegerField |  |  |
| errors | PositiveIntegerField |  |  |
| stats | JSONField |  |  |
| error_message | TextField |  |  |

## Financial filings (financials.py)


### FinancialDocumentSection

`financial_document_sections` · 112,136 rows · 20 MB · **Admin** · Statement / MD&A chunk ranges. Figures derived from them (cash, working capital) are S.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| financial_document | ForeignKey |  | → FinancialDocument (CASCADE) |
| section_type | CharField(24) |  | choices: auditor_report, balance_sheet, income_statement, equity_changes, cash_flow, notes, mda_overview, mda_highlights, mda_exploration, mda_results, mda_liquidity, mda_related_party … |
| heading | CharField(300) |  |  |
| first_chunk_index | IntegerField |  |  |
| last_chunk_index | IntegerField |  |  |
| order | PositiveSmallIntegerField |  |  |

### FinancialDocument

`financial_documents` · 14,116 rows · 19 MB · **Public** · Catalogue of financial filings by company / kind / fiscal period. Review columns are A.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (PROTECT) |
| document | OneToOneField | yes | unique; → Document (SET_NULL) |
| processing_job | ForeignKey | yes | → DocumentProcessingJob (SET_NULL) |
| doc_kind | CharField(20) |  | choices: annual_fs, interim_fs, annual_mda, interim_mda, annual_report, aif, other_financial |
| fiscal_year | IntegerField | yes |  |
| fiscal_quarter | PositiveSmallIntegerField | yes |  |
| period_end | DateField | yes |  |
| period_end_inferred | BooleanField |  |  |
| includes_mda | BooleanField |  |  |
| source_url | CharField(2000) |  |  |
| canonical_url | CharField(2000) |  | unique |
| source_page | CharField(2000) |  |  |
| link_text | CharField(300) |  | **Admin** |
| context_text | CharField(500) |  | **Admin** |
| file_size_mb | DecimalField | yes |  |
| status | CharField(12) |  | choices: discovered, queued, processed, failed, rejected, archived |
| classification_score | IntegerField |  | **Admin** |
| classification_reasons | JSONField |  | **Admin** |
| error_message | TextField |  | **Admin** |
| sections_indexed | JSONField |  |  |
| chunks_count | IntegerField |  |  |
| review_flags | JSONField |  | **Admin** |
| needs_review | BooleanField |  | **Admin** |
| reviewed_flags | JSONField |  | **Admin** |
| discovered_at | DateTimeField |  |  |
| queued_at | DateTimeField | yes |  |
| processed_at | DateTimeField | yes |  |
| updated_at | DateTimeField |  |  |

### FinancialHuntState

`financial_hunt_states` · 395 rows · 0.3 MB · **Admin** · Per-company filing-hunt state (learned year-end, next visit).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | OneToOneField |  | unique; → Company (CASCADE) |
| hunt_status | CharField(12) |  | choices: pending, active, no_page, sedar_only, exhausted, disabled |
| financials_url | CharField(2000) |  |  |
| fiscal_year_end_month | PositiveSmallIntegerField | yes |  |
| fiscal_year_end_day | PositiveSmallIntegerField | yes |  |
| fiscal_year_end_locked | BooleanField |  |  |
| previous_fiscal_year_end_month | PositiveSmallIntegerField | yes |  |
| previous_fiscal_year_end_day | PositiveSmallIntegerField | yes |  |
| fiscal_year_end_changed_after | DateField | yes |  |
| latest_period_end | DateField | yes |  |
| awaiting_period_end | DateField | yes |  |
| awaiting_deadline | DateField | yes |  |
| crawl_attempts | PositiveIntegerField |  |  |
| misses_since_deadline | PositiveSmallIntegerField |  |  |
| last_crawl_at | DateTimeField | yes |  |
| next_crawl_at | DateTimeField | yes |  |
| last_result | CharField(300) |  |  |
| documents_found | PositiveIntegerField |  |  |
| notes | TextField |  |  |
| updated_at | DateTimeField |  |  |

### FinancialPipelineRun

`financial_pipeline_runs` · 56 rows · 0.1 MB · **Admin** · Filing-hunt run log with resource readings.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| started_at | DateTimeField |  |  |
| finished_at | DateTimeField | yes |  |
| status | CharField(20) |  | choices: running, completed, stopped_resources, failed |
| dry_run | BooleanField |  |  |
| companies_selected | PositiveIntegerField |  |  |
| companies_crawled | PositiveIntegerField |  |  |
| companies_skipped_resources | PositiveIntegerField |  |  |
| pages_fetched | PositiveIntegerField |  |  |
| candidates_seen | PositiveIntegerField |  |  |
| documents_new | PositiveIntegerField |  |  |
| documents_queued | PositiveIntegerField |  |  |
| documents_archived | PositiveIntegerField |  |  |
| mem_available_min_mb | IntegerField | yes |  |
| mem_available_max_mb | IntegerField | yes |  |
| load1_max | FloatField | yes |  |
| memory_psi_max | FloatField | yes |  |
| resource_waits_seconds | PositiveIntegerField |  |  |
| stats | JSONField |  |  |
| error_message | TextField |  |  |

## News, documents, people, pipelines (news.py)


### DocumentChunk

`document_chunks` · 390,004 rows · 606 MB · **Admin** · Docling text chunks of processed PDFs; mirrored 1:1 in Chroma document_chunks.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| document | ForeignKey |  | → Document (CASCADE) |
| chunk_index | IntegerField |  |  |
| page_number | IntegerField | yes |  |
| section_title | CharField(500) |  |  |
| text | TextField |  |  |
| token_count | IntegerField |  |  |
| chroma_id | CharField(100) | yes | unique |
| created_at | DateTimeField |  |  |

### NewsChunk

`news_chunks` · 305,067 rows · 796 MB · **Admin** · Release/article text split for RAG; mirrored 1:1 in Chroma news_chunks.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| news_release | ForeignKey | yes | → NewsRelease (CASCADE) |
| news_article | ForeignKey | yes | → NewsArticle (CASCADE) |
| company_news | ForeignKey | yes | → CompanyNews (CASCADE) |
| company | ForeignKey | yes | → Company (CASCADE) |
| content_type | CharField(20) |  | choices: news_release, news_article, company_news |
| chunk_index | IntegerField |  |  |
| section_title | CharField(500) |  |  |
| text | TextField |  |  |
| token_count | IntegerField |  |  |
| chroma_id | CharField(100) | yes | unique |
| source_title | CharField(500) |  |  |
| source_url | CharField(500) |  |  |
| source_date | DateField | yes |  |
| created_at | DateTimeField |  |  |

### NewsRelease

`news_releases` · 19,162 rows · 535 MB · **Public** · Company press release: title, date, type, URL, summary; full_text is the body (535 MB, not exported).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (CASCADE) |
| project | ForeignKey | yes | → Project (SET_NULL) |
| title | CharField(500) |  |  |
| release_type | CharField(30) |  | choices: drill_results, financing, resource_update, study_results, corporate, acquisition, management, other |
| release_date | DateField |  |  |
| summary | TextField |  |  |
| summary_model | CharField(60) |  | **Admin** |
| summary_generated_at | DateTimeField | yes |  |
| full_text | TextField |  | **Admin** |
| url | CharField(500) |  |  |
| is_material | BooleanField |  |  |
| release_type_source | CharField(10) |  | choices: jev, keywords, crawler, manual; **Admin** |
| jev_release_type | CharField(30) |  |  |
| jev_release_type_confidence | FloatField | yes | **Admin** |
| jev_reports_result | FloatField | yes | **Admin** |
| jev_management_change | FloatField | yes | **Admin** |
| jev_model | CharField(60) |  | **Admin** |
| body_status | CharField(12) |  | choices: , stored, short, challenge, not_found, duplicate, unsafe, error, rejected; **Admin** |
| body_attempts | PositiveSmallIntegerField |  | **Admin** |
| body_checked_at | DateTimeField | yes | **Admin** |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| search_vector | SearchVectorField |  | **Admin** |

### CompanyDocument

`company_documents` · 17,870 rows · 7.0 MB · **Admin** · Onboarding scraper's discovered documents (latest presentation / fact sheet).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (CASCADE) |
| document_type | CharField(30) |  | choices: presentation, fact_sheet, ni43101, financial_report, annual_report, quarterly_report, news_release, other |
| title | CharField(500) |  |  |
| description | TextField |  |  |
| source_url | CharField(200) |  |  |
| file_path | FileField(100) | yes |  |
| file_size_bytes | BigIntegerField | yes |  |
| file_format | CharField(20) |  |  |
| publication_date | DateField | yes |  |
| year | IntegerField | yes |  |
| page_count | IntegerField | yes |  |
| is_latest | BooleanField |  |  |
| processing_status | CharField(20) |  | choices: pending, processing, completed, failed |
| processing_error | TextField |  |  |
| processed_at | DateTimeField | yes |  |
| extracted_text | TextField |  |  |
| thumbnail_url | CharField(200) |  |  |
| relevance_score | FloatField |  |  |
| extracted_at | DateTimeField | yes |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### CompanyNews

`company_news` · 15,771 rows · 54 MB · **Admin** · Onboarding scraper's news rows; fallback only when a company has no NewsRelease.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (CASCADE) |
| title | CharField(500) |  |  |
| content | TextField |  |  |
| summary | TextField |  |  |
| source_url | CharField(500) |  |  |
| is_pdf | BooleanField |  |  |
| publication_date | DateField | yes |  |
| publication_datetime | DateTimeField | yes |  |
| news_type | CharField(30) |  | choices: general, drill_results, resource_estimate, financing, acquisition, management, exploration, production, regulatory, corporate |
| is_material | BooleanField |  |  |
| financing_type | CharField(30) |  | choices: none, private_placement, bought_deal, flow_through, rights_offering, debt, warrant_exercise, other |
| financing_amount | DecimalField | yes |  |
| financing_price_per_unit | DecimalField | yes |  |
| has_drill_results | BooleanField |  |  |
| best_intercept | CharField(200) |  |  |
| is_processed | BooleanField |  |  |
| processing_job | ForeignKey | yes | → DocumentProcessingJob (SET_NULL) |
| categories | JSONField |  |  |
| keywords | JSONField |  |  |
| extracted_at | DateTimeField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### DocumentProcessingJob

`document_processing_jobs` · 5,012 rows · 4.2 MB · **Admin** · GPU processing queue and results.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| url | CharField(500) |  |  |
| document_type | CharField(30) |  | choices: ni43101, pea, news_release, financial_statement, mda, annual_report, presentation, fact_sheet, other |
| company_name | CharField(200) |  |  |
| project_name | CharField(200) |  |  |
| status | CharField(20) |  | choices: pending, processing, completed, failed, cancelled |
| progress_message | TextField |  |  |
| error_message | TextField |  |  |
| retry_count | PositiveIntegerField |  |  |
| document | ForeignKey | yes | → Document (SET_NULL) |
| resources_created | IntegerField |  |  |
| chunks_created | IntegerField |  |  |
| created_at | DateTimeField |  |  |
| started_at | DateTimeField | yes |  |
| completed_at | DateTimeField | yes |  |
| processing_time_seconds | IntegerField | yes |  |
| created_by | ForeignKey | yes | → User (SET_NULL) |

### Document

`documents` · 4,918 rows · 1.8 MB · **Public** · Processed PDF catalogue: technical reports, presentations, financials (title, type, date, URL).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (CASCADE) |
| project | ForeignKey | yes | → Project (SET_NULL) |
| title | CharField(300) |  |  |
| document_type | CharField(30) |  | choices: ni43101, presentation, financial_stmt, mda, annual_report, factsheet, map, other |
| document_date | DateField | yes |  |
| file_url | CharField(500) |  |  |
| file_size_mb | DecimalField | yes |  |
| description | TextField |  |  |
| is_public | BooleanField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### CompanyPerson

`company_people` · 4,839 rows · 4.9 MB · **Subscriber** · Management / board / advisors read from company sites. Displayed rows only; email is A.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (CASCADE) |
| full_name | CharField(200) |  |  |
| role_type | CharField(30) |  | choices: board_director, executive, technical_team, advisor |
| title | CharField(200) |  |  |
| credentials | CharField(100) |  |  |
| biography | TextField |  |  |
| photo_url | CharField(1000) |  | **Admin** |
| photo_file | FileField(100) | yes | **Admin** |
| linkedin_url | CharField(500) |  |  |
| email | CharField(254) |  | **Admin** |
| is_director | BooleanField |  |  |
| is_current | BooleanField |  |  |
| last_seen_at | DateTimeField | yes |  |
| read_name_key | CharField(200) |  | **Admin** |
| admin_locked | BooleanField |  | **Admin** |
| source_url | CharField(1000) |  |  |
| extraction_confidence | FloatField |  | **Admin** |
| extracted_at | DateTimeField | yes |  |
| last_verified_at | DateTimeField | yes |  |
| display_order | IntegerField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### NewsScrapeJob

`news_scrape_jobs` · 3,712 rows · 0.7 MB · **Admin** · Industry-news scrape run log.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| status | CharField(20) |  | choices: pending, running, completed, failed |
| triggered_by | ForeignKey | yes | → User (SET_NULL) |
| is_scheduled | BooleanField |  |  |
| sources_processed | IntegerField |  |  |
| articles_found | IntegerField |  |  |
| articles_new | IntegerField |  |  |
| errors | JSONField |  |  |
| created_at | DateTimeField |  |  |
| started_at | DateTimeField | yes |  |
| completed_at | DateTimeField | yes |  |

### NewsArticle

`news_articles` · 2,355 rows · 2.2 MB · **Public · L** · Third-party industry news (Mining.com etc.): headline, link, summary.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| title | CharField(500) |  |  |
| url | CharField(200) |  | unique |
| source | ForeignKey |  | → NewsSource (CASCADE) |
| published_at | DateTimeField | yes |  |
| author | CharField(200) |  |  |
| summary | TextField |  |  |
| image_url | CharField(200) |  |  |
| tags | JSONField |  |  |
| scraped_at | DateTimeField |  |  |
| is_visible | BooleanField |  |  |

### NewsReleaseFlag

`news_release_flags` · 1,442 rows · 2.0 MB · **Admin** · Financing-detection queue over releases (Jev / regex), reviewed by superusers.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| news_release | OneToOneField |  | unique; → NewsRelease (CASCADE) |
| flagged_at | DateTimeField |  |  |
| detected_keywords | JSONField |  |  |
| detection_source | CharField(10) |  | choices: keywords, jev, both |
| jev_probability | FloatField | yes |  |
| jev_financing_type | CharField(30) |  |  |
| jev_stage | CharField(10) |  |  |
| jev_model | CharField(60) |  |  |
| extracted_terms | JSONField | yes |  |
| extracted_at | DateTimeField | yes |  |
| extraction_model | CharField(60) |  |  |
| status | CharField(30) |  | choices: pending, reviewed_financing, reviewed_false_positive |
| reviewed_by | ForeignKey | yes | → User (SET_NULL) |
| reviewed_at | DateTimeField | yes |  |
| created_financing | ForeignKey | yes | → Financing (SET_NULL) |
| review_notes | TextField |  |  |

### DismissedNewsURL

`dismissed_news_urls` · 827 rows · 2.2 MB · **Admin** · URLs rejected as non-releases, so the crawler skips them.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| url | CharField(2000) |  |  |
| normalized_url | CharField(500) |  |  |
| title | CharField(500) |  |  |
| normalized_title | CharField(500) |  |  |
| company | ForeignKey |  | → Company (CASCADE) |
| dismissed_at | DateTimeField |  |  |
| dismissed_by | ForeignKey | yes | → User (SET_NULL) |
| reason | CharField(100) |  |  |
| release_date | DateField | yes |  |

### FailedTaskLog

`failed_task_log` · 719 rows · 3.5 MB · **Admin** · Celery dead-letter log.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| task_name | CharField(255) |  |  |
| task_id | CharField(255) |  | unique |
| args | TextField |  |  |
| kwargs | TextField |  |  |
| exception_type | CharField(255) |  |  |
| exception_message | TextField |  |  |
| traceback | TextField |  |  |
| status | CharField(20) |  | choices: pending, reviewed, reprocessed, ignored |
| review_notes | TextField |  |  |
| reviewed_by | ForeignKey | yes | → User (SET_NULL) |
| reviewed_at | DateTimeField | yes |  |
| created_at | DateTimeField |  |  |

### ScrapingJob

`scraping_jobs` · 646 rows · 4.3 MB · **Admin** · Onboarding scrape jobs.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey | yes | → Company (SET_NULL) |
| company_name_input | CharField(300) |  |  |
| website_url | CharField(200) |  |  |
| job_type | CharField(20) |  | choices: preview, scrape_and_save |
| status | CharField(20) |  | choices: pending, running, success, partial, failed, cancelled |
| requeued_at | DateTimeField | yes |  |
| update_existing | BooleanField |  |  |
| sections_to_process | JSONField |  |  |
| sections_completed | JSONField |  |  |
| sections_failed | JSONField |  |  |
| data_extracted | JSONField |  |  |
| documents_found | IntegerField |  |  |
| people_found | IntegerField |  |  |
| news_found | IntegerField |  |  |
| error_messages | JSONField |  |  |
| error_traceback | TextField |  |  |
| started_at | DateTimeField | yes |  |
| completed_at | DateTimeField | yes |  |
| initiated_by | ForeignKey | yes | → User (SET_NULL) |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### CompanyVerificationLog

`company_verification_logs` · 339 rows · 0.2 MB · **Admin** · Onboarding verification scores.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (CASCADE) |
| status | CharField(20) |  | choices: complete, incomplete, needs_review, error |
| overall_score | IntegerField |  |  |
| issues | JSONField |  |  |
| fixes_applied | JSONField |  |  |
| created_at | DateTimeField |  |  |

### NewsReportFlag

`news_report_flags` · 322 rows · 0.6 MB · **Admin** · Technical-report detection queue over releases.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| news_release | OneToOneField |  | unique; → NewsRelease (CASCADE) |
| flagged_at | DateTimeField |  |  |
| detected_keywords | JSONField |  |  |
| status | CharField(30) |  | choices: pending, reviewed_processed, reviewed_false_positive |
| reviewed_by | ForeignKey | yes | → User (SET_NULL) |
| reviewed_at | DateTimeField | yes |  |
| report_url | CharField(2000) |  |  |
| report_type | CharField(20) |  | choices: ni43101, pea, pfs, dfs, mre, other |
| processing_job | ForeignKey | yes | → DocumentProcessingJob (SET_NULL) |
| review_notes | TextField |  |  |
| document_category | CharField(20) |  | choices: filed, results, forward, unknown |
| project_name | CharField(200) |  |  |
| hunt_status | CharField(20) |  | choices: pending, found, auto_queued, awaiting_approval, approved, not_found, exhausted, not_expected |
| hunt_attempts | PositiveIntegerField |  |  |
| last_hunt_at | DateTimeField | yes |  |
| next_hunt_at | DateTimeField | yes |  |
| expected_filing_by | DateField | yes |  |
| candidates | JSONField |  |  |

### NewsSummaryBatch

`news_summary_batches` · 79 rows · 0.1 MB · **Admin** · Message Batches submissions for release summaries.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| batch_id | CharField(80) |  | unique |
| request_count | IntegerField |  |  |
| status | CharField(20) |  |  |
| written | IntegerField |  |  |
| note | CharField(200) |  |  |
| created_at | DateTimeField |  |  |
| applied_at | DateTimeField | yes |  |

### FailedCompanyDiscovery

`failed_company_discoveries` · 14 rows · 0.1 MB · **Admin** · Failed onboarding attempts.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company_name | CharField(300) |  |  |
| website_url | CharField(200) |  |  |
| failure_reason | TextField |  |  |
| attempts | IntegerField |  |  |
| last_attempted_at | DateTimeField |  |  |
| resolved | BooleanField |  |  |
| resolved_at | DateTimeField | yes |  |
| resolved_by | ForeignKey | yes | → User (SET_NULL) |
| resolution_notes | TextField |  |  |
| resolved_company | ForeignKey | yes | → Company (SET_NULL) |
| created_at | DateTimeField |  |  |

### NewsSource

`news_sources` · 2 rows · 0.1 MB · **Admin** · Industry-news scraper configuration.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| name | CharField(200) |  |  |
| url | CharField(200) |  | unique |
| is_active | BooleanField |  |  |
| scrape_selector | CharField(500) |  |  |
| last_scraped_at | DateTimeField | yes |  |
| last_scrape_status | CharField(50) |  |  |
| articles_found_last_scrape | IntegerField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| created_by | ForeignKey | yes | → User (SET_NULL) |

## Management pipeline (management.py)


### ManagementScrapeState

`management_scrape_states` · 392 rows · 0.6 MB · **Admin** · Per-company team-page state and schedule.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | OneToOneField |  | unique; → Company (CASCADE) |
| status | CharField(12) |  | choices: pending, ok, held, partial, no_page, no_people, unreachable, failed |
| enabled | BooleanField |  |  |
| team_url_override | CharField(1000) |  |  |
| team_urls | JSONField |  |  |
| team_urls_website | CharField(1000) |  |  |
| content_hash | CharField(64) |  |  |
| content_outcome | CharField(12) |  | choices: , ok, no_people, repeatable |
| pending_change | JSONField |  |  |
| people_found | PositiveIntegerField |  |  |
| last_crawl_at | DateTimeField | yes |  |
| last_extracted_at | DateTimeField | yes |  |
| next_crawl_at | DateTimeField | yes |  |
| last_result | CharField(300) |  |  |
| consecutive_failures | PositiveSmallIntegerField |  |  |
| trigger_release | ForeignKey | yes | → NewsRelease (SET_NULL) |
| watch_until | DateTimeField | yes |  |
| read_without_bios | BooleanField |  |  |
| model | CharField(60) |  |  |
| input_tokens | PositiveIntegerField |  |  |
| output_tokens | PositiveIntegerField |  |  |
| notes | TextField |  |  |
| updated_at | DateTimeField |  |  |

## Weekly report (reports.py)


### WeeklyIndustryReport

`weekly_industry_reports` · 24 rows · 2.1 MB · **Public** · Friday snapshot JSON of the week's industry activity (public page + PDF).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| week_ending | DateField |  | unique |
| status | CharField(20) |  | choices: pending, generating, completed, failed |
| html | TextField |  |  |
| pdf_file | FileField(100) | yes |  |
| data_snapshot | JSONField |  |  |
| executive_summary | TextField |  |  |
| generated_at | DateTimeField |  |  |
| generation_duration_seconds | IntegerField | yes |  |
| error_message | TextField |  |  |
| x_post_id | CharField(40) |  |  |
| x_posted_at | DateTimeField | yes |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

## The Core Shack (core_shack.py)


### CoreShackFeature

`core_shack_feature` · 3 rows · 0.1 MB · **Public** · Paid homepage placement, one company a week.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (CASCADE) |
| headline | CharField(60) |  |  |
| pitch | CharField(160) |  |  |
| cta_label | CharField(24) |  |  |
| cta_url | CharField(500) |  |  |
| start_date | DateField |  |  |
| end_date | DateField |  |  |
| is_active | BooleanField |  |  |
| disclosure_text | CharField(200) |  |  |
| image_url | CharField(500) |  |  |
| video_url | CharField(500) |  |  |
| stats | JSONField |  |  |
| event_label | CharField(120) |  |  |
| event_date | DateField | yes |  |
| event_url | CharField(500) |  |  |
| flagship_project | ForeignKey | yes | → Project (SET_NULL) |
| filings_note | CharField(280) |  |  |
| filings_url | CharField(500) |  |  |
| created_by | ForeignKey | yes | → User (SET_NULL) |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

## Ask Socrates (socrates.py)


### SocratesTurn

`socrates_turn` · 226 rows · 0.4 MB · **Own rows** · One message in a dialogue. tool_log / tokens / duration are A.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| dialogue | ForeignKey |  | → SocratesDialogue (CASCADE) |
| role | CharField(10) |  | choices: user, assistant |
| content | TextField |  |  |
| mode | CharField(20) |  |  |
| sources | JSONField |  |  |
| follow_up | CharField(300) |  |  |
| tools_called | JSONField |  |  |
| duration_ms | IntegerField | yes | **Admin** |
| rounds | PositiveSmallIntegerField | yes | **Admin** |
| input_tokens | IntegerField | yes | **Admin** |
| output_tokens | IntegerField | yes | **Admin** |
| tool_log | JSONField |  | **Admin** |
| negative | BooleanField |  | **Admin** |
| partial | BooleanField |  |  |
| created_at | DateTimeField |  |  |

### SocratesDialogue

`socrates_dialogue` · 80 rows · 0.2 MB · **Own rows** · A user's Socrates conversation. Published ones are P.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey |  | → User (CASCADE) |
| company | ForeignKey | yes | → Company (SET_NULL) |
| title | CharField(200) |  |  |
| listed_in_agora | BooleanField |  |  |
| publish_consent | BooleanField |  |  |
| is_public | BooleanField |  |  |
| public_slug | SlugField(140) |  |  |
| published_at | DateTimeField | yes |  |
| published_by | ForeignKey | yes | → User (SET_NULL) |
| recurring_weekly | BooleanField |  |  |
| recurring_last_run_at | DateTimeField | yes |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

## Community, subscriptions, watchlists (community.py)


### ForumDiscussion

`forum_discussions` · 372 rows · 0.3 MB · **Admin** · Company discussion thread (now only reached by the store's share-to-chat).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (CASCADE) |
| title | CharField(255) |  |  |
| description | TextField |  |  |
| created_by | ForeignKey |  | → User (CASCADE) |
| is_active | BooleanField |  |  |
| is_archived | BooleanField |  |  |
| is_pinned | BooleanField |  |  |
| message_count | IntegerField |  |  |
| participant_count | IntegerField |  |  |
| view_count | IntegerField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| last_message_at | DateTimeField | yes |  |

### UserPresence

`user_presence` · 372 rows · 0.3 MB · **Admin** · Online status per discussion.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey |  | → User (CASCADE) |
| discussion | ForeignKey |  | → ForumDiscussion (CASCADE) |
| is_online | BooleanField |  |  |
| is_typing | BooleanField |  |  |
| connection_id | CharField(255) |  |  |
| last_seen | DateTimeField |  |  |
| connected_at | DateTimeField |  |  |

### PlatformSubscription

`platform_subscriptions` · 143 rows · 0.2 MB · **Own rows** · A user's tier and Stripe subscription. Stripe ids are X.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | OneToOneField |  | unique; → User (CASCADE) |
| tier | CharField(20) |  | choices: explorer, prospector, miner |
| status | CharField(30) |  | choices: active, trialing, past_due, canceled, unpaid, incomplete, incomplete_expired |
| stripe_customer_id | CharField(255) |  | **Never** |
| stripe_subscription_id | CharField(255) |  | **Never** |
| stripe_price_id | CharField(255) |  | **Never** |
| plan_interval | CharField(10) |  | choices: month, year |
| price_cents | IntegerField |  |  |
| trial_start | DateTimeField | yes |  |
| trial_end | DateTimeField | yes |  |
| current_period_start | DateTimeField | yes |  |
| current_period_end | DateTimeField | yes |  |
| cancel_at_period_end | BooleanField |  |  |
| canceled_at | DateTimeField | yes |  |
| expiry_notice_sent_at | DateTimeField | yes |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### GlossaryTerm

`glossary_terms` · 110 rows · 0.1 MB · **Public** · Mining glossary.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| term | CharField(200) |  | unique |
| definition | TextField |  |  |
| category | CharField(20) |  | choices: reporting, geology, finance, regulatory, operations, general |
| related_links | JSONField |  |  |
| keywords | CharField(500) |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| created_by | ForeignKey | yes | → User (SET_NULL) |

### Watchlist

`watchlists` · 82 rows · 0.0 MB · **Own rows** · A user's watchlist (M2M to Company via watchlists_companies).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey |  | → User (CASCADE) |
| name | CharField(100) |  |  |
| description | TextField |  |  |
| is_default | BooleanField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| companies | ManyToManyField |  | → Company |

### UserAIUsage

`user_ai_usage` · 53 rows · 0.1 MB · **Own rows** · Daily Socrates message / token counts per user.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | OneToOneField |  | unique; → User (CASCADE) |
| messages_today | IntegerField |  |  |
| tokens_today | IntegerField |  |  |
| last_reset_date | DateField |  |  |
| total_messages | IntegerField |  |  |
| total_tokens | IntegerField |  |  |
| daily_message_limit | IntegerField |  |  |
| daily_token_limit | IntegerField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### ForumMessage

`forum_messages` · 28 rows · 0.2 MB · **Admin** · Message in a discussion thread.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| discussion | ForeignKey |  | → ForumDiscussion (CASCADE) |
| user | ForeignKey |  | → User (CASCADE) |
| content | TextField |  |  |
| reply_to | ForeignKey | yes | → ForumMessage (SET_NULL) |
| is_edited | BooleanField |  |  |
| edited_at | DateTimeField | yes |  |
| is_deleted | BooleanField |  |  |
| deleted_at | DateTimeField | yes |  |
| deleted_by | ForeignKey | yes | → User (SET_NULL) |
| is_pinned | BooleanField |  |  |
| is_highlighted | BooleanField |  |  |
| is_flagged | BooleanField |  |  |
| created_at | DateTimeField |  |  |

### SpeakerEvent

`core_speakerevent` · 19 rows · 0.1 MB · **Public** · Scheduled guest-speaker event.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (CASCADE) |
| created_by | ForeignKey |  | → User (CASCADE) |
| title | CharField(255) |  |  |
| description | TextField |  |  |
| topic | CharField(255) |  |  |
| agenda | TextField |  |  |
| scheduled_start | DateTimeField |  |  |
| scheduled_end | DateTimeField |  |  |
| timezone | CharField(50) |  |  |
| duration_minutes | IntegerField |  |  |
| format | CharField(10) |  | choices: video, text |
| max_participants | IntegerField | yes |  |
| status | CharField(20) |  | choices: draft, scheduled, live, ended, cancelled |
| actual_start | DateTimeField | yes |  |
| actual_end | DateTimeField | yes |  |
| stream_url | CharField(200) |  |  |
| is_recorded | BooleanField |  |  |
| recording_url | CharField(200) |  |  |
| transcript_url | CharField(200) |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| registered_count | IntegerField |  |  |
| attended_count | IntegerField |  |  |
| questions_count | IntegerField |  |  |

### Guide

`guides` · 15 rows · 0.9 MB · **Public** · Plain-text copy of each guide page, for Socrates.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| slug | SlugField(120) |  | unique |
| title | CharField(300) |  |  |
| url | CharField(300) |  | unique |
| description | TextField |  |  |
| sections | JSONField |  |  |
| body_text | TextField |  |  |
| word_count | PositiveIntegerField |  |  |
| content_hash | CharField(64) |  |  |
| chunk_count | PositiveIntegerField |  |  |
| is_active | BooleanField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| last_imported_at | DateTimeField | yes |  |

### EventRegistration

`core_eventregistration` · 14 rows · 0.1 MB · **Own rows** · A user's event registration.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| event | ForeignKey |  | → SpeakerEvent (CASCADE) |
| user | ForeignKey |  | → User (CASCADE) |
| status | CharField(20) |  | choices: registered, attended, no_show, cancelled |
| reminder_sent | BooleanField |  |  |
| joined_at | DateTimeField | yes |  |
| left_at | DateTimeField | yes |  |
| registered_at | DateTimeField |  |  |

### EditorQuestionMessage

`editor_question_messages` · 14 rows · 0.1 MB · **Own rows** · One message in an editor thread.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| thread | ForeignKey |  | → EditorQuestionThread (CASCADE) |
| sender | ForeignKey | yes | → User (SET_NULL) |
| is_from_editor | BooleanField |  |  |
| content | TextField(5000) |  |  |
| is_read | BooleanField |  |  |
| created_at | DateTimeField |  |  |

### ProcessedStripeEvent

`processed_stripe_events` · 13 rows · 0.1 MB · **Never** · Webhook idempotency ledger.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| event_id | CharField(255) |  | unique |
| event_type | CharField(100) |  |  |
| handler | CharField(50) |  |  |
| processed_at | DateTimeField |  |  |

### EventQuestion

`core_eventquestion` · 4 rows · 0.1 MB · **Own rows** · Question asked during an event.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| event | ForeignKey |  | → SpeakerEvent (CASCADE) |
| user | ForeignKey |  | → User (CASCADE) |
| content | TextField |  |  |
| status | CharField(20) |  | choices: pending, approved, answered, rejected |
| answer | TextField |  |  |
| answered_by | ForeignKey | yes | → User (SET_NULL) |
| upvotes | IntegerField |  |  |
| is_featured | BooleanField |  |  |
| created_at | DateTimeField |  |  |
| answered_at | DateTimeField | yes |  |

### EventReaction

`core_eventreaction` · 4 rows · 0.1 MB · **Admin** · Live-event reactions.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| event | ForeignKey |  | → SpeakerEvent (CASCADE) |
| user | ForeignKey |  | → User (CASCADE) |
| reaction_type | CharField(20) |  | choices: applause, thumbs_up, fire, heart |
| timestamp | DateTimeField |  |  |

### PlatformSubscriptionInvoice

`platform_subscription_invoices` · 4 rows · 0.1 MB · **Own rows** · Stripe invoices for a platform subscription.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| subscription | ForeignKey |  | → PlatformSubscription (CASCADE) |
| stripe_invoice_id | CharField(255) |  | unique; **Never** |
| stripe_payment_intent_id | CharField(255) |  | **Never** |
| status | CharField(20) |  | choices: draft, open, paid, void, uncollectible |
| amount_cents | IntegerField |  |  |
| currency | CharField(3) |  |  |
| invoice_date | DateTimeField |  |  |
| paid_at | DateTimeField | yes |  |
| invoice_pdf_url | CharField(200) |  |  |
| hosted_invoice_url | CharField(200) |  |  |
| created_at | DateTimeField |  |  |

### EditorQuestionThread

`editor_question_threads` · 4 rows · 0.1 MB · **Own rows** · Message the Editor conversation.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | OneToOneField |  | unique; → User (CASCADE) |
| last_message_at | DateTimeField |  |  |
| last_message_preview | CharField(200) |  |  |
| unread_for_editor | PositiveIntegerField |  |  |
| unread_for_user | PositiveIntegerField |  |  |
| is_resolved | BooleanField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### EventSpeaker

`core_eventspeaker` · 0 rows · 0.1 MB · **Public** · Speaker on an event.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| event | ForeignKey |  | → SpeakerEvent (CASCADE) |
| user | ForeignKey |  | → User (CASCADE) |
| title | CharField(255) |  |  |
| bio | TextField |  |  |
| is_primary | BooleanField |  |  |
| added_at | DateTimeField |  |  |

### EventQuestionUpvote

`event_question_upvotes` · 0 rows · 0.0 MB · **Admin** · Upvote ledger.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| question | ForeignKey |  | → EventQuestion (CASCADE) |
| user | ForeignKey |  | → User (CASCADE) |
| created_at | DateTimeField |  |  |

### GlossaryTermSubmission

`glossary_term_submissions` · 0 rows · 0.2 MB · **Admin** · User-submitted glossary terms awaiting review.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| term | CharField(200) |  |  |
| definition | TextField |  |  |
| category | CharField(20) |  | choices: reporting, geology, finance, regulatory, operations, general |
| related_links | JSONField |  |  |
| keywords | CharField(500) |  |  |
| submitted_by | ForeignKey |  | → User (CASCADE) |
| submitted_at | DateTimeField |  |  |
| status | CharField(20) |  | choices: pending, approved, rejected |
| reviewed_by | ForeignKey | yes | → User (SET_NULL) |
| reviewed_at | DateTimeField | yes |  |
| rejection_reason | TextField |  |  |
| approved_term | ForeignKey | yes | → GlossaryTerm (SET_NULL) |
| updated_at | DateTimeField |  |  |

## Placement Portal (financial_hub.py)


### InvestmentInterestAggregate

`investment_interest_aggregates` · 339 rows · 0.1 MB · **Public** · Public, PII-free interest totals per financing.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| financing | OneToOneField |  | unique; → Financing (PROTECT) |
| total_interest_count | IntegerField |  |  |
| total_shares_requested | BigIntegerField |  |  |
| total_amount_interested | DecimalField |  |  |
| percentage_filled | DecimalField |  |  |
| last_calculated_at | DateTimeField |  |  |

### EducationalModule

`educational_modules` · 4 rows · 0.1 MB · **Public** · Investor-education module.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| module_type | CharField(30) |  | unique; choices: basics, regulations, investor_rights, risk_disclosure, subscription_agreement, drs |
| title | CharField(255) |  |  |
| description | TextField |  |  |
| content | TextField |  |  |
| estimated_read_time_minutes | IntegerField |  |  |
| sort_order | IntegerField |  |  |
| is_published | BooleanField |  |  |
| is_required | BooleanField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| created_by | ForeignKey | yes | → User (SET_NULL) |

### AccreditedInvestorQualification

`accredited_investor_qualifications` · 1 rows · 0.1 MB · **Own rows** · Accredited-investor questionnaire result. Personal financial data.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey |  | → User (CASCADE) |
| status | CharField(20) |  | choices: pending, qualified, not_qualified, expired |
| criteria_met | CharField(30) |  | choices: income_individual, income_combined, financial_assets, net_assets, entity_assets, professional |
| questionnaire_responses | JSONField |  |  |
| documents_submitted | BooleanField |  |  |
| documents_verified | BooleanField |  |  |
| reviewed_by | ForeignKey | yes | → User (SET_NULL) |
| reviewed_at | DateTimeField | yes |  |
| review_notes | TextField |  |  |
| qualified_at | DateTimeField | yes |  |
| expires_at | DateTimeField | yes |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### ModuleCompletion

`module_completions` · 0 rows · 0.0 MB · **Own rows** · A user's completed modules.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey |  | → User (CASCADE) |
| module | ForeignKey |  | → EducationalModule (CASCADE) |
| started_at | DateTimeField |  |  |
| completed_at | DateTimeField | yes |  |
| time_spent_seconds | IntegerField |  |  |
| quiz_score | DecimalField | yes |  |
| passed | BooleanField |  |  |

### SubscriptionAgreement

`subscription_agreements` · 0 rows · 0.2 MB · **Own rows** · Subscription agreement for a financing (0 rows).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| investor | ForeignKey |  | → User (PROTECT) |
| financing | ForeignKey |  | → Financing (PROTECT) |
| company | ForeignKey |  | → Company (PROTECT) |
| num_shares | BigIntegerField |  |  |
| price_per_share | DecimalField |  |  |
| total_investment_amount | DecimalField |  |  |
| currency | CharField(3) |  |  |
| includes_warrants | BooleanField |  |  |
| warrant_shares | BigIntegerField | yes |  |
| warrant_strike_price | DecimalField | yes |  |
| warrant_expiry_date | DateField | yes |  |
| status | CharField(30) |  | choices: draft, pending_signature, signed, accepted, funded, completed, rejected, cancelled |
| agreement_pdf_url | CharField(200) |  |  |
| docusign_envelope_id | CharField(255) |  |  |
| investor_signed_at | DateTimeField | yes |  |
| investor_ip_address | GenericIPAddressField(39) | yes | **Admin** |
| company_accepted_at | DateTimeField | yes |  |
| company_accepted_by | ForeignKey | yes | → User (SET_NULL) |
| payment_instructions_sent_at | DateTimeField | yes |  |
| payment_received_at | DateTimeField | yes |  |
| payment_reference | CharField(255) |  |  |
| shares_issued | BooleanField |  |  |
| shares_issued_at | DateTimeField | yes |  |
| drs_statement_sent_at | DateTimeField | yes |  |
| certificate_number | CharField(100) |  |  |
| accreditation_verified | BooleanField |  |  |
| kyc_completed | BooleanField |  |  |
| aml_check_completed | BooleanField |  |  |
| notes | TextField |  |  |
| rejection_reason | TextField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| is_deleted | BooleanField |  |  |
| deleted_at | DateTimeField | yes |  |
| deleted_by | ForeignKey | yes | → User (SET_NULL) |

### InvestmentTransaction

`investment_transactions` · 0 rows · 0.1 MB · **Own rows** · Investment lifecycle record (0 rows).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| subscription_agreement | ForeignKey |  | → SubscriptionAgreement (PROTECT) |
| user | ForeignKey |  | → User (PROTECT) |
| financing | ForeignKey |  | → Financing (PROTECT) |
| amount | DecimalField |  |  |
| currency | CharField(3) |  |  |
| status | CharField(20) |  | choices: initiated, payment_pending, payment_received, shares_issued, completed, failed, refunded |
| payment_method | CharField(50) |  |  |
| payment_reference | CharField(255) |  |  |
| payment_date | DateTimeField | yes |  |
| shares_allocated | BigIntegerField | yes |  |
| price_per_share | DecimalField | yes |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| completed_at | DateTimeField | yes |  |
| is_deleted | BooleanField |  |  |
| deleted_at | DateTimeField | yes |  |
| deleted_by | ForeignKey | yes | → User (SET_NULL) |

### FinancingAggregate

`financing_aggregates` · 0 rows · 0.0 MB · **Public** · Aggregate investment figures per financing (0 rows).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| financing | OneToOneField |  | unique; → Financing (PROTECT) |
| total_subscriptions | IntegerField |  |  |
| total_subscribers | IntegerField |  |  |
| total_committed_amount | DecimalField |  |  |
| total_funded_amount | DecimalField |  |  |
| total_shares_allocated | BigIntegerField |  |  |
| status_breakdown | JSONField |  |  |
| investor_type_breakdown | JSONField |  |  |
| last_calculated_at | DateTimeField |  |  |

### PaymentInstruction

`payment_instructions` · 0 rows · 0.1 MB · **Admin** · Wire / payment instructions for a subscription (0 rows). Banking details.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| subscription_agreement | OneToOneField |  | unique; → SubscriptionAgreement (PROTECT) |
| company | ForeignKey |  | → Company (PROTECT) |
| payment_method | CharField(20) |  | choices: wire, ach, check, crypto |
| bank_name | CharField(255) |  | **Never** |
| bank_account_name | CharField(255) |  | **Never** |
| bank_account_number | CharField(255) |  | **Never** |
| routing_number | CharField(50) |  | **Never** |
| swift_code | CharField(50) |  | **Never** |
| reference_code | CharField(100) |  |  |
| special_instructions | TextField |  |  |
| sent_to_investor_at | DateTimeField | yes |  |
| viewed_by_investor_at | DateTimeField | yes |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| is_deleted | BooleanField |  |  |
| deleted_at | DateTimeField | yes |  |
| deleted_by | ForeignKey | yes | → User (SET_NULL) |

### DRSDocument

`drs_documents` · 0 rows · 0.1 MB · **Own rows** · DRS statements delivered for a subscription.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| subscription_agreement | ForeignKey | yes | → SubscriptionAgreement (PROTECT) |
| user | ForeignKey |  | → User (PROTECT) |
| company | ForeignKey |  | → Company (PROTECT) |
| document_type | CharField(20) |  | choices: statement, certificate, confirmation, educational |
| document_url | CharField(200) |  |  |
| document_hash | CharField(64) |  |  |
| num_shares | BigIntegerField | yes |  |
| certificate_number | CharField(100) |  |  |
| issue_date | DateField | yes |  |
| delivery_status | CharField(20) |  | choices: pending, sent, delivered, failed |
| sent_at | DateTimeField | yes |  |
| delivered_at | DateTimeField | yes |  |
| delivery_method | CharField(50) |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| is_deleted | BooleanField |  |  |
| deleted_at | DateTimeField | yes |  |
| deleted_by | ForeignKey | yes | → User (SET_NULL) |

### InvestmentInterest

`investment_interests` · 0 rows · 0.2 MB · **Own rows** · Investor interest in a round (lead data). Existing staff-only CSV export.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey |  | → User (PROTECT) |
| financing | ForeignKey |  | → Financing (PROTECT) |
| company | ForeignKey |  | → Company (PROTECT) |
| is_accredited_investor | BooleanField |  |  |
| accreditation_confirmed_at | DateTimeField |  |  |
| shares_requested | BigIntegerField |  |  |
| price_per_share | DecimalField |  |  |
| investment_amount | DecimalField |  |  |
| currency | CharField(3) |  |  |
| term_sheet_confirmed | BooleanField |  |  |
| term_sheet_confirmed_at | DateTimeField | yes |  |
| subscription_agreement_confirmed | BooleanField |  |  |
| subscription_agreement_confirmed_at | DateTimeField | yes |  |
| contact_email | CharField(254) |  |  |
| contact_phone | CharField(20) |  |  |
| risk_acknowledged | BooleanField |  |  |
| risk_acknowledged_at | DateTimeField | yes |  |
| status | CharField(20) |  | choices: pending, qualified, contacted, converted, rejected, withdrawn |
| status_notes | TextField |  |  |
| subscription_agreement | ForeignKey | yes | → SubscriptionAgreement (SET_NULL) |
| ip_address | GenericIPAddressField(39) | yes | **Admin** |
| user_agent | TextField |  | **Admin** |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| is_deleted | BooleanField |  |  |
| deleted_at | DateTimeField | yes |  |
| deleted_by | ForeignKey | yes | → User (SET_NULL) |

## Prospectors EX and company portal (properties.py)


### ProspectorProfile

`prospector_profiles` · 1 rows · 0.0 MB · **Public** · Seller profile. Contact fields are A.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | OneToOneField |  | unique; → User (CASCADE) |
| display_name | CharField(200) |  |  |
| company_name | CharField(200) |  |  |
| bio | TextField |  |  |
| years_experience | IntegerField |  |  |
| specializations | JSONField |  |  |
| regions_active | JSONField |  |  |
| certifications | JSONField |  |  |
| website_url | CharField(200) |  |  |
| phone | CharField(20) |  |  |
| is_verified | BooleanField |  |  |
| verification_date | DateTimeField | yes |  |
| verification_notes | TextField |  |  |
| profile_image_url | CharField(200) |  |  |
| total_listings | IntegerField |  |  |
| active_listings | IntegerField |  |  |
| successful_transactions | IntegerField |  |  |
| average_rating | DecimalField |  |  |
| commission_agreement_accepted | BooleanField |  |  |
| commission_agreement_date | DateTimeField | yes |  |
| commission_agreement_ip | GenericIPAddressField(39) | yes | **Admin** |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### ProspectorCommissionAgreement

`prospector_commission_agreements` · 1 rows · 0.0 MB · **Admin** · Signed commission agreement.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| prospector | ForeignKey |  | → ProspectorProfile (CASCADE) |
| version | CharField(10) |  |  |
| commission_rate | DecimalField |  |  |
| full_legal_name | CharField(300) |  |  |
| accepted_at | DateTimeField |  |  |
| ip_address | GenericIPAddressField(39) |  | **Admin** |
| user_agent | TextField |  | **Admin** |
| agreement_text | TextField |  |  |
| is_active | BooleanField |  |  |
| revoked_at | DateTimeField | yes |  |
| revocation_reason | TextField |  |  |

### FeaturedPropertyConfig

`featured_property_config` · 1 rows · 0.1 MB · **Admin** · Homepage featured-listing switch.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| listing | ForeignKey | yes | → PropertyListing (SET_NULL) |
| is_manual_selection | BooleanField |  |  |
| selected_at | DateTimeField |  |  |
| selected_by | ForeignKey | yes | → User (SET_NULL) |
| next_auto_rotation | DateTimeField | yes |  |

### CompanyResource

`company_resources` · 1 rows · 0.1 MB · **Public** · File a company rep uploaded.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (CASCADE) |
| resource_type | CharField(20) |  | choices: image, video, document, presentation, spreadsheet, map |
| category | CharField(30) |  | choices: hero, gallery, logo, factsheet, investor_presentation, technical_report, financial_report, annual_report, news_release, map_geological, map_location, map_claims … |
| title | CharField(200) |  |  |
| description | TextField |  |  |
| file_url | CharField(200) |  |  |
| external_url | CharField(200) |  |  |
| thumbnail_url | CharField(200) |  |  |
| file_size_mb | DecimalField | yes |  |
| file_format | CharField(20) |  |  |
| sort_order | IntegerField |  |  |
| is_primary | BooleanField |  |  |
| is_public | BooleanField |  |  |
| is_featured | BooleanField |  |  |
| project | ForeignKey | yes | → Project (CASCADE) |
| uploaded_at | DateTimeField |  |  |
| uploaded_by | ForeignKey | yes | → User (SET_NULL) |

### CompanySubscription

`company_subscriptions` · 1 rows · 0.1 MB · **Admin** · A company's Stripe subscription (editing rights).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | OneToOneField |  | unique; → Company (CASCADE) |
| stripe_customer_id | CharField(255) |  | **Never** |
| stripe_subscription_id | CharField(255) |  | **Never** |
| stripe_price_id | CharField(255) |  | **Never** |
| plan_type | CharField(20) |  | choices: monthly, annual |
| status | CharField(30) |  | choices: trialing, active, past_due, canceled, unpaid, incomplete, incomplete_expired, paused |
| price_cents | IntegerField |  |  |
| trial_start | DateTimeField | yes |  |
| trial_end | DateTimeField | yes |  |
| current_period_start | DateTimeField | yes |  |
| current_period_end | DateTimeField | yes |  |
| cancel_at_period_end | BooleanField |  |  |
| canceled_at | DateTimeField | yes |  |
| features | JSONField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### CompanyAccessRequest

`company_access_requests` · 1 rows · 0.1 MB · **Admin** · Request to represent a company.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey |  | → User (CASCADE) |
| company | ForeignKey |  | → Company (CASCADE) |
| status | CharField(20) |  | choices: pending, approved, rejected, cancelled |
| role | CharField(50) |  | choices: ir_manager, ceo, cfo, marketing, communications, other |
| job_title | CharField(200) |  |  |
| justification | TextField |  |  |
| work_email | CharField(254) |  |  |
| reviewer | ForeignKey | yes | → User (SET_NULL) |
| review_notes | TextField |  |  |
| reviewed_at | DateTimeField | yes |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### PropertyListing

`property_listings` · 0 rows · 0.2 MB · **Public** · Prospectors EX listing (0 rows).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| prospector | ForeignKey |  | → ProspectorProfile (CASCADE) |
| slug | SlugField(255) |  | unique |
| title | CharField(200) |  |  |
| summary | CharField(500) |  |  |
| description | TextField |  |  |
| property_type | CharField(20) |  | choices: claim, lease, fee_simple, option, permit |
| country | CharField(5) |  | choices: CA, US, AU, MX, PE, CL, AR, BR, CO, ZA, GH, ML … |
| province_state | CharField(100) |  |  |
| region_district | CharField(200) |  |  |
| nearest_town | CharField(200) |  |  |
| coordinates_lat | DecimalField | yes |  |
| coordinates_lng | DecimalField | yes |  |
| access_description | TextField |  |  |
| access_type | CharField(20) |  | choices: road, fly_in, boat, combination, seasonal |
| claim_numbers | JSONField |  |  |
| total_claims | IntegerField |  |  |
| total_hectares | DecimalField | yes |  |
| total_acres | DecimalField | yes |  |
| mineral_rights_type | CharField(20) |  | choices: placer, lode, both |
| surface_rights_included | BooleanField |  |  |
| claim_status | CharField(50) |  |  |
| claim_expiry_date | DateField | yes |  |
| annual_holding_cost | DecimalField | yes |  |
| primary_mineral | CharField(30) |  | choices: gold, silver, copper, zinc, lead, nickel, cobalt, lithium, uranium, rare_earth, platinum, diamonds … |
| secondary_minerals | JSONField |  |  |
| deposit_type | CharField(30) |  | choices: vein, placer, porphyry, vms, sedex, skarn, epithermal, orogenic, iocg, mvt, laterite, bif … |
| geological_setting | TextField |  |  |
| mineralization_style | TextField |  |  |
| exploration_stage | CharField(20) |  | choices: grassroots, early, advanced, development, past_producer |
| work_completed | JSONField |  |  |
| historical_production | TextField |  |  |
| assay_highlights | JSONField |  |  |
| resource_estimate | TextField |  |  |
| has_43_101_report | BooleanField |  |  |
| listing_type | CharField(20) |  | choices: sale, option, joint_venture, lease |
| asking_price | DecimalField | yes |  |
| price_currency | CharField(3) |  |  |
| price_negotiable | BooleanField |  |  |
| minimum_offer | DecimalField | yes |  |
| option_terms | TextField |  |  |
| joint_venture_terms | TextField |  |  |
| lease_terms | TextField |  |  |
| nsr_royalty | DecimalField | yes |  |
| includes_equipment | BooleanField |  |  |
| equipment_description | TextField |  |  |
| additional_terms | TextField |  |  |
| status | CharField(20) |  | choices: draft, pending_review, active, under_offer, sold, withdrawn, expired, rejected |
| is_featured | BooleanField |  |  |
| featured_until | DateTimeField | yes |  |
| views_count | IntegerField |  |  |
| inquiries_count | IntegerField |  |  |
| watchlist_count | IntegerField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| published_at | DateTimeField | yes |  |
| expires_at | DateTimeField | yes |  |

### PropertyMedia

`property_media` · 0 rows · 0.1 MB · **Public** · Listing media (0 rows).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| listing | ForeignKey |  | → PropertyListing (CASCADE) |
| media_type | CharField(20) |  | choices: image, video, document, map |
| category | CharField(30) |  | choices: hero, gallery, geological_map, claim_map, location_map, assay, report, permit, other |
| title | CharField(200) |  |  |
| description | TextField |  |  |
| file_url | CharField(200) |  |  |
| thumbnail_url | CharField(200) |  |  |
| file_size_mb | DecimalField | yes |  |
| file_format | CharField(20) |  |  |
| sort_order | IntegerField |  |  |
| is_primary | BooleanField |  |  |
| uploaded_at | DateTimeField |  |  |
| uploaded_by | ForeignKey | yes | → User (SET_NULL) |

### PropertyInquiry

`property_inquiries` · 0 rows · 0.1 MB · **Own rows** · Buyer inquiry on a listing (0 rows).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| listing | ForeignKey |  | → PropertyListing (CASCADE) |
| inquirer | ForeignKey |  | → User (CASCADE) |
| inquiry_type | CharField(20) |  | choices: general, site_visit, offer, documents, technical |
| subject | CharField(255) |  |  |
| message | TextField |  |  |
| contact_preference | CharField(10) |  | choices: email, phone, either |
| phone_number | CharField(20) |  |  |
| status | CharField(20) |  | choices: new, read, responded, closed |
| response | TextField |  |  |
| responded_at | DateTimeField | yes |  |
| is_nda_signed | BooleanField |  |  |
| nda_signed_at | DateTimeField | yes |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### InquiryMessage

`inquiry_messages` · 0 rows · 0.1 MB · **Own rows** · Message in an inquiry (0 rows).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| inquiry | ForeignKey |  | → PropertyInquiry (CASCADE) |
| sender | ForeignKey |  | → User (CASCADE) |
| message | TextField |  |  |
| is_read | BooleanField |  |  |
| created_at | DateTimeField |  |  |

### PropertyWatchlist

`property_watchlist` · 0 rows · 0.1 MB · **Own rows** · Saved listings (0 rows).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey |  | → User (CASCADE) |
| listing | ForeignKey |  | → PropertyListing (CASCADE) |
| notes | TextField |  |  |
| price_alert | BooleanField |  |  |
| added_at | DateTimeField |  |  |

### SpeakingEvent

`speaking_events` · 0 rows · 0.1 MB · **Public** · Conference appearances (0 rows).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| company | ForeignKey |  | → Company (CASCADE) |
| title | CharField(300) |  |  |
| event_type | CharField(20) |  | choices: conference, webinar, investor_day, roadshow, agm, site_visit, panel, presentation, interview, podcast, other |
| description | TextField |  |  |
| event_name | CharField(300) |  |  |
| location | CharField(300) |  |  |
| is_virtual | BooleanField |  |  |
| start_datetime | DateTimeField |  |  |
| end_datetime | DateTimeField | yes |  |
| timezone | CharField(50) |  |  |
| registration_url | CharField(200) |  |  |
| livestream_url | CharField(200) |  |  |
| recording_url | CharField(200) |  |  |
| presentation_url | CharField(200) |  |  |
| speakers | TextField |  |  |
| status | CharField(20) |  | choices: upcoming, live, completed, cancelled |
| is_featured | BooleanField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| created_by | ForeignKey | yes | → User (SET_NULL) |

### SubscriptionInvoice

`subscription_invoices` · 0 rows · 0.0 MB · **Admin** · Company subscription invoices (0 rows).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| subscription | ForeignKey |  | → CompanySubscription (CASCADE) |
| stripe_invoice_id | CharField(255) |  | unique; **Never** |
| stripe_payment_intent_id | CharField(255) |  | **Never** |
| status | CharField(20) |  | choices: draft, open, paid, void, uncollectible |
| amount_cents | IntegerField |  |  |
| currency | CharField(3) |  |  |
| invoice_date | DateTimeField |  |  |
| due_date | DateTimeField | yes |  |
| paid_at | DateTimeField | yes |  |
| invoice_pdf_url | CharField(200) |  |  |
| hosted_invoice_url | CharField(200) |  |  |
| created_at | DateTimeField |  |  |

## Store (store.py)


### StoreCart

`store_carts` · 22,644 rows · 5.0 MB · **Own rows** · Cart (22,644 rows, almost all anonymous sessions).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey | yes | → User (CASCADE) |
| session_key | CharField(255) |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |
| abandoned_at | DateTimeField | yes |  |

### StoreProduct

`store_products` · 13 rows · 0.2 MB · **Public** · Store product.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| category | ForeignKey | yes | → StoreCategory (SET_NULL) |
| name | CharField(200) |  |  |
| slug | SlugField(200) |  | unique |
| description | TextField |  |  |
| short_description | CharField(500) |  |  |
| price_cents | IntegerField |  |  |
| compare_at_price_cents | IntegerField | yes |  |
| product_type | CharField(20) |  | choices: physical, digital |
| sku | CharField(100) | yes | unique |
| inventory_count | IntegerField |  |  |
| weight_grams | IntegerField |  |  |
| is_active | BooleanField |  |  |
| is_featured | BooleanField |  |  |
| badges | JSONField |  |  |
| provenance_info | TextField |  |  |
| authentication_docs | JSONField |  |  |
| min_price_for_inquiry | IntegerField |  |  |
| total_sold | IntegerField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### StoreProductImage

`store_product_images` · 13 rows · 0.0 MB · **Public** · Product image.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| product | ForeignKey |  | → StoreProduct (CASCADE) |
| image_url | CharField(200) |  |  |
| alt_text | CharField(200) |  |  |
| display_order | IntegerField |  |  |
| is_primary | BooleanField |  |  |
| created_at | DateTimeField |  |  |

### StoreProductVariant

`store_product_variants` · 6 rows · 0.0 MB · **Public** · Product variant.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| product | ForeignKey |  | → StoreProduct (CASCADE) |
| name | CharField(100) |  |  |
| sku | CharField(100) |  |  |
| price_cents_override | IntegerField | yes |  |
| inventory_count | IntegerField |  |  |
| is_active | BooleanField |  |  |
| display_order | IntegerField |  |  |
| created_at | DateTimeField |  |  |

### StoreOrder

`store_orders` · 6 rows · 0.1 MB · **Own rows** · Completed order (shipping address, totals).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey | yes | → User (SET_NULL) |
| stripe_checkout_session_id | CharField(255) |  | unique; **Never** |
| stripe_payment_intent_id | CharField(255) |  | **Never** |
| status | CharField(20) |  | choices: pending, paid, processing, shipped, delivered, refunded, cancelled |
| subtotal_cents | IntegerField |  |  |
| shipping_cents | IntegerField |  |  |
| tax_cents | IntegerField |  |  |
| total_cents | IntegerField |  |  |
| currency | CharField(3) |  |  |
| shipping_address | JSONField |  |  |
| shipping_rate_name | CharField(100) |  |  |
| tracking_number | CharField(100) |  |  |
| created_at | DateTimeField |  |  |
| paid_at | DateTimeField | yes |  |
| shipped_at | DateTimeField | yes |  |
| delivered_at | DateTimeField | yes |  |
| customer_email | CharField(254) |  |  |

### StoreOrderItem

`store_order_items` · 6 rows · 0.1 MB · **Own rows** · Item in an order.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| order | ForeignKey |  | → StoreOrder (CASCADE) |
| product | ForeignKey | yes | → StoreProduct (SET_NULL) |
| variant | ForeignKey | yes | → StoreProductVariant (SET_NULL) |
| product_name | CharField(200) |  |  |
| variant_name | CharField(100) |  |  |
| quantity | PositiveIntegerField |  |  |
| price_cents | IntegerField |  |  |
| digital_download_url | CharField(200) |  |  |
| download_count | IntegerField |  |  |
| download_expires_at | DateTimeField | yes |  |
| created_at | DateTimeField |  |  |

### StoreCategory

`store_categories` · 3 rows · 0.1 MB · **Public** · Store category.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| name | CharField(100) |  |  |
| slug | SlugField(100) |  | unique |
| description | TextField |  |  |
| display_order | IntegerField |  |  |
| icon | CharField(50) |  |  |
| is_active | BooleanField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

### StoreShippingRate

`store_shipping_rates` · 3 rows · 0.0 MB · **Public** · Shipping tiers.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| name | CharField(100) |  |  |
| description | CharField(255) |  |  |
| min_weight_grams | IntegerField |  |  |
| max_weight_grams | IntegerField |  |  |
| price_cents | IntegerField |  |  |
| estimated_days_min | IntegerField |  |  |
| estimated_days_max | IntegerField |  |  |
| countries | JSONField |  |  |
| is_active | BooleanField |  |  |
| display_order | IntegerField |  |  |
| created_at | DateTimeField |  |  |

### UserStoreBadge

`user_store_badges` · 3 rows · 0.1 MB · **Own rows** · Badges earned through purchases.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey |  | → User (CASCADE) |
| badge_type | CharField(30) |  | choices: founder, bronze_collector, silver_prospector, gold_miner |
| earned_at | DateTimeField |  |  |
| total_spent_cents | IntegerField |  |  |
| order_count | IntegerField |  |  |

### StoreDigitalAsset

`store_digital_assets` · 2 rows · 0.0 MB · **Admin** · The paid file behind a digital product.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| product | ForeignKey |  | → StoreProduct (CASCADE) |
| file_url | CharField(200) |  |  |
| file_name | CharField(255) |  |  |
| file_size_bytes | BigIntegerField |  |  |
| download_limit | IntegerField |  |  |
| expiry_hours | IntegerField |  |  |
| created_at | DateTimeField |  |  |

### StoreCartItem

`store_cart_items` · 2 rows · 0.1 MB · **Own rows** · Item in a cart.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| cart | ForeignKey |  | → StoreCart (CASCADE) |
| product | ForeignKey |  | → StoreProduct (CASCADE) |
| variant | ForeignKey | yes | → StoreProductVariant (SET_NULL) |
| quantity | PositiveIntegerField |  |  |
| added_at | DateTimeField |  |  |

### StoreRecentPurchase

`store_recent_purchases` · 2 rows · 0.1 MB · **Admin** · Social-proof feed source.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey | yes | → User (SET_NULL) |
| product | ForeignKey |  | → StoreProduct (CASCADE) |
| order | ForeignKey |  | → StoreOrder (CASCADE) |
| city | CharField(100) |  |  |
| country | CharField(100) |  |  |
| is_anonymous | BooleanField |  |  |
| amount_cents | IntegerField |  |  |
| created_at | DateTimeField |  |  |

### StoreProductShare

`store_product_shares` · 0 rows · 0.0 MB · **Admin** · Share-to-chat analytics.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey |  | → User (CASCADE) |
| product | ForeignKey |  | → StoreProduct (CASCADE) |
| shared_to | CharField(20) |  | choices: forum, inquiry, direct_message |
| destination_id | CharField(100) |  |  |
| created_at | DateTimeField |  |  |

### StoreProductInquiry

`store_product_inquiries` · 0 rows · 0.0 MB · **Own rows** · Vault-item inquiry.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey |  | → User (CASCADE) |
| product | ForeignKey |  | → StoreProduct (CASCADE) |
| status | CharField(20) |  | choices: new, contacted, negotiating, sold, closed |
| message | TextField |  |  |
| phone | CharField(20) |  |  |
| preferred_contact | CharField(20) |  | choices: email, phone |
| admin_notes | TextField |  |  |
| created_at | DateTimeField |  |  |
| updated_at | DateTimeField |  |  |

## Django and JWT internals


### Session

`django_session` · 22,469 rows · 7.4 MB · **Never** · Django sessions.

| Field | Type | Null | Notes |
|---|---|---|---|
| session_key | CharField(40) |  | PK |
| session_data | TextField |  |  |
| expire_date | DateTimeField |  |  |

### LogEntry

`django_admin_log` · 2,925 rows · 0.6 MB · **Admin** · Django admin change log.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | AutoField |  | PK |
| action_time | DateTimeField |  |  |
| user | ForeignKey |  | → User (CASCADE) |
| content_type | ForeignKey | yes | → ContentType (SET_NULL) |
| object_id | TextField | yes |  |
| object_repr | CharField(200) |  |  |
| action_flag | PositiveSmallIntegerField |  | choices: 1, 2, 3 |
| change_message | TextField |  |  |

### Permission

`auth_permission` · 504 rows · 0.2 MB · **Admin** · Auth permissions.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | AutoField |  | PK |
| name | CharField(255) |  |  |
| content_type | ForeignKey |  | → ContentType (CASCADE) |
| codename | CharField(100) |  |  |

### ContentType

`django_content_type` · 126 rows · 0.0 MB · **Admin** · Django content types.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | AutoField |  | PK |
| app_label | CharField(100) |  |  |
| model | CharField(100) |  |  |

### OutstandingToken

`token_blacklist_outstandingtoken` · 50 rows · 0.1 MB · **Never** · Issued JWT refresh tokens.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| user | ForeignKey | yes | → User (SET_NULL) |
| jti | CharField(255) |  | unique |
| token | TextField |  |  |
| created_at | DateTimeField | yes |  |
| expires_at | DateTimeField |  |  |

### BlacklistedToken

`token_blacklist_blacklistedtoken` · 24 rows · 0.0 MB · **Never** · Rotated JWT refresh tokens.

| Field | Type | Null | Notes |
|---|---|---|---|
| id | BigAutoField |  | PK |
| token | OneToOneField |  | unique; → OutstandingToken (CASCADE) |
| blacklisted_at | DateTimeField |  |  |

### Group

`auth_group` · 0 rows · 0.0 MB · **Admin** · Auth groups (unused).

| Field | Type | Null | Notes |
|---|---|---|---|
| id | AutoField |  | PK |
| name | CharField(150) |  | unique |
| permissions | ManyToManyField |  | → Permission |
