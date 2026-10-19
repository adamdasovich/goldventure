# Financial Documents Pipeline

Collection, storage and indexing of company **annual reports, quarterly
(interim) financial statements and MD&A**, built on the technical-report
pipeline (hunt → GPU/Docling → PostgreSQL chunks → ChromaDB). Written
2026-09-22.

Everything the technical pipeline does is reused: the same
`DocumentProcessingJob` queue, the same GPU orchestrator and worker, the same
`Document` / `DocumentChunk` tables, the same `document_chunks` ChromaDB
collection and Voyage embeddings, the same assistant tool server. What is new
is the calendar-driven hunter, a catalogue of filings by fiscal period, a
structure-aware chunker for statements, a section classifier (balance sheet,
cash flow, MD&A liquidity, …) whose labels reach ChromaDB metadata, and a
resource guard that keeps the batch off a busy box.

---

## 1. How it differs from technical reports

|                  | Technical reports                                            | Financial filings                                                                                                        |
| ---------------- | ------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------ |
| Trigger          | A news release flags that a report exists (`NewsReportFlag`) | The filing calendar: NI 51-102 deadlines per fiscal period                                                               |
| Unit of hunting  | One flag → one document                                      | One company → its whole financials page, catalogued by period                                                            |
| Revisit schedule | Backoff inside the 45-day filing window                      | Next period's deadline (venture issuer: 60 days after a quarter-end, 120 after year-end, +10 grace), then a miss backoff |
| Size gate        | ≥ 2.5 MB confirmed (a real NI 43-101 is big)                 | No floor (a quarterly is often < 1 MB); ≤ 80 MB ceiling                                                                  |
| Chunking         | 512-word window, newlines dropped                            | Heading-aligned, tables kept whole, `section_title` populated                                                            |
| Sections         | None                                                         | Classified into statement / MD&A ranges; in ChromaDB metadata                                                            |
| Audit            | Morning audit reverts announcement PDFs                      | Finalize task reverts anything without statement or MD&A headings                                                        |

Source is the company website only, as with technical reports. SEDAR+ is not
fetched: it has no public API, its Pega front end needs a session and a
browser per query, and its terms restrict automated access. Sites that only
link to SEDAR+ are recorded as `sedar_only` and re-checked every 120 days. See
§10.

---

## 2. Data flow

```
04:05 ET  hunt_financial_documents_task (scrape queue)
          ├─ select ≤30 companies: due FinancialHuntState first, then never-visited
          ├─ per company: resource guard → crawl4ai → extract links + row/heading context
          │   → classify (kind, annual/interim, period) → upsert FinancialDocument
          │   → queue ≤8 per company / ≤60 per run as DocumentProcessingJob (pending)
          │   → schedule next visit (FinancialHuntState.next_crawl_at)
          └─ FinancialPipelineRun row: counts + min free memory / max load / PSI

~04:06+   gpu_orchestrator sees pending heavy jobs → one droplet (shared with the
          04:00 technical chain) → gpu_worker: download → Docling (OCR + tables)
          → chunk_markdown_structured → document_chunks rows, Document row dated
          from the catalogue (document_date = period_end)

every 30m finalize_financial_documents_task (scrape queue)
          ├─ job completed → link Document → classify sections → content audit
          │   → FinancialDocumentSection rows, canonical Document title/type/date
          │   → ChromaDB upsert with section metadata → status processed
          │   (status flips ONLY after the upsert succeeds; a Chroma outage
          │   means the row is retried next pass, never left half-indexed)
          ├─ audit fails on a Document this pipeline's own job produced →
          │   job cancelled, Document + chunks + vectors deleted, status
          │   rejected (never auto-queued again). An ADOPTED Document (matched
          │   by URL, no job of ours) is only unlinked: it may be a technical
          │   report or a hand-processed file and is never deleted.
          └─ job failed/cancelled → status failed/rejected with the message

hourly    reconcile_chroma_index_task also indexes any chunk still missing; it
          uses the same payload builder, so financial metadata is present either way.
```

Code map:

