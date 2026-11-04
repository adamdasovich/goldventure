"""
Financial-document pipeline models: annual reports and quarterly financials.

The technical-report pipeline is announcement-driven: a news release flags that
a report exists, and the hunter looks for that one document. Financial
disclosure is calendar-driven instead. Every listed issuer files annual audited
statements plus MD&A, and interim statements plus MD&A for Q1-Q3, on deadlines
set by NI 51-102 (venture issuers: 120 days after year-end for the annual
filing, 60 days after quarter-end for interims). So the unit of work here is
the company, not a flag: the hunter visits a company's financial-reports page,
catalogues every statement it finds by kind and period, queues the recent ones
to the same GPU pipeline the technical reports use, and schedules its next
visit around the next filing deadline.

Three tables carry that:

  FinancialDocument          one row per (company, source PDF). The catalogue.
                             Links to the shared Document row once the GPU has
                             processed it, so chunks, ChromaDB indexing and the
                             assistant's document tools stay on one path.
  FinancialHuntState         one row per company. Where its financials live,
                             what the latest period found is, and when to
                             look again.
  FinancialDocumentSection   which chunk ranges of a processed document are the
                             balance sheet, the cash-flow statement, the MD&A
                             liquidity discussion, and so on. Written by the
                             section classifier after the GPU has chunked the
                             text; read into ChromaDB metadata so retrieval can
                             be scoped to a statement.
  FinancialPipelineRun       one row per hunt run, with the throughput and the
                             resource readings (free memory, load) observed
                             while it ran.
"""

from django.db import models

from .news import Document, DocumentProcessingJob
from .users import Company

# DocumentProcessingJob.document_type values this pipeline queues. The GPU
# worker and orchestrator carry their own copies (the droplet has no Django);
# everything on the main server imports this one.
FINANCIAL_JOB_TYPES = ['financial_statement', 'mda', 'annual_report']
# DocumentProcessingJob.url and Document.file_url are varchar(500).
MAX_JOB_URL_LENGTH = 500


