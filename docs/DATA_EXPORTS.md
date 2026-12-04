# Data exports

CSV exports for paying subscribers after the beta, and a superuser view of who
downloads what. Built in phases; each one is approved before the next starts.

| Phase | Scope                                                             | Status                          |
| ----- | ----------------------------------------------------------------- | ------------------------------- |
| 1     | Schema review: tables, collections, relationships, sensitivity    | Approved 2026-11-04             |
| 2     | Export recommendations, limits and abuse alerts                   | Approved 2026-11-04             |
| 3     | Exports, limits, alerts and the subscriber page (`/data-exports`) | Deployed 2026-11-04 (1e433951)  |
| 4     | Admin dashboard (`/admin/data-exports`)                           | Deployed 2026-11-04 (e761bbee)  |
| 5     | Reuse analysis (§5); first batch (§5.3), second round (§5.5)      | Deployed 2026-11-04 (§5.3, 5.5) |
| Help  | In-app help and the `/guides/data-exports` guide (§6)             | Deployed 2026-11-05 (aa3f5410)  |

The complete field-by-field listing is generated:
[DATA_EXPORTS_SCHEMA.md](DATA_EXPORTS_SCHEMA.md).

---

## 1. Phase 1: what the databases hold

Row counts, sizes and date spans were read from production on 2026-11-04 by
two read-only probes (`c:/tmp/decisions/export_phase1_probe.py` and
`export_phase1_probe2.py`; the session was set `default_transaction_read_only`).
Field types come from Django model introspection of the current tree.

### 1.1 At a glance

- **PostgreSQL:** 112 Django models (105 in `core`, 7 Django / simplejwt) on
  118 tables. The six without a model are M2M join tables, `django_migrations`
  and `projects_premerge` (1,341 rows left over from a project merge).
  1.16 M rows, 2.2 GB on disk.
- Four tables are 90% of the bytes: `news_chunks` 796 MB, `document_chunks`
  606 MB, `news_releases` 535 MB (the release bodies) and `company_news`
  54 MB. Every table an export would plausibly read is small: the largest,
  `market_data`, is 79 K rows.
- **ChromaDB:** 4 collections, 695,612 vectors, cosine distance. Every vector's
  text is a copy of a Postgres row (§1.3).
- **Live universe:** 389 companies (active, approved, not deleted): TSX-V 268,
  TSX 53, CSE 50, ASX 4, NYSE American 3, no exchange 11. 1,360 active
  projects; 475 financings (456 closed, 19 open); 19,162 press releases;
  41,129 insider transactions over 375 companies and 3,104 insiders; 14,116
  financial filings catalogued, 3,742 processed; 386 companies with daily
  prices.
- **Accounts:** 144 users. 141 platform subscriptions are Prospector
  `trialing` (sign-up and beta grants); 2 are Stripe-backed.

### 1.2 How the tables relate

`Company` is the hub: almost every table worth exporting hangs off it by
`company_id`.

```mermaid
erDiagram
    Company ||--o{ Project : owns
    Project ||--o{ ResourceEstimate : ""
    Project ||--o{ EconomicStudy : ""
    Company ||--o{ Financing : raises
    Financing ||--o{ FinancingStructure : ""
    Financing ||--o{ FinancingAmendment : ""
    Company ||--o{ NewsRelease : publishes
    NewsRelease ||--o{ NewsReleaseFlag : "flagged by"
    NewsReleaseFlag |o--o{ Financing : "source of"
    Company ||--o{ StockPrice : ""
    Company ||--o{ MarketData : ""
    Company ||--o{ InsiderFiling : ""
    Company ||--o{ CompanyPerson : ""
    Company ||--o{ Document : ""
    Company ||--o{ FinancialDocument : ""
    FinancialDocument |o--o| Document : "processed as"
    FinancialDocument ||--o{ FinancialDocumentSection : ""
    Document ||--o{ DocumentChunk : ""
    NewsRelease ||--o{ NewsChunk : ""
    IndexDefinition ||--o{ IndexValue : ""
    IndexDefinition ||--o{ IndexConstituent : ""
    IndexDefinition ||--o{ IndexEvent : ""
    IndexConstituent }o--|| Company : ""
    User ||--o| PlatformSubscription : ""
    User ||--o{ Watchlist : ""
    Watchlist }o--o{ Company : watches
    User ||--o{ SocratesDialogue : ""
    SocratesDialogue ||--o{ SocratesTurn : ""
```

Joins worth knowing about:

- **Projects.** `ResourceEstimate` and `EconomicStudy` hang off `Project`, not
  `Company`. `NewsRelease.project` and `Document.project` are optional links,
  filled only where release-to-project linking found a match.
- **Financings.** One `Financing` has n `FinancingStructure` rows (security
  classes) and n `FinancingAmendment` rows (upsize, tranche, close). The flat
  price and warrant columns on `Financing` mirror the primary structure
  (`sync_legacy_columns()`), so a one-row-per-round export can read
  `Financing` alone. `Financing.source_news_flag` → `NewsReleaseFlag` →
  `NewsRelease` ties a round to the release it came from.
- **Financial filings.** `FinancialDocument` becomes 1:1 with `Document` once
  processed; `FinancialDocumentSection` holds chunk ranges into
  `DocumentChunk`. Balance-sheet figures (cash, working capital, current
  assets and liabilities) are **not stored**: `extract_statement_metrics`
  reads them from chunks at request time, cached a day per document.