| Concern                                | File                                                                                                                                         |
| -------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| Models                                 | `backend/core/models/financials.py` (migration `0082_financial_documents`)                                                                   |
| Hunter (crawl, classify, calendar)     | `backend/mcp_servers/financial_hunter.py`                                                                                                    |
| Tasks (hunt, finalize, requeue/reject) | `backend/core/tasks_financials.py`                                                                                                           |
| Section classifier + content audit     | `backend/core/financial_sections.py`                                                                                                         |
| Resource guard                         | `backend/core/resource_guard.py`                                                                                                             |
| ChromaDB payload (shared with reindex) | `backend/core/chroma_payload.py`                                                                                                             |
| GPU worker changes                     | `backend/gpu_worker.py` (`chunk_markdown_structured`, `FINANCIAL_JOB_TYPES`, `JOB_TO_DOCUMENT_TYPE`)                                         |
| Orchestrator                           | `backend/gpu_orchestrator.py` (`HEAVY_JOB_TYPES`)                                                                                            |
| API                                    | `backend/core/views/financial_documents.py`, `core/serializers/financials.py`, `core/urls.py`                                                |
| Assistant tools                        | `backend/mcp_servers/ni43101_reports.py` (`reports_financials_list`, `reports_financials_search`)                                            |
| Commands                               | `hunt_financial_documents`, `classify_financial_sections`, `financial_pipeline_status`, `financial_quirks`, `reclassify_financial_documents` |
| Settings                               | `FINANCIAL_PIPELINE`, `CELERY_TASK_ROUTES`, `CELERY_BEAT_SCHEDULE` in `config/settings.py`                                                   |
| Quirk detection                        | `backend/core/financial_quirks.py` (migration `0083`), recorded cases in `core/test_data/financial_hunter_cases.json`                        |
| Tests                                  | `backend/core/tests_financials.py`                                                                                                           |

---

## 3. Schema

### `financial_documents` (`FinancialDocument`) — the catalogue

One row per (company, PDF). `canonical_url` (cache-buster params stripped,
same rule as `DocumentProcessingJob.url`) is unique.

| Column                                                   | Meaning                                                                                                                                                                        |
| -------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `doc_kind`                                               | `annual_fs`, `interim_fs`, `annual_mda`, `interim_mda`, `annual_report`, `aif`, `other_financial`                                                                              |
| `fiscal_year`, `fiscal_quarter`                          | Quarter 1–3 for interims, 4 for the annual filing. Fiscal year is the calendar year the year-end falls in (Sept-2026 year-end ⇒ FY2026; its Q1 ending Dec 2025 is also FY2026) |
| `period_end`, `period_end_inferred`                      | The period the statements cover. Inferred = derived from a quarter label plus the learned year-end                                                                             |
| `includes_mda`                                           | Statements and MD&A in one PDF                                                                                                                                                 |
| `source_url`, `source_page`, `link_text`, `context_text` | Provenance; context is the row/heading the period was read from                                                                                                                |
| `status`                                                 | `discovered` → `queued` → `processed`; or `failed`, `rejected`, `archived`                                                                                                     |
| `document` (1:1 → `documents`), `processing_job`         | Links into the shared pipeline                                                                                                                                                 |
| `classification_score`, `classification_reasons`         | Why the hunter believed the link (audit trail)                                                                                                                                 |
| `sections_indexed`, `chunks_count`                       | Filled by finalize                                                                                                                                                             |

Indexes: `(company, -period_end)`, `(company, doc_kind, fiscal_year)`,
`(status, -discovered_at)`.

### `financial_hunt_states` (`FinancialHuntState`) — one per company

`hunt_status` (`pending` / `active` / `no_page` / `sedar_only` / `exhausted` /
`disabled`), `financials_url` (fetched first on the next visit),
`fiscal_year_end_month/day` (learned from annual statements),
`latest_period_end`, `awaiting_period_end`, `awaiting_deadline`,
`misses_since_deadline`, `next_crawl_at`, `last_result`.

### `financial_document_sections` (`FinancialDocumentSection`)

Chunk ranges: `section_type`, `heading`, `first_chunk_index`,
`last_chunk_index`, `order`. Section types:

| Statements                                                                                                                  | MD&A                                                                                                                                                                |
| --------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `auditor_report`, `balance_sheet`, `income_statement`, `equity_changes`, `cash_flow`, `notes` (one range per numbered note) | `mda_overview`, `mda_highlights`, `mda_exploration`, `mda_results`, `mda_liquidity`, `mda_related_party`, `mda_share_data`, `mda_risks`, `mda_outlook`, `mda_other` |

plus `front_matter` and `unclassified`.

### `financial_pipeline_runs` (`FinancialPipelineRun`)