class FinancialDocument(models.Model):
    """One financial filing (a PDF) found on a company's website."""

    # What the document is. 'annual_report' is the glossy combined document some
    # issuers publish in addition to the statutory filings; 'aif' is the Annual
    # Information Form, catalogued but not queued by default.
    DOC_KIND_CHOICES = [
        ('annual_fs', 'Annual Financial Statements'),
        ('interim_fs', 'Interim Financial Statements'),
        ('annual_mda', 'Annual MD&A'),
        ('interim_mda', 'Interim MD&A'),
        ('annual_report', 'Annual Report'),
        ('aif', 'Annual Information Form'),
        ('other_financial', 'Other Financial Document'),
    ]

    # Where the row is in the pipeline.
    #   discovered  catalogued, not yet queued (waiting for the nightly cap, or
    #               older than the backfill window)
    #   queued      a DocumentProcessingJob exists and is pending/processing
    #   processed   the GPU produced chunks, sections are classified, ChromaDB
    #               holds the vectors
    #   failed      the job failed terminally; retry by hand from the admin
    #   rejected    the content audit found it is not a financial document, or
    #               a superuser rejected it. Never auto-queued again.
    #   archived    catalogued but outside the backfill window; queue by hand
    STATUS_CHOICES = [
        ('discovered', 'Discovered'),
        ('queued', 'Queued'),
        ('processed', 'Processed'),
        ('failed', 'Failed'),
        ('rejected', 'Rejected'),
        ('archived', 'Archived'),
    ]

    # PROTECT (2026-10-24): the catalogue and its GPU-processed documents
    # are not re-crawlable at will. Company.soft_delete is the path.
    company = models.ForeignKey(
        Company, on_delete=models.PROTECT, related_name='financial_documents'
    )
    document = models.OneToOneField(
        Document, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='financial_document',
        help_text='The processed Document (chunks live under it)',
    )
    processing_job = models.ForeignKey(
        DocumentProcessingJob, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='financial_documents',
    )

    doc_kind = models.CharField(max_length=20, choices=DOC_KIND_CHOICES, db_index=True)
    # Period the statements cover. fiscal_quarter is 1-3 for interims and 4 for
    # the annual filing; period_end is null when only "Q2 2026" was readable
    # and the company's year-end is not yet known.
    fiscal_year = models.IntegerField(null=True, blank=True, db_index=True)
    fiscal_quarter = models.PositiveSmallIntegerField(null=True, blank=True)
    period_end = models.DateField(null=True, blank=True, db_index=True)
    # True when period_end was derived from a quarter label plus an assumed or
    # learned year-end rather than read from the link itself.
    period_end_inferred = models.BooleanField(default=False)
    # Some issuers publish statements and MD&A as one PDF.
    includes_mda = models.BooleanField(default=False)

    # Identity. canonical_url has the cache-buster params stripped, exactly as
    # DocumentProcessingJob.url and Document.file_url are keyed. 2000 wide:
    # investor-relations download handlers run far past 500 characters.
    source_url = models.URLField(max_length=2000)
    canonical_url = models.URLField(max_length=2000, unique=True)
    source_page = models.URLField(max_length=2000, blank=True, default='')
    link_text = models.CharField(max_length=300, blank=True, default='')
    # The heading/row text around the link that the period was read from.
    context_text = models.CharField(max_length=500, blank=True, default='')
    file_size_mb = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)

    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='discovered', db_index=True)
    classification_score = models.IntegerField(default=0)
    classification_reasons = models.JSONField(default=list, blank=True)
    error_message = models.TextField(blank=True, default='')
    # Section types found after processing, e.g. ["balance_sheet", "cash_flow"].
    sections_indexed = models.JSONField(default=list, blank=True)
    chunks_count = models.IntegerField(default=0)
    # Balance-sheet figures (core/statement_metrics.py), read once when
    # finalize processes a statement and by `backfill_statement_metrics`;
    # the extractor's dict as it returns it, null = never read. The exports read 2,400 filings
    # in one query from here instead of re-parsing chunks (~0.055 s each).
    statement_metrics = models.JSONField(null=True, blank=True)
    statement_metrics_at = models.DateTimeField(null=True, blank=True)
    # Quirk markers from core/financial_quirks.py: e.g. ["period_unknown",
    # "duplicate_period"]. needs_review is set by the hard flags. Cleared by
    # `manage.py reclassify_financial_documents` once the parser is fixed.
    review_flags = models.JSONField(default=list, blank=True)
    needs_review = models.BooleanField(default=False, db_index=True)
    # Hard flags a superuser marked as seen and fine on this row ("Mark
    # reviewed"): a real year-end change, a genuine amended filing. They no
    # longer set needs_review, whatever recomputes the flags; a new one does.
    reviewed_flags = models.JSONField(default=list, blank=True)

    discovered_at = models.DateTimeField(auto_now_add=True)
    queued_at = models.DateTimeField(null=True, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'financial_documents'
        ordering = ['-period_end', '-discovered_at']
        indexes = [
            models.Index(fields=['company', '-period_end'], name='findoc_company_period_idx'),
            models.Index(fields=['company', 'doc_kind', 'fiscal_year'], name='findoc_company_kind_year_idx'),
            models.Index(fields=['status', '-discovered_at'], name='findoc_status_idx'),
        ]

    def __str__(self):
        return f"{self.company_id} {self.doc_kind} {self.period_label} ({self.status})"

    # Statuses whose flags stay as data but ask nothing of a reviewer: an
    # archived row is never processed, a rejected one is on no surface. 518
    # of the 786 rows marked needs_review on 2026-09-29 were one or the other.
    # A replay that un-archives a row puts it back in the queue.
    OUT_OF_REVIEW_STATUSES = ('archived', 'rejected')

    @classmethod
    def review_queue(cls):
        """The rows the admin 'Needs Review' tab lists."""
        return cls.objects.filter(needs_review=True).exclude(status__in=cls.OUT_OF_REVIEW_STATUSES)

    # Archive reasons that still describe a real filing: one older than the
    # backfill window, a kind that is catalogued but never queued (the AIF),
    # a download URL too long for a GPU job, or a host that blocks only this
    # server at its edge (GR Silver, Fortuna: readers open the PDFs). The
    # other reasons — the parser reads it as a non-filing, a French twin, the
    # same PDF at a second address — are rows a reader should not see.
    PUBLIC_ARCHIVE_PREFIXES = ('period ended before the', 'kind is catalogued only', 'URL exceeds the',
                               'host blocks the server at the edge')
    # archive_reason() returns the first rule that matches, and the period
    # rule runs before the score rule, so an old row reads 'period ended
    # before...' whatever it scored; and cleanups re-archive only rows still
    # 'discovered'. An archived row is therefore listed only at the score a
    # new row needs to be queued, and never as a French copy.
    _FRENCH_COPY_SQL = r'(/(fr|fr-ca|francais|french)/|[_-](fr|fra)\.pdf$)'
    # A failed row is listed (most failures are the GPU droplet's: an edge
    # 403, a 429, a reset, links that open fine for a reader) unless its
    # download error says the link itself is dead: gone (404 / 410, as the
    # GPU worker words it) or a certificate no browser accepts (the wrong
    # host, expired, self-signed). Not 'unable to get local issuer
    # certificate': an incomplete chain, which browsers complete themselves.
    _DEAD_LINK_SQL = (r'(^HTTP error downloading document: 4(04|10) |'
                      r'certificate.verify.failed: (hostname mismatch|certificate has expired|self.signed))')

    @classmethod
    def public_filings(cls, company_id):
        """The filings the company page's Financial Statements tab lists."""
        from mcp_servers.financial_hunter import QUEUE_THRESHOLD

        archived_ok = models.Q()
        for prefix in cls.PUBLIC_ARCHIVE_PREFIXES:
            archived_ok |= models.Q(error_message__startswith=prefix)
        archived_ok &= models.Q(classification_score__gte=QUEUE_THRESHOLD)
        archived_ok &= ~models.Q(source_url__iregex=cls._FRENCH_COPY_SQL)
        return (cls.objects.filter(company_id=company_id)
                .exclude(status='rejected')
                .exclude(status='failed', error_message__iregex=cls._DEAD_LINK_SQL)
                .filter(~models.Q(status='archived') | archived_ok))

    @property
    def is_annual(self):
        return self.doc_kind in ('annual_fs', 'annual_mda', 'annual_report', 'aif')

    @property
    def period_label(self):
        """'FY2025' or 'Q2 2026', falling back to the period-end date."""
        if self.fiscal_year and self.fiscal_quarter:
            if self.fiscal_quarter == 4 or self.is_annual:
                return f'FY{self.fiscal_year}'
            return f'Q{self.fiscal_quarter} {self.fiscal_year}'
        if self.fiscal_year:
            return f'FY{self.fiscal_year}' if self.is_annual else str(self.fiscal_year)
        if self.period_end:
            return self.period_end.isoformat()
        return 'unknown period'

    def display_title(self):
        """Canonical title written onto the Document row after processing."""
        kind = dict(self.DOC_KIND_CHOICES).get(self.doc_kind, self.doc_kind)
        if self.includes_mda and self.doc_kind.endswith('_fs'):
            kind = kind + ' and MD&A'
        if self.period_end:
            return f"{kind} - {self.period_label} (period ended {self.period_end.isoformat()})"
        return f"{kind} - {self.period_label}"


class FinancialHuntState(models.Model):
    """Per-company state for the calendar-driven financial-filing hunt."""

    #   pending     never visited
    #   active      a financials page is known and yields documents
    #   no_page     no financial-reports page could be found on the site
    #   sedar_only  the page exists but every link points at SEDAR+,
    #               which this hunter does not fetch
    #   exhausted   repeated visits found nothing new past the filing deadline
    #   disabled    switched off by a superuser
    HUNT_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('active', 'Active'),
        ('no_page', 'No Financials Page'),
        ('sedar_only', 'SEDAR-only'),
        ('exhausted', 'Exhausted'),
        ('disabled', 'Disabled'),
    ]

    company = models.OneToOneField(
        Company, on_delete=models.CASCADE, related_name='financial_hunt_state'
    )
    hunt_status = models.CharField(max_length=12, choices=HUNT_STATUS_CHOICES,
                                   default='pending', db_index=True)
    # The page that last yielded documents. Fetched first on the next visit so
    # a routine check costs one page load instead of a site sweep.
    financials_url = models.URLField(max_length=2000, blank=True, default='')
    # Learned from the annual statements found (the month/day their period
    # ends). Null until an annual filing has been catalogued.
    fiscal_year_end_month = models.PositiveSmallIntegerField(null=True, blank=True)
    fiscal_year_end_day = models.PositiveSmallIntegerField(null=True, blank=True)
    # Set by a human: the year-end above is a fact, not a guess, and neither
    # the hunt nor a replay re-learns it. For a year-end the learner gets
    # wrong and never recovers from: Apollo's posting dates taught February
    # (it is November), Blue Lagoon's December quarters taught December (it
    # is March). Annual filings from before the locked year-end's first one
    # are not year-end conflicts. Not for a company that changed its
    # year-end (Tudor, Heliostar, ATEX in 2025): one year-end cannot read
    # both eras (docs/FINANCIAL_DOCUMENTS_PIPELINE.md §9).
    fiscal_year_end_locked = models.BooleanField(default=False)
    # A change of year-end: the old one, and the last period end filed under
    # it. Periods up to that date read on the old calendar, later ones on
    # the current, and a learner only sees the later ones. Tudor and
    # Heliostar moved March 31 -> December 31 in 2025 (changed_after
    # 2025-03-31), ATEX September 30 -> December 31 (2024-09-30), South
    # Pacific December 31 -> March 31 (2023-12-31). Set by a human, through
    # apply_financial_decisions or the Django admin, from a transition
    # cover ('fifteen months ended', 'nine months ended ... and the year
    # ended'). Quarters inside the transition period take the new
    # calendar's numbering.
    previous_fiscal_year_end_month = models.PositiveSmallIntegerField(null=True, blank=True)
    previous_fiscal_year_end_day = models.PositiveSmallIntegerField(null=True, blank=True)
    fiscal_year_end_changed_after = models.DateField(null=True, blank=True)

    def fiscal_calendar(self):
        """The mcp_servers.financial_hunter.FiscalCalendar this state describes."""
        from mcp_servers.financial_hunter import FiscalCalendar
        return FiscalCalendar(self.fiscal_year_end_month, self.fiscal_year_end_day,
                              self.previous_fiscal_year_end_month, self.previous_fiscal_year_end_day,
                              self.fiscal_year_end_changed_after)
    # Most recent period for which any statement was catalogued.
    latest_period_end = models.DateField(null=True, blank=True)
    # The period whose filing we are waiting for, and the deadline by which a
    # venture issuer must have filed it.
    awaiting_period_end = models.DateField(null=True, blank=True)
    awaiting_deadline = models.DateField(null=True, blank=True)

    crawl_attempts = models.PositiveIntegerField(default=0)
    # Consecutive visits since the awaiting deadline passed that found nothing
    # new. Drives the backoff.
    misses_since_deadline = models.PositiveSmallIntegerField(default=0)
    last_crawl_at = models.DateTimeField(null=True, blank=True)
    next_crawl_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_result = models.CharField(max_length=300, blank=True, default='')
    documents_found = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'financial_hunt_states'
        indexes = [
            models.Index(fields=['hunt_status', 'next_crawl_at'], name='finhunt_status_next_idx'),
        ]

    def __str__(self):
        return f"{self.company_id}: {self.hunt_status} next={self.next_crawl_at}"


