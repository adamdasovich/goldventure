"""
Information-circular pipeline models: management information circulars.

A circular (NI 51-102 Part 9, Form 51-102F5) is what management sends with
the proxy for a shareholders' meeting: the business of the meeting, the
director nominees, the statement of executive compensation, the equity
plans, corporate governance and the audit committee, and for a special
meeting the transaction put to the vote (a consolidation, a name change, a
plan of arrangement).

It is calendar-driven like the financial filings, but on the meeting's
calendar, not the reporting periods': one annual meeting a year, the circular
posted on the company's site three to six weeks before it (notice-and-access
under NI 54-101 requires a website other than SEDAR+), plus the occasional
special meeting, which a news release announces. So the unit of work is the
company, as in core/models/financials.py, and the tables mirror that module's:

  InformationCircular   one row per (company, source PDF). The catalogue.
                        Links to the shared Document row once the GPU has
                        processed it, so chunks and ChromaDB indexing stay
                        on the one document path.
  CircularHuntState     one row per company. Where its circulars live, when
                        it holds its annual meeting, when to look again.
  CircularSection       which chunk ranges of a processed circular are the
                        executive compensation, the director nominees, the
                        governance disclosure and so on. Read into ChromaDB
                        metadata, and kept here so a reindex rebuilds it.
  CircularPipelineRun   one row per hunt run, with throughput and resource
                        readings.

Kept apart from the financial tables on purpose: the Financial Statements
tab, the financial review queue and the financial search all read
FinancialDocument, and none of them should list a circular.
"""

from django.db import models

from .news import Document, DocumentProcessingJob
from .users import Company

# DocumentProcessingJob.document_type and Document.document_type of a
# circular. The GPU worker and orchestrator carry their own copies (the
# droplet has no Django); everything on the main server imports this one.
CIRCULAR_JOB_TYPE = 'info_circular'
CIRCULAR_DOCUMENT_TYPE = 'info_circular'