Per run: `companies_selected/crawled/skipped_resources`, `pages_fetched`,
`candidates_seen`, `documents_new/queued/archived`, `mem_available_min_mb`,
`mem_available_max_mb`, `load1_max`, `memory_psi_max`,
`resource_waits_seconds`, `status` (`completed` / `stopped_resources` /
`failed`), `stats` JSON.

### Shared tables

- `documents.document_type` is `financial_stmt`, `mda` or `annual_report`;
  `document_date` = `period_end`; `title` is canonical after finalize, e.g.
  `Interim Financial Statements and MD&A - Q2 2026 (period ended 2026-06-30)`.
- `document_chunks.section_title` holds the Docling heading that governs the
  chunk (previously always empty on the GPU path).
- `document_processing_jobs.document_type` gained `mda` and `annual_report`.

### ChromaDB metadata (collection `document_chunks`)

Every chunk: `document_id`, `chunk_index`, `company`, `company_id`,
`document_type`, `document_date`, `document_title`, optional `project_id`,
`page_number`, `section_title`. Financial chunks add **`doc_kind`,
`fiscal_year`, `fiscal_quarter`, `period_end`, `section_type`**.

---

## 4. Collection strategy (time series)

1. **First visit.** The whole financials page is catalogued. Statements whose
   period ended within `BACKFILL_YEARS` (3) are queued newest-first,
   statements before MD&A, at most `MAX_QUEUE_PER_COMPANY` (8) per visit; the
   rest stay `discovered` and drain on later visits. Older filings are
   `archived` (queue by hand). AIFs are catalogued only.
2. **Year-end is learned**, not assumed: the modal month/day of the annual
   statements found. Quarter labels ("Q2 2026") resolve to a `period_end`
   only once a year-end is known; the row is re-resolved on the next visit.