class FinancialDocumentSection(models.Model):
    """
    A contiguous run of chunks in a processed financial document that belongs
    to one statement or MD&A section. Chunk ranges rather than per-chunk
    labels: a balance sheet is one to three chunks, and a range is what the
    ChromaDB payload builder and the "show me the cash-flow statement" tool
    both want.
    """

    SECTION_TYPE_CHOICES = [
        # Financial statements
        ('auditor_report', "Auditor's Report / Notice of No Review"),
        ('balance_sheet', 'Statement of Financial Position'),
        ('income_statement', 'Statement of Loss / Comprehensive Loss'),
        ('equity_changes', 'Statement of Changes in Equity'),
        ('cash_flow', 'Statement of Cash Flows'),
        ('notes', 'Notes to the Financial Statements'),
        # MD&A
        ('mda_overview', 'MD&A: Overview / Description of Business'),
        ('mda_highlights', 'MD&A: Highlights / Significant Events'),
        ('mda_exploration', 'MD&A: Exploration and Projects'),
        ('mda_results', 'MD&A: Results of Operations'),
        ('mda_liquidity', 'MD&A: Liquidity and Capital Resources'),
        ('mda_related_party', 'MD&A: Related Party Transactions'),
        ('mda_share_data', 'MD&A: Outstanding Share Data'),
        ('mda_risks', 'MD&A: Risk Factors'),
        ('mda_outlook', 'MD&A: Outlook / Subsequent Events'),
        ('mda_other', 'MD&A: Other'),
        ('front_matter', 'Cover / Table of Contents'),
        ('unclassified', 'Unclassified'),
    ]

    financial_document = models.ForeignKey(
        FinancialDocument, on_delete=models.CASCADE, related_name='sections'
    )
    section_type = models.CharField(max_length=24, choices=SECTION_TYPE_CHOICES, db_index=True)
    heading = models.CharField(max_length=300, blank=True, default='')
    first_chunk_index = models.IntegerField()
    last_chunk_index = models.IntegerField()
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = 'financial_document_sections'
        ordering = ['financial_document', 'order']
        indexes = [
            models.Index(fields=['financial_document', 'section_type'],
                         name='finsec_doc_type_idx'),
        ]

    def __str__(self):
        return f"{self.section_type} [{self.first_chunk_index}-{self.last_chunk_index}]"