class InformationCircular(models.Model):
    """A management information circular found on a company's website."""

    KIND_CHOICES = [
        ('annual', 'Annual meeting'),
        ('annual_special', 'Annual and special meeting'),
        ('special', 'Special meeting'),
        ('unknown', 'Meeting type unknown'),
    ]

    STATUS_CHOICES = [
        ('discovered', 'Discovered'),   # catalogued, not yet queued
        ('queued', 'Queued'),           # DocumentProcessingJob created
        ('processed', 'Processed'),     # chunks stored, sections classified, indexed
        ('failed', 'Failed'),           # GPU job failed
        ('rejected', 'Rejected'),       # audit or superuser: not a circular
        ('archived', 'Archived'),       # outside the backfill window, or a second copy
    ]

    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name='information_circulars'
    )
    document = models.OneToOneField(
        Document, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='information_circular',
    )
    processing_job = models.ForeignKey(
        DocumentProcessingJob, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='information_circulars',
    )

    circular_kind = models.CharField(max_length=16, choices=KIND_CHOICES, default='unknown',
                                     db_index=True)
    # The year of the meeting the circular is for. Read off the link, the
    # file name or the row at catalogue time; replaced by the meeting date's
    # year once the text has been read.
    meeting_year = models.IntegerField(null=True, blank=True, db_index=True)
    meeting_date = models.DateField(null=True, blank=True, db_index=True)
    # True once the meeting date was read from the circular's own text
    # ("to be held on Thursday, June 18, 2026"); a date off the link or the
    # row may be the circular's date or a posting date.
    meeting_date_from_text = models.BooleanField(default=False)
    circular_date = models.DateField(null=True, blank=True)
    record_date = models.DateField(null=True, blank=True)
    language = models.CharField(max_length=2, default='en')

    # Provenance. canonical_url is the dedupe key (cache-buster params
    # stripped, as for FinancialDocument and DocumentProcessingJob.url).
    source_url = models.URLField(max_length=2000)
    canonical_url = models.URLField(max_length=2000, unique=True)
    source_page = models.URLField(max_length=2000, blank=True, default='')
    link_text = models.CharField(max_length=300, blank=True, default='')
    context_text = models.CharField(max_length=500, blank=True, default='')
    file_size_mb = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)

    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default='discovered',
                              db_index=True)
    classification_score = models.IntegerField(default=0)
    classification_reasons = models.JSONField(default=list, blank=True)
    error_message = models.TextField(blank=True, default='')

    # Matters put to the vote beyond the annual business, read from the
    # notice of meeting at finalize: 'consolidation', 'name_change',
    # 'arrangement', 'amalgamation', 'continuance', 'option_plan',
    # 'omnibus_plan', 'control_person', 'articles'.
    special_business = models.JSONField(default=list, blank=True)
    sections_indexed = models.JSONField(default=list, blank=True)
    chunks_count = models.IntegerField(default=0)

    discovered_at = models.DateTimeField(auto_now_add=True)
    queued_at = models.DateTimeField(null=True, blank=True)
    processed_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'information_circulars'
        ordering = ['-meeting_date', '-meeting_year', '-discovered_at']
        indexes = [
            models.Index(fields=['company', '-meeting_date'], name='infocirc_company_meeting_idx'),
            models.Index(fields=['company', 'meeting_year'], name='infocirc_company_year_idx'),
            models.Index(fields=['status', '-discovered_at'], name='infocirc_status_idx'),
        ]

    def __str__(self):
        return f"{self.company_id} circular {self.meeting_label} ({self.status})"

    @property
    def meeting_label(self):
        """'2026 annual and special meeting', or the bare year, or 'unknown meeting'."""
        kind = dict(self.KIND_CHOICES).get(self.circular_kind, '')
        year = self.meeting_date.year if self.meeting_date else self.meeting_year
        if self.circular_kind == 'unknown':
            return f'{year} meeting' if year else 'unknown meeting'
        return f'{year} {kind.lower()}' if year else kind.lower()

    def display_title(self):
        """Canonical title written onto the Document row after processing."""
        title = f'Management Information Circular - {self.meeting_label}'
        if self.meeting_date:
            title += f' (meeting {self.meeting_date.isoformat()})'
        return title


class CircularHuntState(models.Model):
    """Per-company state of the circular hunt: where to look and when."""

    HUNT_STATUS_CHOICES = [
        ('pending', 'Pending first visit'),
        ('active', 'Active'),
        ('no_page', 'No circulars found on the site'),
        ('sedar_only', 'Site links only to SEDAR+'),
        ('disabled', 'Disabled'),
    ]

    MEETING_SOURCE_CHOICES = [
        ('', 'Unknown'),
        ('circular', 'A circular on file'),
        ('news', 'An annual meeting results release'),
        ('year_end', 'Fiscal year-end plus six months'),
        ('default', 'June (no year-end known)'),
    ]

    company = models.OneToOneField(
        Company, on_delete=models.CASCADE, related_name='circular_hunt_state'
    )
    hunt_status = models.CharField(max_length=12, choices=HUNT_STATUS_CHOICES, default='pending',
                                   db_index=True)
    # The page that last yielded circulars; fetched first on the next visit.
    circulars_url = models.URLField(max_length=2000, blank=True, default='')

    # When the company holds its annual meeting, learned from the circulars
    # read and the meeting-results releases (circular_hunter.learn_meeting_day).
    meeting_month = models.PositiveSmallIntegerField(null=True, blank=True)
    meeting_day = models.PositiveSmallIntegerField(null=True, blank=True)
    meeting_source = models.CharField(max_length=10, choices=MEETING_SOURCE_CHOICES,
                                      blank=True, default='')
    latest_meeting_date = models.DateField(null=True, blank=True)
    # The meeting the current cycle waits for, and how many cycles in a row
    # ended without its circular.
    expected_meeting_date = models.DateField(null=True, blank=True)
    misses = models.PositiveSmallIntegerField(default=0)
    # A release naming a special meeting, an arrangement or a circular
    # (circular_hunter.MEETING_TRIGGER) brings the visit forward; the
    # follow-up visits are counted from this date.
    trigger_release_date = models.DateField(null=True, blank=True)

    crawl_attempts = models.PositiveIntegerField(default=0)
    last_crawl_at = models.DateTimeField(null=True, blank=True)
    next_crawl_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_result = models.CharField(max_length=300, blank=True, default='')
    documents_found = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True, default='')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'circular_hunt_states'
        indexes = [
            models.Index(fields=['hunt_status', 'next_crawl_at'], name='circhunt_status_next_idx'),
        ]

    def __str__(self):
        return f"{self.company_id}: {self.hunt_status} next={self.next_crawl_at}"