3. **Next visit** = deadline of the period after the latest one found.
   Venture issuers (TSX-V, CSE, and anything not on the TSX): `period_end +
60 + 10` days for interims, `+ 120 + 10` for the annual. TSX-listed
   (non-venture) issuers: `+ 45 + 10` and `+ 90 + 10`, from `Company.exchange`.
   Only statements and MD&A advance the calendar or teach the year-end; an
   AIF or glossy annual report carries a filing date, not a period end, and a
   mid-month date in a row (posting date, auditor's report date) is never
   read as a period end.
   Past the deadline with nothing new: backoff 3, 7, 14, 21, 30, 45 days, then
   `exhausted` for that period and the schedule rolls to the next one. Every
   active company is revisited at least every 90 days regardless.
4. **No page / SEDAR-only** sites are re-checked after 60 / 120 days.
5. Selection each night: due hunt states by `next_crawl_at`, then never-visited
   companies by id, up to `MAX_COMPANIES_PER_RUN` (30). With ~400 companies the
   initial sweep takes about two weeks; steady state is a handful per night.

Dedupe: `canonical_url` on the catalogue (unique across all companies; a PDF
already catalogued under another company record is skipped), `url` on jobs,
`file_url` on documents. A document already processed by hand (admin
batch-add) is adopted by the catalogue and section-classified without a new
GPU job. Jobs and documents hold 500-character URLs: a filing whose URL is
longer is catalogued as `archived` with that reason rather than queued under a
truncated address.

Each company's visit runs in its own try/except: one broken site or database
error is written to that company's hunt state (retry tomorrow) and the run
moves on. A hunt state with `next_crawl_at` NULL counts as due, so a run
killed mid-company cannot strand it.

---

## 5. Resource management

**Where it runs.** Both tasks are routed to the `scrape` queue (4 slots,
4800M MemoryMax). The hunt is one Chromium at a time (~1 GB, ~1.4 cores).
Finalize is light except for the RAGManager import (~780 MB) it makes only
when there is something to index — the same reason `import_guides_task` is
kept off the 850M default worker.

**When it runs.** 04:05 ET, five minutes after the technical hunt, so the two
crawls share the scrape queue and every job lands on **one** GPU droplet.
Starting the financial hunt at another hour would spin a second droplet, and
DigitalOcean bills each spin-up by the hour.

**Guard.** `core/resource_guard.py` reads `/proc/meminfo`, `os.getloadavg()`
and `/proc/pressure/memory` (no psutil) before every company:

| Threshold (settings `FINANCIAL_PIPELINE`) | Default                     | Rationale                                                                                    |
| ----------------------------------------- | --------------------------- | -------------------------------------------------------------------------------------------- |
| `MIN_FREE_MEMORY_MB`                      | 2500                        | one scrape slot is ~1 GB; leaves the other slots and a gunicorn worker recycle room on 16 GB |
| `MAX_LOAD_PER_CPU`                        | 0.9 (load1 ≤ 7.2 on 8 vCPU) | four scrape slots (~5.6 cores) + Postgres                                                    |
| `MAX_MEMORY_PSI_SOME_AVG60`               | 20 %                        | where the 2026-08-20 batch visibly slowed everything                                         |
| `RESOURCE_WAIT_MAX_S` / `POLL_S`          | 180 / 15                    | wait briefly, then **end the run**; the remaining companies stay due for the next night      |

**Caps.** `MAX_COMPANIES_PER_RUN` 30, `MAX_QUEUE_PER_RUN` 60 (≈ 1 GPU hour,
~$1.60), `MAX_QUEUE_PER_COMPANY` 8, ≤ 10 page loads per company with a 1 s
pause between them, 25 s page timeout, ≤ 80 MB per file, HEAD-checked before
queueing. Task `time_limit` 2 h (hunt), 30 min (finalize). Page loads per
company are usually 2-4: the last known financials page first, then every
homepage link that names financials / MD&A / filings, and weaker matches
("reports", "statements") plus the conventional paths only while no page has
yielded a catalogue.

**Env overrides** (backend `.env`): `FINANCIAL_PIPELINE_ENABLED=false` stops
the nightly hunt (manual runs still work); `FINANCIAL_MAX_COMPANIES_PER_RUN`,
`FINANCIAL_MAX_QUEUE_PER_RUN`, `FINANCIAL_MIN_FREE_MEMORY_MB`.

**Metrics.** Every run writes a `FinancialPipelineRun` row; read them with
`manage.py financial_pipeline_status` or `GET /api/admin/financial-pipeline/`
(superuser), which also returns the live snapshot and whether the guard would
currently allow a run. Watch the first week: if `mem_available_min_mb` sits
near the floor or `resource_waits_seconds` is non-zero on most runs, lower
`MAX_COMPANIES_PER_RUN` before raising anything.

---

## 6. Deploy

```bash
# server
ssh root@137.184.168.166
cd /var/www/goldventure && git pull
cd backend && source venv/bin/activate
python manage.py migrate core            # 0082_financial_documents
python manage.py test core.tests_financials
systemctl restart celery-worker celery-scrape celery-interactive celery-beat
systemctl reload gunicorn
cd ../frontend && ./deploy.sh            # document-queue page: "Financial filings" tab
```

The GPU worker needs nothing: the orchestrator `scp`s `gpu_worker.py` to each
droplet at start-up, so the next droplet runs the new code.

First run by hand, one company, before letting beat run it:

```bash
python manage.py hunt_financial_documents --company-name "1911 Gold" --dry-run
python manage.py hunt_financial_documents --company-name "1911 Gold"        # queues ≤8 jobs
# next morning
python manage.py financial_pipeline_status
python manage.py classify_financial_sections --document-id <id> --show --dry-run
```

---

## 7. Data access patterns

### Django ORM

```python
from core.models import FinancialDocument, FinancialDocumentSection, DocumentChunk

# Latest processed quarterly statements for a company
FinancialDocument.objects.filter(company_id=42, doc_kind='interim_fs', status='processed') \
    .order_by('-period_end').first()

# Every filing catalogued for FY2026, processed or not
FinancialDocument.objects.filter(company_id=42, fiscal_year=2026).exclude(status='rejected')

# The cash-flow statement text of one filing
fd = FinancialDocument.objects.get(pk=88)
rng = fd.sections.filter(section_type='cash_flow').first()
text = '\n'.join(DocumentChunk.objects.filter(
    document=fd.document,
    chunk_index__range=(rng.first_chunk_index, rng.last_chunk_index),
).order_by('chunk_index').values_list('text', flat=True))

# Companies whose latest filing is more than 200 days old (stale coverage)
from django.utils import timezone
from datetime import timedelta
FinancialHuntState.objects.filter(latest_period_end__lt=timezone.localdate() - timedelta(days=200),
                                  hunt_status='active')

# Section coverage across the corpus
FinancialDocumentSection.objects.values('section_type').annotate(n=Count('id')).order_by('-n')
```

### SQL

```sql
-- Time series: every period a company has statements for
SELECT fiscal_year, fiscal_quarter, doc_kind, period_end, status
FROM financial_documents
WHERE company_id = 42 AND status <> 'rejected'
ORDER BY period_end DESC, doc_kind;

-- MD&A liquidity discussion, latest quarter, one company
SELECT c.chunk_index, c.text
FROM financial_documents fd
JOIN financial_document_sections s ON s.financial_document_id = fd.id
JOIN document_chunks c ON c.document_id = fd.document_id
  AND c.chunk_index BETWEEN s.first_chunk_index AND s.last_chunk_index
WHERE fd.company_id = 42 AND fd.doc_kind = 'interim_mda' AND fd.status = 'processed'
  AND s.section_type = 'mda_liquidity'
ORDER BY fd.period_end DESC, c.chunk_index
LIMIT 20;

-- Pipeline health: last 7 runs with resource readings
SELECT id, started_at, status, companies_crawled, documents_queued,
       mem_available_min_mb, load1_max, memory_psi_max, resource_waits_seconds
FROM financial_pipeline_runs ORDER BY started_at DESC LIMIT 7;
```

### ChromaDB (via `RAGManager().collection`)

```python
from mcp_servers.rag_utils import RAGManager
col = RAGManager().collection

# Cash position, scoped to one company's balance sheets
col.query(query_texts=['cash and cash equivalents'], n_results=5,
          where={'$and': [{'company_id': 42}, {'section_type': 'balance_sheet'}]})

# Going-concern language across all MD&A for FY2026
col.query(query_texts=['going concern material uncertainty'], n_results=10,
          where={'$and': [{'fiscal_year': 2026},
                          {'section_type': {'$in': ['mda_liquidity', 'notes']}}]})

# Everything from one filing, in order
col.get(where={'document_id': 4521}, include=['documents', 'metadatas'])
```

Metadata filters available: `company_id`, `document_type`, `doc_kind`,
`fiscal_year`, `fiscal_quarter`, `period_end` (ISO string), `section_type`.

### REST

```
GET  /api/financial-documents/?company=42&doc_kind=interim_fs&fiscal_year=2026
GET  /api/financial-documents/?company=1911-gold&section=cash_flow&processed=1
GET  /api/financial-documents/88/                # includes the section index
GET  /api/admin/financial-pipeline/              # superuser status board
GET  /api/admin/financial-pipeline/hunt-states/?due=1
GET  /api/admin/financial-pipeline/runs/?limit=30
GET  /api/admin/financial-pipeline/documents/?status=failed
POST /api/admin/financial-pipeline/88/requeue/
POST /api/admin/financial-pipeline/88/reject/    {"reason": "..."}
POST /api/admin/financial-pipeline/hunt-now/     {"company_ids": [42], "dry_run": false}
POST /api/admin/financial-pipeline/hunt-state/   {"company_id": 42, "hunt_status": "pending",
                                                  "financials_url": "https://…/investors/financials/"}
```

`/admin/document-queue` has a **Financial filings** tab (source=`financial`)
for cancelling a job before the GPU picks it up.

### Company profile: Financial Statements tab (2026-09-30)

`GET /api/companies/<id>/financial-statements/` (`core/views/company_tabs.py`)
backs the profile tab (`frontend/components/company/FinancialStatementsPanel.tsx`):
the filings newest period first, plus cash, working capital and current
assets / liabilities from the newest processed statement whose balance sheet
reads (`extract_statement_metrics`, the weekly report's parser; cached a day
per document version, and the next two statements are tried when the newest
gives nothing).

Which rows a reader sees is `FinancialDocument.public_filings()`: everything
but `rejected`, and `archived` only when the reason still describes a real
filing (`PUBLIC_ARCHIVE_PREFIXES`: older than the backfill window, a
catalogue-only kind such as the AIF, a download URL too long for a GPU job, or
a host that blocks only this server at its edge, GR Silver and Fortuna, whose
PDFs readers open) **and** the row scores at the queue threshold and is not a
French copy.
A `failed` row is listed (most failures are the GPU droplet's: an edge 403, a
429, a reset) unless its download error says the link itself is dead for a
reader too: a 404 / 410, or a certificate for the wrong host, expired or
self-signed (`_DEAD_LINK_SQL`; an incomplete chain, "unable to get local
issuer certificate", opens fine in a browser and stays listed).
`archive_reason()` returns the first rule that matches, so an old row reads
'period ended before…' whatever it scored; the score bar keeps old non-filings
out. The same queryset gives the company detail payload `has_financial_filings`;
false hides the tab.

Rows are grouped into periods (`_period_keys`) by period end when known; a
year-end change keeps two "Q3 2025"s apart. An undated row joins the dated
rows with its own fiscal year and quarter when they have exactly one period
end between them. Otherwise it gets a row of its own by fiscal year and
quarter: an interim MD&A with a year but no quarter or end sits on a row
labelled with the bare year, not beside the dated Q2 statement of that year.
Each period is labelled with the most specific label among its rows, and
periods sort newest first by fiscal year, quarter, then period end.
A period shows one chip per kind (`_one_per_kind`). It keeps the row furthest
along (processed first), then the first found. This applies only among
filings whose own period is known (an end, or a year with a quarter or an
annual kind). An undated filing is always listed: its row key is shared
with others that may be other periods. That covers a year with no quarter,
no year at all, or an end borrowed from a dated row. Two chips with the same label
were a re-upload (`...-FS-1.pdf`), a copy in a second folder, or an old release
dated into the period: on 2026-10-02 there were 182 such rows, nearly all
archived rows past the backfill window.

Prospector feature, free for signed-in users while `BETA_FREE_ACCESS` is on
(anonymous visitors still get the teaser). **Only the balance-sheet figures
are gated**; every filing keeps its link at every tier
(they are the company's own public PDFs, and the AllowAny
`/api/financial-documents/` above lists them anyway).

### Assistant tools

`reports_financials_list` and `reports_financials_search` on the NI 43-101
reports server; see `docs/AI_ASSISTANT_TOOLS.md`. Example prompts:

- "What financial statements do we have for Aston Bay?"
- "What was 1911 Gold's cash position at the end of its latest quarter?"
- "Does Aftermath Silver's latest MD&A raise going-concern doubt?"
- "How much did GROY spend on exploration in FY2025 versus FY2024?"

---

## 8. Operations

| Symptom                                                        | Look at                                                                                                                                                                                                                                                                            |
| -------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Nothing catalogued for a company                               | `FinancialHuntState.last_result`; `no_page` means the site sweep found no financials page — set `financials_url` via the hunt-state endpoint and re-hunt; `sedar_only` means the site only links to SEDAR+                                                                         |
| Row stuck `queued`                                             | The job: `DocumentProcessingJob.status`; the GPU orchestrator log; `cleanup_stuck_jobs_task` requeues transient failures                                                                                                                                                           |
| Row `failed` with "URL blocked by security policy"             | The PDF is hosted off the company's domain and outside the worker's allowlist patterns (`gpu_worker.py` `ALLOWED_HOST_PATTERNS`). Same limitation as technical reports                                                                                                             |
| Row `rejected` by the audit                                    | The PDF was not a filing (announcement, image-only). Its URL never auto-queues again; `requeue` overrides. If the row had adopted an existing Document, that Document is untouched and only unlinked                                                                               |
| Row `failed` "adopted document has no chunks"                  | The catalogue matched a hand-added Document whose GPU job never produced chunks; `requeue` creates a job                                                                                                                                                                           |
| Row `archived` "URL exceeds the 500-character job limit"       | The job/document tables cannot hold the address; process by hand via the Django admin batch-add if wanted                                                                                                                                                                          |
| Row stuck `queued` with "ChromaDB unavailable / upsert failed" | Sections are classified; the vector upsert retries every 30 min until ChromaDB answers                                                                                                                                                                                             |
| Sections look wrong                                            | `manage.py classify_financial_sections --document-id N --show --dry-run`; adjust `core/financial_sections.py`; `--reprocess` to re-run and re-index                                                                                                                                |
| Run `stopped_resources`                                        | Expected under load; the guard yields. Frequent → lower `MAX_COMPANIES_PER_RUN` or check what else is on the box at 04:00                                                                                                                                                          |
| Period wrong / `period_end_inferred`                           | The year-end was unknown at first sight. Learned from annual statements on a later visit; fix `fiscal_year_end_month` on the hunt state if the company has an odd year-end and no annual on the site, and tick `fiscal_year_end_locked` if the learner keeps getting it wrong (§9) |

Disable everything: `FINANCIAL_PIPELINE_ENABLED=false` in `.env` and restart
`celery-scrape` + `celery-beat`. Disable one company: hunt-state endpoint with
`"hunt_status": "disabled"`.

---

## 9. Handling site quirks (detect → reproduce → fix → replay)

Every IR site labels its filings differently, and the parser only knows the
labels it has seen (the first dry run read "1911-FS-Q1-2021.pdf" as fiscal
1911). The pipeline therefore treats an implausible classification as data,
not as a log line.

**Detect.** `core/financial_quirks.py` checks every catalogued row and every
processed document and writes `review_flags` plus a `needs_review` bit:

| Flag                                                                          | Hard? | Meaning                                                                                                                                                     |
| ----------------------------------------------------------------------------- | ----- | ----------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `period_unknown`                                                              | yes   | no fiscal year readable from link, filename or context                                                                                                      |
| `quarter_unknown`                                                             | yes   | interim filing with no quarter                                                                                                                              |
| `future_period`                                                               | yes   | period end more than 120 days ahead                                                                                                                         |
| `duplicate_period`                                                            | yes   | another row of the company claims the same kind + year + quarter (rejected rows, and archived non-filings, French twins and second addresses, do not count) |
| `year_end_conflict`                                                           | yes   | annual filing's period end is not in the learned year-end month                                                                                             |
| `sections_incomplete`                                                         | yes   | processed statements lack balance sheet / income / cash flow, or MD&A has < 3 sections                                                                      |
| `mostly_unclassified`                                                         | yes   | over half the chunks could not be assigned a section                                                                                                        |
| `content_kind_mismatch`, `content_audit_failed`                               | yes   | finalize's content audit: the text reads as the other kind, or as no filing at all                                                                          |
| `kind_from_context`, `low_score`, `period_end_inferred`, `quarter_unresolved` | no    | recorded for the report only                                                                                                                                |

Hard flags do not stop processing: the GPU text is the best evidence, and the
section flags at finalize confirm or clear the doubt. Every hard-flagged row
is logged as a `[QUIRK]` line carrying the link text, URL, context and
year-end, which is everything the classifier read. `financial_pipeline_status`
and `GET /api/admin/financial-pipeline/` show the counts; the public catalogue
API filters with `?needs_review=1`; the assistant's list tool returns the bit.

**The review queue** (the admin "Needs Review" tab, `FinancialDocument.review_queue()`)
is `needs_review` on live rows only. Archived rows are never processed and
rejected ones are on no surface, so their flags stay as data but ask nothing
of anyone: on 2026-09-29, 518 of the 786 flagged rows were one or the other.
A replay that un-archives a row puts it back in the queue. **Mark reviewed**
on a card (`POST .../<id>/mark-reviewed/`) copies its hard flags into
`reviewed_flags`; they stop setting `needs_review` through every later hunt,
replay and finalize, and a new hard flag still asks. Use it for flags that
are true but fine: a real year-end change, an amended filing beside its
original, statements whose titles Docling lost.

**Reproduce.** `manage.py financial_quirks` prints the flagged rows grouped by
company with those inputs. `--export-cases core/test_data/financial_hunter_cases.json`
appends them as test cases whose `expected` block holds the parser's current
answer; correct it by hand, set `"verified": true`, and `RecordedCaseTests`
in `core/tests_financials.py` enforces it from then on. The four 1911 Gold
cases are the seed.

**Fix.** Change `parse_period` / `classify_candidate` in
`mcp_servers/financial_hunter.py` until `manage.py test core.tests_financials`
passes (or `core/financial_sections.py` for section flags, checked with
`classify_financial_sections --document-id N --show --dry-run`).

**Replay.** `manage.py reclassify_financial_documents [--company-name X] [--all]`
re-runs the classifier over the stored rows without a crawl and shows every
field that would change; `--apply` writes only the rows that changed,
recomputes the flags, re-decides `archived` versus `discovered` (a filing
archived on a misparse comes back and queues on the next visit), and updates
processed Documents' title and date; `--reindex` pushes the corrected period
metadata into ChromaDB. A kind change on a row whose GPU job is already
queued is reported, not re-queued. For section-side fixes, rerun
`classify_financial_sections --reprocess`.

The replay keeps what the link cannot overrule: a row marked fixed by hand
(`HAND_FIXED_MARK`) or read from its cover (`COVER_READ_MARK`) keeps its kind
and period, and a processed row keeps the period its cover gave finalize. It
re-learns the year-end from the fresh reading plus only those stored dates,
and archives a `discovered` row that is the same PDF as another row at a
second address (same kind, period and file name: New Pacific's `www.` twins).

**When the link cannot say.** `manage.py read_financial_covers [--apply]`
downloads each live flagged row's PDF (SSRF-checked, at most 40MB), reads the
text layer of its first two pages with pypdf (no OCR, no GPU) and takes the
stated period end, and statements versus MD&A, from the cover, as finalize
does for a processed document. For hashed or numbered file names (Kirkland
Lake, Lahontan) and one year heading over four quarters. `--apply` replays
each company it touched. A transition year the cover calls "nine months
ended December 31" reads as Q3: fix those by hand.

**Decisions.** A reviewer's verdicts on many rows go in a JSON file for
`manage.py apply_financial_decisions FILE [--apply]`: relabel (hand-fixed),
reject (the superuser reject), mark reviewed, and a company's year-end with
an optional lock; every row is matched by id and a company-name fragment.
Then run `reclassify_financial_documents --all --apply`. The 2026-09-29
file is `c:/tmp/decisions/financial_review_2026-09-29.json`.

Site-specific facts that are not parser bugs live on the hunt state and are
edited through the hunt-state endpoint or Django admin: `financials_url`
(the page to read), `fiscal_year_end_month/day` (when the site never shows a
dated annual statement), `hunt_status=disabled`. `fiscal_year_end_locked`
stops the hunt and the replay re-learning a year-end the learner gets wrong
(Apollo's posting dates read as a February year-end; Blue Lagoon's December
quarters as a December one).

**A company that changed its year-end** gets both calendars on its hunt
state: `previous_fiscal_year_end_month/day` and
`fiscal_year_end_changed_after`, the last period end filed under the old
year-end (`apply_financial_decisions` takes them as `previous_month`,
`previous_day`, `changed_after` on a `year_ends` entry). The hunter, the
replay, finalize's cover read and the cover reader all go through
`FiscalCalendar` (`mcp_servers/financial_hunter.py`): a stated period end on
or before the change reads on the old year-end, a label ("Q3 2023") by
the period it names on the current calendar, and an undated file by its
upload month. The learner only sees annuals after the change, and an old
annual is no conflict. Quarters inside the transition period take the new
calendar's numbering. Recorded so far: Tudor and Heliostar (March 31 ->
December 31 after 2025-03-31), ATEX (September 30 -> December 31 after
2024-09-30), South Pacific (December 31 -> March 31 after 2023-12-31).
Since 2026-10-19 finalize's cover read detects the change itself
(`core/year_end_change.py`): "fifteen months ended March 31, 2025" (13 to
18 months: the old year-end is the date less the length), "nine months
ended December 31, 2025 and the year ended March 31, 2025" (9 to 11 months
named with the comparative year, which must be that many months earlier),
or "changed its fiscal year end from September 30 to December 31" (dated
by the period the cover states). The change is written to the hunt state
with a dated note before the period is read, so the transition period
reads on the new calendar as an annual (Q4) period whatever its length,
and the row is flagged `year_end_changed` (hard; kept by every recompute)
so a human looks at it. A locked year-end is not changed, only flagged;
the same change already on record is left alone. No processed filing on
file carried any of these phrasings when the detector was written, so the
first real case should be checked against its cover.

---

## 10. Known limitations / next steps

- **Website-only source.** Companies that post nothing beyond a SEDAR+ link
  are not covered; SEDAR+ itself offers no supported programmatic access.
- **Off-domain hosting.** PDFs on IR platforms outside the worker allowlist
  patterns fail at download. Extending `ALLOWED_HOST_PATTERNS` is a security
  decision, not a pipeline one.
- **No numeric extraction.** Statements are indexed as text and tables; there
  is no `FinancialMetric` table of cash / working capital / net loss per
  period. That is the natural next layer (extract from `balance_sheet` /
  `cash_flow` ranges with Claude, as `extract_resources` does for NI 43-101s).
- **Page numbers** are not recorded (Docling's markdown export carries none).
- **Legacy chunks.** Filings processed before this change through the admin
  batch-add have word-window chunks with inline `##` markers; the classifier
  reads them but section boundaries are coarser. `classify_financial_sections
--reprocess` covers what can be recovered without re-running the GPU.