class FinancialPipelineRun(models.Model):
    """One execution of the financial-document hunt, with resource readings."""

    STATUS_CHOICES = [
        ('running', 'Running'),
        ('completed', 'Completed'),
        ('stopped_resources', 'Stopped: resource pressure'),
        ('failed', 'Failed'),
    ]

    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='running')
    dry_run = models.BooleanField(default=False)

    companies_selected = models.PositiveIntegerField(default=0)
    companies_crawled = models.PositiveIntegerField(default=0)
    companies_skipped_resources = models.PositiveIntegerField(default=0)
    pages_fetched = models.PositiveIntegerField(default=0)
    candidates_seen = models.PositiveIntegerField(default=0)
    documents_new = models.PositiveIntegerField(default=0)
    documents_queued = models.PositiveIntegerField(default=0)
    documents_archived = models.PositiveIntegerField(default=0)

    # Resource readings sampled before each company. Null on hosts without
    # /proc (local Windows dev).
    mem_available_min_mb = models.IntegerField(null=True, blank=True)
    mem_available_max_mb = models.IntegerField(null=True, blank=True)
    load1_max = models.FloatField(null=True, blank=True)
    memory_psi_max = models.FloatField(null=True, blank=True)
    resource_waits_seconds = models.PositiveIntegerField(default=0)

    stats = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True, default='')

    class Meta:
        db_table = 'financial_pipeline_runs'
        ordering = ['-started_at']

    def __str__(self):
        return f"run {self.id} {self.status} {self.started_at:%Y-%m-%d %H:%M}"

    @property
    def duration_seconds(self):
        if self.finished_at:
            return int((self.finished_at - self.started_at).total_seconds())
        return None