class CircularSection(models.Model):
    """A contiguous run of chunks in a processed circular on one subject."""

    SECTION_TYPE_CHOICES = [
        ('front_matter', 'Letter / Notice of Meeting / Contents'),
        ('voting', 'Proxies, Voting Securities and Principal Holders'),
        ('business', 'Particulars of Matters to be Acted Upon'),
        ('director_nominees', 'Election of Directors'),
        ('exec_comp', 'Executive and Director Compensation'),
        ('equity_plans', 'Equity Compensation Plans'),
        ('governance', 'Corporate Governance'),
        ('audit_committee', 'Audit Committee and Auditor'),
        ('interests', 'Interests of Insiders / Indebtedness / Management Contracts'),
        ('special_business', 'Special Business'),
        ('other', 'Other'),
    ]

    circular = models.ForeignKey(
        InformationCircular, on_delete=models.CASCADE, related_name='sections'
    )
    section_type = models.CharField(max_length=20, choices=SECTION_TYPE_CHOICES, db_index=True)
    heading = models.CharField(max_length=300, blank=True, default='')
    first_chunk_index = models.IntegerField()
    last_chunk_index = models.IntegerField()
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        db_table = 'circular_sections'
        ordering = ['circular', 'order']
        indexes = [
            models.Index(fields=['circular', 'section_type'], name='circsec_circ_type_idx'),
        ]

    def __str__(self):
        return f"{self.section_type} [{self.first_chunk_index}-{self.last_chunk_index}]"


class CircularPipelineRun(models.Model):
    """One execution of the circular hunt, with resource readings."""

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
    # Whether this run created GPU jobs (a queue day) or catalogued only.
    queue_day = models.BooleanField(default=False)

    companies_selected = models.PositiveIntegerField(default=0)
    companies_crawled = models.PositiveIntegerField(default=0)
    companies_skipped_resources = models.PositiveIntegerField(default=0)
    pages_fetched = models.PositiveIntegerField(default=0)
    candidates_seen = models.PositiveIntegerField(default=0)
    documents_new = models.PositiveIntegerField(default=0)
    documents_queued = models.PositiveIntegerField(default=0)
    documents_archived = models.PositiveIntegerField(default=0)

    mem_available_min_mb = models.IntegerField(null=True, blank=True)
    mem_available_max_mb = models.IntegerField(null=True, blank=True)
    load1_max = models.FloatField(null=True, blank=True)
    memory_psi_max = models.FloatField(null=True, blank=True)
    resource_waits_seconds = models.PositiveIntegerField(default=0)

    stats = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(blank=True, default='')

    class Meta:
        db_table = 'circular_pipeline_runs'
        ordering = ['-started_at']

    def __str__(self):
        return f"circular run {self.id} {self.status} {self.started_at:%Y-%m-%d %H:%M}"

    @property
    def duration_seconds(self):
        if self.finished_at:
            return int((self.finished_at - self.started_at).total_seconds())
        return None