- **Prices.** Two daily per-company tables: `StockPrice` (the index
  calculation reads it) and `MarketData` (adds that day's `market_cap_usd`).
  Both cover 386 companies. `MetalPrice` stands alone.
- **Indexes.** `IndexDefinition` has n `IndexValue` (daily level), n
  `IndexConstituent` (membership spells, each → `Company`) and n `IndexEvent`.
- **User side.** `User` 1:1 `PlatformSubscription`; n `Watchlist` (M2M to
  `Company` through `watchlists_companies`, 33 rows today); n
  `SocratesDialogue` → n `SocratesTurn`.
- **Chunks.** `NewsChunk` points at exactly one of `NewsRelease`,
  `NewsArticle` or `CompanyNews` (237,999 / 2,324 / 64,744 rows);
  `DocumentChunk` → `Document`. Both carry `chroma_id`.

Every foreign key, with its `on_delete`, is in the reference.

### 1.3 ChromaDB

| Collection         | Vectors | Postgres source                            | Metadata keys                                                                               | Id scheme                     |    Avg text |
| ------------------ | ------: | ------------------------------------------ | ------------------------------------------------------------------------------------------- | ----------------------------- | ----------: |
| `document_chunks`  | 390,004 | `document_chunks`, 390,004 rows            | document_id, document_title, document_type, document_date, company_id, company, chunk_index | md5 hash                      | 3,188 chars |
| `news_chunks`      | 305,067 | `news_chunks`, 305,067 rows                | company_id, company, title, date, url, source_id, content_type, chunk_index                 | `news_release_<id>_chunk_<n>` | 1,666 chars |
| `company_profiles` |     396 | `companies` (one profile text per company) | company_id, company_name, ticker, exchange, type                                            | `company_<id>_profile`        | 1,233 chars |
| `guide_chunks`     |     145 | `guides`, 15 rows                          | guide_id, slug, title, url, chunk_index                                                     | `guide_<id>_chunk_<n>`        | 2,338 chars |

Chunk counts match Postgres exactly. Chroma holds nothing an export needs that
Postgres lacks: the only thing unique to it is the embedding vectors, which are
no use in a spreadsheet. **Exports read Postgres.** Chroma's only possible role
is as a filter: a semantic query ("releases about heap-leach recovery") that
returns ids for a Postgres query to expand. Socrates already does this.

### 1.4 Sensitivity classes

| Class          | Meaning                                                                                                                                                               | Who may export it                                                                                    |
| -------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------- |
| **Public**     | Anyone sees it on the site today, signed out.                                                                                                                         | Bulk is still the paid product: the company CSV is Prospector-only although every profile is public. |
| **Subscriber** | Free callers get a teaser (`tier_gated`, first `FREE_PREVIEW_COUNT` = 3 rows) or a locked field (balance-sheet figures, management bios past the first three people). | Prospector.                                                                                          |
| **Own rows**   | Personal data about one user.                                                                                                                                         | That user, their own rows only.                                                                      |
| **Admin**      | Pipeline state, review queues, logs, other people's data.                                                                                                             | Superusers.                                                                                          |
| **Never**      | Password hashes, sessions, JWT tokens, Stripe ids, bank details.                                                                                                      | Nobody, not even in an admin CSV.                                                                    |
| **· L**        | Flag: the source's terms restrict redistribution.                                                                                                                     | Owner decision first (§1.5.1).                                                                       |

A Public or Subscriber table can still carry Admin or Never columns. The main
ones: Company's IR and general contact fields and review fields;
`NewsRelease.full_text` and its Jev / body-fetch columns;
`CompanyPerson.email`; `InsiderFiling.raw`; FinancialDocument's review and
classification columns; `IndexConstituent.held_price`; SocratesTurn's
`tool_log` and token counts; every IP address and user agent; every Stripe id.
The reference marks each one.

By table: 34 Public, 5 Subscriber, 26 Own rows, 43 Admin, 4 Never.

#### Companies and accounts (users.py)

| Model         | Table              | Rows |   Size | Class    | Holds                                                                                     |
| ------------- | ------------------ | ---: | -----: | -------- | ----------------------------------------------------------------------------------------- |
| Company       | `companies`        |  398 | 1.2 MB | Public   | Issuer profile: listing, HQ, officers, share count, price, market cap. Hub of the schema. |
| User          | `users`            |  144 | 0.1 MB | Own rows | Account. Own profile only; the password hash is X.                                        |
| WeeklyMailLog | `weekly_mail_logs` |  143 | 0.1 MB | Admin    | One row per weekly email delivered (dedupe ledger).                                       |

#### Projects, resources, studies, financings (mining.py)

| Model              | Table                  |  Rows |   Size | Class      | Holds                                                                                              |
| ------------------ | ---------------------- | ----: | -----: | ---------- | -------------------------------------------------------------------------------------------------- |
| Project            | `projects`             | 1,374 | 0.7 MB | Public     | Mineral project: stage, commodity, country, ownership, flagship (coordinates on 1 of 1,360).       |
| FinancingStructure | `financing_structures` |   521 | 0.2 MB | Subscriber | One security class within a financing (units, FT shares...) with its own price and warrant terms.  |
| Financing          | `financings`           |   513 | 0.6 MB | Subscriber | Capital raise: type, status, dates, amount (native currency, usually CAD), price, warrants, agent. |
| ResourceEstimate   | `resource_estimates`   |   393 | 0.1 MB | Public     | NI 43-101 / JORC estimate per project and category (Au/Ag/Cu columns only).                        |
| FinancingAmendment | `financing_amendments` |    72 | 0.1 MB | Subscriber | Dated change to a financing: upsize, tranche, close.                                               |
| EconomicStudy      | `economic_studies`     |    57 | 0.0 MB | Public     | PEA / PFS / FS headline economics per project (NPV, IRR, capex, AISC).                             |

#### Prices (market.py)

| Model          | Table              |   Rows |   Size | Class      | Holds                                                                                                                                                  |
| -------------- | ------------------ | -----: | -----: | ---------- | ------------------------------------------------------------------------------------------------------------------------------------------------------ |
| MarketData     | `market_data`      | 78,693 |  27 MB | Public · L | Daily OHLCV per company from 2023 (one company back to 2005), plus that day's market cap in USD.                                                       |
| StockPrice     | `stock_prices`     | 73,773 |  31 MB | Public · L | Daily close/OHLC/volume per company since 2023-02. The index calculation reads this table.                                                             |
| MetalPrice     | `metal_prices`     |  4,903 | 1.1 MB | Public · L | Metal quote snapshots (bid/ask/change): precious twice daily since 2025-12-30, Cu since 2026-01-02, U/Li/Co since 2026-05-21, Ni/REE since 2026-09-22. |
| CommodityPrice | `commodity_prices` |      0 | 0.0 MB | Admin      | Unused (0 rows).                                                                                                                                       |

#### JMI indexes (indexes.py)

| Model              | Table                       |  Rows |   Size | Class  | Holds                                                                       |
| ------------------ | --------------------------- | ----: | -----: | ------ | --------------------------------------------------------------------------- |
| IndexConstituent   | `market_index_constituents` | 2,012 | 1.1 MB | Public | Membership spells with share snapshot, cap factor, weight. held_price is A. |
| ShareCountSnapshot | `share_count_snapshots`     | 1,407 | 0.4 MB | Admin  | Share counts captured at each index review.                                 |
| IndexValue         | `market_index_values`       |   855 | 0.4 MB | Public | Daily level per index (divisor, return, coverage, status).                  |
| IndexEvent         | `market_index_events`       |   155 | 0.4 MB | Public | Every divisor change (entry, exit, correction, restatement).                |
| IndexDefinition    | `market_indexes`            |     5 | 0.1 MB | Public | The five JMI indexes: rules, base date, caps.                               |

#### Insider activity (insiders.py)

| Model                | Table                     |   Rows |   Size | Class          | Holds                                                                                       |
| -------------------- | ------------------------- | -----: | -----: | -------------- | ------------------------------------------------------------------------------------------- |
| InsiderFiling        | `insider_filings`         | 41,129 |  48 MB | Subscriber · L | SEDI transaction via TMX Money: insider, relationship, type, amount, price, value, balance. |
| InsiderCoverageState | `insider_coverage_states` |    387 | 0.6 MB | Admin          | Per-company insider-fetch state and coverage verdict.                                       |
| InsiderFetchRun      | `insider_fetch_runs`      |     47 | 0.1 MB | Admin          | Insider-fetch run log.                                                                      |

#### Financial filings (financials.py)

| Model                    | Table                         |    Rows |   Size | Class  | Holds                                                                                   |
| ------------------------ | ----------------------------- | ------: | -----: | ------ | --------------------------------------------------------------------------------------- |
| FinancialDocumentSection | `financial_document_sections` | 112,136 |  20 MB | Admin  | Statement / MD&A chunk ranges. Figures derived from them (cash, working capital) are S. |
| FinancialDocument        | `financial_documents`         |  14,116 |  19 MB | Public | Catalogue of financial filings by company / kind / fiscal period. Review columns are A. |
| FinancialHuntState       | `financial_hunt_states`       |     395 | 0.3 MB | Admin  | Per-company filing-hunt state (learned year-end, next visit).                           |
| FinancialPipelineRun     | `financial_pipeline_runs`     |      56 | 0.1 MB | Admin  | Filing-hunt run log with resource readings.                                             |

#### News, documents, people, pipelines (news.py)

| Model                  | Table                        |    Rows |   Size | Class      | Holds                                                                                                 |
| ---------------------- | ---------------------------- | ------: | -----: | ---------- | ----------------------------------------------------------------------------------------------------- |
| DocumentChunk          | `document_chunks`            | 390,004 | 606 MB | Admin      | Docling text chunks of processed PDFs; mirrored 1:1 in Chroma document_chunks.                        |
| NewsChunk              | `news_chunks`                | 305,067 | 796 MB | Admin      | Release/article text split for RAG; mirrored 1:1 in Chroma news_chunks.                               |
| NewsRelease            | `news_releases`              |  19,162 | 535 MB | Public     | Company press release: title, date, type, URL, summary; full_text is the body (535 MB, not exported). |
| CompanyDocument        | `company_documents`          |  17,870 | 7.0 MB | Admin      | Onboarding scraper's discovered documents (latest presentation / fact sheet).                         |
| CompanyNews            | `company_news`               |  15,771 |  54 MB | Admin      | Onboarding scraper's news rows; fallback only when a company has no NewsRelease.                      |
| DocumentProcessingJob  | `document_processing_jobs`   |   5,012 | 4.2 MB | Admin      | GPU processing queue and results.                                                                     |
| Document               | `documents`                  |   4,918 | 1.8 MB | Public     | Processed PDF catalogue: technical reports, presentations, financials (title, type, date, URL).       |
| CompanyPerson          | `company_people`             |   4,839 | 4.9 MB | Subscriber | Management / board / advisors read from company sites. Displayed rows only; email is A.               |
| NewsScrapeJob          | `news_scrape_jobs`           |   3,712 | 0.7 MB | Admin      | Industry-news scrape run log.                                                                         |
| NewsArticle            | `news_articles`              |   2,355 | 2.2 MB | Public · L | Third-party industry news (Mining.com etc.): headline, link, summary.                                 |
| NewsReleaseFlag        | `news_release_flags`         |   1,442 | 2.0 MB | Admin      | Financing-detection queue over releases (Jev / regex), reviewed by superusers.                        |
| DismissedNewsURL       | `dismissed_news_urls`        |     827 | 2.2 MB | Admin      | URLs rejected as non-releases, so the crawler skips them.                                             |
| FailedTaskLog          | `failed_task_log`            |     719 | 3.5 MB | Admin      | Celery dead-letter log.                                                                               |
| ScrapingJob            | `scraping_jobs`              |     646 | 4.3 MB | Admin      | Onboarding scrape jobs.                                                                               |
| CompanyVerificationLog | `company_verification_logs`  |     339 | 0.2 MB | Admin      | Onboarding verification scores.                                                                       |
| NewsReportFlag         | `news_report_flags`          |     322 | 0.6 MB | Admin      | Technical-report detection queue over releases.                                                       |
| NewsSummaryBatch       | `news_summary_batches`       |      79 | 0.1 MB | Admin      | Message Batches submissions for release summaries.                                                    |
| FailedCompanyDiscovery | `failed_company_discoveries` |      14 | 0.1 MB | Admin      | Failed onboarding attempts.                                                                           |
| NewsSource             | `news_sources`               |       2 | 0.1 MB | Admin      | Industry-news scraper configuration.                                                                  |

#### Management pipeline (management.py)

| Model                 | Table                      | Rows |   Size | Class | Holds                                     |
| --------------------- | -------------------------- | ---: | -----: | ----- | ----------------------------------------- |
| ManagementScrapeState | `management_scrape_states` |  392 | 0.6 MB | Admin | Per-company team-page state and schedule. |

#### Weekly report (reports.py)

| Model                | Table                     | Rows |   Size | Class  | Holds                                                                     |
| -------------------- | ------------------------- | ---: | -----: | ------ | ------------------------------------------------------------------------- |
| WeeklyIndustryReport | `weekly_industry_reports` |   24 | 2.1 MB | Public | Friday snapshot JSON of the week's industry activity (public page + PDF). |

#### The Core Shack (core_shack.py)

| Model            | Table                | Rows |   Size | Class  | Holds                                        |
| ---------------- | -------------------- | ---: | -----: | ------ | -------------------------------------------- |
| CoreShackFeature | `core_shack_feature` |    3 | 0.1 MB | Public | Paid homepage placement, one company a week. |

#### Ask Socrates (socrates.py)

| Model            | Table               | Rows |   Size | Class    | Holds                                                          |
| ---------------- | ------------------- | ---: | -----: | -------- | -------------------------------------------------------------- |
| SocratesTurn     | `socrates_turn`     |  226 | 0.4 MB | Own rows | One message in a dialogue. tool_log / tokens / duration are A. |
| SocratesDialogue | `socrates_dialogue` |   80 | 0.2 MB | Own rows | A user's Socrates conversation. Published ones are P.          |

#### Community, subscriptions, watchlists (community.py)

| Model                       | Table                            | Rows |   Size | Class    | Holds                                                                      |
| --------------------------- | -------------------------------- | ---: | -----: | -------- | -------------------------------------------------------------------------- |
| ForumDiscussion             | `forum_discussions`              |  372 | 0.3 MB | Admin    | Company discussion thread (now only reached by the store's share-to-chat). |
| UserPresence                | `user_presence`                  |  372 | 0.3 MB | Admin    | Online status per discussion.                                              |
| PlatformSubscription        | `platform_subscriptions`         |  143 | 0.2 MB | Own rows | A user's tier and Stripe subscription. Stripe ids are X.                   |
| GlossaryTerm                | `glossary_terms`                 |  110 | 0.1 MB | Public   | Mining glossary.                                                           |
| Watchlist                   | `watchlists`                     |   82 | 0.0 MB | Own rows | A user's watchlist (M2M to Company via watchlists_companies).              |
| UserAIUsage                 | `user_ai_usage`                  |   53 | 0.1 MB | Own rows | Daily Socrates message / token counts per user.                            |
| ForumMessage                | `forum_messages`                 |   28 | 0.2 MB | Admin    | Message in a discussion thread.                                            |
| SpeakerEvent                | `core_speakerevent`              |   19 | 0.1 MB | Public   | Scheduled guest-speaker event.                                             |
| Guide                       | `guides`                         |   15 | 0.9 MB | Public   | Plain-text copy of each guide page, for Socrates.                          |
| EventRegistration           | `core_eventregistration`         |   14 | 0.1 MB | Own rows | A user's event registration.                                               |
| EditorQuestionMessage       | `editor_question_messages`       |   14 | 0.1 MB | Own rows | One message in an editor thread.                                           |
| ProcessedStripeEvent        | `processed_stripe_events`        |   13 | 0.1 MB | Never    | Webhook idempotency ledger.                                                |
| EventQuestion               | `core_eventquestion`             |    4 | 0.1 MB | Own rows | Question asked during an event.                                            |
| EventReaction               | `core_eventreaction`             |    4 | 0.1 MB | Admin    | Live-event reactions.                                                      |
| PlatformSubscriptionInvoice | `platform_subscription_invoices` |    4 | 0.1 MB | Own rows | Stripe invoices for a platform subscription.                               |
| EditorQuestionThread        | `editor_question_threads`        |    4 | 0.1 MB | Own rows | Message the Editor conversation.                                           |
| EventSpeaker                | `core_eventspeaker`              |    0 | 0.1 MB | Public   | Speaker on an event.                                                       |
| EventQuestionUpvote         | `event_question_upvotes`         |    0 | 0.0 MB | Admin    | Upvote ledger.                                                             |
| GlossaryTermSubmission      | `glossary_term_submissions`      |    0 | 0.2 MB | Admin    | User-submitted glossary terms awaiting review.                             |

#### Placement Portal (financial_hub.py)

| Model                           | Table                                | Rows |   Size | Class    | Holds                                                                     |
| ------------------------------- | ------------------------------------ | ---: | -----: | -------- | ------------------------------------------------------------------------- |
| InvestmentInterestAggregate     | `investment_interest_aggregates`     |  339 | 0.1 MB | Public   | Public, PII-free interest totals per financing.                           |
| EducationalModule               | `educational_modules`                |    4 | 0.1 MB | Public   | Investor-education module.                                                |
| AccreditedInvestorQualification | `accredited_investor_qualifications` |    1 | 0.1 MB | Own rows | Accredited-investor questionnaire result. Personal financial data.        |
| ModuleCompletion                | `module_completions`                 |    0 | 0.0 MB | Own rows | A user's completed modules.                                               |
| SubscriptionAgreement           | `subscription_agreements`            |    0 | 0.2 MB | Own rows | Subscription agreement for a financing (0 rows).                          |
| InvestmentTransaction           | `investment_transactions`            |    0 | 0.1 MB | Own rows | Investment lifecycle record (0 rows).                                     |
| FinancingAggregate              | `financing_aggregates`               |    0 | 0.0 MB | Public   | Aggregate investment figures per financing (0 rows).                      |
| PaymentInstruction              | `payment_instructions`               |    0 | 0.1 MB | Admin    | Wire / payment instructions for a subscription (0 rows). Banking details. |
| DRSDocument                     | `drs_documents`                      |    0 | 0.1 MB | Own rows | DRS statements delivered for a subscription.                              |
| InvestmentInterest              | `investment_interests`               |    0 | 0.2 MB | Own rows | Investor interest in a round (lead data). Existing staff-only CSV export. |

#### Prospectors EX and company portal (properties.py)

| Model                         | Table                              | Rows |   Size | Class    | Holds                                             |
| ----------------------------- | ---------------------------------- | ---: | -----: | -------- | ------------------------------------------------- |
| ProspectorProfile             | `prospector_profiles`              |    1 | 0.0 MB | Public   | Seller profile. Contact fields are A.             |
| ProspectorCommissionAgreement | `prospector_commission_agreements` |    1 | 0.0 MB | Admin    | Signed commission agreement.                      |
| FeaturedPropertyConfig        | `featured_property_config`         |    1 | 0.1 MB | Admin    | Homepage featured-listing switch.                 |
| CompanyResource               | `company_resources`                |    1 | 0.1 MB | Public   | File a company rep uploaded.                      |
| CompanySubscription           | `company_subscriptions`            |    1 | 0.1 MB | Admin    | A company's Stripe subscription (editing rights). |
| CompanyAccessRequest          | `company_access_requests`          |    1 | 0.1 MB | Admin    | Request to represent a company.                   |
| PropertyListing               | `property_listings`                |    0 | 0.2 MB | Public   | Prospectors EX listing (0 rows).                  |
| PropertyMedia                 | `property_media`                   |    0 | 0.1 MB | Public   | Listing media (0 rows).                           |
| PropertyInquiry               | `property_inquiries`               |    0 | 0.1 MB | Own rows | Buyer inquiry on a listing (0 rows).              |
| InquiryMessage                | `inquiry_messages`                 |    0 | 0.1 MB | Own rows | Message in an inquiry (0 rows).                   |
| PropertyWatchlist             | `property_watchlist`               |    0 | 0.1 MB | Own rows | Saved listings (0 rows).                          |
| SpeakingEvent                 | `speaking_events`                  |    0 | 0.1 MB | Public   | Conference appearances (0 rows).                  |
| SubscriptionInvoice           | `subscription_invoices`            |    0 | 0.0 MB | Admin    | Company subscription invoices (0 rows).           |

#### Store (store.py)

| Model               | Table                     |   Rows |   Size | Class    | Holds                                              |
| ------------------- | ------------------------- | -----: | -----: | -------- | -------------------------------------------------- |
| StoreCart           | `store_carts`             | 22,644 | 5.0 MB | Own rows | Cart (22,644 rows, almost all anonymous sessions). |
| StoreProduct        | `store_products`          |     13 | 0.2 MB | Public   | Store product.                                     |
| StoreProductImage   | `store_product_images`    |     13 | 0.0 MB | Public   | Product image.                                     |
| StoreProductVariant | `store_product_variants`  |      6 | 0.0 MB | Public   | Product variant.                                   |
| StoreOrder          | `store_orders`            |      6 | 0.1 MB | Own rows | Completed order (shipping address, totals).        |
| StoreOrderItem      | `store_order_items`       |      6 | 0.1 MB | Own rows | Item in an order.                                  |
| StoreCategory       | `store_categories`        |      3 | 0.1 MB | Public   | Store category.                                    |
| StoreShippingRate   | `store_shipping_rates`    |      3 | 0.0 MB | Public   | Shipping tiers.                                    |
| UserStoreBadge      | `user_store_badges`       |      3 | 0.1 MB | Own rows | Badges earned through purchases.                   |
| StoreDigitalAsset   | `store_digital_assets`    |      2 | 0.0 MB | Admin    | The paid file behind a digital product.            |
| StoreCartItem       | `store_cart_items`        |      2 | 0.1 MB | Own rows | Item in a cart.                                    |
| StoreRecentPurchase | `store_recent_purchases`  |      2 | 0.1 MB | Admin    | Social-proof feed source.                          |
| StoreProductShare   | `store_product_shares`    |      0 | 0.0 MB | Admin    | Share-to-chat analytics.                           |
| StoreProductInquiry | `store_product_inquiries` |      0 | 0.0 MB | Own rows | Vault-item inquiry.                                |

#### Django and JWT internals

| Model            | Table                              |   Rows |   Size | Class | Holds                       |
| ---------------- | ---------------------------------- | -----: | -----: | ----- | --------------------------- |
| Session          | `django_session`                   | 22,469 | 7.4 MB | Never | Django sessions.            |
| LogEntry         | `django_admin_log`                 |  2,925 | 0.6 MB | Admin | Django admin change log.    |
| Permission       | `auth_permission`                  |    504 | 0.2 MB | Admin | Auth permissions.           |
| ContentType      | `django_content_type`              |    126 | 0.0 MB | Admin | Django content types.       |
| OutstandingToken | `token_blacklist_outstandingtoken` |     50 | 0.1 MB | Never | Issued JWT refresh tokens.  |
| BlacklistedToken | `token_blacklist_blacklistedtoken` |     24 | 0.0 MB | Never | Rotated JWT refresh tokens. |
| Group            | `auth_group`                       |      0 | 0.0 MB | Admin | Auth groups (unused).       |

### 1.5 Constraints on the export design

These are what Phase 2 has to work within. Items 1-3 need an owner decision.

**1. Licensing on the L tables.** Showing a figure on a page and selling a
file of it are different acts.

- Insider filings come from TMX Money's GraphQL, whose terms are
  non-commercial and forbid derivative works
  ([INSIDER_ACTIVITY.md](INSIDER_ACTIVITY.md)). The licence-clean routes are
  the ASC reseller feed and TMX Datalinx.
- Daily prices: Stockwatch for TSX / TSX-V / CSE, Yahoo for ASX and US
  listings and as the fallback and back-fill, Alpha Vantage as last resort.
  Nobody has yet read Stockwatch's or Yahoo's terms on redistribution.
  Yahoo Finance data is generally licensed for personal use.
- Metals: Kitco (precious), Yahoo (copper), Trading Economics (U, Li, Co, Ni,
  REE). Trading Economics' terms prohibit scraping, a risk accepted for
  display; Kitco's terms have not been checked.
- `NewsArticle` is third-party journalism: titles and links at most.

The current company CSV already ships `current_price`, `market_cap_usd` and
"Insider Net 90d". Derived figures (JMI index levels, insider net per company,
cluster-buy counts) are the platform's own work and carry less risk than raw
rows. Phase 2 will be shaped by where that line is drawn.

**2. "Paying subscribers" is not a tier check during the beta.**
`BETA_FREE_ACCESS` resolves every signed-in account to Prospector, so
`requires_tier('prospector')` lets all 144 accounts through today. If exports
are meant for paying users only, the gate needs the Stripe-backed test that
`chat_limit_for` already makes, not `requires_tier`.

**3. Personal data.** The company CSV leaves out IR emails and phones on
purpose ("turns the directory into a mailing list"). The same reasoning
reaches:

- `CompanyPerson`: 3,753 displayed people. None has an email stored, but
  biographies and LinkedIn URLs are there.
- Insider names: 3,104 individuals. SEDI publishes them, but a file of names,
  relationships and holdings is a list of the same kind.

Names and titles are business information. Bios, LinkedIn URLs and insider
holdings in a file are the judgement call.

**4. Data gaps that rule exports in or out.**

- Project coordinates: 1 of 1,360 active projects. A map / GIS export is not
  possible yet.
- `ResourceEstimate` has grade and ounce columns for Au, Ag and Cu only (393
  rows). A lithium or uranium resource has tonnes and nothing else.
- `EconomicStudy`: 57 rows. NPV and capex are USD millions.
- Release summaries exist on 13,009 of 19,162 releases (68%); bodies on 11,512
  (60%).
- Metal history starts 2025-12-30 (precious), 2026-01-02 (Cu), 2026-05-21 (U,
  Li, Co), 2026-09-22 (Ni, REE). The first XAU row is bad data.
- Company prices: `StockPrice` from 2023-02-07. `MarketData`'s pre-2023 rows
  (4,376) are a single company.
- Index levels: 2026-03-02 to 2026-10-12 is reconstructed; live data starts
  2026-10-13 (`live_from`).
- Currency: `Financing.amount_raised_usd` holds the round's own currency
  (usually CAD) despite its name; `Company.market_cap_usd` really is USD.
  Export headers have to say which.

**5. Volume is small.** The largest plausible exports (every daily close, 74-79
K rows; every insider transaction, 41 K) can stream in one request the way
`export_companies_csv` does. No full-text or chunk export is proposed: 1.9 GB
of body and chunk text is a copyright problem before it is a performance one.
Phase 2 will time each proposed query.

**6. Nothing records downloads.** `export_companies_csv` writes one
`logger.info` line to journald. The 14 tool exports are built in the browser
and leave no trace on the server. Phase 4 needs a new log table, and the
browser-side exports can only be counted if they report themselves.

### 1.6 What exists already

| Export                             | Where                                                                                                   | Gate                                                                        | How                                                                                           |
| ---------------------------------- | ------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------- |
| Company directory                  | `GET /api/companies/export/csv/` (`core/views/exports.py`); `ExportCompaniesButton.tsx` on `/companies` | `requires_tier('prospector')`                                               | Server-streamed, 200-row chunks, counts annotated in one query, insider net batched per chunk |
| Investor-tool tables               | `lib/exportCsv.ts` + `components/ui/ExportButton.tsx`, on 14 tools                                      | Whatever the tool's `tier_gated` returned; a gated file is named `-preview` | Built in the browser from rows already on screen, BOM for Excel                               |
| Investment interests per financing | `GET /api/investment-interest/export/<financing_id>/`                                                   | Staff / superuser                                                           | Server CSV                                                                                    |

Phases 3-5 build on these rather than beside them: the streaming pattern and
the `-preview` convention already do what a shared export layer needs.

---

## 2. Phase 2: recommended exports

### 2.0 Owner decisions (2026-11-04)

1. **Licensing:** anything in the databases may be exported. This supersedes
   §1.5.1, and the copyright caution in §1.5.5 no longer rules out release full
   text (offered opt-in and capped, §2.3 E2).
2. **Access:** nobody pays yet. Every signed-in user can try the exports while
   charging is worked out over the coming weeks. The gate is
   `requires_tier('prospector')`: `BETA_FREE_ACCESS` opens it to every
   signed-in account now, and it closes by itself when the beta ends (after
   `end_beta`'s 30-day grant runs out). Signed-out visitors are asked to sign
   in. Every export is labelled as a premium feature.
3. **Personal data is excluded:** no biographies, LinkedIn URLs, photos,
   emails or phone numbers for anyone; no insider names, insider numbers or
   post-trade holdings. Executives' and directors' names and titles stay.
   They are business information already shown on every public profile.
4. **Limits:** downloads have a usage maximum and a throttle, and superusers
   are alerted to abuse (§2.5).

### 2.1 Evidence for the order

Two usage signals, both small, so they rank the exports rather than prove
demand:

- **GA4, 90 days to 2026-11-03, engaged sessions, Singapore excluded:**
  company profiles 889, homepage 643, `/companies` 629, guides 585, news 95,
  glossary 94, properties 88, reports 64, insiders 50, dashboard 45,
  `/investor-tools` 37, open financings 27, metals 25, closed financings 24,
  Placement Portal 17, indexes 6. No single tool page has more than 19.
- **Socrates tool calls (all turns, 11 users):** reading and searching news
  leads by far (`news_read_release` 39, `news_search` 31, plus 57 calls to
  the retired news tools). Then `company_dossier` 31, `documents_search` 21,
  `screen_companies` 17, economic re-rate 16, projects 23, market data 10,
  financings 8, insiders 8, dilution history 8.

Company data and news are what people come for. Financings and insiders are
the platform's own datasets, with steady but smaller traffic.

### 2.2 The ten exports

Measured on production on 2026-11-04 at 14:26 UTC (load 0.00) by
`c:/tmp/decisions/export_phase2_probe.py`. Each export was built unfiltered,
which is the worst case, with the columns below, into memory with
`tracemalloc` on. That inflates the times; streaming lowers the peak.

| #   | Export                          | One row per                    | Rows today |           Size |                              Build | Peak   |
| --- | ------------------------------- | ------------------------------ | ---------: | -------------: | ---------------------------------: | ------ |
| E1  | Company snapshot                | live company                   |        389 |         0.1 MB |             3.0 s (+ cash, see E5) | 30 MB  |
| E2  | Press releases                  | release                        |     18,881 |        11.9 MB |                              1.2 s | 30 MB  |
|     | ... with full text, last 90 d   | release                        |      1,887 |        64.1 MB |                              2.5 s | 340 MB |
| E3  | Financings                      | round                          |        473 |         0.2 MB |                              1.1 s | 19 MB  |
| E4  | Projects, resources and studies | project                        |      1,337 |         0.2 MB |                              1.4 s | 15 MB  |
| E5  | Cash and working capital        | company × balance-sheet period |    ≤ 2,419 | ~0.4 MB (est.) | ~133 s cold (needs stored figures) | n/a    |
| E6a | Insider transactions            | transaction                    |     40,539 |         6.8 MB |                              2.4 s | 16 MB  |
| E6b | Insider activity by month       | company × month                |      3,837 |         0.2 MB |                              0.5 s | 3 MB   |
| E7  | Price history                   | company × trading day          |     72,937 |         6.0 MB |                              3.7 s | 22 MB  |
| E8  | Management and board            | person                         |      3,725 |         0.5 MB |                              0.1 s | 3 MB   |
| E9  | Metal prices                    | day                            |        308 |        0.02 MB |                              0.2 s | 1 MB   |
| E10 | JMI index levels / members      | day / member                   |  171 / 523 | 0.02 / 0.08 MB |                       0.03 / 0.2 s | 4 MB   |

Every export reads **live companies only** (active, approved, not deleted).
The current company CSV filters on `is_deleted` alone and ships 397 rows: eight
inactive or unapproved companies whose profiles 404. E1 replaces it.

### 2.3 Each export

**E1 · Company snapshot.** The screening spreadsheet: one row per company with
everything needed to sort and filter the universe in Excel. It is the
most-visited data on the site and backs `screen_companies` / `company_dossier`
in Socrates. It replaces the current company CSV.

- _Columns:_ Company, Ticker, Exchange, Primary Commodity, Flagship Project,
  Flagship Stage, Flagship Country, Active Projects, HQ Country, CEO, Last
  Close, Close Date, Currency, Change 1M %, Change 3M %, Change YTD %, 52W
  High, 52W Low, Avg Daily Value 30D, Shares Outstanding, Shares As Of, Market
  Cap (USD), Cash, Working Capital, Balance Sheet Date, Going-Concern Note,
  Financings Open, Financings 12M, Raised 12M, Last Financing Announced, Last
  Financing Amount, Insider Net 90D (CAD), Insider Buys 90D, Insider Sells 90D,
  JMI Indexes, Releases 90D, Last Release, Website, Profile URL.
- _Filters:_ exchange, commodity, flagship stage, country, market-cap band,
  JMI member, my watchlist.
- _Transforms:_
  - Price changes compare the last close with the close on or before 30 and
    91 days back and at the prior year-end.
  - 52-week high and low come from closes. Average daily value is the mean of
    close × volume over 30 days; volume has only been stored since 2026-09-29.
  - The commodity is `index_calc.assign_commodity`, the index's own rule.
  - Insider figures come from `net_by_company`, as on the profile.
  - The cash columns come from E5's stored figures.

**E2 · Press releases.** The news archive as a table: news is the leading
Socrates demand and, after company pages, the homepage and guides, the
most-visited section.

- _Columns:_ Date, Company, Ticker, Type, Title, Summary, Material, Project,
  Release URL, Profile URL. Optional: Full Text.
- _Filters:_ date range (default 12 months), type, company / watchlist,
  commodity, material only.
- _Full text_ is opt-in and capped. 90 days of every company is 64 MB
  (≈0.7 MB a day), and full history would run to several hundred MB.
  Proposed: up to 1,000 releases per file, or any number when filtered to a
  company or watchlist. It must stream in chunks of 200: built in one piece,
  the 90-day file peaked at 340 MB on top of a worker that starts near 1 GB.
- Summaries exist on 68% of releases. The newest wait for the daily Batches
  run, so a fresh release has a blank Summary.

**E3 · Financings.** One row per round, the platform's signature dataset.
This is what brokers and placement investors track; nobody else publishes it
structured.

- _Columns:_ Company, Ticker, Exchange, Primary Commodity, Type, Status, LIFE,
  Announced, Closing Date, Days To Close, Original Amount, Amount, Closed To
  Date, Price Per Security, Securities, Structure, Warrants, Warrants Per Unit,
  Warrant Strike, Warrant Expiry, Lead Agent, Upsized, Tranches, Insider
  Take-up (CAD), Insiders Participating, Use Of Proceeds, Press Release,
  Profile URL. The header states that amounts are in the round's currency,
  usually CAD (there is no currency column to read).
- _Granularity option:_ one row per security class (`FinancingStructure`:
  kind, amount, price, securities, warrants per unit, strike, expiry).
- _Filters:_ announced date range, open / closed / all, type, exchange,
  commodity, minimum amount, my watchlist.
- _Transforms:_
  - Structure is a label summary ("Flow-Through Units + Units").
  - Upsized and Tranches come from `FinancingAmendment`.
  - Closed To Date is the tranches' sum (`amount_closed_to_date`); a round
    closed in one piece has none, so a closed round shows its amount
    (blank until 2026-12-03).
  - Securities is every class the round sold (`Financing.securities_issued`),
    not the first structure's count (`shares_issued`, before 2026-12-03).
  - Insider take-up is `participation_by_financing` (the site's own matching:
    a week before announcement to 45 days after closing, price within 15%).
  - Use of proceeds is cut at 500 characters.
- `closing_date` is the _expected_ date while a round is open (Thunder Gold:
  announced 2026-11-04, closing 2026-11-13, status announced). The header says
  "Closing Date (expected while open)".

**E4 · Projects, resources and studies.** One row per project with its latest
resource and study. It backs the project and economic re-rate questions in
Socrates (39 calls) and the grade-ranker and drill-scanner tools.

- _Columns:_ Company, Ticker, Project, Flagship, Stage, Commodity, Country,
  Province/State, Ownership %, Last Drill Program, Resource Effective Date,
  Standard; M&I Tonnes / Au g/t / Au oz / Ag oz / Cu %; Inferred, the same
  five; P&P Tonnes / Au oz; Study, Study Date, NPV5 (USD M), IRR %, Payback,
  Initial Capex (USD M), AISC (USD/oz), Mine Life, Annual Production (oz),
  Gold Price Assumption, Profile URL.
- _Granularity option:_ one row per estimate line, unpivoted.
- _Transforms:_
  - The pivot takes the latest effective date's lines. M&I is the `mni` line,
    else measured + indicated; Inferred and P&P are summed the same way.
  - Grades are the stored ones, tonnage-weighted across combined lines; Au
    g/t is computed as oz × 31.1035 / tonnes only when no line stores one.
    (Changed in Phase 3 from "always recompute": True North's M&I line is
    stored as 140,000 t, 4.11 g/t and 1.1 Moz, which disagree, and the
    recomputation printed 244 g/t. It is the only one of 275 gold lines
    more than 10% out.) Tonnes are tonnes.
  - The study is the newest by release date.
- Coverage is thin: 393 estimate lines and 57 studies across 1,337 projects,
  Au/Ag/Cu only (§1.5.4). Most rows carry the project facts alone.

**E5 · Cash and working capital history.** One row per company per
balance-sheet period. This is the burn-rate question, the one that matters
most for juniors: how much cash, how fast it is going, when the next
financing has to come. Today it can only be read one profile at a time.

- _Columns:_ Company, Ticker, Period End, Period (FY2025 / Q2 2026),
  Statement (annual / interim), Cash, Total Current Assets, Total Current
  Liabilities, Working Capital, Currency, Going-Concern Note, Cash Change vs
  Prior Period, Filing URL.
- _Performance:_ the figures are not stored; `extract_statement_metrics`
  reads them from chunks. On 40 sampled filings it took a mean of 0.055 s
  (p95 0.077 s, max 0.114 s), and 39 of 40 were readable. All 2,419 filings
  (255 companies) is ~133 s cold, too long for a request. E1's cash columns
  would be up to ~14 s cold.
- _Recommendation:_ store the figures on `FinancialDocument` when finalize
  processes a filing. That is a JSON field plus a one-off backfill of about
  2.5 minutes. E5 then costs what E1 costs, and the profile tab can read the
  same field. This needs a migration. Without it, E5 is dropped and E1's cash
  columns come from the per-document day cache.

**E6 · Insider activity.** Two files, both without names, insider numbers or
holdings (decision 3).

- _E6a, transactions:_ Company, Ticker, Exchange, Transaction Date, Filing
  Date, Days To File, Insider Role, Ownership (direct / indirect), Transaction
  Type, Category, Security, Direction, Quantity, Unit Price, Currency, Value,
  Amendment.
- _E6b, by company and month:_ Company, Ticker, Month, Open-Market Buys,
  Open-Market Sells, Buy Value (CAD), Sell Value (CAD), Net (CAD), Placement
  Take-up (CAD), Insiders Trading. It uses the site's own definitions:
  open-market equity trades by people, not the issuer, plus placements.
  Distinct insiders are counted, never named.
- _Filters:_ date range (default 12 months), category (default open market),
  direction, minimum value, company / watchlist.
- A blank currency from the feed is CAD, as the `CAD` filter already treats it.

**E7 · Price history.** Daily OHLCV for backtesting and charting outside the
site.

- _Columns:_ Company, Ticker, Exchange, Date, Open, High, Low, Close, Volume,
  Change %, Value Traded, Currency, Market Cap (USD).
- _Filters:_ one company, several, my watchlist, or all; date range (default
  one year); frequency daily / weekly / monthly. Weekly and monthly take the
  last close of the period and sum volume and value.
- Reads `StockPrice`, the index's source. Market cap is joined from
  `MarketData` and exists only on days the fetch stamped it, which are recent
  ones.

**E8 · Management and board.** Names and titles only. Who sits on which
boards (interlocks) and how deep a technical team is.

- _Columns:_ Company, Ticker, Name, Title, Group (board / executive /
  technical / advisor), Director, Designations (P.Geo., CPA), Last Verified,
  Profile URL.
- _Filters:_ group, company / watchlist, name contains.
- Displayed rows only (`last_seen_at` set and `is_current`), as the tab shows.

**E9 · Metal prices.** One row per day, one column per metal, for
correlation work against E7.

- The last snapshot of each day (`MetalPrice.get_daily_series`, what the
  `/metals` charts use). Units in each header come from `MetalPrice.unit`.
- History starts 2025-12-30 for precious metals and later for the rest
  (§1.5.4).

**E10 · JMI indexes.** Two small files.

- _Levels:_ Date, Reconstructed (before `live_from`), then each published
  index's level and day %.
- _Members:_ Index, Company, Ticker, Exchange, Commodity, Weight, Weighting,
  Shares, Cap Factor, Member Since, Profile URL.
- `is_published` is respected, as on every public surface.

**Format, all exports:**

- UTF-8 with a BOM (Excel), RFC 4180 quoting, ISO dates.
- Plain numbers: no thousands separators or currency signs; units go in the
  header.
- Blank means unknown, never 0.
- Choice fields use their display labels ("Private Placement", "Advanced
  Exploration"); booleans are "yes" or blank.
- One file per export, named `jmi-<export>-<YYYY-MM-DD>.csv` with
  `-filtered` when a filter applied.

### 2.4 Performance

- **One request each, no background jobs.** Everything except E5 (until its
  figures are stored) builds in under 4 s, unfiltered, with at most 7
  queries. Phase 3's "progress" can be a spinner with a byte count, not a
  Celery job queue.
- **Streaming.** `StreamingHttpResponse` over `.iterator()`, as
  `export_companies_csv` does. Streaming matters for full text and the price
  and insider files; peak memory then stays at one chunk.
- **Capacity.** Gunicorn runs 3 gthread workers × 6 threads (18 request
  slots) with a 300 s timeout. nginx buffers `/api/` responses (no
  `proxy_buffering off`), so a slow download does not hold a thread for the
  transfer. A burst of exports from one user could still fill slots, which is
  one reason for the concurrency limit in §2.5.
- **No caching needed** at these timings. E1, E9 and E10 change once a day if
  that changes.

### 2.5 Limits, throttling and abuse alerts

Every server export goes through one gate in this order. Each step that
refuses returns `429` with a plain message and `Retry-After`, and writes an
`ExportLog` row with the refusal's status, so refusals appear in the Phase 4
dashboard beside the downloads.

| Check            | Default                               | Mechanism                                                                                                                 |
| ---------------- | ------------------------------------- | ------------------------------------------------------------------------------------------------------------------------- |
| Blocked          | n/a                                   | A superuser has suspended this user's exports (until a date, or indefinitely). Set and lifted from the Phase 4 dashboard. |
| Burst            | 5 per minute per user                 | DRF scoped throttle (`export_burst`), the `PasswordResetThrottle` pattern, keyed on user id.                              |
| Concurrency      | 1 export in flight per user           | `cache.add` lock with a 5-minute TTL, released in the stream generator's `finally`.                                       |
| Daily maximum    | 20 files per user per Toronto day     | Counted from `ExportLog` (durable, so a cache flush cannot reset it). Resets at midnight ET.                              |
| Monthly maximum  | 200 files per user per calendar month | Same count.                                                                                                               |
| Full-text budget | 3 full-text release files per day     | Same count, on the export key.                                                                                            |

Superusers and staff are exempt from the limits but still logged. Every
default sits in one `EXPORT_LIMITS` dict in `settings.py`, overridable from
`.env`, so a limit changes without a code change. Twenty files a day covers
a heavy honest user: one of every export is 12 files, 14 with the two
granularity options.

**Abuse alerts.** Each rule is checked after every export, from `ExportLog`.
A tripped rule mails the superusers through `core.notifications.mail_recipients_once`,
at most once per user per rule per 24 hours, with the user's email, account
age, the day's counts by export, IP and a link to that user's rows in the
dashboard.

| Rule                   | Trips when                                                                                                   |
| ---------------------- | ------------------------------------------------------------------------------------------------------------ |
| Hit the daily maximum  | the first refusal of the day for that user                                                                   |
| Hammering              | 3 or more burst refusals within an hour                                                                      |
| Whole-database pull    | 8 or more different exports, unfiltered, within 24 hours                                                     |
| New account, heavy use | account under 24 hours old with 10 or more files                                                             |
| Shared IP              | 3 or more accounts exporting from one IP within 24 hours (sign-up farming to get round the per-user maximum) |

The alert thresholds sit in the same `EXPORT_LIMITS` dict. The IP and user
agent are stored on the log row (Admin class, §1.4) for this rule and the
dashboard, and are never shown to the user.

**`ExportLog`** (new model, shared with Phase 4): user, export key, filters
(JSON), rows, bytes, duration (ms), status (`running` / `ok` / `throttled` /
`capped` / `busy` / `blocked` / `error`; `running` since §5.8), IP, user
agent, started and finished times.
Bytes and rows are written in the generator's `finally`, so a download the
client abandoned is still recorded with what it got.

**Browser-side tool exports** (the 14 tools' `ExportButton`) are built from
rows already on screen, which the API's own throttles have already limited.
They send one ping to the log so they count in the dashboard and against the
daily maximum. A ping can be bypassed, so for them the maximum is a record,
not a wall.

### 2.6 Not proposed

- **Chunks and vectors** (`news_chunks`, `document_chunks`, Chroma): the
  chunk text duplicates E2's full text and the PDFs, and an embedding has no
  use in a spreadsheet.
- **A map / GIS export:** 1 of 1,360 projects has coordinates.
- **Own-data files** (Socrates dialogues, account data): little to gain as
  CSV. The watchlist is instead a filter on every export.
- **Admin tables:** the Phase 4 dashboard can export its own log; nothing
  else is needed now.

### 2.7 Data issues the prototype surfaced

- **Fixed 2026-11-04 (owner):** Standard Uranium's seven projects were
  tagged gold; they are uranium now. It stays in JMI Gold until the December
  review, because sub-index membership is only re-assigned at reconstitution.
  1911 Gold's flagship is now True North Gold Mine (project 1440). Project 51,
  "True North Complex Mill and Tailings Project", looks like the same asset
  and is untouched.
- **Open:** True North's M&I estimate line (id 1) is self-inconsistent:
  140,000 t, 4.11 g/t and 1.1 Moz.
- `closing_date` is an expected date while a round is open (E3 header
  handles it).
- Market cap in E7 and average daily value in E1 have only weeks of history.

---

## 3. Phase 3: what was built

### 3.1 Backend

| File                                                               | What                                                                                                                                                                    |
| ------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `core/data_exports/catalog.py`                                     | The ten exports: filters, columns per view, row builders                                                                                                                |
| `core/data_exports/filters.py`                                     | Filter declarations (sent to the page as-is) and the query parser                                                                                                       |
| `core/data_exports/limits.py`                                      | The §2.5 gate, `ExportLog` rows, the five alert rules                                                                                                                   |
| `core/data_exports/stream.py`                                      | `CsvStream`: BOM, 64 KB chunks, settles the log row and releases the lock on close (also when closed before the first row)                                              |
| `core/views/exports.py`                                            | `GET exports/` (public catalog + usage), `GET exports/<key>/csv/`, `GET exports/history/`, `POST exports/ping/`; `companies/export/csv/` now serves E1 through the gate |
| `core/models/exports.py`                                           | `ExportLog`, `ExportSuspension` (both in the Django admin; the alert mails link to them)                                                                                |
| `core/statement_metrics.py`, `FinancialDocument.statement_metrics` | The stored balance-sheet figures; finalize stores them for every new statement                                                                                          |
| `manage.py backfill_statement_metrics`                             | Dry run by default; `--apply` reads the ~2,419 existing statements (~2.5 min)                                                                                           |
| `config/settings.py` `EXPORT_LIMITS`                               | Every limit and alert threshold, each overridable from `.env` (`EXPORT_DAILY_FILES`, ...)                                                                               |
| migration `0131_exports_and_statement_metrics`                     | Two nullable columns, two new tables; no rewrite, normal deploy order                                                                                                   |
| `core/tests_data_exports.py`                                       | Gate, limits, alerts, personal-data exclusions, parser, stream                                                                                                          |

Three details beyond the Phase 2 text:

- **Clearing a filter that has a default:** the page sends `*`. For example,
  insider categories default to open market, and releases default to the
  last 12 months. For a multi-select, `*` means every value; for a date, it
  means no limit.
- **Reshaping is not filtering:** the row granularity, a weekly or monthly
  roll-up and full text are `narrows=False`. They do not make a file
  "filtered" for the whole-database alert or the `-filtered` filename.
- **Price history drops TSX holiday and weekend rows** for TSX / TSX-V / CSE
  listings, as the index does. That was 2,123 rows on 2026-11-04.

Every export and view was built on production on 2026-11-04 from the
undeployed modules, read-only (26 variants; the slowest, unfiltered E1, took
3.2 s). E5 waits for the backfill.

### 3.2 Frontend

| File                                                 | What                                                                                                                                                                                        |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `app/data-exports/page.tsx`, `DataExportsClient.tsx` | The page: premium badge ("free for every signed-in account during the beta"), today / month / full-text usage, export cards, filter panel, download with bytes received and Cancel, history |
| `components/data-exports/ExportFilterForm.tsx`       | Renders each export's declared filters (chips, selects, dates, company picker); 44px phone targets, 16px inputs                                                                             |
| `components/data-exports/ExportHistory.tsx`          | The last 50 requests, refusals included; "Run again" loads the filters                                                                                                                      |
| `lib/dataExportsApi.ts`                              | Catalog / history / ping clients, query building, the streamed download                                                                                                                     |
| `lib/api.ts` `authorizedFetch`                       | Raw authenticated fetch with apiFetch's refresh-on-401, for file downloads                                                                                                                  |
| `components/ui/ExportButton.tsx`                     | The 14 tools' button pings first; a refusal holds the file back with the server's sentence                                                                                                  |
| `components/ExportCompaniesButton.tsx`               | Shows a limit or suspension message instead of the upgrade modal                                                                                                                            |
| `components/SiteHeader.tsx`                          | "Data Exports" in the Tools menu, Research group                                                                                                                                            |
| `lib/analytics.ts`                                   | GA4 `export_view / select / download / refused / signin_prompt / rerun`                                                                                                                     |

`tsc --noEmit` and ESLint pass on the changed files. The page has not been
seen in a browser yet: it needs the deployed API.

### 3.3 Deploy (done 2026-11-04)

These are the steps for any re-deploy. The run on 2026-11-04 went as
follows:

- **Tests:** `core.tests_data_exports` (23) and `core.tests_financials` (62)
  passed locally.
- **Server:** migration 0131 applied, then the services were restarted and
  reloaded.
- **Backfill:** stored 2,419 statements (2,389 with cash or working capital),
  0 failed, 137 s.
- **Frontend:** `deploy.sh` passed its asset check.
- **Live smoke test** (superuser, user agent `deploy-smoke-test`): three
  downloads through nginx (cash 2,356 rows; company snapshot of JMI members,
  296 rows; financing structures, 471 rows). Each logged a finished row.
  Signed-out downloads get 401.

1. Commit and push. Then, on the server, `git pull`, then
   `manage.py migrate` (0131).
2. `systemctl restart celery-worker celery-scrape celery-interactive
celery-beat`. Finalize runs on Celery and now stores figures. Then
   `systemctl reload gunicorn`.
3. `runuser -u goldventure -- venv/bin/python manage.py
backfill_statement_metrics --apply`: about 2.5 minutes, reading
   Postgres only.
4. Frontend: `./deploy.sh`.
5. Check on the live site: the page loads, each export downloads, a refusal
   shows its sentence, and `/admin/core/exportlog/` has the rows.

---

## 4. Phase 4: admin dashboard

`/admin/data-exports` (superusers): in the admin sidebar, on the dashboard's
Admin Actions, and linked from every abuse alert email
(`?user=<id>` opens it on that user's log rows).

| Brief item                        | Where on the page                                                                                                                                                             |
| --------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Real-time and historical activity | Totals today / 7 days / window (1, 7, 30, 90 days); served vs refused per day and per hour for the last 24 h; exports running now; refreshes every 20 s while Live is on      |
| Users and download frequency      | Top 50 users: today against the daily maximum, files and data in the window, refusals, what they mostly take, last export, IP count, flags, suspension; Logs / Suspend / Lift |
| Most popular exports              | Per export and view: share of files, files, users, rows, data, average and p95 time, refused / failed                                                                         |
| System resource usage             | Host load, memory, memory pressure and swap now (`core/resource_guard.snapshot`); export time today and in the window; the ten slowest exports                                |
| Filter and search the log         | Email or name, export (or every tool table), result, IP, Eastern date range, filtered or not; 50 a page; a row opens to its filters, user agent and finish time               |

Also on the page:

- **Abuse watch:** the five alert rules evaluated over the last 24 hours with
  the same thresholds as the emails. An email goes once a day per account;
  this panel shows the state now.
- **Suspend and lift:** until a date (Eastern) or until lifted, with a reason.
  Staff cannot be suspended; they are never limited.
- **The limits in force:** shown with their `.env` names.

| File                                                               | What                                                                                                                                                                         |
| ------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `core/data_exports/dashboard.py`                                   | `summary(days)`, `flags()`, `search_logs()`                                                                                                                                  |
| `core/views/exports_admin.py`                                      | `admin/exports/summary/`, `logs/`, `suspensions/` (POST / DELETE)                                                                                                            |
| `app/admin/data-exports/`                                          | The page                                                                                                                                                                     |
| `components/admin/data-exports/ActivityChart.tsx`                  | Stacked columns: served `#b8860b`, refused `#6366f1`, validated on the slate-900 surface (lightness, CVD ΔE 32.5, contrast all pass); per-column tooltip, legend, table view |
| `components/admin/data-exports/LogSearch.tsx`, `SuspendDialog.tsx` | The log search and the suspend form                                                                                                                                          |
| `lib/dataExportsAdminApi.ts`                                       | Client and types                                                                                                                                                             |

Fixed on the way: `ExportLog.duration_ms` measured the streaming only, so
the company snapshot's ~2 s of joins logged as 192 ms. It now runs from the
first query to the last byte (`CsvStream(started=)`). The alert emails link
to this page.

**Checks:**

- `core.tests_data_exports` (30, of which 7 cover the dashboard) passes
  locally.
- `summary()` and `flags()` ran read-only against production's log: 0.05 s
  for any window, 7 KB of JSON.
- `tsc` and ESLint pass.
- The page has not been opened in a browser; it needs the deployed API.
  Deployed 2026-11-04 (e761bbee): the page and its 21 script and style assets
  return 200, signed-out calls to `admin/exports/*` get 401, and the summary
  answers through nginx in 0.12 s. The dashboard's first rows are the three
  Phase 3 smoke-test downloads under the owner's account.

---

## 5. Phase 5: reuse analysis

Survey of 2026-11-04. The first batch (§5.3) is built; the rest is not.

### 5.1 Already shared (Phases 3-4)

| Piece                                      | Serves                                                                                                      |
| ------------------------------------------ | ----------------------------------------------------------------------------------------------------------- |
| `data_exports/catalog.py` registry         | One `Export` per dataset: filters, columns per view, builder. A new export is one entry, no new view or URL |
| `data_exports/filters.py`                  | The same declarations validate the query string and render the page's form                                  |
| `data_exports/limits.py`                   | Gate, log rows and alerts for every server export and every tool ping                                       |
| `data_exports/stream.py` `CsvStream`       | BOM, chunking, cell rules (blank for unknown, ISO dates, plain decimals), log settled on close              |
| `components/data-exports/ExportFilterForm` | Any export's form, from its declarations                                                                    |
| `downloadExport`, `authorizedFetch`        | Streamed download with progress, refresh on 401, the server's refusal sentence                              |

### 5.2 Opportunities, ranked

Effort: S under half a day, M about a day, L more.

**Shared export utilities (backend)**

| #   | Opportunity                                                                                                                                                                                                                                   | Effort | Risk                                                                                                                       |
| --- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ | -------------------------------------------------------------------------------------------------------------------------- |
| B1  | The investment-interest CSV (`views/investment_interest.py`, a hand-written `csv.writer` into an HttpResponse) becomes a staff-only catalog entry, so it is streamed, logged and on the dashboard. Needs an `audience` field on `Export`.     | S      | Low; the old URL stays as an alias. The table has 0 rows today, so the gain is consistency, not traffic.                   |
| B2  | One refusal shape. `requires_tier` answers `{error: "upgrade_required", detail}`; the limits answer `{error: <sentence>, code, retry_after}`. Add `code` and a sentence to the `requires_tier` payload, keeping `error` as it is.             | S      | Low while `error` stays: three clients compare it to `"upgrade_required"`.                                                 |
| B3  | `Scope` (live companies, watchlist, picked companies, exchange, commodity) moves to `core/company_scope.py`. `views/dashboard.py` and `mcp_servers/insights_tools.py` each build the watchlist set and call `assign_commodity` their own way. | M      | Medium: the daily briefing reads it. The win is one definition of "live company" (the old company CSV used the wrong one). |
| B4  | A shared `IsSuperUser` permission. There are 53 inline `if not request.user.is_superuser` checks in 17 view files; `views/glossary.py` defines a class that 4 views use.                                                                      | S      | Low, but wide; adjacent to exports.                                                                                        |
| B5  | Server exports for the investor-tool tables, so their full results pass the limits rather than a browser-built CSV that only reports itself.                                                                                                  | L      | Worth it only if the dashboard shows tool exports in use.                                                                  |

**Reusable UI components (frontend)**

| #   | Opportunity                                                                                                                                                                        | Effort | Risk                          |
| --- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ | ----------------------------- |
| F1  | `components/ui/StatTile.tsx`. Five admin pages (insider coverage, insiders, news bodies, Socrates quality, data exports) each define a local `Tile` with the same look.            | S      | Cosmetic only.                |
| F2  | `components/ui/ChipGroup.tsx`: multi-select chips with `aria-pressed` and the 44px phone target. Hand-built in ExportFilterForm, LogSearch and about 12 other files.               | M      | Low if migrated file by file. |
| F3  | Formatters in `lib/format.ts` (which has only `fmtDate` and `num` today): `formatBytes` (dataExportsApi), `formatMs` and `formatWhen` (LogSearch), `ago` (DataExportsAdminClient). | S      | None.                         |
| F4  | Export status labels and tones in one place: `ExportHistory.STATUS_TONE` and `LogSearch.TONE` are copies.                                                                          | S      | None.                         |

**Standard download pattern and error handling (frontend)**

| #   | Opportunity                                                                                                                                                                                                                                                                      | Effort | Risk                                     |
| --- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------ | ---------------------------------------- |
| D1  | `saveBlob(blob, filename)` and `filenameFrom(response)` in `lib`. There are four hand-written copies of the anchor-and-object-URL save: exportCsv, ExportCompaniesButton, the investment-interests page and dataExportsApi.                                                      | S      | None.                                    |
| D2  | `ExportCompaniesButton` becomes a thin wrapper over `downloadExport('companies')`. Today it is a second implementation using raw `fetch` with no refresh on 401, so a tab open over an hour gets a failed download.                                                              | S      | Low.                                     |
| D3  | One `readRefusal(response)` returning `{message, code, retryAfter}`, used by downloadExport, the tool ping and ExportCompaniesButton. With B2 it covers the upgrade case too. The investment-interests page drops its `alert("Failed to export CSV")` for the server's sentence. | S      | Low.                                     |
| D4  | Nine admin pages (27 raw-fetch call sites) call `fetch` with `authHeader()` and skip apiFetch's refresh-and-retry, so an admin page left open over an hour starts failing. Moving them to apiFetch fixes a real bug.                                                             | M      | Medium: nine pages, adjacent to exports. |

### 5.3 First batch (approved and built 2026-11-04)

Seven small items, all inside the export feature, in one commit:

- **B1:** the investment-interest CSV is the staff export
  `investment-interests` in `catalog.STAFF_EXPORTS`.
  - `Export.audience = 'staff'`: not in the public catalog. `export_download`
    answers an unknown export (404) to anyone not staff, and serves staff
    whatever their tier.
  - Its one filter, `financing`, is `required` (a new `Filter` flag) and
    names the file: `jmi-investment-interests-financing-<id>-<date>.csv`.
  - Same columns as before plus `Currency` (the model's own; it defaults to
    USD). Booleans are yes / blank and amounts plain decimals, as in every
    other file.
  - The old URL `investment-interest/export/<id>/` is an alias in
    `views/exports.py`, still 403 to non-staff and 404 for an unknown
    financing.
  - It is the one export with personal data (the contact details investors
    gave), which is why it is staff-only and outside `catalog.EXPORTS`, the
    list the personal-data test walks.
  - **Found on the way:** the page's request carried `?format=csv`, which DRF
    reads as a renderer choice and answers 404, so that button could not
    have worked. Found from DRF's `filter_renderers`, not observed live: the
    table has no rows.
- **B2:** `entitlements.upgrade_refusal()`, the 403 that `requires_tier`
  answers, now carries `code: 'upgrade_required'`. `error` keeps the same
  value for older clients, and the sentence stays in `detail`.
  `export_download` calls it directly, since the staff check comes first.
- **D1:** `lib/download.ts`: `saveBlob` and `filenameFrom`, used by
  `downloadExport` and `exportCsv`.
- **D2:** `ExportCompaniesButton` calls `downloadExport('companies')`: refresh
  on 401, and the server's sentence for a limit or a suspension.
- **D3:** `readRefusal(res)` in `dataExportsApi.ts`. It is used by
  `downloadExport` and the tool ping, and through them by the company button
  and the investment-interests page, which shows the message inline instead
  of an `alert()`.
- **F3:** `formatBytes`, `formatMs`, `formatWhen(iso, withSeconds)` and `ago`
  are in `lib/format.ts`. ExportHistory's local `when` was `formatWhen`
  without seconds.
- **F4:** `EXPORT_STATUS` (short label and tone per status) and the
  `ExportStatus` type are in `dataExportsApi.ts`, read by the history, the log
  search's chips and rows, and the admin row type.

Users see three changes: the company-directory button gains refresh-on-401
and the page's messages, and the investment-interest export works.

Then, separately:

- **Consistency pass:** F1, F2 and B4.
- **Wider blast radius:** B3 and D4, each deployed and checked on its own.
- **Only on evidence:** B5, if the dashboard shows tool exports in use.

### 5.5 Second round (approved 2026-11-04)

Deployed 2026-11-04 in three steps, each checked live before the next.

- **B4 (debd91d1):** 14 converted endpoints across every kind of
  conversion answered 401 signed out and 200 to a superuser through
  nginx.
- **B3 (f8e19f11):** production data compared against inline copies of the
  replaced code, with no mismatch:
  - 389 live and 389 pipeline-eligible companies;
  - the default list for all 82 users with a watchlist;
  - 8 export scope cases;
  - the suggestions for all 24 commodities.
- **F1, F2 and D4:** shipped in the commit that carries this section.

The full backend suite passed beforehand (2,019 tests), as did the
frontend type check, lint and unit tests.

- **B4:** `core/permissions.py` has `IsSuperUser` (moved from
  `views/glossary.py`) and `IsStaffOrSuperUser`. They replace the plain
  `if not request.user.is_superuser: return 403` gates at the top of 67
  views in 21 files (61 inline checks, 6 views behind a `_superuser`
  helper).
  - Five admin viewsets whose every method was gated now set the class
    once: the document queue, financial pipeline, insider pipeline, news
    bodies and Socrates quality.
  - Function views: `@permission_classes`. Other actions: their `@action`.
  - FinancingViewSet (upsize, tranche) and PropertyListingViewSet (pending,
    approve, reject) override `get_permissions`, where an action's
    `permission_classes` is ignored, so the gate went there. Upsize and
    tranche were `AllowAny` plus the inline check; a signed-out call now
    gets 401 instead of 403.
  - The `_superuser` / `_forbidden` / `_denied` helpers are gone.
  - Not converted, because they are logic rather than gates: queryset
    filters for non-superusers (companies, company tabs, news flags,
    report flags), ownership checks (events, properties, company portal)
    and `CompanyViewSet.destroy` (superuser-only inside a staff-edit
    viewset).
  - A refused call's body is
    `{error: "Superuser access required.", detail: ...}` (or "Admin access
    required."), the same sentence under both keys, in place of each
    view's own wording. The classes first answered `{detail}` alone, which
    the admin pages that read `error` would have shown as a generic
    failure; fixed in §5.7.
- **B3:** `core/company_scope.py` holds:
  - `live_companies()`, the one definition: active, not deleted, approved;
  - `find_default_watchlist()`, moved from views/dashboard.py;
  - `watched_company_ids()`, `with_commodity()` and the exports' `Scope`.

  The exports, the dashboard's watch suggestions, the alerts digest, the
  Socrates watchlist briefing (which re-implemented the default-list rule),
  the management pipeline's `eligible_companies` and the similar-companies
  rows read it. Behaviour is unchanged.

  A watchlist's own pages keep `is_deleted=False` rather than
  `live_companies()`, so a watched company that goes inactive stays where
  its owner can remove it.

- **B5: not built.** On 2026-11-04 production had no `tool:` pings at all;
  the five log rows were the deploy smoke tests. Recheck after a few weeks
  of real use with `ExportLog.objects.filter(export_key__startswith='tool:')`.
- **F1:** `components/ui/StatTile.tsx`, with three looks (`default`, `caps`,
  `compact`) and a `size`. It replaces the five admin boards' local
  `Tile`s, which render the same classes as before.
  - The non-admin tiles were left alone. Those in InsiderPersonClient,
    InsiderPlacementsClient and InsiderActivityPanel are close to `caps`,
    with an always-on sub line. WarrantRadar's is a different look.
- **F2:** `components/ui/ChipGroup.tsx`: single- or multi-select toggle
  chips with `aria-pressed`, in four looks (`chip`, `segment`, `tab`,
  `pill`), or `classes` for a one-off look.
  - Used by ExportFilterForm, LogSearch, the insider admin pages,
    `/insiders`, the insider-placements tool, the company Insiders tab, the
    dashboard's Start here, the published-answers list and the weekly
    report.
  - Not used where a button is a single toggle: WatchButton,
    CompanyActions, RegisterModal's password toggle.
  - The `pill` and `tab` looks are 26-32px tall, under the 44px phone
    target. They were before too.
- **D4:** the eight admin pages that built `Authorization` by hand from
  `authHeader()` now call `authorizedFetch`: 28 calls in document-queue,
  financial-documents, news-flags, news-flags-reports, insider-coverage,
  insiders, news-bodies and socrates-quality.
  - The pages read the status and body themselves (409s, a multipart
    upload, the server's `error` text), so `apiFetch`'s own messages and
    JSON header would have changed them.
  - §5.2 said nine pages; there were eight.
  - Eight more admin pages still put `Bearer ${accessToken}` on a raw
    `fetch`, with the same one-hour failure: companies (and its failed,
    jobs, pending and update pages), core-shack, document-summary and
    glossary/pending.
- **Found while checking B4 live:** `GET /api/admin/news-bodies/` runs for
  minutes. Its "with chunks" coverage count is a `.distinct().count()`
  over whole `news_releases` rows, full text included, for up to 90 days.
  The code predates this round; it is not fixed here.

### 5.6 Follow-ups (approved 2026-11-04)

- **The news-bodies board.** Each of its queries was timed on production
  (days=30, 30 s cap). Only the "with chunks" count was slow: the 8-30
  and 31-90 day buckets ran past 30 s. As an `Exists` subquery it takes
  0.01-0.04 s and gives the same numbers. `tests_news_bodies.BoardTests`
  pins that a release with three chunks counts once.
- **The other eight admin pages** now call `authorizedFetch` instead of a raw
  `fetch` with `Bearer ${accessToken}` (13 calls): companies, its failed,
  jobs, pending and update pages, core-shack's image upload,
  document-summary and glossary/pending.
  - On the update page, DRF's absolute `next` link is turned into the path
    `authorizedFetch` takes.
  - core-shack's server action (`actions.ts`) keeps its token argument; it
    runs on the server.
  - Two non-admin files build the header the same way and are not touched:
    `companies/[id]/events/[eventId]` and `FinancingWizard`.
- **Chips on phones.** Every ChipGroup look is now at least 44x44 under
  `md` (768px), the site's phone cut-off, and steps down from there.
  - The gold `chip` and `segment` looks used to step down at `sm`
    (640px), so a phone held sideways (667px) got 30-36px chips. `pill`
    and `tab` had no phone floor at all.
  - The two one-off looks short of it, the answers list (36px) and the
    weekly report's drill chips (about 24px), take the same
    `PHONE_TARGET`.
  - `tests/mobile/touch-targets.spec.ts` now also measures `/insiders`,
    the insider-placements tool, `/data-exports`, `/ask-socrates/answers`
    and `/reports/weekly`. None of the chip pages was in its routes, which
    is how this passed.
  - Its first run on those pages passed every chip but failed four older
    controls, now fixed:
    - `/insiders`'s two links to the people board and the placements tool
      (16px; under the 24px hard floor at every width);
    - the answers list's empty-state "Ask the first question →" (20px);
    - the weekly archive's Read and PDF buttons (34px).

    The text links keep a 24px floor from `md` up (`md:min-h-6`), not
    `md:min-h-0`, because the hard floor is not a phone rule.

### 5.7 Code review (2026-11-04)

The xhigh review of `a3525798..618fc359` raised 15 findings. 14 were
fixed; the eight most serious were checked against the code first, and
1-8 each have a test in `core/tests_data_exports.py`.

1. **Formula injection.** `stream.cell()` (and `exportCsv.ts` for the tool
   tables) prefixes `'` to text starting with `=`, `+`, `-`, `@`, a tab
   or a carriage return. Numbers, and strings that are only a number
   (DRF's decimals), are left alone.
2. **Full-text cap.** Lifted only for picked companies or a watchlist of
   at most 200 companies. A watchlist has no size limit.
3. **Lock ownership.** The lock holds its export's log id (`hold()`), and
   `finish()` frees it only while it still holds that id. The live list
   shows unfinished rows for an hour, not the lock's 5 minutes.
4. **Suspend with a cleared date.** The button is disabled, and the server
   answers 400 for a blank or impossible `until`. `null` still means
   "until lifted".
5. **`*` counted as filtered.** A cleared filter widens the export, so it
   no longer marks the file filtered. A hand-typed wider value
   (`since=1900-01-01`) still does: the declarations do not say which
   direction narrows, and the page sends `*`.
6. **Partial IP in the log search.** It is validated, and a bad one gets a
   400 with a sentence.
7. **Shared-IP alert.** Staff are left out, as the dashboard's copy of the
   rule already did.
8. **Huge numbers.** A number filter refuses 1e15 or more, and more than
   six decimals.
9. **Throttle order.** The maximums are checked before the per-minute
   throttle, so a capped user's retries are told the maximum. A busy
   refusal (another export running) still counts towards the throttle,
   which is what stops hammering while an export runs.
10. **Alert mail off the request.** `core/tasks_exports.send_export_alert_task`
    on `default`. A rule already mailed in the last 24 h queues nothing.
11. **Dashboard polling.** The window-wide tables are cached 60 s per
    window. Today, the hourly chart, what is running, the host and the
    suspensions are read fresh on every poll.
12. **403 body.** `IsSuperUser` / `IsStaffOrSuperUser` answer `error` and
    `detail`.
13. **The night the clocks go back.** Hourly buckets are UTC hours,
    labelled in Toronto time with the offset, so the two 1 AMs stay apart.
14. **Not changed:** the lead list's yes / blank booleans are the house
    style in every export, and those columns cannot be null.
15. **Duplicated helpers.** `exports_admin` uses `int_param` (a bad
    integer is now a 400, not the default), and the log search uses
    `date_param`.

### 5.8 Second code review (2026-11-05)

The xhigh review of `a3525798..544e8fa5` raised 15 findings. 13 were
fixed. Two were kept by owner decision, and are behaviour, not bugs:

- A cancelled download counts towards the maximums.
- A busy refusal counts towards the per-minute throttle (§5.7 item 9).

Fixes 1-8 have tests in `core/tests_data_exports.py` (`BuilderRuleTests`,
`ExportLifecycleTests`). Fix 9 has one in
`frontend/tests/unit/dataExportsQuery.test.mjs`.

1. **Financings: warrants per unit.** The rounds view took it from the
   first structure, which is often a hard-dollar share tranche with no
   warrants. It now comes from the first units structure, the one the
   strike and expiry columns already came from (`sync_legacy_columns`).
2. **Company snapshot: holiday closes.** The feed stamps rows on TSX
   holidays. The prices export drops them, and now the snapshot's last
   close, returns and 52-week range do too.
3. **Company snapshot: balance sheet.** The candidates now match the
   profile tab's: processed statements with a balance-sheet section, the
   newest three. A candidate without stored figures uses up one of the
   three, as an unreadable one does on the profile.
4. **Management: Last Verified.** This is the Toronto day; it was the
   UTC day, a day ahead from 8 PM ET.
5. **`running` status.** `record()` writes `running`, and `finish()`
   settles it to `ok` or `error`.
   - A running export counts towards the maximums, as before.
   - The dashboard's live list reads `running`.
   - A row still running after an hour lost its worker. The 15-minute
     `cleanup_stuck_jobs_task` closes it as an error
     (`limits.settle_stale`), and it then counts towards nothing.
   - Before this, such a row stayed `ok` forever with no rows.
   - Migration 0132 changes the choices only, so it runs no SQL.
6. **Member history: errors.** Members see one plain sentence. The
   stored detail is the exception's repr, and it stays on the dashboard.
7. **Lock after a failed log write.** If `record()` or `hold()` raises,
   `limits.give_back` frees the lock `admit()` took. Before, the next
   export was refused as busy for five minutes.
8. **Retry-After across DST.** The seconds are counted on timestamps.
   Before, two Toronto datetimes subtracted as wall clocks, which was an
   hour out on the nights the clocks change.
9. **Download again.** A choice filter (a view, a status) newer than the
   history row now takes its default. Before, it went to the server as
   `*`, which only lists and dates accept, and the re-run got a 400.
10. **Where the dashboard lands.** Once the summary has loaded, the page
    goes to the top. The alert mail's `?user=` link goes to that user's
    log instead. Until the summary loads the page is one line, so the
    scroll position the browser brought from the last page survived into
    the full page, which the owner saw as landing mid-page. The log
    section is not mounted before the summary loads either, so the old
    `?user=` scroll did nothing.
11. **Insider monthly view** uses the queryset's `common_shares()` and
    `by_people()`, the one definition the other insider readers share.
12. **Company snapshot screen.** Stage, country, market cap and JMI are
    applied before the price, financing, insider and release reads. Those
    now cover only the companies the file lists.
13. **Stream chunks** are encoded once. The byte count and the response
    share the same bytes.

### 5.4 The standard from here on

- **A new downloadable dataset is a catalog entry.** No view writes a CSV by
  hand. It passes `limits.admit` / `record` and streams through `CsvStream`.
- **A staff-only dataset** goes in `STAFF_EXPORTS` with `audience='staff'`;
  it never joins `EXPORTS`.
- **Refusals** carry a `code` and a sentence.
  - The export limits answer `{error: <sentence>, code, retry_after?}`, with
    `Retry-After` on a 429.
  - `upgrade_refusal` answers
    `{error: 'upgrade_required', code, detail: <sentence>}`.
  - The client reads both through `readRefusal`.
- **The client downloads** with `downloadExport`, or `ExportButton` for a
  table already on screen. A save goes through `saveBlob`. The client shows
  the server's sentence, not one of its own.
- **Columns** carry units and currency in the header. No personal data in a
  subscriber export, and no `_usd` field labelled USD unless it is.

## 6. Documentation and in-app help

Two Claude Docs, split on 2026-11-05 so the member part can be shared:

- **Data Exports Guide** (https://claude.ai/artifact/3m4g7FTn9RBWrqMfQKXgs1),
  members only: what each file holds, how to download, the format, the
  limits, troubleshooting, who can download what. Linked as "New" from
  /data-exports and listed on /guides (`frontend/lib/dataExportsGuide.ts`);
  it opens for visitors once the owner shares it.
- **Data Exports Staff Reference**
  (https://claude.ai/artifact/H7h5GJyRRKAeAntA3E9Y28), private: the support
  playbook with the abuse-alert thresholds, the developer reference, and the
  in-app help (built and deployed 2026-11-05, aa3f5410; its part 3 lists the
  four items that differ from the plan). Never link it from the site or
  share it publicly: the thresholds tell an abuser how to stay under the
  alerts.

- **Help text lives in the catalog.** A filter's `help=`, each export's
  `covers` line and `COLUMN_NOTES` (`core/data_exports/catalog.py`) reach
  the page through `GET /api/exports/`. A new filter or an unclear column
  gets its line in the same change.
- **`components/ui/InfoTip.tsx`** is the (i) note: tap, focus or hover,
  44px on phones, the note tied with `aria-describedby`. Use it instead of a
  `title` attribute wherever the note matters on a phone.
- **`/guides/data-exports`** reads the export list and the limits from
  `/api/exports/` at build (ISR, a day). Its literals are the fallback only;
  keep them in step with `EXPORT_LIMITS`. The sitemap entry is how Ask
  Socrates imports it (`import_guides`, on every deploy and nightly).
- **Mobile suite:** `/data-exports` is in the touch-target routes, and it
  and the guide are in the overflow routes.
