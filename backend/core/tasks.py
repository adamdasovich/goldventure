"""
Background Tasks for Document Processing and News Scraping
Processes document queue jobs sequentially
"""

import os
import logging
import time
import traceback
from celery import shared_task
from celery.exceptions import Retry, SoftTimeLimitExceeded
from django.conf import settings
from django.utils import timezone
from datetime import datetime
from .models import DocumentProcessingJob, Company, NewsRelease, Document
from .trading_calendar import today_et
from .news_classification import (
    classify_release_type,
    is_material_release_type,
    VALID_RELEASE_TYPES,
)
from mcp_servers.document_processor_hybrid import HybridDocumentProcessor
from mcp_servers.egress_proxy import proxy_url_for
from mcp_servers.website_crawler import crawl_news_releases
from django.db.models import Q
from django.core.cache import cache
import asyncio

# Configure task logger
logger = logging.getLogger(__name__)


# =============================================================================
# TASK FAILURE HANDLING - Dead Letter Queue Alternative
# =============================================================================

# Lives in core/task_failures.py (2026-12-08) so a task module can import it
# without importing this one: tasks_financials did, and since the circulars
# module (which imports tasks_financials) is imported at the end of this one,
# any process that imported tasks_financials first failed on a circular
# import (apply_financial_decisions, reclassify_financial_documents).
from .task_failures import log_task_failure  # noqa: E402,F401

# =============================================================================
# CONSTANTS - Centralized configuration for consistency across tasks
# =============================================================================

# Financing detection keywords (used for flagging news releases for review)
FINANCING_KEYWORDS = [
    'private placement',
    'financing',
    'funding round',
    'capital raise',
    'bought deal',
    'equity financing',
    'debt financing',
    'flow-through',
    'warrant',
    'subscription',
    'offering'
]

# Strategic investment keywords (major miner investments in juniors)
STRATEGIC_KEYWORDS = [
    'strategic investment',
    'strategic partner',
    'equity stake',
    'strategic alliance',
    'strategic equity',
    'cornerstone investor',
]

# Major miner names to detect strategic investments
MAJOR_MINERS = [
    'barrick',
    'newmont',
    'agnico eagle',
    'franco-nevada',
    'kinross',
    'anglogold ashanti',
    'gold fields',
    'wheaton precious metals',
    'royal gold',
    'eldorado gold',
    'iamgold',
    'endeavour mining',
    'b2gold',
    'yamana gold',
]

# Combined keywords for news flagging
ALL_FINANCING_KEYWORDS = FINANCING_KEYWORDS + STRATEGIC_KEYWORDS + MAJOR_MINERS

# Technical-report detection keywords. Matched (case-insensitive) against news
# release titles to flag releases that announce NI 43-101 / PEA / PFS / DFS /
# MRE / other technical reports. The superuser then submits the report PDF URL
# from /admin/news-flags-reports and the existing docling GPU pipeline ingests it.
REPORT_KEYWORDS = [
    'ni 43-101',
    'ni43-101',
    '43-101',
    'preliminary economic assessment',
    'pea',
    'prefeasibility study',
    'pre-feasibility study',
    'pfs',
    'feasibility study',
    'definitive feasibility',
    'dfs',
    'mineral resource estimate',
    'resource estimate',
    'mre',
    'technical report',
    'scoping study',
    # Reserve disclosures. A reserve statement is always backed by a technical
    # report, and 'resource estimate' above does not catch them.
    'mineral reserve',
    'reserve estimate',
    'maiden resource',
    # Non-Canadian equivalents: JORC for ASX-listed issuers, S-K 1300 for SEC
    # filers. No historical matches for S-K 1300 in the news table yet, but US
    # filers are moving to it and the term costs nothing to watch for.
    'jorc',
    's-k 1300',
    'sk-1300',
    # Catches 'Positive Economic Assessment' etc. where 'preliminary' is absent.
    'economic assessment',
    # Resource updates headlined without the word 'estimate'. Eight in 120 days
    # were never flagged: "Silver X Increases Measured and Indicated Resources
    # 173%", "Lahontan Announces 22% Increase in Mineral Resources at Santa
    # Fe", "Canada Nickel Announces Initial Mineral Resource at Nesbitt",
    # "MITHRIL DERISKS TARGET 1 WITH 75% INDICATED RESOURCE", McFarlane,
    # Stillwater, Nord's Gowganda, Alkane. Over the year before 2026-09-28
    # these add 50 titles; the drill-results ones among them ("... Drill
    # Intercepts ... Supporting Mineral Resource Continuity") are triaged as
    # 'forward' by the hunter and never crawled.
    'mineral resource',
    'indicated resource',
    'inferred resource',
]

# Deliberately NOT in the list above: 'metallurgical'. It matches 119 titles in
# the news table, 115 of which no other keyword catches — and they are things
# like "POSITIVE METALLURGICAL TEST RESULTS", "Metallurgical Test Work
# Programme" and an acquisition of a metallurgical facility. Met results are a
# precursor to a technical report, not a technical report, so the keyword would
# have more than doubled a review queue that already stands at 218 pending and
# made it less likely the real reports get worked. 'technical report summary'
# is also absent, but only because 'technical report' already matches it — the
# word-boundary regex below stops at the space, not at the end of the phrase.


import re as _re

# Pre-compile a regex per report keyword with word boundaries so short acronyms
# like 'pea', 'mre', 'pfs', 'dfs' don't substring-match unrelated words
# (e.g. 'Peak', 'more', 'before'). Longer phrases work fine either way but the
# uniform regex keeps the logic single-path.
#
# Plurals are allowed: the trailing boundary rejected "Silvercorp Announces
# Filing of Updated Technical Reports" and "StrikePoint Gold Files Updated
# Technical Reports for its Hercules and Cuprite Projects", so neither filing
# ever reached the hunt.
def _report_keyword_pattern(kw):
    body = _re.escape(kw)
    if kw.endswith('study'):
        body = body[:-len('study')] + 'stud(?:y|ies)'
    else:
        body += 's?'
    return _re.compile(r'(?<![a-z0-9])' + body + r'(?![a-z0-9])', _re.IGNORECASE)


_REPORT_KEYWORD_PATTERNS = [(kw, _report_keyword_pattern(kw)) for kw in REPORT_KEYWORDS]


def _detect_report_keywords(title_lower: str):
    """Return list of REPORT_KEYWORDS that appear as standalone tokens in the title."""
    return [kw for kw, pat in _REPORT_KEYWORD_PATTERNS if pat.search(title_lower)]


def _maybe_flag_report(news_release_obj, company, title, url, release_date, is_new_company, cutoff_days=None):
    """
    Flag a news release as a potential technical report if its title contains
    report keywords, the release is recent, and it hasn't been dismissed under
    the report scope. Mirrors the financing-flag logic but writes to
    NewsReportFlag and uses the 'report_false_positive' dismissal scope.

    `cutoff_days` overrides the default age cutoff. Used by the backfill
    management command (e.g. 120 days) to flag historical releases.

    Since 2026-12-08 Jev's report_status answer on the release (asked in the
    one call per new release, core/release_signals.py) is read beside the
    keywords: a keyword hit Jev reads as a passing mention, an update about
    an existing study or no report at all is not flagged, and a filed or
    results headline Jev is sure of is flagged without a keyword
    (release_signals.report_flag_decision). No answer: keywords alone.
    """
    from datetime import timedelta
    from core.models import NewsReportFlag, DismissedNewsURL
    from core.release_signals import report_flag_decision

    if not release_date:
        return

    title_lower = (title or '').lower()
    detected = _detect_report_keywords(title_lower)
    should_flag, reason = report_flag_decision(detected, getattr(news_release_obj, 'jev_signals', None))
    if not should_flag:
        if detected:
            logger.info(f"  [SKIP report] {reason}: {title[:60]}")
        return
    if not detected:
        detected = [f"jev: {reason.split(' ')[1]}"]

    if cutoff_days is None:
        cutoff_days = REPORT_FLAG_DAYS_ONBOARDING if is_new_company else REPORT_FLAG_DAYS_DAILY
    # ET wall-clock date, not the server's (UTC) date: after 8 PM ET the UTC
    # date is tomorrow, which shifted the cutoff a day and skipped valid flags
    cutoff_date = timezone.localtime().date() - timedelta(days=cutoff_days)
    if release_date < cutoff_date:
        logger.info(f"  [SKIP report] Old news (not flagging): {title[:50]}... (date: {release_date})")
        return

    is_similar, _matched = DismissedNewsURL.is_similar_to_dismissed(
        company=company,
        url=url,
        title=title,
        similarity_threshold=NEWS_SIMILARITY_THRESHOLD,
        reason='report_false_positive',
        # Held to a date window: undated, a dismissed PEA-results release
        # swallowed White Gold's PEA filing 46 days later.
        release_date=release_date,
    )
    if is_similar:
        logger.info(f"  [SKIP report] Similar to previously dismissed #{_matched.id}: {title[:50]}...")
        return

    flag, created = NewsReportFlag.objects.get_or_create(
        news_release=news_release_obj,
        defaults={
            'detected_keywords': detected,
            'status': 'pending',
        }
    )
    if created:
        logger.info(f"   Flagged technical-report news: {title[:60]}...")
        logger.info(f"     Keywords: {', '.join(detected)}")


# "Not asked yet": _maybe_flag_financing then makes its own Jev call. None
# means the caller asked and Jev had no opinion, which takes the keyword path.
_ASK_JEV = object()


def _maybe_flag_financing(news_release_obj, company, title, url, release_date, is_new_company,
                          assessment=_ASK_JEV):
    """
    Flag a newly created news release for financing review.

    Every release inside the flag window is put to the Jev decision model
    (core/financing_decisions.py) with the title keyword hit as a second
    signal; `decide()` owns the threshold logic and the fallback to the
    keyword path when Jev is unavailable. Age and dismissed-similarity checks
    run first; whatever the answer, a release they stop is never flagged.
    Returns the NewsReleaseFlag, or None.

    The scrape loops pass `assessment`: the financing part of the one call
    core/release_type_decisions.py makes per new release (None when Jev had
    no opinion), so the gates decide the flag but no longer save a call.
    Callers that pass nothing (reflag_suppressed_releases) get the
    financing-only call, after the gates, exactly as before. On 25 headlines
    (2026-09-28) the shared call's is_financing differed from the
    financing-only call's by at most 0.08, and on 77 stored flags by 0.00 at
    the median.
    """
    from datetime import timedelta
    from core.models import NewsReleaseFlag, DismissedNewsURL
    from core.financing_decisions import assess, decide, flag_defaults

    if not release_date:
        return None

    title_lower = (title or '').lower()
    detected_keywords = [kw for kw in ALL_FINANCING_KEYWORDS if kw in title_lower]

    # 90 days for every company (2026-11-28). This runs only for a row just
    # stored, so nothing is flagged twice; the 7 days existing companies had
    # meant a release found late (a crawler fix reading older listing pages,
    # a 48-month history scrape) was never asked: 80 such releases since
    # March 2026, Galleon Gold's C$30M bought deal and Goldgroup's US$122M
    # placement among them.
    # Past 90 days (2026-11-29, the owner's choice): an existing company's
    # release found that late is still flagged, back to the history
    # scrape's 48 months, with a "Found late:" note and no automatic read
    # (tasks_financing.FOUND_LATE_PREFIX). A company's first scrape keeps
    # the 90 days: its backfill flags 12 months itself.
    today = timezone.localtime().date()
    cutoff_date = today - timedelta(days=NEWS_FLAG_DAYS_ONBOARDING)
    found_late = release_date < cutoff_date
    if found_late and (is_new_company or release_date < today - timedelta(days=FOUND_LATE_MAX_DAYS)):
        if detected_keywords:
            logger.info(f"  [SKIP] Old news (not flagging): {title[:50]}... (date: {release_date})")
        return None

    is_similar, _matched = DismissedNewsURL.is_similar_to_dismissed(
        company=company,
        url=url,
        title=title,
        similarity_threshold=NEWS_SIMILARITY_THRESHOLD,
        # Held to a date window: undated, dismissed titles dropped Grizzly's
        # and Perseverance's September 2026 placements ~200 days later.
        release_date=release_date,
    )
    if is_similar:
        logger.info(f"  [SKIP] Similar to previously dismissed #{_matched.id}: {title[:50]}...")
        return None

    if assessment is _ASK_JEV:
        from core.jev import company_label
        assessment = assess(title=title, company_name=company_label(company))
    should_flag, source, reason = decide(assessment, detected_keywords)
    if not should_flag:
        if detected_keywords:
            logger.info(f"  [SKIP financing] {reason}: {title[:60]}...")
        return None

    defaults = flag_defaults(assessment, detected_keywords, source)
    if found_late:
        from core.tasks_financing import FOUND_LATE_PREFIX
        defaults['review_notes'] = (
            f"{FOUND_LATE_PREFIX} stored {(today - release_date).days} days after its date "
            f"({release_date}), so it was not read automatically.")
    flag, flag_created = NewsReleaseFlag.objects.get_or_create(
        news_release=news_release_obj,
        defaults=defaults,
    )
    if not flag_created:
        return flag

    logger.info(f"   Flagged financing-related news ({source}, {reason}"
                f"{', found late' if found_late else ''}): {title[:60]}...")
    if detected_keywords:
        logger.info(f"     Keywords: {', '.join(detected_keywords)}")
    # A flag found late sends no email (the owner's choice, 2026-11-29): a
    # history scrape can bring dozens at once, and the queue shows them.
    if found_late:
        return flag
    try:
        from core.notifications import send_financing_flag_notification
        send_financing_flag_notification(flag, company, news_release_obj)
    except Exception as e:
        logger.warning(f"Notification error: {str(e)}")
    return flag

# News scraping configuration
NEWS_SCRAPE_MONTHS_ONBOARDING = 48  # Months to look back for new companies
NEWS_SCRAPE_MONTHS_DAILY = 3  # Months to look back for daily scrapes
NEWS_FLAG_DAYS_ONBOARDING = 90  # Days to flag financing news: every newly stored release, since 2026-11-28
FOUND_LATE_MAX_DAYS = 1461  # An existing company's release found later than that is flagged "found late" back to 48 months
NEWS_FLAG_DAYS_DAILY = 7  # No longer the financing flag window (see _maybe_flag_financing)

# Technical-report flag windows, kept separate from the financing ones above.
# A financing decays — a placement announced eight months ago is not news, and
# the 7-day daily cutoff is right for it. A technical report does not: a 2023
# NI 43-101 is still the current technical report for its project and still the
# document the mining assistant needs to answer questions about it. Reusing the
# financing cutoffs is why 410 of the 632 keyword-matching releases in the news
# table carry no flag.
#
# These only ever apply to newly-created NewsRelease rows — _maybe_flag_report()
# is called inside `if created:` at both scrape sites — so a wider window means
# an older release found for the first time still gets flagged. It does not
# re-flag anything already in the table.
REPORT_FLAG_DAYS_ONBOARDING = 1460  # 48 months, matching NEWS_SCRAPE_MONTHS_ONBOARDING
REPORT_FLAG_DAYS_DAILY = 365  # Existing companies: a year of technical history
NEWS_SIMILARITY_THRESHOLD = 0.85  # Threshold for detecting duplicate news


def process_general_document(document_url: str, document_type: str,
                            company_name: str, processor: HybridDocumentProcessor) -> dict:
    """
    Process general documents (presentations, fact sheets, etc.) using Docling.
    Extracts text and stores it in RAG for chatbot access.

    Args:
        document_url: URL to the PDF document
        document_type: Type of document (presentation, fact_sheet, etc.)
        company_name: Name of the company
        processor: HybridDocumentProcessor instance

    Returns:
        dict with success status and processing stats
    """
    try:
        # Find company
        company = Company.objects.filter(
            Company.identity_q(company_name)
        ).first() if company_name else None

        if not company:
            return {"error": f"Company '{company_name}' not found"}

        # Download and process with Docling
        pdf_path = processor._download_pdf(document_url)
        docling_data = processor._process_with_docling(pdf_path)
        pdf_path.unlink()

        # Create document record
        doc_title_map = {
            'presentation': 'Corporate Presentation',
            'fact_sheet': 'Fact Sheet',
            'news_release': 'News Release',
            'financial_statement': 'Financial Statement',
            'pea': 'Preliminary Economic Assessment',
        }

        # Read the publication date out of the document itself. Stamping
        # datetime.now() here made every document look simultaneous, which
        # collapsed Resource Growth's timeline and left Grade Ranker unable to
        # tell which estimate superseded which. The titles assigned below are
        # generic ("Corporate Presentation"), so the text is the only source —
        # and it is already in hand. None is recorded when it cannot be read;
        # unknown beats a plausible lie.
        from core.document_dates import parse_date_from_body
        parsed_date, _how = parse_date_from_body(docling_data.get('text', ''))

        document = Document.objects.create(
            company=company,
            title=doc_title_map.get(document_type, 'Document'),
            document_type=document_type,
            document_date=parsed_date,
            file_url=document_url,
            description=f"Auto-processed on {datetime.now().strftime('%Y-%m-%d')}"
        )

        # Store document chunks for RAG/semantic search
        chunks_stored = 0
        try:
            from mcp_servers.rag_utils import RAGManager
            rag_manager = RAGManager()
            full_text = docling_data['text']
            chunks_stored = rag_manager.store_document_chunks(document, full_text)
            logger.info(f"Stored {chunks_stored} chunks for semantic search")
        except Exception as e:
            logger.error(f"Error storing document chunks for RAG: {str(e)}")

        return {
            "success": True,
            "method": "Docling extraction + RAG storage",
            "document_id": document.id,
            "company": company.name,
            "processing_stats": {
                "pages_processed": docling_data.get('page_count', 0),
                "tables_extracted": len(docling_data.get('tables', [])),
                "document_chunks_stored": chunks_stored
            },
            "message": f"{document_type} processed successfully"
        }

    except Exception as e:
        return {"error": f"Document processing failed: {str(e)}"}


def process_document_queue():
    """
    Process all pending document jobs in queue
    Runs sequentially to avoid overloading resources
    """
    pending_jobs = DocumentProcessingJob.objects.filter(status='pending').order_by('created_at')

    logger.info(f"Found {pending_jobs.count()} pending jobs to process")

    for job in pending_jobs:
        process_single_job(job)


def process_single_job(job: DocumentProcessingJob):
    """Process a single document processing job"""

    # Mark as processing
    job.status = 'processing'
    job.started_at = timezone.now()
    job.progress_message = "Starting document processing..."
    job.save()

    try:
        # Initialize processor
        processor = HybridDocumentProcessor()

        # Update progress
        job.progress_message = "Downloading PDF..."
        job.save()

        # Determine company and project names
        company_name = job.company_name if job.company_name else None
        project_name = job.project_name if job.project_name else None

        # Process based on document type
        if job.document_type == 'ni43101':
            job.progress_message = "Processing NI 43-101 report (this may take 30-90 minutes)..."
            job.save()

            result = processor._process_ni43101_hybrid(
                document_url=job.url,
                company_name=company_name,
                project_name=project_name
            )

        elif job.document_type == 'pea':
            # PEA reports use the same hybrid processor as NI 43-101 (they contain economic data)
            job.progress_message = "Processing PEA report (this may take 30-90 minutes)..."
            job.save()

            result = processor._process_ni43101_hybrid(
                document_url=job.url,
                company_name=company_name,
                project_name=project_name
            )

        elif job.document_type in ['presentation', 'fact_sheet', 'news_release', 'financial_statement']:
            # Process all general documents (presentations, fact sheets, news releases, financial statements)
            # These documents are processed with Docling extraction and stored in RAG for chatbot queries
            job.progress_message = f"Processing {job.get_document_type_display()}..."
            job.save()

            result = process_general_document(
                document_url=job.url,
                document_type=job.document_type,
                company_name=company_name,
                processor=processor
            )

        else:
            # For other/unknown document types, use basic processing
            job.progress_message = f"Processing {job.get_document_type_display()}..."
            job.save()

            # Fall back to general processing
            result = process_general_document(
                document_url=job.url,
                document_type=job.document_type,
                company_name=company_name,
                processor=processor
            )

        # Check result
        if result.get('success'):
            # Update job with success
            job.status = 'completed'
            job.progress_message = "Processing completed successfully"
            job.document_id = result.get('document_id')
            job.resources_created = result.get('processing_stats', {}).get('resources_stored', 0)
            job.chunks_created = result.get('processing_stats', {}).get('document_chunks_stored', 0)
            job.completed_at = timezone.now()

            # Calculate processing time
            if job.started_at:
                duration = (job.completed_at - job.started_at).total_seconds()
                job.processing_time_seconds = int(duration)

            job.save()

            logger.info(f" Job {job.id} completed successfully")
            logger.info(f"  - Document ID: {job.document_id}")
            logger.info(f"  - Resources created: {job.resources_created}")
            logger.info(f"  - Chunks created: {job.chunks_created}")
            logger.info(f"  - Processing time: {job.duration_display}")

            # Send email notification for NI 43-101 reports
            if job.document_type == 'ni43101' and job.document_id:
                try:
                    from core.notifications import send_ni43101_discovery_notification
                    document = Document.objects.get(id=job.document_id)
                    if document.company:
                        send_ni43101_discovery_notification(document, document.company)
                except Exception as e:
                    logger.warning(f"Failed to send NI 43-101 notification: {str(e)}")

        else:
            # Processing failed
            error_msg = result.get('error', 'Unknown error occurred')
            job.status = 'failed'
            job.error_message = error_msg
            job.completed_at = timezone.now()

            if job.started_at:
                duration = (job.completed_at - job.started_at).total_seconds()
                job.processing_time_seconds = int(duration)

            job.save()

            logger.error(f"Job {job.id} failed: {error_msg}")

    except Exception as e:
        # Handle unexpected errors
        job.status = 'failed'
        job.error_message = f"Unexpected error: {str(e)}"
        job.completed_at = timezone.now()

        if job.started_at:
            duration = (job.completed_at - job.started_at).total_seconds()
            job.processing_time_seconds = int(duration)

        job.save()

        logger.exception(f"Job {job.id} failed with exception: {str(e)}")


def _storable_scrape_item(url: str, title: str):
    """(url, title) as the release table can hold them, or ('', title) for an
    item that cannot be stored. NewsRelease.url is 500 characters: one longer URL (Yukon Metals' URL-encoded PDF names,
    2026-11-24) failed the whole company's insert with DataError, the task
    retried three times and stored nothing, every run. A cut URL would be a
    dead link, so the item is skipped; a long headline is cut to fit."""
    if len(url) > NewsRelease._meta.get_field('url').max_length:
        logger.warning(f"  [TOO LONG] URL of {len(url)} characters not stored: {url[:120]}")
        return '', title
    return url, title[:NewsRelease._meta.get_field('title').max_length]


@shared_task(bind=True, max_retries=3, retry_backoff=True, retry_backoff_max=600, retry_jitter=True, time_limit=1800, soft_time_limit=1740, on_failure=log_task_failure)
def scrape_company_news_task(self, company_id):
    """
    Background task to scrape news releases for a company.

    Args:
        company_id (int): ID of the company to scrape news for

    Returns:
        dict: Status information about the scraping operation
    """
    try:
        # Get the company
        company = Company.objects.get(id=company_id)

        if not company.website:
            return {
                'status': 'error',
                'message': f'Company {company.name} has no website configured',
                'news_count': 0
            }

        # Run the async crawler in a new event loop
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        try:
            news_releases, successful_url = loop.run_until_complete(
                crawl_news_releases(
                    url=company.website,
                    months=NEWS_SCRAPE_MONTHS_ONBOARDING,  # Use constant for consistency
                    max_depth=2,
                    custom_news_url=company.news_url if company.news_url else None,
                    # The page the daily crawl reads: its older pages are
                    # the company's history (only 20 of the 132 listings
                    # that link to older pages had news_url set, 2026-11-23).
                    # `thorough` keeps it from ending the sweep early unless
                    # it is current and those pages were read.
                    cached_news_url=company.last_working_news_url if company.last_working_news_url else None,
                    thorough=True,
                    proxy_url=proxy_url_for(company, 'news crawl'),
                )
            )
        finally:
            loop.close()

        # Cache the successful URL for future scrapes (major performance optimization)
        if successful_url and successful_url != company.last_working_news_url:
            company.last_working_news_url = successful_url
            company.save(update_fields=['last_working_news_url'])
            logger.info(f"  [ONBOARDING] Cached successful URL: {successful_url}")

        # Process and save news releases
        created_count = 0
        updated_count = 0

        # Check if this is a new company being onboarded (no existing NewsRelease records)
        # For new companies: use 90-day rule (3 months) to show recent financing history
        # For existing companies: use 7-day rule to avoid re-flagging old news daily
        # Use .exists() instead of .count() == 0 for better performance
        is_new_company = not NewsRelease.objects.filter(company=company).exists()
        if is_new_company:
            logger.info(f"  [ONBOARDING] New company detected - will flag financing from last 90 days")

        # Link each new release to the project its title names. Only the
        # manual crawl_news path did this, so 1 of the 113 releases stored
        # 2026-09-22..28 had a project and the weekly report's drill board
        # lost its project labels. Summary-only mentions are picked up later
        # by `manage.py link_release_projects`.
        from functools import partial
        from core.models import Project, NewsReleaseFlag, NewsReportFlag
        from core.project_linking import match_project
        from core.jev import company_label
        from core.release_type_decisions import JevBudget, classify_created_release
        from core.news_language import is_not_english_title
        jev_budget = JevBudget()
        company_projects = list(
            Project.objects.filter(company=company, is_active=True).values_list('id', 'name')
        )
        # Flagged releases keep the headline their reviewer saw; see
        # upsert_from_scrape's keep_ids.
        flagged_ids = set(NewsReleaseFlag.objects.filter(news_release__company=company)
                          .values_list('news_release_id', flat=True))
        flagged_ids |= set(NewsReportFlag.objects.filter(news_release__company=company)
                           .values_list('news_release_id', flat=True))

        # A compromised website's posts are not the company's releases
        # (core/news_guard.py): what is out of character for this company
        # is held for a person to see, not stored.
        from core.news_guard import guard as guard_news
        news_releases = guard_news(company, news_releases)

        for news in news_releases:
            title = news.get('title', '').strip()
            url = news.get('url', '').strip()
            date_str = news.get('date')
            doc_type = news.get('document_type')
            # The platform is English: a bilingual site's French twin of a
            # release is not stored (core/news_language.py).
            if is_not_english_title(title):
                logger.info(f"  [FRENCH] not stored: {title[:70]}")
                continue
            crawler_type = doc_type if doc_type in VALID_RELEASE_TYPES else None
            keyword_type = classify_release_type(title, company.name)
            # Stored on create; a created row is then retyped by Jev below.
            release_type = crawler_type or keyword_type
            # is_material flags genuine catalyst events (drilling, resources,
            # studies, financings, M&A).
            is_material = is_material_release_type(release_type)

            # Parse date
            if date_str:
                try:
                    release_date = datetime.strptime(date_str, '%Y-%m-%d').date()
                except (ValueError, TypeError):
                    release_date = None
            else:
                release_date = None

            # Skip if no URL
            if not url:
                continue
            url, title = _storable_scrape_item(url, title)
            if not url:
                continue

            # If no date provided, use today's date as fallback
            if not release_date:
                continue  # Skip entries without valid dates

            # Create or update news release (using URL as unique identifier)
            # SECURITY: Use update_or_create to prevent TOCTOU race condition
            obj, created = NewsRelease.upsert_from_scrape(
                company=company,
                url=url,
                # NOT summary or full_text. upsert_from_scrape applies every
                # default to an existing row, so listing them here reset both
                # columns on every release the daily scrape re-saw: 938 AI
                # summaries and ~3,600 stored bodies were wiped on 2026-09-15
                # alone, and it is why full_text read as "never populated"
                # for months. Both columns default to '' on create anyway.
                defaults={
                    'title': title,
                },
                # Set once, when the row is created. Re-applying them on every
                # re-seen release undid reclassifications and re-dated rows
                # whose listing shows today's date; see upsert_from_scrape.
                create_defaults={
                    'release_type': release_type,
                    'release_date': release_date,
                    'is_material': is_material,
                    # company_name is what stops a project named after its
                    # company ("Gunnison Project" at Gunnison Copper) from
                    # being linked to every release that names the company.
                    # A callable: run only if the row is created.
                    'project_id': partial(match_project, company_projects, title,
                                          company_name=company.name, release_type=release_type),
                },
                keep_ids=flagged_ids,
            )
            if created:
                # The body, the moment the row exists (core/news_bodies.py).
                from core.tasks_news_bodies import enqueue_body_fetch
                enqueue_body_fetch(obj.id)

            # No CompanyNews copy: that table is retired (2026-11-26). Nothing
            # read it, and the news embedder chunked both, so 9,935 releases
            # were embedded twice.

            # PDF news releases are NOT queued to the GPU any more.
            #
            # This used to create a DocumentProcessingJob(document_type=
            # 'news_release') for any news URL ending in .pdf, because
            # NewsContentProcessor._fetch_content_from_url() refused PDFs
            # outright — so Docling on a GPU droplet was the only way to read
            # one. That produced 2,532 GPU jobs and left 15,163 news chunks in
            # document_chunks: 30% of the technical-document collection was news
            # releases, diluting NI 43-101 and PEA retrieval and costing
            # ~$1.57/hr of droplet time for content the news pipeline already
            # covers for free.
            #
            # The news processor now reads a PDF's text layer directly, so this
            # content reaches news_chunks through embed_recent_news_for_rag_task
            # like every other news item. A news release is a few pages of
            # digitally generated text; it never needed a GPU.
            #
            # Technical reports are unaffected — they are queued deliberately by
            # the report hunter and the flag-review page, not from here.

            if created:
                created_count += 1

                # RELEASE TYPE: one Jev call per new release, whatever its
                # date, asking the release type and the financing questions
                # together (core/release_type_decisions.py). Jev unavailable
                # leaves the keyword type stored above. An unexpected error
                # here lets the financing flagger make its own call, as before.
                financing_assessment = _ASK_JEV
                try:
                    ask_jev = jev_budget.allow()
                    release_assessment = classify_created_release(obj, company_label(company), keyword_type, crawler_type,
                                                                  ask_jev=ask_jev, budget=jev_budget)
                    # Past the budget, or with Jev unavailable, nothing was
                    # asked, so the financing flagger keeps its own call
                    # (after its window and dismissal gates, so only a few
                    # releases ever reach it). The budget is charged inside
                    # classify_created_release, only for a call made.
                    if ask_jev:
                        financing_assessment = release_assessment.financing if release_assessment else None
                except Exception as e:
                    if type(e).__name__ == 'SoftTimeLimitExceeded':
                        raise
                    logger.warning(f"Release-type classification error for {title[:50]}: {e}")

                # TECHNICAL-REPORT DETECTION: flag releases that mention
                # NI 43-101, PEA, PFS, DFS, MRE, etc. Runs independently of
                # financing detection — a single release may produce both flags.
                try:
                    _maybe_flag_report(
                        news_release_obj=obj,
                        company=company,
                        title=title,
                        url=url,
                        release_date=release_date,
                        is_new_company=is_new_company,
                    )
                except Exception as e:
                    logger.warning(f"Report-flag detection error for {title[:50]}: {e}")

                # FINANCING DETECTION: Jev decision model + title keywords,
                # see _maybe_flag_financing / core/financing_decisions.py
                try:
                    _maybe_flag_financing(
                        news_release_obj=obj,
                        company=company,
                        title=title,
                        url=url,
                        release_date=release_date,
                        is_new_company=is_new_company,
                        assessment=financing_assessment,
                    )
                except Exception as e:
                    logger.warning(f"Financing-flag detection error for {title[:50]}: {e}")

            else:
                updated_count += 1

        # Auto-process news content into vector database for semantic search
        # SIGSEGV-SAFE: Using subprocess isolation to protect against ChromaDB Rust binding crashes
        # See: https://github.com/chroma-core/chroma/issues/4365 - tokio-runtime segfaults
        # The subprocess isolation ensures SIGSEGV crashes don't kill the Celery worker
        if created_count > 0 and is_new_company:
            try:
                from core.chromadb_isolated import process_company_news_isolated

                logger.info(f"  Processing news into ChromaDB (subprocess-isolated)...")
                process_result = process_company_news_isolated(
                    company_name=company.name,
                    company_id=company.id,
                    limit=created_count + 5,
                    timeout=120  # 2 minute timeout per company
                )

                if process_result.get('success'):
                    inner_result = process_result.get('result', {})
                    chunks_created = inner_result.get('chunks_created', 0)
                    items_processed = inner_result.get('news_items_processed', 0)
                    logger.info(f"  ChromaDB: Processed {items_processed} news items into {chunks_created} searchable chunks")
                elif process_result.get('crash'):
                    # Subprocess crashed (SIGSEGV) but we survived
                    logger.warning(f"  ChromaDB: Subprocess crashed ({process_result.get('error', 'unknown')}), but worker survived")
                elif process_result.get('timeout'):
                    logger.warning(f"  ChromaDB: Processing timed out, skipping")
                else:
                    logger.warning(f"  ChromaDB: Processing failed: {process_result.get('error', 'unknown')}")
            except Exception as e:
                logger.warning(f"  Warning: News content processing failed: {str(e)}")
                # Don't fail the whole task if content processing fails

        return {
            'status': 'success',
            'company': company.name,
            'news_count': len(news_releases),
            'created': created_count,
            'updated': updated_count,
            'message': f'Successfully scraped {len(news_releases)} news releases for {company.name}'
        }

    except Company.DoesNotExist:
        return {
            'status': 'error',
            'message': f'Company with ID {company_id} not found',
            'news_count': 0
        }

    except SoftTimeLimitExceeded:
        # Out of time is not a transient fault: three backoff retries of a
        # 30-minute crawl were re-running the same site (audit 2026-10-24).
        logger.error(f"[NEWS] Company {company_id}: soft time limit reached; not retried")
        return {
            'status': 'timeout',
            'message': 'News scrape exceeded its time limit',
            'news_count': 0
        }

    except Exception as e:
        # Logged first: the retry alone left no trace, and Yukon Metals' news
        # scrape failed the same way on every attempt unseen (2026-11-24).
        logger.exception(f"[NEWS SCRAPE] company {company_id} failed, retrying: {e}")
        # Retry on failure with exponential backoff (handled by retry_backoff=True)
        self.retry(exc=e)

        return {
            'status': 'error',
            'message': f'Error scraping news: {str(e)}',
            'news_count': 0
        }


@shared_task(bind=True, max_retries=3, retry_backoff=True, retry_backoff_max=600, retry_jitter=True, time_limit=300, soft_time_limit=280, on_failure=log_task_failure)
def scrape_metals_prices_task(self):
    """
    Scheduled task to scrape precious metals prices from Kitco.
    Runs twice daily (e.g., 9 AM and 4 PM ET).

    Returns:
        dict: Status information about the scraping operation
    """
    try:
        from mcp_servers.kitco_scraper import scrape_and_save_metals_prices

        result = scrape_and_save_metals_prices()

        if result['success']:
            logger.info(f"Successfully scraped {result['scraped']} metals prices from Kitco")
            if result.get('missing'):
                # A row the parser could not reconcile is dropped, never
                # stored as a 0.00 change: say which metals have no price
                # this run so the break is visible without reading the DB.
                logger.warning(
                    f"Metals scrape: {len(result['missing'])} metal(s) missing from Kitco this run, "
                    f"dropped as absent or misread: {', '.join(result['missing'])}"
                )
            return result
        else:
            logger.error(f"Metals scrape failed: {result.get('error', 'Unknown error')}")
            # Retry on failure
            raise Exception(result.get('error', 'Scraping failed'))

    except Exception as e:
        logger.error(f"Error in metals scraping task: {str(e)}")
        self.retry(exc=e)  # Retry with exponential backoff

        return {
            'success': False,
            'error': str(e)
        }


@shared_task(bind=True, max_retries=3, retry_backoff=True, retry_backoff_max=600, retry_jitter=True, time_limit=300, soft_time_limit=280, on_failure=log_task_failure)
def fetch_base_metals_prices_task(self):
    """
    Scheduled task to fetch base / critical metals prices not covered by Kitco.

    Fetches daily copper (CU) from Yahoo Finance, plus Uranium, Cobalt
    Hydroxide and Lithium from Trading Economics. Runs once per weekday.

    A failure in one source does not block the other.

    Returns:
        dict: Status information about the fetch operation
    """
    try:
        from mcp_servers.base_metals_scraper import (
            fetch_daily_copper, fetch_daily_nickel, fetch_daily_tradingeconomics_metals,
        )

        copper_result = fetch_daily_copper()
        te_result = fetch_daily_tradingeconomics_metals()
        # Nickel from Westmetall since 2026-12-06 (Trading Economics is behind a bot challenge).
        nickel_result = fetch_daily_nickel()
        if nickel_result.get('success'):
            if nickel_result['saved']:
                logger.info(f"Nickel: stored {len(nickel_result['saved'])} LME settlement(s)")
        else:
            logger.error(f"Nickel fetch failed: {nickel_result.get('error', 'Unknown error')}")

        if copper_result.get('success'):
            logger.info(f"Stored daily copper price: ${copper_result['price']}/lb "
                        f"({copper_result['date']})")
        else:
            logger.error(f"Copper fetch failed: {copper_result.get('error', 'Unknown error')}")

        if te_result.get('success'):
            logger.info(f"Trading Economics: stored {len(te_result['saved'])} metals")
        else:
            logger.error(f"Trading Economics fetch failed: {te_result.get('error', 'Unknown error')}")
        for err in te_result.get('errors', []):
            logger.warning(f"Trading Economics: {err}")

        # A metal whose newest price is old is named once a week (core/metal_staleness.py).
        from core.metal_staleness import alert_stale_metals
        alert_stale_metals()

        # Retry only if the sources all failed (likely a transient network issue).
        if (not copper_result.get('success') and not te_result.get('success')
                and not nickel_result.get('success')):
            raise Exception('All base-metal sources failed')

        return {'success': True, 'copper': copper_result, 'trading_economics': te_result,
                'nickel': nickel_result}

    except Exception as e:
        logger.error(f"Error in base metals fetch task: {str(e)}")
        self.retry(exc=e)

        return {
            'success': False,
            'error': str(e)
        }


@shared_task(bind=True, max_retries=3, retry_backoff=True, retry_backoff_max=600, retry_jitter=True, time_limit=600, soft_time_limit=580, on_failure=log_task_failure)
def fetch_stock_prices_task(self):
    """
    Scheduled task to fetch and store daily stock prices for all companies.
    Runs weekdays after market close (4:30 PM ET / 21:30 UTC).

    Primary source: Stockwatch.com (for Canadian exchanges)
    Fallback: Alpha Vantage API

    Returns:
        dict: Status information about the scraping operation
    """
    try:
        from mcp_servers.stock_price_scraper import fetch_and_save_stock_prices

        result = fetch_and_save_stock_prices()
        if result.get('locked'):
            # The fetch that holds the lock calculates the indexes when it
            # finishes; a second calculation here would run on its half. A
            # lock a killed fetch left behind (SIGKILL at the time limit, a
            # worker restart mid-batch) expires in 15 min, so retry rather
            # than give the day up: this is the acks-late redelivery path.
            # Four tries five minutes apart outlast the lock's 15-minute TTL.
            logger.warning('Stock price fetch skipped: another fetch is running; retrying in 5 min')
            raise self.retry(countdown=300, max_retries=4)

        # A missing quote is only counted as 'skipped' above, which is how
        # 26 public companies sat on frozen prices for up to six months
        # (2026-09-28 sweep). Report them after every fetch. Kept out of the
        # retry path: a failed check must not re-run the whole fetch.
        try:
            from mcp_servers.stock_price_scraper import check_price_feed
            result['price_feed_check'] = check_price_feed()
        except Exception as exc:
            logger.error(f"Stale-price check failed: {exc}")

        # The JMI indexes are computed from these closes; chained here, not
        # on a fixed clock, so a day is never calculated from half a fetch
        # (core/tasks_indexes.py).
        try:
            from .tasks_indexes import calculate_indexes_task
            calculate_indexes_task.delay()
        except Exception as exc:
            logger.error(f"Index calculation dispatch failed: {exc}")

        if result['success']:
            logger.info(f"Successfully fetched {result['successful']} stock prices")
            logger.info(f"Failed: {result['failed']}, Skipped: {result['skipped']}")
            return result
        else:
            # Partial success - some companies had errors
            logger.info(f"Stock price fetch completed with errors:")
            logger.info(f"Successful: {result['successful']}, Failed: {result['failed']}")
            if result['errors']:
                for error in result['errors'][:5]:  # Show first 5 errors
                    logger.info(f"  - {error}")
            return result

    except Retry:
        # The lock retry above: Celery's Retry is an Exception, and the
        # handler below would schedule a second retry on top of it.
        raise
    except Exception as e:
        logger.error(f"Error in stock price fetching task: {str(e)}")
        self.retry(exc=e)  # Retry with exponential backoff

        return {
            'success': False,
            'error': str(e)
        }


# 2 h, not 1: the nightly chain visits 20 companies (chain_discovery_limit in
# CELERY_BEAT_SCHEDULE) at 2-3 min each, and a run of slow sites at the old
# 1 h limit would have been killed mid-batch with no rotation stamps written
# for the companies it had not reached.
@shared_task(bind=True, time_limit=7200, soft_time_limit=7140, on_failure=log_task_failure)
def auto_discover_and_process_documents_task(self, company_ids=None, document_types=None,
                                             limit=None, dry_run=False):
    """
    Crawl company websites for technical documents and queue the credible ones.

    Rotation: companies are visited least-recently-first via
    Company.last_discovered_at, which is stamped after every visit — including
    failed crawls, so a broken site cannot pin the head of the rotation.

    Gate: a discovered document only becomes a DocumentProcessingJob if it
    passes check_discovered_document() — it must not read as an announcement,
    presentation or financial statement, and it must have a confirmed
    Content-Length at or above the report-size floor. Discovery has no news
    release to score against, so these are the two structural checks that
    transfer from the hunter; everything refused is logged with its reason.

    Jobs are left pending for the GPU orchestrator. This task used to end by
    calling process_document_queue(), which runs Docling in-process on the
    Celery worker — the exact thing CLAUDE.md forbids (the workers hold
    850M-2400M memory caps, a 300-page NI 43-101 does not fit) — while also
    racing the GPU worker for the same rows without its row locking.

    Args:
        company_ids: explicit companies, bypassing the rotation.
        document_types: optional pre-filter on crawler-emitted types.
        limit: companies per run.
        dry_run: crawl and report what would be queued, but write nothing —
            no jobs, no rotation stamps.
    """
    try:
        from core.models import Company
        from mcp_servers.website_crawler import crawl_company_website
        from mcp_servers.report_hunter import check_discovered_document
        
        # Get companies to process
        if company_ids:
            companies = Company.objects.filter(id__in=company_ids, website__isnull=False).exclude(website='')
        else:
            # Least-recently-visited first, never-visited before that. The old
            # selection sliced [:limit] off default ordering, which meant the
            # weekly run crawled the same 25 companies every Sunday and
            # coverage never advanced past them.
            from django.db.models import F
            # Live companies only (2026-10-24): the rotation was crawling
            # soft-deleted, inactive and unapproved rows. Same filter as
            # tasks_financials.huntable_companies, plus approval.
            companies = Company.objects.filter(
                website__isnull=False, is_active=True, is_deleted=False,
                approval_status='approved',
            ).exclude(website='').order_by(
                F('last_discovered_at').asc(nulls_first=True), 'id'
            )

        if limit:
            companies = companies[:limit]

        companies = list(companies)
        
        if not companies:
            return {
                'status': 'warning',
                'message': 'No companies with websites found to process',
                'total_discovered': 0,
                'jobs_created': 0
            }
        
        # Track statistics
        total_discovered = 0
        total_jobs_created = 0
        total_gated = 0
        total_previously_cancelled = 0
        held_for_review = []
        companies_processed = 0

        logger.info(f"Auto-discovery task: Processing {len(companies)} companies")
        
        for company in companies:
            try:
                logger.info(f"Crawling {company.name}...")
                
                # Discover documents
                documents = asyncio.run(crawl_company_website(company.website, max_depth=2))

                if not documents:
                    logger.info(f"  No documents discovered for {company.name}")
                    continue

                # Filter by document type if specified
                if document_types:
                    documents = [d for d in documents if d['document_type'] in document_types]

                # IMPORTANT: Filter to only important recent documents
                # Keep: the newest technical report of each subtype
                discovered_count = len(documents)
                # dedupe key -> every candidate of that subtype, newest first
                candidates = {}
                deck_candidates = []

                # Technical report types, in the canonical job vocabulary that
                # crawl_company_website() now guarantees. This list previously
                # read ['ni_43_101', 'pea', 'feasibility_study', 'resource_estimate'],
                # which no crawler emitted after canonicalization and which the
                # main crawler never emitted at all — so 'ni43101' documents
                # matched no branch below, fell off the end of the loop and were
                # dropped without ever being queued.
                priority_types = ['ni43101', 'pea']

                # Newest first. Technical-page documents carry no 'date', so
                # this sort was a no-op for them and crawl order decided which
                # report of a subtype came first; fall back to the newest year
                # in the name or upload path ('/uploads/2026/06/...'). The host
                # is left out: buckets carry their setup year
                # ('wp-sitkagold-2024.s3...'), and with the walk below
                # stopping at an oversized newest, a host year could put an
                # older file first and hold back the real newest.
                def _recency(d):
                    if d.get('date'):
                        return str(d['date'])
                    path = _re.sub(r'^[a-z][a-z0-9+.-]*://[^/?#]*', '', d.get('url', ''),
                                   flags=_re.IGNORECASE)
                    years = _re.findall(r'(?<!\d)(?:19|20)\d{2}(?!\d)',
                                        f"{d.get('title', '')} {path}")
                    return max(years) if years else '0000'

                documents.sort(key=_recency, reverse=True)

                for doc in documents:
                    doc_type = doc.get('document_type', 'other')

                    # Technical reports: every candidate is kept, grouped by
                    # distinct subtype (a company can publish an NI 43-101, a
                    # feasibility study and an MRE that all canonicalize to
                    # 'ni43101'). The first one per subtype that is on file or
                    # passes the gate wins, below. Deduplicating here, before
                    # the gate, let a refused figure take the subtype's slot
                    # and hide the report behind it until the next visit
                    # ~8 weeks later.
                    if doc_type in priority_types:
                        dedupe_key = doc.get('document_subtype') or doc_type
                        candidates.setdefault(dedupe_key, []).append(doc)

                    # Decks and fact sheets never pass the report gate
                    # ('presentation' is in its negative pattern: ~150 of the
                    # 198 refusals logged 2026-09-14..27). Since 2026-11-30
                    # they go to the deck refresh below instead of being
                    # dropped (core/company_decks.py): the newest of each,
                    # against the copy on file.
                    elif doc_type in ('presentation', 'fact_sheet'):
                        deck_candidates.append(doc)

                    # Skip old financial statements, news releases (handled separately), and 'other' types
                    elif doc_type in ['financial_statement', 'news_release', 'other']:
                        continue

                    # Never drop silently. An unrecognized type reaching this
                    # branch means the crawler vocabulary and this filter have
                    # drifted apart again, which is the failure that hid the
                    # 'ni43101' drop for as long as it did.
                    else:
                        logger.warning(
                            f"    [DROP] Unhandled document_type {doc_type!r} for "
                            f"{company.name}: {doc.get('title', 'No title')[:50]}"
                        )

                candidate_count = sum(len(group) for group in candidates.values())
                for dedupe_key, group in candidates.items():
                    logger.info(
                        f"    [KEEP] {dedupe_key} ({group[0]['document_type']}): "
                        f"{group[0].get('title', 'No title')[:50]}"
                        + (f" (+{len(group) - 1} behind it)" if len(group) > 1 else '')
                    )
                logger.info(
                    f"  Filtered to {candidate_count} technical candidates in "
                    f"{len(candidates)} subtypes (from {discovered_count} discovered; "
                    f"{len(deck_candidates)} decks and fact sheets to the deck refresh)"
                )
                total_discovered += candidate_count

                from mcp_servers.report_hunter import (
                    OVERSIZE_PREFIX, REVIEW_PREFIX, canonical_document_url,
                )

                # Candidates tried per subtype. Each untried one costs at most
                # a DB check and a HEAD (12 s timeout), and the task's 2 h
                # budget covers 20 companies.
                max_tries_per_subtype = 10

                # Create processing jobs (skip existing)
                jobs_created = 0
                for dedupe_key, group in candidates.items():
                    for tried, doc in enumerate(group):
                        if tried >= max_tries_per_subtype:
                            logger.info(f"    [STOP] {dedupe_key}: {len(group) - tried} "
                                        f"further candidates not tried")
                            break
                        title = doc.get('title', 'No title')[:80]

                        # Canonical identity: cache-buster params change per
                        # page render, so raw-URL keys ingested the same PDF
                        # repeatedly.
                        doc_url = canonical_document_url(doc['url'])
                        url_forms = [doc_url, doc['url']]

                        # Already on file (either URL form — historical rows
                        # carry raw URLs): this subtype's newest is covered.
                        if Document.objects.filter(company=company,
                                                   file_url__in=url_forms).exists():
                            break

                        # Already through the queue. A cancelled job means a
                        # person or the morning audit rejected this file, and
                        # it never re-queues; that used to be invisible
                        # (get_or_create simply returned the old row), so a
                        # wrong revert was permanent without a trace. Say so,
                        # and let the next candidate of the subtype be tried.
                        prior = DocumentProcessingJob.objects.filter(
                            url__in=url_forms).order_by('-created_at').first()
                        if prior is not None:
                            if prior.status in ('cancelled', 'failed'):
                                logger.info(
                                    f"    [SKIP-{prior.status.upper()}] job {prior.id}: "
                                    f"{(prior.error_message or 'no reason recorded')[:200]} "
                                    f"({doc['url']})"
                                )
                            if prior.status == 'cancelled':
                                total_previously_cancelled += 1
                                continue
                            break

                        # Structural gate before anything reaches the GPU.
                        # Discovery has no announcement to score against, so
                        # the anchored hunter scoring cannot apply — but the
                        # checks that caught every wrong auto-queue do. Plain
                        # refusals and documents held for review are both
                        # logged with the full URL and the page linking it.
                        doc_text = f"{doc.get('title', '')} {doc.get('link_text', '')}"
                        ok, reason = check_discovered_document(doc_url, doc_text,
                                                               company.website)
                        if not ok:
                            total_gated += 1
                            source_page = doc.get('source_page') or 'unknown page'
                            if reason.startswith(REVIEW_PREFIX):
                                held_for_review.append({
                                    'company': company.name,
                                    'url': doc['url'],
                                    'title': title,
                                    'reason': reason[len(REVIEW_PREFIX):],
                                    'source_page': source_page,
                                })
                                logger.warning(f"    [REVIEW] {reason}: {title} "
                                               f"({doc['url']}) linked from {source_page}")
                            else:
                                logger.info(f"    [GATED] {reason}: {title} "
                                            f"({doc['url']}) linked from {source_page}")
                            # An oversized file is this subtype's newest (the
                            # walk is newest first): stop here rather than
                            # queue the older, superseded report behind it.
                            # A figure or an off-domain file says nothing
                            # about the report behind it, so those move on.
                            if reason.startswith(OVERSIZE_PREFIX):
                                logger.info(f"    [STOP] {dedupe_key}: {len(group) - tried - 1} "
                                            f"older candidates not tried while its newest "
                                            f"is held for review")
                                break
                            continue

                        if dry_run:
                            jobs_created += 1
                            logger.info(f"    [DRY-RUN would queue] {reason}: {title} "
                                        f"({doc_url})")
                            break

                        # get_or_create against a concurrent run (TOCTOU)
                        job, job_created = DocumentProcessingJob.objects.get_or_create(
                            url=doc_url,
                            defaults={
                                'document_type': doc['document_type'],
                                'company_name': company.name,
                                'status': 'pending'
                            }
                        )
                        if job_created:
                            jobs_created += 1
                            logger.info(f"    [QUEUED] {reason}: {title} ({doc_url})")
                        break

                # The newest deck and fact sheet the crawl found, against
                # the copies on file: a new or replaced file is queued, an
                # unchanged one costs a download and a hash. A failure here
                # never costs the company its technical reports above.
                if deck_candidates:
                    try:
                        from core.company_decks import refresh_from_crawl
                        decisions = refresh_from_crawl(company, deck_candidates, apply_changes=not dry_run)
                        jobs_created += sum(1 for d in decisions if d.get('job_id'))
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(f"    [DECKS] {company.name}: refresh failed: {exc}")

                total_jobs_created += jobs_created
                companies_processed += 1

                logger.info(f"  Created {jobs_created} new processing jobs")

            except Exception as e:
                logger.warning(f"Error processing {company.name}: {str(e)}")
                continue
            finally:
                # Advance the rotation whatever happened. Stamping only on
                # success would let one broken site sit at the head of the
                # least-recently-visited order and block every company behind
                # it, every week.
                if not dry_run:
                    Company.objects.filter(pk=company.pk).update(
                        last_discovered_at=timezone.now()
                    )
        
        # Jobs are deliberately left pending for the GPU orchestrator (60s
        # poll). This used to call process_document_queue() here, which runs
        # Docling in-process on this Celery worker — the "never process
        # documents on CPU" case — while racing the GPU worker for the same
        # pending rows without its FOR UPDATE SKIP LOCKED claim.

        return {
            'status': 'success',
            'dry_run': dry_run,
            'companies_processed': companies_processed,
            'total_discovered': total_discovered,
            'gated': total_gated,
            'previously_cancelled': total_previously_cancelled,
            'held_for_review': held_for_review,
            'jobs_created': total_jobs_created,
            'message': (f'Auto-discovery completed: {companies_processed} companies, '
                        f'{total_discovered} documents discovered, {total_gated} gated '
                        f'({len(held_for_review)} held for review), '
                        f'{total_previously_cancelled} previously cancelled, '
                        f'{total_jobs_created} jobs '
                        + ('would be created (dry run)' if dry_run else 'created'))
        }
        
    except Exception as e:
        logger.error(f"Error in auto-discovery task: {str(e)}")
        return {
            'status': 'error',
            'error': str(e),
            'message': f'Auto-discovery task failed: {str(e)}'
        }


# Timeout for async operations (Celery's soft_time_limit doesn't work with asyncio)
ASYNC_SCRAPE_TIMEOUT = 300  # 5 minutes - enforced inside event loop


@shared_task(bind=True, max_retries=2, retry_backoff=True, retry_backoff_max=300, retry_jitter=True, time_limit=600, soft_time_limit=580, on_failure=log_task_failure)
def scrape_single_company_news_task(self, company_id: int):
    """
    Background task to scrape news releases for a SINGLE company.
    This task is spawned by scrape_all_companies_news_task for each company.

    Time limit: 10 minutes per company (but asyncio timeout at 5 min)

    NOTE: Celery's soft_time_limit doesn't work with asyncio because signals
    can't interrupt the event loop. We use asyncio.wait_for() to enforce timeout.
    """
    try:
        company = Company.objects.get(id=company_id)
        logger.info(f"Scraping news for {company.name}...")

        # Run the async crawler with explicit timeout
        # (Celery's soft_time_limit doesn't interrupt asyncio)
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

        try:
            news_releases, successful_url = loop.run_until_complete(
                asyncio.wait_for(
                    crawl_news_releases(
                        url=company.website,
                        months=NEWS_SCRAPE_MONTHS_DAILY,
                        max_depth=2,
                        custom_news_url=company.news_url if company.news_url else None,
                        cached_news_url=company.last_working_news_url if company.last_working_news_url else None,
                        proxy_url=proxy_url_for(company, 'news crawl'),
                    ),
                    timeout=ASYNC_SCRAPE_TIMEOUT
                )
            )
        except asyncio.TimeoutError:
            logger.error(f"   {company.name}: Timed out after {ASYNC_SCRAPE_TIMEOUT}s")
            return {'company_id': company_id, 'company_name': company.name, 'status': 'timeout', 'created': 0, 'updated': 0}
        finally:
            loop.close()

        # Cache the successful URL for future scrapes (major performance optimization)
        if successful_url and successful_url != company.last_working_news_url:
            company.last_working_news_url = successful_url
            company.save(update_fields=['last_working_news_url'])
            logger.info(f"   {company.name}: Cached successful URL: {successful_url}")

        # Process and save news releases
        created_count = 0
        updated_count = 0

        # Project links for new releases, and flagged releases kept as their
        # reviewer saw them; see scrape_company_news_task.
        from functools import partial
        from core.models import Project, NewsReleaseFlag, NewsReportFlag
        from core.project_linking import match_project
        from core.jev import company_label
        from core.release_type_decisions import JevBudget, classify_created_release
        from core.news_language import is_not_english_title
        jev_budget = JevBudget()
        company_projects = list(
            Project.objects.filter(company=company, is_active=True).values_list('id', 'name')
        )
        flagged_ids = set(NewsReleaseFlag.objects.filter(news_release__company=company)
                          .values_list('news_release_id', flat=True))
        flagged_ids |= set(NewsReportFlag.objects.filter(news_release__company=company)
                           .values_list('news_release_id', flat=True))

        # A compromised website's posts are not the company's releases
        # (core/news_guard.py): what is out of character for this company
        # is held for a person to see, not stored.
        from core.news_guard import guard as guard_news
        news_releases = guard_news(company, news_releases)

        for news in news_releases:
            title = news.get('title', '').strip()
            url = news.get('url', '').strip()
            date_str = news.get('date')
            doc_type = news.get('document_type')
            # The platform is English: a bilingual site's French twin of a
            # release is not stored (core/news_language.py).
            if is_not_english_title(title):
                logger.info(f"  [FRENCH] not stored: {title[:70]}")
                continue
            crawler_type = doc_type if doc_type in VALID_RELEASE_TYPES else None
            keyword_type = classify_release_type(title, company.name)
            # Stored on create; a created row is then retyped by Jev below.
            release_type = crawler_type or keyword_type

            if not url:
                continue
            url, title = _storable_scrape_item(url, title)
            if not url:
                continue

            # Parse date
            release_date = None
            if date_str:
                try:
                    release_date = datetime.strptime(date_str, '%Y-%m-%d').date()
                except (ValueError, TypeError):
                    logger.warning(f"   {company.name}: Skipping news with unparseable date '{date_str}': {title[:60]}")
                    continue  # Skip entries without valid dates
            else:
                logger.debug(f"   {company.name}: Skipping news with no date: {title[:60]}")
                continue  # Skip entries without valid dates

            # Create or update news release
            # SECURITY: Use update_or_create to prevent TOCTOU race condition
            obj, created = NewsRelease.upsert_from_scrape(
                company=company,
                url=url,
                # NOT summary or full_text; see the note at the other call site.
                defaults={
                    'title': title,
                },
                # Create-only, as at the other call site.
                create_defaults={
                    'release_type': release_type,
                    'release_date': release_date,
                    'is_material': is_material_release_type(release_type),
                    'project_id': partial(match_project, company_projects, title,
                                          company_name=company.name, release_type=release_type),
                },
                keep_ids=flagged_ids,
            )

            if created:
                created_count += 1
                # The body, the moment the row exists (core/news_bodies.py),
                # as at the other call site; NEWS_BODY_FETCH_AUTO is honoured
                # inside enqueue_body_fetch.
                from core.tasks_news_bodies import enqueue_body_fetch
                enqueue_body_fetch(obj.id)

                # RELEASE TYPE: one Jev call per new release, shared with the
                # financing flagger; see the other call site.
                financing_assessment = _ASK_JEV
                try:
                    ask_jev = jev_budget.allow()
                    release_assessment = classify_created_release(obj, company_label(company), keyword_type, crawler_type,
                                                                  ask_jev=ask_jev, budget=jev_budget)
                    # Past the budget, or with Jev unavailable, nothing was
                    # asked, so the financing flagger keeps its own call
                    # (after its window and dismissal gates, so only a few
                    # releases ever reach it). The budget is charged inside
                    # classify_created_release, only for a call made.
                    if ask_jev:
                        financing_assessment = release_assessment.financing if release_assessment else None
                except Exception as e:
                    if type(e).__name__ == 'SoftTimeLimitExceeded':
                        raise
                    logger.warning(f"Release-type classification error for {title[:50]}: {e}")

                # TECHNICAL-REPORT DETECTION: flag releases that mention
                # NI 43-101, PEA, PFS, DFS, MRE, etc. Independent of financing.
                try:
                    _maybe_flag_report(
                        news_release_obj=obj,
                        company=company,
                        title=title,
                        url=url,
                        release_date=release_date,
                        is_new_company=False,
                    )
                except Exception as e:
                    logger.warning(f"Report-flag detection error for {title[:50]}: {e}")

                # FINANCING DETECTION: Jev decision model + title keywords,
                # see _maybe_flag_financing / core/financing_decisions.py
                try:
                    _maybe_flag_financing(
                        news_release_obj=obj,
                        company=company,
                        title=title,
                        url=url,
                        release_date=release_date,
                        is_new_company=False,
                        assessment=financing_assessment,
                    )
                except Exception as e:
                    logger.warning(f"Financing-flag detection error for {title[:50]}: {e}")
            else:
                updated_count += 1

        logger.info(f"   {company.name}: {created_count} new, {updated_count} updated")
        return {
            'company_id': company_id,
            'company_name': company.name,
            'status': 'success',
            'created': created_count,
            'updated': updated_count
        }

    except Company.DoesNotExist:
        return {'company_id': company_id, 'status': 'error', 'message': 'Company not found'}
    except Exception as e:
        logger.error(f"   Error scraping company {company_id}: {str(e)}")
        return {'company_id': company_id, 'status': 'error', 'message': str(e)}


@shared_task(bind=True, max_retries=1, time_limit=300, on_failure=log_task_failure)
def scrape_all_companies_news_task(self):
    """
    Background task to queue news scraping for ALL companies with websites.
    Spawns individual tasks for each company with staggered delays.

    Scheduled to run daily in the morning via Celery Beat.

    IMPORTANT: Tasks are staggered with 30-second delays between each company
    to avoid overwhelming target websites and getting IP-blocked.

    Uses a distributed lock to prevent duplicate batches from running concurrently.
    """
    # Distributed lock to prevent duplicate batch runs
    LOCK_KEY = 'scrape_all_companies_news_lock'
    LOCK_TTL = 7200  # 2 hours - longer than expected batch duration

    # Try to acquire lock - returns True only if lock was successfully set
    lock_acquired = cache.add(LOCK_KEY, self.request.id, timeout=LOCK_TTL)

    if not lock_acquired:
        existing_task_id = cache.get(LOCK_KEY)
        logger.warning(f"Skipping scrape batch - another batch is already running (task: {existing_task_id})")
        return {
            'status': 'skipped',
            'reason': 'batch_already_running',
            'existing_task_id': existing_task_id,
            'message': f'A scrape batch is already running (task: {existing_task_id}). Skipping to prevent duplicates.'
        }

    logger.info("Starting company news scrape - spawning individual tasks with staggered delays...")
    logger.info(f"Acquired batch lock (key: {LOCK_KEY}, task: {self.request.id})")

    # Delay between each company scrape (seconds)
    # Reduced from 30s to 10s since each task hits DIFFERENT domains (no IP blocking risk)
    # Combined with URL caching optimization, this cuts total scrape time significantly
    SCRAPE_DELAY_SECONDS = 10
    # Redis redelivers a reserved message after visibility_timeout (7200 s);
    # a countdown past that is delivered twice. 5400 keeps the tail under it
    # with room for the queue to drain; past ~540 companies the rest start
    # together and the scrape queue's 4 slots pace them (audit 2026-10-24).
    STAGGER_CAP_SECONDS = 5400

    try:
        # Live companies only (2026-10-24): the batch was crawling
        # soft-deleted, inactive and unapproved rows.
        companies = Company.objects.filter(
            website__isnull=False, is_active=True, is_deleted=False,
            approval_status='approved',
        ).exclude(website='').order_by('name')

        total_companies = companies.count()
        logger.info(f"Found {total_companies} companies with websites to scrape")
        logger.info(f"Staggering tasks with {SCRAPE_DELAY_SECONDS}s delay between each")
        logger.info(f"Estimated total time: {(total_companies * SCRAPE_DELAY_SECONDS) / 60:.1f} minutes")

        # Spawn individual tasks for each company with staggered delays
        task_ids = []
        cap_logged = False
        for i, company in enumerate(companies):
            # Queue individual task with countdown delay
            # First company starts immediately, subsequent ones are delayed
            countdown = min(i * SCRAPE_DELAY_SECONDS, STAGGER_CAP_SECONDS)
            if countdown == STAGGER_CAP_SECONDS and not cap_logged:
                cap_logged = True
                logger.warning(f"Stagger cap reached at company {i} of {total_companies}; "
                               f"the rest are queued at {STAGGER_CAP_SECONDS}s")
            task = scrape_single_company_news_task.apply_async(
                args=[company.id],
                countdown=countdown
            )
            task_ids.append(task.id)
            logger.info(f"  Queued: {company.name} (task {task.id}, delay: {countdown}s)")

        logger.info(f"\nQueued {len(task_ids)} individual scraping tasks with staggered delays")

        # Keep the lock for the window the batch actually RUNS, not just the
        # under-a-minute it takes to queue. Deleting it here (the previous
        # behavior) let any second trigger start a full duplicate batch while
        # ~400 staggered tasks were still executing — doubled crawls of every
        # company site. The 30-minute margin covers the tail tasks' runtime;
        # the TTL means a crashed batch can never wedge the lock forever.
        # Early forced re-runs: `manage.py release_scrape_lock` on the server.
        estimated_seconds = total_companies * SCRAPE_DELAY_SECONDS
        cache.set(LOCK_KEY, self.request.id, timeout=estimated_seconds + 1800)
        logger.info(
            f"Holding batch lock for ~{(estimated_seconds + 1800) / 60:.0f} minutes "
            f"(key: {LOCK_KEY})"
        )

        return {
            'status': 'success',
            'total_companies': total_companies,
            'tasks_queued': len(task_ids),
            'delay_between_tasks': SCRAPE_DELAY_SECONDS,
            'estimated_duration_minutes': (total_companies * SCRAPE_DELAY_SECONDS) / 60,
            'message': f"Queued {len(task_ids)} company news scraping tasks with {SCRAPE_DELAY_SECONDS}s stagger"
        }

    except Exception as e:
        # Queuing itself failed — release immediately so a retry isn't blocked
        cache.delete(LOCK_KEY)
        logger.info(f"Released batch lock after queuing error (key: {LOCK_KEY})")
        logger.error(f"Error queuing company news scrape tasks: {str(e)}")
        return {
            'status': 'error',
            'error': str(e),
            'message': f'Failed to queue company news scrape tasks: {str(e)}'
        }


@shared_task(bind=True, max_retries=3, retry_backoff=True, retry_backoff_max=600, retry_jitter=True, time_limit=600, soft_time_limit=580, on_failure=log_task_failure)
def scrape_mining_news_task(self, user_id: int = None, job_id: int = None):
    """
    Background task to scrape mining news from configured sources.
    Runs the async news scraper and saves articles to the database.

    Scheduled to run multiple times daily via Celery Beat; the manual
    trigger (news_scrape_trigger) passes the superuser's id so the job row
    records who asked and is_scheduled stays False. (review 2026-10-31)
    Since 2026-10-31 the trigger also creates the NewsScrapeJob row itself
    and passes `job_id`, so the admin page has the id to show and poll at
    once; the task reuses that row instead of creating a second one.
    """
    from mcp_servers.news_scraper import run_scrape_job
    from .models import NewsScrapeJob

    logger.info("Starting mining news scrape task...")

    try:
        # Reuse the row the manual trigger created (it already carries
        # triggered_by / is_scheduled); a retry re-executes this body, so
        # the row is reset to pending rather than left as the last attempt
        # wrote it. Scheduled runs have no row yet and create one.
        job = NewsScrapeJob.objects.filter(id=job_id).first() if job_id else None
        if job is None:
            job = NewsScrapeJob.objects.create(
                status='pending',
                is_scheduled=user_id is None,
                triggered_by_id=user_id,
            )
            logger.info(f"Created scrape job {job.id}")
        elif job.status != 'pending' or job.started_at or job.completed_at:
            job.status = 'pending'
            job.started_at = None
            job.completed_at = None
            job.save(update_fields=['status', 'started_at', 'completed_at'])
            logger.info(f"Reusing scrape job {job.id} (reset to pending)")

        # Run the async scraper
        result = asyncio.run(run_scrape_job(job_id=job.id))

        logger.info(f"Mining news scrape completed: {result}")
        return {
            'status': 'success',
            'job_id': job.id,
            'sources_processed': result.get('sources_processed', 0),
            'articles_found': result.get('articles_found', 0),
            'message': f"Successfully scraped mining news: {result.get('articles_found', 0)} articles found"
        }

    except Exception as e:
        logger.error(f"Error in mining news scrape task: {str(e)}")
        # Close out this run's job row before retrying: self.retry()
        # re-executes the whole body and creates a NEW NewsScrapeJob, so
        # without this the abandoned row sat in pending/running until
        # cleanup_stuck_jobs_task closed it two hours on
        # (NewsScrapeJob.close_stale, since 2026-11-30).
        try:
            if 'job' in locals() and job.status not in ('completed', 'failed'):
                job.status = 'failed'
                job.errors = list(job.errors or []) + [str(e)[:500]]
                job.completed_at = timezone.now()
                job.save()
        except Exception:
            pass
        # Retry on failure
        try:
            self.retry(exc=e)
        except self.MaxRetriesExceededError:
            return {
                'status': 'error',
                'error': str(e),
                'message': f'Mining news scrape failed after retries: {str(e)}'
            }


@shared_task(bind=True, max_retries=3, retry_backoff=True, retry_backoff_max=300, retry_jitter=True, time_limit=1200, soft_time_limit=1140, acks_late=True, on_failure=log_task_failure)
def scrape_company_website_task(self, job_id: int, sections: list = None):
    """
    Background task to scrape a company website using Crawl4AI.
    This task runs the heavy headless browser scraping in the background,
    preventing timeouts and server resource exhaustion.

    Args:
        job_id (int): ID of the ScrapingJob record
        sections (list, optional): List of sections to scrape

    Returns:
        dict: Status information about the scraping operation

    Notes:
        - time_limit=600: Hard limit of 10 minutes per task
        - soft_time_limit=580: Soft limit to allow graceful shutdown
        - acks_late=True: Task is only acknowledged after completion, so if worker
          crashes the task will be redelivered to another worker
    """
    from mcp_servers.company_scraper import scrape_company_website
    from .models import ScrapingJob
    from celery.exceptions import SoftTimeLimitExceeded

    logger.info(f"[ASYNC SCRAPE] Starting company scrape task for job {job_id}...")

    try:
        # Get the scraping job
        job = ScrapingJob.objects.get(id=job_id)

        # Check if job is already completed or failed (idempotency for acks_late redelivery)
        if job.status in ['success', 'partial', 'failed', 'cancelled']:
            logger.info(f"[ASYNC SCRAPE] Job {job_id} already has status '{job.status}', skipping")
            return {
                'status': 'skipped',
                'job_id': job_id,
                'message': f'Job already completed with status: {job.status}'
            }

        # A duplicate delivery (cleanup requeue / acks_late redelivery) while
        # the first run is still executing: skip unless the run looks dead
        # (older than the 20-minute task hard limit).
        if job.status == 'running' and job.started_at and \
                (timezone.now() - job.started_at).total_seconds() < 1500:
            logger.info(f"[ASYNC SCRAPE] Job {job_id} is already running (started {job.started_at}), skipping duplicate")
            return {
                'status': 'skipped',
                'job_id': job_id,
                'message': 'Job is already running in another worker'
            }

        job.status = 'running'
        job.started_at = timezone.now()
        job.save()

        url = job.website_url
        logger.info(f"[ASYNC SCRAPE] Scraping URL: {url}")

        # Run the async scraper
        result = asyncio.run(scrape_company_website(url, sections=sections))

        # Update job with scraped data
        job.data_extracted = result['data']
        job.error_messages = result['errors']
        job.sections_completed = sections or ['all']
        job.status = 'success'
        job.completed_at = timezone.now()

        # Count extracted items
        data = result['data']
        job.documents_found = len(data.get('documents', []))
        job.people_found = len(data.get('people', []))
        job.news_found = len(data.get('news', []))
        job.save()

        logger.info(f"[ASYNC SCRAPE] Job {job_id} completed successfully")
        logger.info(f"  - Documents: {job.documents_found}")
        logger.info(f"  - People: {job.people_found}")
        logger.info(f"  - News: {job.news_found}")

        return {
            'status': 'success',
            'job_id': job_id,
            'data': result['data'],
            'errors': result['errors'],
            'urls_visited': result['urls_visited'],
            'message': f"Successfully scraped company website"
        }

    except ScrapingJob.DoesNotExist:
        logger.info(f"[ASYNC SCRAPE] Job {job_id} not found")
        return {
            'status': 'error',
            'job_id': job_id,
            'error': f'ScrapingJob with ID {job_id} not found'
        }

    except SoftTimeLimitExceeded:
        # Task timed out - mark as failed with timeout message
        logger.info(f"[ASYNC SCRAPE] Job {job_id} timed out (exceeded 10 minute limit)")
        try:
            job = ScrapingJob.objects.get(id=job_id)
            job.status = 'failed'
            job.completed_at = timezone.now()
            job.error_messages = ['Task timed out - exceeded 10 minute limit. The website may be too slow or complex.']
            job.save()
        except Exception as e:
            logger.error(f" Failed to update job {job_id} status on timeout: {e}")

        return {
            'status': 'error',
            'job_id': job_id,
            'error': 'Task timed out',
            'message': 'Company scrape timed out after 10 minutes'
        }

    except Exception as e:
        logger.exception(f"[ASYNC SCRAPE] Job {job_id} failed: {str(e)}")

        # 'failed' only on the last attempt: the idempotency check at the top
        # skips a failed job, so marking it before self.retry() meant every
        # retry was skipped (audit 2026-10-24). Until then the job goes back
        # to 'pending' with started_at kept, which the stuck-job cleanup
        # leaves alone (it only rescues never-started jobs).
        final = self.request.retries >= self.max_retries
        try:
            job = ScrapingJob.objects.get(id=job_id)
            job.status = 'failed' if final else 'pending'
            job.completed_at = timezone.now() if final else None
            job.error_messages = [str(e)] if final else [
                f'attempt {self.request.retries + 1} failed, retrying: {str(e)[:500]}']
            job.error_traceback = traceback.format_exc()
            job.save()
        except Exception as update_err:
            logger.error(f" Failed to update job {job_id} status on error: {update_err}")

        # Retry on failure (but not for timeouts)
        try:
            self.retry(exc=e)
        except self.MaxRetriesExceededError:
            return {
                'status': 'error',
                'job_id': job_id,
                'error': str(e),
                'message': f'Company scrape failed after retries: {str(e)}'
            }


def _queue_company_backfill(company) -> None:
    """Chain the per-company backfill behind onboarding; a queueing failure
    is logged, never raised, so the onboarding job still reports success.

    Only for a company this onboarding created. A re-onboarding
    (update_existing) of a long-listed issuer would otherwise run a
    12-month Jev pass, an Opus auto-fill per new flag and a summary batch
    nobody asked for; the admin page has a button for that."""
    from datetime import timedelta
    if timezone.now() - company.created_at > timedelta(hours=1):
        logger.info(f"[ONBOARDING] Company {company.id} existed before this run; backfill not chained")
        return
    try:
        from core.tasks_onboarding import backfill_company_task
        backfill_company_task.apply_async(args=[company.id], countdown=120)
        logger.info(f"[ONBOARDING] Backfill queued for company {company.id}")
    except Exception as exc:
        logger.error(f"[ONBOARDING] Could not queue the backfill for company {company.id}: {exc}")


@shared_task(bind=True, max_retries=3, retry_backoff=True, retry_backoff_max=300, retry_jitter=True, time_limit=1200, soft_time_limit=1140, acks_late=True, on_failure=log_task_failure)
def scrape_and_save_company_task(self, job_id: int, update_existing: bool = False, user_id: int = None):
    """
    Background task to scrape a company website AND save to database.
    This prevents timeout issues when onboarding companies with lots of content.

    Args:
        job_id (int): ID of the ScrapingJob record (already created by the view)
        update_existing (bool): Whether to update existing company if found
        user_id (int): ID of the user who initiated the request

    Returns:
        dict: Status information about the scraping operation
    """
    from mcp_servers.company_scraper import scrape_company_website
    from .models import ScrapingJob, Company, FailedCompanyDiscovery
    from .views.onboarding import CompanyIdentityConflict, normalize_site_url
    from django.contrib.auth import get_user_model
    from celery.exceptions import SoftTimeLimitExceeded

    # Import the save function from views
    import sys
    import importlib

    logger.info(f"[ASYNC SCRAPE+SAVE] Starting scrape and save task for job {job_id}...")

    try:
        # Get the scraping job
        job = ScrapingJob.objects.get(id=job_id)

        # Check if job is already completed (idempotency)
        if job.status in ['success', 'partial', 'failed', 'cancelled']:
            logger.info(f"[ASYNC SCRAPE+SAVE] Job {job_id} already has status '{job.status}', skipping")
            return {
                'status': 'skipped',
                'job_id': job_id,
                'message': f'Job already completed with status: {job.status}'
            }

        # A duplicate delivery (cleanup requeue / acks_late redelivery) while
        # the first run is still executing: skip unless the run looks dead
        # (older than the 20-minute task hard limit). Two concurrent runs of
        # this task double-save the same company data.
        if job.status == 'running' and job.started_at and \
                (timezone.now() - job.started_at).total_seconds() < 1500:
            logger.info(f"[ASYNC SCRAPE+SAVE] Job {job_id} is already running (started {job.started_at}), skipping duplicate")
            return {
                'status': 'skipped',
                'job_id': job_id,
                'message': 'Job is already running in another worker'
            }

        job.status = 'running'
        job.started_at = timezone.now()
        job.save()

        url = job.website_url
        sections = job.sections_to_process
        logger.info(f"[ASYNC SCRAPE+SAVE] Scraping URL: {url}")

        # Get user if provided
        User = get_user_model()
        user = User.objects.filter(id=user_id).first() if user_id else None

        # Run the async scraper
        result = asyncio.run(scrape_company_website(url, sections=sections if sections != ['all'] else None))
        data = result['data']
        errors = result['errors']

        # Import and call the save function
        from core.views import _save_scraped_company_data
        company = _save_scraped_company_data(data, url, update_existing, user)

        if company:
            # Update job with success
            job.company = company
            job.status = 'success'
            job.completed_at = timezone.now()
            job.data_extracted = data
            job.documents_found = len(data.get('documents', []))
            job.people_found = len(data.get('people', []))
            job.news_found = len(data.get('news', []))
            job.sections_completed = sections or ['all']
            job.error_messages = errors
            job.save()

            # Trigger comprehensive news scraping
            # scrape_company_website() has LIMITED news strategies
            # scrape_company_news_task uses crawl_news_releases() with ALL strategies
            scrape_company_news_task.delay(company.id)

            # Run Claude-powered verification to check data completeness
            # This will auto-fix missing descriptions and projects when possible
            verification = {'status': 'skipped', 'message': 'Verification not run'}
            try:
                from core.claude_validator import verify_onboarded_company
                # The news scrape was queued just above: the verification
                # must not queue another while it has stored nothing yet.
                verification = verify_onboarded_company(company.id, news_scrape_queued=True)
            except Exception as e:
                logger.warning(f"[ASYNC SCRAPE+SAVE] Verification failed for company {company.id}: {e}")
                verification = {'status': 'error', 'message': str(e)}

            # Everything else the platform can fill in (share count, prices,
            # insiders, older flags, filings hunt, links, summaries...). It
            # waits for the news crawl above before the steps that read
            # releases; see core/tasks_onboarding.py.
            _queue_company_backfill(company)

            logger.info(f"[ASYNC SCRAPE+SAVE] Job {job_id} completed successfully")
            logger.info(f"  - Company: {company.name} (ID: {company.id})")
            logger.info(f"  - Documents: {job.documents_found}")
            logger.info(f"  - People: {job.people_found}")
            logger.info(f"  - News scraping triggered")
            logger.info(f"  - Verification: {verification.get('status', 'unknown')} (score: {verification.get('overall_score', 0)})")
            if verification.get('fixes_applied'):
                logger.info(f"  - Auto-fixes applied: {verification['fixes_applied']}")

            return {
                'status': 'success',
                'job_id': job_id,
                'company_id': company.id,
                'company_name': company.name,
                'documents_found': job.documents_found,
                'people_found': job.people_found,
                'news_found': job.news_found,
                'verification': verification,
                'message': f'Successfully scraped and saved {company.name}'
            }
        else:
            raise Exception("Failed to create company record")

    except ScrapingJob.DoesNotExist:
        logger.info(f"[ASYNC SCRAPE+SAVE] Job {job_id} not found")
        return {
            'status': 'error',
            'job_id': job_id,
            'error': f'ScrapingJob with ID {job_id} not found'
        }

    except SoftTimeLimitExceeded:
        logger.info(f"[ASYNC SCRAPE+SAVE] Job {job_id} timed out")
        try:
            job = ScrapingJob.objects.get(id=job_id)
            job.status = 'failed'
            job.completed_at = timezone.now()
            job.error_messages = ['Task timed out - exceeded 10 minute limit']
            job.save()
        except Exception as e:
            logger.error(f" Failed to update job {job_id} status on timeout: {e}")
        return {
            'status': 'error',
            'job_id': job_id,
            'error': 'Task timed out',
            'message': 'Scrape and save timed out after 10 minutes'
        }

    except CompanyIdentityConflict as e:
        # The site was read; what it says clashes with a company on file. No
        # fallback company: that would hide the clash under a stub record.
        logger.warning(f"[ASYNC SCRAPE+SAVE] Job {job_id} not saved: {e}")
        ScrapingJob.objects.filter(id=job_id).update(
            status='failed', completed_at=timezone.now(), error_messages=[str(e)])
        return {
            'status': 'error',
            'job_id': job_id,
            'error': str(e),
            'message': str(e),
        }

    except Exception as e:
        logger.exception(f"[ASYNC SCRAPE+SAVE] Job {job_id} failed: {str(e)}")

        # Update job with failure
        fallback_company = None
        try:
            job = ScrapingJob.objects.get(id=job_id)
            job.status = 'failed'
            job.completed_at = timezone.now()
            job.error_messages = [str(e)]
            job.error_traceback = traceback.format_exc()
            job.save()

            # FALLBACK: If scraping failed but we have a URL, try to create a minimal
            # company and let Claude verification populate it with data.
            # This handles cases where the scraper couldn't extract company name
            # but the website is valid and contains useful information.
            # The host of an address typed without a scheme was '' and
            # `website__icontains=''` matches every company: jobs 694 and 695
            # ('karusmining.ca') were linked to 1911 Gold and re-ran its
            # verification. No host, no fallback.
            from .views.onboarding import site_host
            domain = site_host(job.website_url)
            if domain:
                from .models import Company

                # Extract a fallback name from the domain (e.g., "libertygold.ca" -> "Libertygold")
                fallback_name = domain.split('.')[0].title()  # "libertygold" -> "Libertygold"

                # Check if company already exists with this URL
                existing = Company.objects.filter(website__icontains=domain).first()
                if existing:
                    logger.info(f"[FALLBACK] Company already exists for {domain}: {existing.name} (ID: {existing.id})")
                    fallback_company = existing
                else:
                    # Create minimal company record - Claude verification will populate it
                    logger.info(f"[FALLBACK] Creating minimal company record for {job.website_url}")
                    fallback_company = Company.objects.create(
                        name=f"{fallback_name} (pending verification)",
                        website=normalize_site_url(job.website_url),
                        headquarters_country='Canada',  # Default for junior mining
                        description='Company data pending verification - scraped data incomplete.',
                    )
                    logger.info(f"[FALLBACK] Created fallback company: {fallback_company.name} (ID: {fallback_company.id})")

                # Run Claude verification to populate the company with real data
                # This can extract: proper company name, description, projects from website
                if fallback_company:
                    # CRITICAL: Link the job to the fallback company to prevent orphaned jobs
                    job.company = fallback_company
                    job.save(update_fields=['company'])
                    logger.info(f"[FALLBACK] Linked ScrapingJob {job.id} to company {fallback_company.id}")

                    logger.info(f"[FALLBACK] Running Claude verification on company {fallback_company.id}...")
                    from core.claude_validator import verify_onboarded_company
                    # The news scrape is queued just below.
                    verification = verify_onboarded_company(fallback_company.id, news_scrape_queued=True)
                    logger.info(f"[FALLBACK] Verification result: {verification.get('status', 'unknown')}")
                    if verification.get('fixes_applied'):
                        logger.info(f"[FALLBACK] Auto-fixes applied: {verification['fixes_applied']}")

                    # Also trigger news scraping
                    scrape_company_news_task.delay(fallback_company.id)
                    logger.info(f"[FALLBACK] News scraping triggered for company {fallback_company.id}")
                    _queue_company_backfill(fallback_company)
            else:
                # Record failed discovery only if we couldn't create a fallback
                FailedCompanyDiscovery.objects.update_or_create(
                    website_url=job.website_url or 'unknown',
                    defaults={
                        'company_name': job.website_url or 'unknown',
                        'failure_reason': str(e),
                    }
                )
        except Exception as fallback_error:
            logger.exception(f"[FALLBACK] Failed to create fallback company: {fallback_error}")

        # Return appropriate response
        if fallback_company:
            return {
                'status': 'partial_success',
                'job_id': job_id,
                'company_id': fallback_company.id,
                'company_name': fallback_company.name,
                'error': str(e),
                'message': f'Scraping failed but fallback company created. Claude verification will populate data.'
            }

        return {
            'status': 'error',
            'job_id': job_id,
            'error': str(e),
            'message': f'Scrape and save failed: {str(e)}'
        }


# ---------------------------------------------------------------------------
# Bounded retry for transient document-processing failures
# ---------------------------------------------------------------------------

# Checked FIRST. These describe the document or the host, not a bad moment, and
# will fail identically on a retry — so retrying only spends GPU minutes to
# reconfirm the same error. Measured against the 151 historical failures: 52
# were 403s (all but a handful from one host, which needs a User-Agent change
# rather than a retry), 48 were Docling pipeline failures on specific PDFs, 22
# were 404s, and the remainder were unsupported media types or company names
# that could not be resolved.
_TERMINAL_JOB_ERROR = _re.compile(
    r'\b40[0-9]\b'                      # 403, 404, 415 and friends
    r'|Docling|StandardPdfPipeline'     # the PDF itself will not convert
    r'|Unsupported\s+Media'
    r'|No\s+content\s+extracted'
    r"|Company\s+'.*'\s+not\s+found",
    _re.IGNORECASE,
)

# Worth another attempt: the failure was in the moment, not in the document.
_RETRYABLE_JOB_ERROR = _re.compile(
    r'timed?\s*out|timeout'
    r'|ConnectionPool|Connection\s*(?:refused|reset|error|aborted)'
    r'|NameResolution|SSL|Max\s+retries\s+exceeded'
    r'|\b5\d\d\b'                       # 500, 502, 503, 504
    r'|\b429\b|Too\s+Many\s+Requests'   # rate limited: retry later, slowly
    r'|stuck\s+in\s+processing',        # worker crash or restart mid-job
    _re.IGNORECASE,
)

# Rate limiting is retryable, but on a different clock. 41 jobs failed 429
# against a single host within minutes because a bulk requeue had the worker
# downloading from it back to back. 429 matched neither the terminal pattern
# (\b40[0-9]\b stops at 409) nor the retryable one, so those jobs were being
# dropped silently — and retrying them on the ordinary half-hour backoff would
# just reproduce the burst that caused them.
_RATE_LIMITED_ERROR = _re.compile(r'\b429\b|Too\s+Many\s+Requests', _re.IGNORECASE)
RATE_LIMIT_BACKOFF_HOURS = 6

MAX_JOB_RETRIES = 2

# Requeued per cleanup run. The task runs every 15 minutes, and every requeued
# job can wake a GPU droplet, so this keeps a backlog from arriving all at once.
MAX_REQUEUES_PER_RUN = 5

# Minimum wait before retrying, multiplied by the attempt already made. A host
# that just timed out is unlikely to be healthy sixty seconds later.
RETRY_BACKOFF_MINUTES = 30


def _is_retryable_job_error(message: str) -> bool:
    """Transient failures only; terminal patterns win when both appear."""
    if not message:
        return False
    if _TERMINAL_JOB_ERROR.search(message):
        return False
    return bool(_RETRYABLE_JOB_ERROR.search(message))


def requeue_transient_document_failures(now):
    """
    Return failed DocumentProcessingJob rows to 'pending' when the failure looks
    transient and the job has retries left.

    Called from cleanup_stuck_jobs_task, which already runs every 15 minutes.
    Nothing else re-queued these: 151 jobs had failed permanently with no path
    back, 22 of them technical reports that were correctly identified and then
    lost.
    """
    from datetime import timedelta
    from urllib.parse import urlparse

    from .models import DocumentProcessingJob

    candidates = DocumentProcessingJob.objects.filter(
        status='failed',
        retry_count__lt=MAX_JOB_RETRIES,
    ).exclude(error_message='').order_by('-completed_at')

    requeued = 0
    hosts_this_run = set()
    for job in candidates.iterator(chunk_size=200):
        if requeued >= MAX_REQUEUES_PER_RUN:
            break
        if not _is_retryable_job_error(job.error_message):
            continue

        # Back off from the last attempt rather than retrying immediately.
        if _RATE_LIMITED_ERROR.search(job.error_message or ''):
            wait = timedelta(hours=RATE_LIMIT_BACKOFF_HOURS * (job.retry_count + 1))
        else:
            wait = timedelta(minutes=RETRY_BACKOFF_MINUTES * (job.retry_count + 1))
        last_attempt = job.completed_at or job.started_at or job.created_at
        if last_attempt and now - last_attempt < wait:
            continue

        # At most one job per host per run. The 429 burst came from requeuing
        # many documents that all live on the same site, so spacing them across
        # runs stops a retry recreating the condition it is recovering from.
        host = (urlparse(job.url or '').hostname or '').lower()
        if host and host in hosts_this_run:
            continue
        if host:
            hosts_this_run.add(host)

        previous = (job.error_message or '')[:200]
        job.status = 'pending'
        job.retry_count += 1
        job.error_message = ''
        job.progress_message = (
            f'Retry {job.retry_count}/{MAX_JOB_RETRIES} after a transient '
            f'failure: {previous}'
        )
        job.started_at = None
        job.completed_at = None
        # Queued again now (the batch day's 15 quiet minutes count from it).
        # The retry still rides with the next batch day: the orchestrator's
        # 48-hour rule reads never-retried jobs only (retry_count 0).
        job.queued_at = now
        job.save(update_fields=[
            'status', 'retry_count', 'error_message', 'progress_message',
            'started_at', 'completed_at', 'queued_at',
        ])
        requeued += 1
        logger.info(
            f'[CLEANUP] Requeued DocumentProcessingJob {job.id} '
            f'(attempt {job.retry_count}/{MAX_JOB_RETRIES}): {previous[:80]}'
        )

    return requeued


@shared_task(bind=True, time_limit=300, soft_time_limit=280, on_failure=log_task_failure)
def cleanup_stuck_jobs_task(self):
    """
    Periodic task to clean up stuck jobs.
    Runs every 15 minutes to detect and mark as failed any jobs that have been
    stuck in 'running' or 'pending' status for too long.

    A job is considered stuck if:
    - Status is 'running' and started_at is more than 15 minutes ago
    - Status is 'pending' and created_at is more than 30 minutes ago

    This handles cases where:
    - Celery worker crashed during task execution
    - Task was lost due to broker issues
    - Worker was restarted before task completed
    """
    from .models import ScrapingJob, DocumentProcessingJob
    from datetime import timedelta

    logger.info("[CLEANUP] Running stuck jobs cleanup task...")

    now = timezone.now()
    # Must exceed the scrape tasks' own time_limit (1200s = 20 min): at 15
    # minutes this was failing jobs whose task was still legitimately running
    stuck_running_threshold = now - timedelta(minutes=25)
    stuck_pending_threshold = now - timedelta(minutes=30)

    # Cleanup stuck ScrapingJobs - running too long
    stuck_scraping_running = ScrapingJob.objects.filter(
        status='running',
        started_at__lt=stuck_running_threshold
    )

    # Find jobs stuck in pending (never started) for more than 5 minutes.
    # requeued_at guards against re-dispatching the same job every 30 minutes
    # while the queue is merely backed up — one rescue attempt per job.
    stuck_pending_threshold_short = now - timedelta(minutes=5)
    stuck_scraping_pending = ScrapingJob.objects.filter(
        status='pending',
        started_at__isnull=True,
        requeued_at__isnull=True,
        created_at__lt=stuck_pending_threshold_short
    )

    scraping_fixed = 0
    scraping_retried = 0

    # Mark stuck running jobs as failed
    for job in stuck_scraping_running:
        duration = (now - job.started_at).total_seconds() / 60
        logger.info(f"[CLEANUP] Marking stuck ScrapingJob {job.id} as failed (running for {duration:.1f} minutes)")
        job.status = 'failed'
        job.completed_at = now
        job.error_messages = [f'Job stuck in running state for {duration:.1f} minutes. Likely worker crash or restart.']
        job.save()
        scraping_fixed += 1

    # RETRY stuck pending jobs by re-queueing them THROUGH THE TASK THEY WERE
    # CREATED FOR. Every job used to go through scrape_and_save_company_task,
    # which turned stuck preview jobs into unrequested company creations.
    for job in stuck_scraping_pending:
        age_minutes = (now - job.created_at).total_seconds() / 60
        logger.warning(f"[CLEANUP] ScrapingJob {job.id} stuck in pending for {age_minutes:.1f} minutes - retrying...")
        try:
            job.requeued_at = now
            job.save(update_fields=['requeued_at'])
            from core.tasks import scrape_and_save_company_task, scrape_company_website_task
            if job.job_type == 'preview':
                task = scrape_company_website_task.delay(job.id, sections=job.sections_to_process or None)
            else:
                # The job row carries who asked (initiated_by) and how
                # (update_existing, stored since 2026-10-24), so a rescued
                # re-onboard runs as the update it was requested as.
                task = scrape_and_save_company_task.delay(
                    job_id=job.id, update_existing=bool(job.update_existing),
                    user_id=job.initiated_by_id)
            logger.info(f"[CLEANUP] Re-queued task {task.id} for ScrapingJob {job.id} ({job.job_type})")
            scraping_retried += 1
        except Exception as e:
            # If retry fails, mark as failed
            logger.error(f"[CLEANUP] Failed to retry ScrapingJob {job.id}: {e}")
            job.status = 'failed'
            job.completed_at = now
            job.error_messages = [f'Job stuck in pending for {age_minutes:.1f} minutes. Retry failed: {str(e)}']
            job.save()
            scraping_fixed += 1

    # Cleanup stuck DocumentProcessingJobs — droplet-aware.
    #
    # "How long is too long" depends entirely on whether a GPU worker can
    # exist. The orchestrator's state file says whether a droplet is up:
    #
    #   * No droplet -> a 'processing' job is provably orphaned (there is no
    #     machine that could be working on it), so 15 minutes is generous.
    #   * Droplet up -> Docling with OCR runs ~5s/page, and documents big
    #     enough to matter exist: Scottie's 2020 assessment report ran 63
    #     honest minutes for 2,995 chunks. The old flat 90-minute threshold
    #     would have killed a ~1,000-page document mid-conversion, the
    #     "stuck in processing" message is classified retryable, and the
    #     requeue would start the same doomed pass again — a loop burning a
    #     droplet-hour per lap. Four hours covers any document the pipeline
    #     has seen with 4x headroom.
    def _gpu_droplet_active(state_path='/var/run/gpu_orchestrator_state.json'):
        try:
            import json as _json
            with open(state_path) as fh:
                return bool(_json.load(fh).get('droplet_id'))
        except Exception:
            # Unreadable state: assume a droplet may exist and use the long
            # threshold — the conservative direction, since the failure mode
            # of guessing "no droplet" is killing a live job.
            return True

    if _gpu_droplet_active():
        document_stuck_threshold = now - timedelta(hours=4)
        stuck_reason = 'processing for {dur:.1f} minutes with a droplet up — beyond any legitimate document'
    else:
        document_stuck_threshold = now - timedelta(minutes=15)
        stuck_reason = 'processing for {dur:.1f} minutes with NO GPU droplet running — worker cannot exist'

    stuck_processing = DocumentProcessingJob.objects.filter(
        status='processing',
        started_at__lt=document_stuck_threshold
    )

    processing_fixed = 0
    for job in stuck_processing:
        duration = (now - job.started_at).total_seconds() / 60
        logger.info(f"[CLEANUP] Marking stuck DocumentProcessingJob {job.id} as failed ({stuck_reason.format(dur=duration)})")
        job.status = 'failed'
        job.completed_at = now
        job.error_message = f'Job stuck in processing state for {duration:.1f} minutes. Likely worker crash or restart.'
        job.save()
        processing_fixed += 1

    # Give transient document failures another attempt. Nothing else did this,
    # so a timeout or a worker crash meant the document was lost for good.
    #
    # Only during the nightly chain's window (4-6 AM ET). This task runs every
    # 30 minutes, and un-windowed it drip-fed up to 5 retries per run around
    # the clock — each batch of historical NI 43-101s takes ~25-30 GPU-minutes,
    # so the queue was never empty for the 5 continuous minutes the
    # orchestrator's idle-destroy needs, and on 2026-09-07 a droplet that
    # should have lived ~20 minutes ran 1.34h ($2.11) until the retry pool
    # happened to drain. Windowed, retries ride the droplet the hunt and
    # discovery chain has already paid to spin up; a retry deferred to 4 AM
    # loses nothing, since its backoff is measured in hours anyway.
    local_hour = timezone.localtime(now).hour
    if 4 <= local_hour < 6:
        documents_requeued = requeue_transient_document_failures(now)
    else:
        documents_requeued = 0

    # Uploaded report PDFs nothing will use (core/report_uploads.py): a
    # handful of files, and a failure here must not fail the cleanup.
    try:
        from core import report_uploads
        report_uploads.purge_orphans(now)
    except Exception as e:
        logger.error(f"[CLEANUP] Report-upload purge failed: {e}")

    # A data export whose gunicorn worker died mid-stream never settles its
    # ExportLog row; close it so it stops counting toward the user's maximum.
    try:
        from core.data_exports.limits import settle_stale
        stale_exports = settle_stale(now)
        if stale_exports:
            logger.info(f"[CLEANUP] Closed {stale_exports} export(s) left running")
    except Exception as e:
        logger.error(f"[CLEANUP] Stale export sweep failed: {e}")

    # A homepage news scrape whose worker stopped mid-run (2026-11-30).
    news_scrape_fixed = 0
    try:
        from .models import NewsScrapeJob
        news_scrape_fixed = NewsScrapeJob.close_stale(now)
    except Exception as e:
        logger.error(f"[CLEANUP] Stale news scrape sweep failed: {e}")

    total_fixed = scraping_fixed + processing_fixed + news_scrape_fixed
    logger.info(f"[CLEANUP] Fixed {total_fixed} stuck jobs (ScrapingJobs: {scraping_fixed}, DocumentProcessingJobs: {processing_fixed}, NewsScrapeJobs: {news_scrape_fixed}), Retried: {scraping_retried}, Documents requeued: {documents_requeued}")

    return {
        'status': 'success',
        'scraping_jobs_fixed': scraping_fixed,
        'scraping_jobs_retried': scraping_retried,
        'processing_jobs_fixed': processing_fixed,
        'news_scrape_jobs_fixed': news_scrape_fixed,
        'documents_requeued': documents_requeued,
        'total_fixed': total_fixed
    }


@shared_task(bind=True, time_limit=120, soft_time_limit=100, on_failure=log_task_failure)
def cleanup_browser_processes_task(self):
    """
    Periodic task to clean up orphaned Chrome/Chromium processes.

    These processes are spawned by crawl4ai/playwright during web scraping.
    If a Celery worker crashes or gets OOM-killed, the browser processes
    can become orphaned and accumulate, consuming memory.

    This task:
    1. Finds Chrome processes older than 10 minutes (should complete within that time)
    2. Kills them gracefully, then forcefully if needed
    3. Cleans up /tmp/playwright* directories

    Runs every 10 minutes to prevent memory accumulation.
    """
    import subprocess
    import os

    logger.info("[BROWSER-CLEANUP] Starting browser process cleanup...")

    killed_count = 0
    errors = []

    try:
        # Find Chrome/Chromium processes older than 10 minutes
        # Using ps with elapsed time (etime) to find old processes
        result = subprocess.run(
            ['ps', 'aux'],
            capture_output=True,
            text=True,
            timeout=30
        )

        if result.returncode == 0:
            lines = result.stdout.strip().split('\n')
            for line in lines:
                # Look for Chrome/Chromium processes
                if 'chrome' in line.lower() or 'chromium' in line.lower():
                    parts = line.split()
                    if len(parts) >= 2:
                        pid = parts[1]
                        try:
                            # Check process age using /proc/<pid>/stat
                            stat_file = f'/proc/{pid}/stat'
                            if os.path.exists(stat_file):
                                # Get process start time
                                with open(stat_file, 'r') as f:
                                    stat = f.read().split()
                                    # Field 22 is starttime (in clock ticks since boot)
                                    if len(stat) > 21:
                                        starttime = int(stat[21])
                                        # Get system uptime
                                        with open('/proc/uptime', 'r') as u:
                                            uptime = float(u.read().split()[0])
                                        # Get clock ticks per second
                                        clk_tck = os.sysconf(os.sysconf_names['SC_CLK_TCK'])
                                        # Calculate process age in seconds
                                        process_age = uptime - (starttime / clk_tck)

                                        # Kill if older than 10 minutes (600 seconds)
                                        if process_age > 600:
                                            logger.info(f"[BROWSER-CLEANUP] Killing old Chrome process {pid} (age: {process_age/60:.1f} min)")
                                            # Try graceful kill first
                                            subprocess.run(['kill', '-15', pid], timeout=5)
                                            # Give it a moment
                                            import time
                                            time.sleep(1)
                                            # Force kill if still running
                                            if os.path.exists(f'/proc/{pid}'):
                                                subprocess.run(['kill', '-9', pid], timeout=5)
                                            killed_count += 1
                        except (ValueError, FileNotFoundError, PermissionError) as e:
                            # Process may have already exited
                            pass
                        except Exception as e:
                            errors.append(f"Error checking process {pid}: {e}")

        # Clean up old playwright temp directories
        import glob
        import shutil
        # time must be imported HERE, not only inside the kill branch above —
        # on runs that killed nothing, line dir_age below raised NameError and
        # temp dirs were never cleaned
        import time
        playwright_dirs = glob.glob('/tmp/playwright_*')
        cleaned_dirs = 0
        for pdir in playwright_dirs:
            try:
                # Check if directory is older than 15 minutes
                dir_age = time.time() - os.path.getmtime(pdir)
                if dir_age > 900:  # 15 minutes
                    shutil.rmtree(pdir, ignore_errors=True)
                    cleaned_dirs += 1
            except Exception as e:
                errors.append(f"Error cleaning {pdir}: {e}")

        logger.info(f"[BROWSER-CLEANUP] Killed {killed_count} old Chrome processes, cleaned {cleaned_dirs} temp dirs")

    except Exception as e:
        logger.error(f"[BROWSER-CLEANUP] Error during cleanup: {e}")
        errors.append(str(e))

    return {
        'status': 'success',
        'killed_processes': killed_count,
        'errors': errors[:5] if errors else []  # Limit errors in response
    }


@shared_task(bind=True, time_limit=60, soft_time_limit=50, on_failure=log_task_failure)
def celery_worker_health_check_task(self):
    """
    Periodic health check task that verifies Celery workers are responsive.

    This task simply runs and returns success. If Celery workers are frozen
    or unresponsive, this task will timeout and the failure will be logged.

    Additionally, it logs memory usage to help detect memory pressure issues
    before they cause OOM kills.
    """
    import subprocess

    logger.info("[HEALTH-CHECK] Celery worker health check running...")

    health_data = {
        'status': 'healthy',
        'worker_id': self.request.id,
        'timestamp': timezone.now().isoformat()
    }

    try:
        # Check memory usage
        result = subprocess.run(
            ['free', '-m'],
            capture_output=True,
            text=True,
            timeout=10
        )
        if result.returncode == 0:
            lines = result.stdout.strip().split('\n')
            for line in lines:
                if line.startswith('Mem:'):
                    parts = line.split()
                    if len(parts) >= 3:
                        total_mb = int(parts[1])
                        used_mb = int(parts[2])
                        free_mb = int(parts[3]) if len(parts) > 3 else 0
                        health_data['memory'] = {
                            'total_mb': total_mb,
                            'used_mb': used_mb,
                            'free_mb': free_mb,
                            'percent_used': round(used_mb / total_mb * 100, 1)
                        }

                        # Warn if memory is critically low (< 500MB free)
                        if free_mb < 500:
                            logger.warning(f"[HEALTH-CHECK] LOW MEMORY WARNING: Only {free_mb}MB free!")
                            health_data['status'] = 'warning'
                            health_data['warning'] = f'Low memory: {free_mb}MB free'

        # Count Chrome processes
        result = subprocess.run(
            ['bash', '-c', 'ps aux | grep -c "[c]hrome"'],
            capture_output=True,
            text=True,
            timeout=10
        )
        if result.returncode == 0:
            chrome_count = int(result.stdout.strip())
            health_data['chrome_processes'] = chrome_count

            # Warn if too many Chrome processes (> 30)
            if chrome_count > 30:
                logger.warning(f"[HEALTH-CHECK] HIGH CHROME COUNT: {chrome_count} processes!")
                health_data['status'] = 'warning'
                health_data['warning'] = f'High Chrome count: {chrome_count}'

    except Exception as e:
        logger.error(f"[HEALTH-CHECK] Error collecting health data: {e}")
        health_data['error'] = str(e)

    logger.info(f"[HEALTH-CHECK] Health check complete: {health_data.get('status')}")
    return health_data


@shared_task(bind=True, max_retries=2, retry_backoff=True, retry_backoff_max=300, retry_jitter=True, time_limit=300, soft_time_limit=280, on_failure=log_task_failure)
def process_company_news_for_rag_task(self, company_id: int, limit: int = 20):
    """
    Background Celery task to process a company's news into the RAG knowledge base.

    This task:
    1. Fetches full content from news URLs
    2. Chunks the text into manageable pieces
    3. Generates embeddings using Voyage AI
    4. Stores chunks in PostgreSQL (NewsChunk) and ChromaDB

    SIGSEGV-SAFE: Uses subprocess isolation to protect against ChromaDB Rust binding crashes.

    Args:
        company_id: ID of the Company to process news for
        limit: Maximum number of news items to process (default 20)

    Returns:
        dict: Processing result with counts
    """
    from .models import Company, NewsChunk
    from core.chromadb_isolated import process_company_news_isolated

    logger.info(f"[RAG TASK] Starting news processing for company {company_id}...")

    try:
        company = Company.objects.get(id=company_id)

        # Check if already has chunks (avoid reprocessing)
        existing_chunks = NewsChunk.objects.filter(company=company).count()
        if existing_chunks > 0:
            logger.info(f"[RAG TASK] Company {company.name} already has {existing_chunks} chunks, skipping")
            return {
                'status': 'skipped',
                'company': company.name,
                'existing_chunks': existing_chunks,
                'message': 'Company already has news chunks processed'
            }

        # Process news using subprocess isolation (protects against SIGSEGV crashes)
        result = process_company_news_isolated(
            company_name=company.name,
            company_id=company.id,
            limit=limit,
            timeout=180  # 3 minute timeout
        )

        if result.get('success'):
            inner_result = result.get('result', {})
            logger.info(f"[RAG TASK] Processed {inner_result.get('news_items_processed', 0)} news items, "
                  f"created {inner_result.get('chunks_created', 0)} chunks for {company.name}")
            return {
                'status': 'success',
                'company': company.name,
                'news_items_processed': inner_result.get('news_items_processed', 0),
                'chunks_created': inner_result.get('chunks_created', 0),
                'errors': inner_result.get('errors')
            }
        elif result.get('crash'):
            # Subprocess crashed (SIGSEGV) but we survived
            logger.warning(f"[RAG TASK] ChromaDB subprocess crashed for {company.name}: {result.get('error')}")
            return {
                'status': 'crash',
                'company': company.name,
                'error': result.get('error', 'Subprocess crashed'),
                'message': 'ChromaDB subprocess crashed (SIGSEGV), worker survived'
            }
        elif result.get('timeout'):
            logger.warning(f"[RAG TASK] Processing timed out for {company.name}")
            return {
                'status': 'timeout',
                'company': company.name,
                'error': 'Processing timed out'
            }
        else:
            error_msg = result.get('error', 'Unknown error')
            logger.error(f"[RAG TASK] Processing failed for {company.name}: {error_msg}")
            return {
                'status': 'error',
                'company': company.name,
                'error': error_msg
            }

    except Company.DoesNotExist:
        logger.info(f"[RAG TASK] Company {company_id} not found")
        return {
            'status': 'error',
            'company_id': company_id,
            'error': f'Company with ID {company_id} not found'
        }

    except Exception as e:
        logger.exception(f"[RAG TASK] Error processing company {company_id}: {str(e)}")

        # Retry on failure
        try:
            self.retry(exc=e)
        except self.MaxRetriesExceededError:
            return {
                'status': 'error',
                'company_id': company_id,
                'error': str(e),
                'message': 'RAG processing failed after retries'
            }



def embed_industry_articles(limit=300):
    """
    Embed industry news headlines (NewsArticle) into news_chunks.

    These are trade-press articles from outside publishers, so their bodies
    are not fetched — the headline is embedded, with source, url and date in
    the metadata. That is enough for semantic "what is happening in the
    sector" retrieval, costs no crawling of third-party sites, and closes the
    last scraped dataset with no vectors: 1,961 articles, zero embedded.

    Postgres rows are written first; if the ChromaDB add then fails, the
    hourly reconcile_chroma_index_task re-embeds exactly the chunks Postgres
    has and Chroma lacks, so nothing is lost either way.
    """
    from .models import NewsArticle, NewsChunk

    pending = list(
        NewsArticle.objects.filter(is_visible=True)
        .exclude(id__in=NewsChunk.objects.filter(news_article__isnull=False)
                 .values('news_article_id'))
        .select_related('source')
        .order_by('-published_at')[:limit]
    )
    if not pending:
        return {'embedded': 0, 'skipped': 0}

    rows, ids, docs, metas = [], [], [], []
    skipped = 0
    for a in pending:
        text = (a.title or '').strip()
        if len(text) < 15:
            skipped += 1
            continue
        chroma_id = f"news_article_{a.id}_chunk_0"
        rows.append(NewsChunk(
            company=None, news_article=a, content_type='news_article',
            chunk_index=0, text=text, token_count=max(1, len(text) // 4),
            chroma_id=chroma_id, source_title=text[:500],
            source_url=a.url or '',
            source_date=a.published_at.date() if a.published_at else None,
        ))
        ids.append(chroma_id)
        docs.append(text)
        metas.append({
            'chunk_index': 0,
            'company_id': 0,          # Chroma rejects None; 0 matches no company
            'company': '',
            'source_id': a.id,
            'content_type': 'news_article',
            'title': text[:100],
            'url': a.url or '',
            'date': str(a.published_at.date()) if a.published_at else '',
        })

    NewsChunk.objects.bulk_create(rows, ignore_conflicts=True)

    try:
        from core.chroma_client import chroma_client
        from mcp_servers.embeddings import get_embedding_function

        # The worker's one client (core/chroma_client.py): one per run piled
        # up in chromadb's process-wide cache.
        collection = chroma_client().get_or_create_collection(
            name='news_chunks', metadata={'hnsw:space': 'cosine'},
            embedding_function=get_embedding_function(),
        )
        for start in range(0, len(ids), 200):
            collection.add(ids=ids[start:start + 200],
                           documents=docs[start:start + 200],
                           metadatas=metas[start:start + 200])
    except Exception:
        logger.exception(
            "Industry-article embed: Postgres rows written but the ChromaDB "
            "add failed for %d article(s); reconcile_chroma_index_task will "
            "repair them.", len(ids))

    logger.info("[NEWS RAG] industry articles embedded: %d (skipped %d)",
                len(rows), skipped)
    return {'embedded': len(rows), 'skipped': skipped}



# The nightly embed's time budget. Each company runs in a subprocess killed
# at NEWS_EMBED_COMPANY_TIMEOUT (VR Resources hit it on 2026-09-20 and -27).
# The loop draws another company only while that ceiling plus
# NEWS_EMBED_TAIL_RESERVE still fits inside the soft limit, so the last
# subprocess has ended before the soft limit and the hard kill. A hard kill
# SIGKILLs only the pool process: a subprocess.run child still running is
# orphaned (~1-1.3 GB of torch + voyage in the celery-scrape cgroup,
# MemoryMax 4800M) just as the 04:00 / 04:05 hunts start their browsers.
# The reserve covers embed_industry_articles (7-8 headlines a night
# 2026-09-18..29, one Voyage request and one Chroma add, plus the ~16 s
# voyage/torch import the first time a pool process makes it) and the
# difference between Celery's timer start and this function's.
NEWS_EMBED_COMPANY_TIMEOUT = 180
NEWS_EMBED_TAIL_RESERVE = 120


def _news_embed_clock():
    """time.monotonic, under a name tests can patch without patching it for every caller."""
    import time
    return time.monotonic()


@shared_task(bind=True, time_limit=3600, soft_time_limit=3540, on_failure=log_task_failure)
def embed_recent_news_for_rag_task(self, days: int = 7, max_companies: int = 40,
                                   limit_per_company: int = 10, dry_run: bool = False):
    """
    Embed recently published news that has no vectors yet.

    Nothing was keeping the news_chunks collection current. The only writer,
    process_company_news_for_rag_task, is called from the onboard_company
    command alone, and it returns early if the company has ANY chunk at all —
    so the 84 companies that were embedded once at onboarding never gained
    another vector, and the other 312 never gained a first one. Coverage sat
    at 8% of NewsRelease with nothing added since 2026-01-29.

    This runs item-wise instead: it looks only at companies whose recent news
    is missing chunks, and leans on _process_company_news, which already skips
    individual items that have them.

    Deliberately bounded. An item without a stored body means fetching its
    article — roughly 9 seconds each. A day's new releases is about 20 items,
    a couple of minutes; the full historical backlog is 30,000 items and some
    38 hours of crawling, which belongs in a supervised command, not a beat
    schedule. `max_companies` is the ceiling that keeps a quiet day cheap and
    a surprise flood from turning into an all-night crawl.

    The cap alone does not bound the run's length: 70 companies at the 180 s
    subprocess ceiling is 12,600 s against a 3,540 s soft limit. The loop
    therefore also stops drawing companies once another one could run past
    the soft limit (see NEWS_EMBED_TAIL_RESERVE), and leaves the rest to the
    next night's random draw.

    Args:
        days: how far back to consider news
        max_companies: most companies to touch in one run
        limit_per_company: most news items to look at per company
        dry_run: report what would be processed, embed nothing
    """
    from datetime import timedelta

    from celery.exceptions import SoftTimeLimitExceeded

    from .models import Company, NewsChunk, NewsRelease
    from core.chromadb_isolated import process_company_news_isolated

    started = _news_embed_clock()
    # A per-call soft_time_limit (apply_async) arrives in request.timelimit
    # as (hard, soft); the beat entry sets none, so the decorator's 3540 s.
    soft_limit = ((getattr(self.request, 'timelimit', None) or (None, None))[1]
                  or self.soft_time_limit or 3540)

    def seconds_left():
        return soft_limit - (_news_embed_clock() - started)

    cutoff = timezone.localtime().date() - timedelta(days=days)

    embedded_nr = NewsChunk.objects.filter(
        news_release__isnull=False).values('news_release_id')

    # Companies with recent news that has no vectors. NewsRelease only:
    # CompanyNews is retired (2026-11-26) and never embedded.
    from core.news_bodies import FINAL, MAX_ATTEMPTS
    pending = set(
        NewsRelease.objects
        .filter(release_date__gte=cutoff)
        .exclude(id__in=embedded_nr)
        # Text-less rows the body fetch has given up on are not pending:
        # they would hold their company in this set every night.
        .exclude(Q(full_text='') & (Q(body_status__in=FINAL) | Q(body_attempts__gte=MAX_ATTEMPTS)))
        .values_list('company_id', flat=True)
    )

    # Shuffled, not sorted. With pending above the cap, a stable order means
    # the same low-id companies claim the slots every night — a company whose
    # links are dead re-fails daily while high-id companies never get a first
    # attempt until its items age out of the window. Random order spreads the
    # cap fairly across nights.
    import random
    pending_list = list(pending)
    random.shuffle(pending_list)
    company_ids = pending_list[:max_companies]
    logger.info(
        "[NEWS RAG] %d companies have unembedded news since %s; processing %d "
        "(cap %d)%s",
        len(pending), cutoff, len(company_ids), max_companies,
        " [DRY RUN]" if dry_run else "",
    )

    if dry_run:
        names = list(
            Company.objects.filter(id__in=company_ids)
            .values_list('name', flat=True)[:20]
        )
        return {
            'status': 'dry_run',
            'companies_pending': len(pending),
            'would_process': len(company_ids),
            'sample': names,
        }

    processed = chunks = failed = attempted = deferred = 0
    for index, company_id in enumerate(company_ids):
        # Start a company only if its subprocess, at its full timeout, ends
        # with the tail reserve still left before the soft limit.
        left = seconds_left()
        if left < NEWS_EMBED_COMPANY_TIMEOUT + NEWS_EMBED_TAIL_RESERVE:
            deferred = len(company_ids) - index
            logger.warning(
                "[NEWS RAG] stopping with %.0f s of the %d s soft limit left; "
                "%d of %d drawn companies left for the next run",
                left, soft_limit, deferred, len(company_ids),
            )
            break
        company = Company.objects.filter(id=company_id).first()
        if not company:
            continue
        attempted += 1
        try:
            result = process_company_news_isolated(
                company_name=company.name,
                company_id=company.id,
                limit=limit_per_company,
                timeout=NEWS_EMBED_COMPANY_TIMEOUT,
            )
        except SoftTimeLimitExceeded:
            # SoftTimeLimitExceeded subclasses Exception. Counted as one failed
            # company below, the loop would start another subprocess that the
            # hard kill 60 s later orphans.
            raise
        except Exception as exc:
            failed += 1
            logger.warning("[NEWS RAG] %s raised: %s", company.name, exc)
            continue

        if result.get('success'):
            inner = result.get('result', {})
            processed += inner.get('news_items_processed', 0)
            chunks += inner.get('chunks_created', 0)
        else:
            # A SIGSEGV in the Chroma binding is why this runs in a subprocess
            # at all; one bad company must not end the run.
            failed += 1
            logger.warning(
                "[NEWS RAG] %s failed: %s", company.name,
                result.get('error', 'unknown'),
            )

    # Industry headlines ride along: no fetching, a handful a day. Skipped
    # only if a company overran the budget above, which the subprocess timeout
    # should prevent. process_company_news_isolated catches every Exception,
    # so a soft limit that fired inside it (after subprocess.run had killed its
    # child) comes back as a plain failure; this check keeps the task from
    # then running into the hard kill.
    left = seconds_left()
    if left >= NEWS_EMBED_TAIL_RESERVE:
        industry = embed_industry_articles(limit=300)
    else:
        logger.warning("[NEWS RAG] %.0f s of the soft limit left; industry "
                       "headlines wait for the next run", left)
        industry = {'embedded': 0, 'skipped': 0, 'deferred_for_time': True}

    logger.info(
        "[NEWS RAG] done — %d companies, %d items embedded, %d chunks, %d failed"
        ", %d left for the next run",
        attempted, processed, chunks, failed, deferred,
    )
    return {
        'status': 'success',
        'companies_pending': len(pending),
        'companies_processed': attempted,
        'companies_left_for_next_run': deferred,
        'news_items_embedded': processed,
        'chunks_created': chunks,
        'failed': failed,
        'industry_articles': industry,
    }


@shared_task(bind=True, time_limit=600, soft_time_limit=580, on_failure=log_task_failure)
def store_company_profile_in_rag_task(self, company_id: int):
    """
    Background task to store a company's profile in the RAG knowledge base.

    Stores company overview, description, tagline, stock info, and project summaries
    in ChromaDB for semantic search.

    SIGSEGV-SAFE: Uses subprocess isolation to protect against ChromaDB Rust binding crashes.

    Args:
        company_id: ID of the Company to store profile for

    Returns:
        dict: Storage result
    """
    from core.chromadb_isolated import store_company_profile_isolated

    logger.info(f"[RAG TASK] Storing profile for company {company_id} (subprocess-isolated)...")

    try:
        result = store_company_profile_isolated(company_id=company_id, timeout=120)

        if result.get('success'):
            inner_result = result.get('result', {})
            if inner_result.get('status') == 'skipped':
                return inner_result
            logger.info(f"[RAG TASK] Stored {inner_result.get('chars_stored', 0)} chars of profile for {inner_result.get('company', 'unknown')}")
            return inner_result
        elif result.get('crash'):
            logger.warning(f"[RAG TASK] ChromaDB subprocess crashed for company {company_id}: {result.get('error')}")
            return {
                'status': 'crash',
                'company_id': company_id,
                'error': result.get('error', 'Subprocess crashed'),
                'message': 'ChromaDB subprocess crashed (SIGSEGV), worker survived'
            }
        elif result.get('timeout'):
            logger.warning(f"[RAG TASK] Profile storage timed out for company {company_id}")
            return {
                'status': 'timeout',
                'company_id': company_id,
                'error': 'Processing timed out'
            }
        else:
            error_msg = result.get('error', 'Unknown error')
            logger.error(f"[RAG TASK] Profile storage failed for company {company_id}: {error_msg}")
            return {'status': 'error', 'error': error_msg}

    except Exception as e:
        logger.error(f"[RAG TASK] Error storing profile for {company_id}: {str(e)}")
        return {'status': 'error', 'error': str(e)}


# Weekly mail: one send per (user, kind, week), logged in WeeklyMailLog.
# Under acks_late a worker lost mid-loop redelivers the task, which used to
# mail everyone again; and with no time limit a stuck send ran into the next
# beat tick (audit 2026-10-24). The soft limit stops the loop cleanly; the
# users not yet logged go out on the next run or redelivery.
WEEKLY_MAIL_TIME_LIMIT = 1500
WEEKLY_MAIL_SOFT_LIMIT = 1440


def _weekly_mail_sent_to(kind: str, week_ending) -> set:
    from core.models.users import WeeklyMailLog
    return set(WeeklyMailLog.objects.filter(kind=kind, week_ending=week_ending)
               .values_list('user_id', flat=True))


def _log_weekly_mail(user, kind: str, week_ending) -> None:
    from core.models.users import WeeklyMailLog
    WeeklyMailLog.objects.get_or_create(user=user, kind=kind, week_ending=week_ending)


@shared_task(bind=True, time_limit=WEEKLY_MAIL_TIME_LIMIT, soft_time_limit=WEEKLY_MAIL_SOFT_LIMIT,
             on_failure=log_task_failure)
def send_weekly_briefings_task(self):
    """
    Email the weekly watchlist briefing to every opted-in user (runs Saturdays).
    It carries the reader's "Ask this every Saturday" Socrates answers too
    (tasks_socrates.recurring_answers, asked at 6 AM), so a reader with an
    empty watchlist still gets the email when there are answers: that
    section alone. A reader with neither gets the week at the five largest
    JMI Gold members and "Pick your metals" while
    SATURDAY_SAMPLE_FOR_EMPTY_WATCHLIST is on (2026-12-08; about 170 of the
    accounts with the email on watched nothing that day), and is skipped
    otherwise. Readers already mailed for this week are skipped.
    """
    from django.conf import settings

    from core.models import User
    from core.views.dashboard import build_briefing, briefing_email_token, saturday_sample_briefing
    from core.email_service import EmailService
    from core.tasks_socrates import recurring_answers

    users = User.objects.filter(
        email_briefing_enabled=True, is_active=True,
    ).exclude(email='')

    # Keyed on the week the briefing covers, not the day it is sent: a run
    # finished after midnight, or re-run on Tuesday to complete a partial
    # send, would otherwise mail everyone twice. (review 2026-10-31)
    week = _most_recent_friday()
    done = _weekly_mail_sent_to('briefing', week)
    sent = skipped = failed = already = sampled = 0
    sample_on = bool(getattr(settings, 'SATURDAY_SAMPLE_FOR_EMPTY_WATCHLIST', False))
    sample = None   # the sample list's week, built once, for the first reader who needs it
    try:
        for user in users:
            if user.id in done:
                already += 1
                continue
            try:
                # weekly: the headline leads with the week, not the session.
                briefing = build_briefing(user, weekly=True)
                try:
                    recurring = recurring_answers(user)
                except Exception as e:
                    # The watchlist part still goes out without them.
                    logger.error(f"Recurring answers failed for user {user.id}: {e}")
                    recurring = []
                if not briefing.get('has_watchlist') and not recurring:
                    if not sample_on:
                        skipped += 1
                        continue
                    if sample is None:
                        sample = saturday_sample_briefing() or {}
                    if not sample:
                        skipped += 1
                        continue
                    briefing = sample
                    sampled += 1
                token = briefing_email_token(user)
                unsubscribe_url = (
                    'https://juniorminingintelligence.com'
                    f'/api/briefing-email/unsubscribe/?token={token}'
                )
                if EmailService.send_weekly_briefing(user, briefing, unsubscribe_url,
                                                     recurring=recurring):
                    _log_weekly_mail(user, 'briefing', week)
                    sent += 1
                else:
                    failed += 1
            except SoftTimeLimitExceeded:
                raise
            except Exception as e:
                logger.error(f"Weekly briefing failed for user {user.id}: {str(e)}")
                failed += 1
    except SoftTimeLimitExceeded:
        logger.error(f"Weekly briefings: soft time limit after sent={sent}; "
                     f"the rest go out on the next run")

    logger.info(
        f"Weekly briefings: sent={sent} skipped={skipped} failed={failed} already_sent={already} "
        f"sample={sampled}"
    )
    return {'sent': sent, 'skipped': skipped, 'failed': failed, 'already_sent': already,
            'sample': sampled}


# =============================================================================
# Weekly industry report (Friday 5:30 PM ET, after fetch_stock_prices_task)
# =============================================================================

def _most_recent_friday(today=None):
    """Return today if today is Friday, else the previous Friday."""
    from datetime import date, timedelta
    d = today or timezone.localtime().date()
    # weekday(): Mon=0 ... Fri=4 ... Sun=6
    return d - timedelta(days=(d.weekday() - 4) % 7)


def _build_weekly_industry_report(wk, started, stored_narrative=None):
    """Build and store one week's report. On failure the row is marked failed
    and the error re-raised for the task to retry. `stored_narrative` (kept
    by an earlier attempt that failed past the Claude call) is reused rather
    than paid for again (2026-10-24)."""
    from django.core.files.base import ContentFile

    from core.models import WeeklyIndustryReport
    from core.reports.weekly_industry import collect_weekly_data
    from core.reports.scoring import annotate
    from core.reports.narrative import attach_narrative
    from core.reports.render import render_report

    report, _ = WeeklyIndustryReport.objects.update_or_create(
        week_ending=wk,
        defaults={'status': 'generating', 'generated_at': started, 'error_message': ''},
    )

    try:
        data = collect_weekly_data(wk)
        data = annotate(data)
        if stored_narrative:
            data = {**data, 'narrative': stored_narrative}
        else:
            data = attach_narrative(data)
            # Keep the narrative before rendering: a failure past this point
            # retries without a second Claude call.
            report.data_snapshot = data
            report.save(update_fields=['data_snapshot', 'updated_at'])

        html, pdf_bytes = render_report(data)

        report.html = html
        report.data_snapshot = data
        report.executive_summary = (data.get('narrative') or {}).get('executive_summary', '')

        if pdf_bytes:
            report.pdf_file.save(
                f'weekly-{wk.isoformat()}.pdf',
                ContentFile(pdf_bytes),
                save=False,
            )

        report.status = 'completed'
        report.generation_duration_seconds = int((timezone.now() - started).total_seconds())
        report.save()

    except Exception as exc:
        logger.exception("Weekly industry report generation failed for %s", wk)
        report.status = 'failed'
        report.error_message = f"{type(exc).__name__}: {exc}"
        report.generation_duration_seconds = int((timezone.now() - started).total_seconds())
        report.save()
        raise
    return report


@shared_task(bind=True, max_retries=2, default_retry_delay=600,
             time_limit=WEEKLY_MAIL_TIME_LIMIT, soft_time_limit=WEEKLY_MAIL_SOFT_LIMIT)
def generate_weekly_industry_report_task(self, week_ending: str = None, force: bool = False):
    """
    Build the Friday weekly industry report. Idempotent on (week_ending):
    a week already `completed` is not rebuilt unless `force`, only the mail
    not yet logged goes out; a retry after a failure reuses the stored
    narrative rather than paying for a second Claude call (2026-10-24).

    Args:
        week_ending: Optional 'YYYY-MM-DD'. Defaults to the most recent
            Friday in local time (so the scheduled 5:30 PM ET run picks up
            today's date when running on a Friday).
        force: Rebuild (and re-narrate) a week that is already completed.
    """
    from datetime import date as date_cls

    from core.models import User, WeeklyIndustryReport
    from core.email_service import EmailService
    from core.views.dashboard import weekly_report_email_token

    if week_ending:
        wk = date_cls.fromisoformat(week_ending)
    else:
        wk = _most_recent_friday()

    started = timezone.now()

    existing = WeeklyIndustryReport.objects.filter(week_ending=wk).first()
    built = False
    if existing is not None and existing.status == 'completed' and not force:
        # A redelivery or a second trigger: the report stands; only the
        # recipients not yet logged are left to do.
        report = existing
        logger.info(f"Weekly industry report {wk.isoformat()} already completed; mail only")
    else:
        stored_narrative = None
        if existing is not None and not force:
            stored_narrative = (existing.data_snapshot or {}).get('narrative') or None
        try:
            report = _build_weekly_industry_report(wk, started, stored_narrative)
        except Exception as exc:
            raise self.retry(exc=exc)
        built = True

    # Email every account that has not opted out (default on since 2026-09-22).
    # Each message carries its own signed one-click unsubscribe link. One
    # send per user per week (WeeklyMailLog); the soft limit ends the loop
    # and the rest go out on the redelivery.
    public_url = f"https://juniorminingintelligence.com/api/reports/weekly/{wk.isoformat()}/"
    done = _weekly_mail_sent_to('industry_report', wk)
    sent = failed = already = 0
    try:
        for user in User.objects.filter(
            email_weekly_industry_report_enabled=True, is_active=True,
        ).exclude(email=''):
            if user.id in done:
                already += 1
                continue
            try:
                unsubscribe_url = (
                    'https://juniorminingintelligence.com'
                    f'/api/weekly-report-email/unsubscribe/?token={weekly_report_email_token(user)}'
                )
                if EmailService.send_weekly_industry_report(
                    user, report, public_url, unsubscribe_url,
                ):
                    _log_weekly_mail(user, 'industry_report', wk)
                    sent += 1
                else:
                    failed += 1
            except SoftTimeLimitExceeded:
                raise
            except Exception as e:
                logger.error(f"Weekly industry report email failed for user {user.id}: {e}")
                failed += 1
    except SoftTimeLimitExceeded:
        logger.error(f"Weekly industry report {wk.isoformat()}: soft time limit after "
                     f"emails_sent={sent}; the rest go out on the next run")

    logger.info(
        f"Weekly industry report week_ending={wk.isoformat()} "
        f"status={report.status} duration={report.generation_duration_seconds}s "
        f"emails_sent={sent} emails_failed={failed} already_sent={already}"
    )

    # Announce it on X. Off until X_AUTOPOST_ENABLED is set, so the first
    # weeks can be previewed with `manage.py post_weekly_to_x` instead.
    # Only when this run built the report: a mail-only redelivery must not
    # announce it again.
    from django.conf import settings
    if built and getattr(settings, 'X_AUTOPOST_ENABLED', False):
        post_weekly_report_to_x_task.delay(wk.isoformat())
    if built:
        # Tell Bing the new report and roundup pages exist, plus their indexes.
        indexnow_submit_task.delay([
            f"https://juniorminingintelligence.com/reports/weekly/{wk.isoformat()}",
            f"https://juniorminingintelligence.com/reports/financings/{wk.isoformat()}",
            "https://juniorminingintelligence.com/reports/weekly",
            "https://juniorminingintelligence.com/reports/financings",
        ])

    return {
        'week_ending': wk.isoformat(),
        'status': report.status,
        'duration_seconds': report.generation_duration_seconds,
        'built': built,
        'emails_sent': sent,
        'emails_failed': failed,
        'emails_already_sent': already,
    }


@shared_task(bind=True, max_retries=3, default_retry_delay=600, on_failure=log_task_failure)
def indexnow_submit_task(self, urls: list):
    """Ping IndexNow with changed URLs. Retries on 429 and 5xx only."""
    from core.social.indexnow import IndexNowError, submit_urls

    try:
        return submit_urls(urls)
    except IndexNowError as exc:
        text = str(exc)
        if text.startswith('HTTP 429') or text.startswith('HTTP 5'):
            raise self.retry(exc=exc)
        logger.error("IndexNow submission failed: %s", text)
        return {'status': 'failed', 'error': text}


@shared_task(bind=True, max_retries=2, default_retry_delay=900, on_failure=log_task_failure)
def post_weekly_report_to_x_task(self, week_ending: str, force: bool = False):
    """Post one week's industry report to X, exactly once.

    Idempotent on the report row: a week that already carries x_post_id is
    skipped unless force=True. Every post is billed by X, so the guard is the
    record on the row, not the task's own memory.
    """
    from datetime import date as date_cls

    from core.models import WeeklyIndustryReport
    from core.social.weekly_post import compose_weekly_post
    from core.social.x_client import XNotConfigured, XPostError, post_to_x

    wk = date_cls.fromisoformat(week_ending)
    report = WeeklyIndustryReport.objects.filter(week_ending=wk, status='completed').first()
    if not report:
        logger.warning("X post skipped: no completed weekly report for %s", week_ending)
        return {'week_ending': week_ending, 'posted': False, 'reason': 'no_report'}
    if report.x_post_id and not force:
        logger.info("X post skipped: %s already posted as %s", week_ending, report.x_post_id)
        return {'week_ending': week_ending, 'posted': False, 'reason': 'already_posted',
                'x_post_id': report.x_post_id}

    text = compose_weekly_post(report.week_ending, report.data_snapshot)
    try:
        data = post_to_x(text)
    except XNotConfigured as exc:
        logger.error("X post skipped for %s: %s", week_ending, exc)
        return {'week_ending': week_ending, 'posted': False, 'reason': 'not_configured'}
    except XPostError as exc:
        # 4xx means the request itself is wrong (auth, permissions, duplicate
        # text, no credit); retrying would only be billed again if it got
        # through. Only retry on 5xx.
        if str(exc).startswith('HTTP 5'):
            raise self.retry(exc=exc)
        raise

    report.x_post_id = str(data.get('id') or '')
    report.x_posted_at = timezone.now()
    report.save(update_fields=['x_post_id', 'x_posted_at', 'updated_at'])
    logger.info("Weekly report %s posted to X as %s", week_ending, report.x_post_id)
    # The week's Phrase of the Week, when the editor published it before the
    # report went out, goes under the post as a reply (2026-12-05). Never
    # raises: the weekly post stands either way.
    from core.phrase_of_the_week import post_reply_to_weekly
    phrase_post = post_reply_to_weekly(wk, report.x_post_id)
    if phrase_post:
        logger.info("Phrase of the Week %s posted to X as %s", week_ending, phrase_post)
    return {'week_ending': week_ending, 'posted': True, 'x_post_id': report.x_post_id, 'text': text}


# =============================================================================
# CHROMADB / POSTGRESQL INDEX RECONCILIATION
# =============================================================================

@shared_task(bind=True, time_limit=900, soft_time_limit=840, on_failure=log_task_failure)
def backfill_document_dates_task(self):
    """Date documents the GPU worker ingested without one.

    The GPU worker inserts document_date NULL because it has no publication
    date at insert time, and stamping today's date made every document look
    simultaneous — which collapsed Resource Growth's timeline and left Grade
    Ranker unable to tell which estimate superseded which. The text lands in
    Postgres a moment later, so the date is recovered here rather than guessed
    there.

    A no-op when nothing is undated.
    """
    from io import StringIO

    from django.core.management import call_command

    out = StringIO()
    call_command('backfill_document_dates', stdout=out)
    summary = next((ln for ln in out.getvalue().splitlines() if 'recovered' in ln), '')
    logger.info("backfill_document_dates: %s", summary or 'nothing to do')
    return summary


@shared_task(bind=True, time_limit=1800, soft_time_limit=1740, on_failure=log_task_failure)
def reconcile_chroma_index_task(self, repair_limit=2000):
    """
    Detect and heal drift between PostgreSQL chunk rows and the ChromaDB index.

    `RAGManager.store_document_chunks` commits DocumentChunk rows (chroma_id
    included) before embedding them, and the two steps share no transaction. A
    Voyage timeout therefore leaves Postgres asserting an index entry that was
    never written. That went unnoticed until the index had drifted to 3,147
    vectors against 32,228 rows — roughly 90% of the technical corpus silently
    unsearchable, with no error anywhere.

    This task closes that loop. Small drift is repaired in place so it never
    accumulates; drift larger than `repair_limit` is left alone and logged at
    ERROR, because a large gap means something systemic broke and re-embedding
    tens of thousands of chunks unattended would burn API budget without
    addressing the cause. Run `manage.py reindex_chroma` for that.

    Args:
        repair_limit: Maximum chunks to re-embed per collection per run.
                      0 disables repair (report only).
    """
    from .models import DocumentChunk, NewsChunk

    logger.info("[CHROMA-RECONCILE] Starting index reconciliation...")

    try:
        from mcp_servers.rag_utils import RAGManager
        rag = RAGManager()
    except Exception as exc:
        logger.error(f"[CHROMA-RECONCILE] Could not open ChromaDB: {exc}")
        return {'success': False, 'error': str(exc)}

    collections = [
        ('document_chunks', rag.collection, DocumentChunk),
        ('news_chunks', rag.news_collection, NewsChunk),
    ]

    report = {}
    healthy = True

    for name, collection, model in collections:
        pg_count = model.objects.exclude(chroma_id__isnull=True).exclude(chroma_id='').count()

        try:
            chroma_count = collection.count()
        except Exception as exc:
            # A count that aborts means a corrupt segment — that is how the
            # news_chunks collection failed, and it takes the worker with it.
            logger.error(
                f"[CHROMA-RECONCILE] {name}: count() failed ({exc}). "
                f"Segment may be corrupt — rebuild with "
                f"`manage.py reindex_chroma --collection {name} --rebuild`."
            )
            report[name] = {'postgres': pg_count, 'chroma': None, 'error': str(exc)}
            healthy = False
            continue

        drift = pg_count - chroma_count
        entry = {'postgres': pg_count, 'chroma': chroma_count, 'drift': drift, 'repaired': 0}

        if drift <= 0:
            logger.info(f"[CHROMA-RECONCILE] {name}: in sync ({pg_count:,})")
            report[name] = entry
            continue

        healthy = False
        pct = (drift / pg_count * 100) if pg_count else 0
        logger.warning(
            f"[CHROMA-RECONCILE] {name}: {drift:,} chunks missing "
            f"({pct:.1f}% of {pg_count:,})"
        )

        if not repair_limit:
            report[name] = entry
            continue

        if drift > repair_limit:
            logger.error(
                f"[CHROMA-RECONCILE] {name}: drift of {drift:,} exceeds the "
                f"{repair_limit:,}-chunk repair limit — not auto-repairing. "
                f"Investigate, then run `manage.py reindex_chroma`."
            )
            report[name] = entry
            continue

        entry['repaired'] = _repair_chroma_gap(name, collection, repair_limit)
        entry['drift_after'] = pg_count - entry['repaired'] - chroma_count
        report[name] = entry

    logger.info(f"[CHROMA-RECONCILE] Done. healthy={healthy} report={report}")
    return {'success': True, 'healthy': healthy, 'collections': report}


def _repair_chroma_gap(name, collection, limit):
    """
    Re-embed chunks Postgres claims are indexed but ChromaDB does not hold.

    Returns the number of vectors actually added, measured from the collection
    itself rather than trusting the command's own tally.
    """
    from django.core.management import call_command
    from io import StringIO

    try:
        before = collection.count()
    except Exception as exc:
        logger.error(f"[CHROMA-RECONCILE] {name}: cannot count before repair: {exc}")
        return 0

    out = StringIO()
    try:
        call_command(
            'reindex_chroma',
            collection=('documents' if name == 'document_chunks' else 'news'),
            limit=limit,
            batch_size=128,
            stdout=out,
            stderr=out,
        )
    except Exception as exc:
        logger.error(f"[CHROMA-RECONCILE] {name}: repair failed: {exc}")
        return 0

    try:
        added = max(0, collection.count() - before)
    except Exception:
        added = 0

    logger.info(f"[CHROMA-RECONCILE] {name}: re-embedded {added:,} chunks")
    return added


@shared_task
def notify_expiring_comp_grants_task(days_ahead: int = 5):
    """Warn early-access comp-grant holders before their access lapses.

    Comp grants carry no Stripe subscription, so nothing external tells the
    holder they are about to drop back to Explorer - PlatformSubscription
    .is_active simply starts returning False once the expiry passes. Without
    this, the first signal a user gets is the product quietly doing less.

    Runs daily. Each subscription is warned once, tracked by
    expiry_notice_sent_at, so a longer window or a re-run can't double-send.
    """
    from django.conf import settings
    from datetime import timedelta

    from .email_service import EmailService
    from .models import PlatformSubscription

    # Free beta: access doesn't lapse (effective_tier is forced to Prospector),
    # so an "your early access ends" upsell would be both wrong and off-message.
    # The beat entry stays; this early-exit is the whole off switch. The unsent
    # notices simply wait — grants re-issued by `manage.py end_beta` clear
    # expiry_notice_sent_at, and the warnings resume when the flag drops.
    if getattr(settings, 'BETA_FREE_ACCESS', False):
        logger.info("[GRANT-EXPIRY] skipped: BETA_FREE_ACCESS is on")
        return {'sent': 0, 'skipped': 0, 'failed': 0, 'beta': True}

    now = timezone.now()
    cutoff = now + timedelta(days=days_ahead)

    candidates = PlatformSubscription.objects.select_related('user').filter(
        stripe_subscription_id='',      # comp grants only
        expiry_notice_sent_at__isnull=True,
        tier__in=('prospector', 'miner'),
    )

    promo_code = getattr(settings, 'STRIPE_LAUNCH_PROMO_CODE', '') or None

    sent = skipped = failed = 0
    for sub in candidates:
        expiry = sub.trial_end or sub.current_period_end
        # No expiry means the grant never lapses, so there is nothing to warn about.
        if expiry is None or expiry > cutoff:
            skipped += 1
            continue
        if not sub.is_active:
            # Already lapsed - a warning now would be worse than none.
            skipped += 1
            continue

        # Round up, don't truncate: timedelta.days on 2.9 days gives 2, and the
        # email would tell someone with nearly three days left that they have two.
        import math
        days_left = max(0, math.ceil((expiry - now).total_seconds() / 86400))
        ok = EmailService.send_grant_expiry_notice(
            sub.user, sub, days_left, promo_code=promo_code
        )
        if ok:
            sub.expiry_notice_sent_at = now
            sub.save(update_fields=['expiry_notice_sent_at', 'updated_at'])
            sent += 1
        else:
            failed += 1

    logger.info(
        f"[GRANT-EXPIRY] sent={sent} skipped={skipped} failed={failed} "
        f"(window: {days_ahead}d)"
    )
    return {'sent': sent, 'skipped': skipped, 'failed': failed}


@shared_task(bind=True, max_retries=3, retry_backoff=True, time_limit=120,
             soft_time_limit=110, on_failure=log_task_failure)
def notify_editor_question_task(self, thread_id: int, message_id: int):
    """Email the editor about a new "Message the Editor" question.

    Dispatched from EditorChatConsumer, which runs in the ASGI event loop -
    send_mail is a blocking SMTP round trip and must not happen there.

    Throttled to one email per thread per 15 minutes: someone typing four
    short messages in a row is one question, not four, and the inbox link is
    the same either way. The key is claimed BEFORE the send so a retry storm
    can't multiply the mail - but it is released again on failure, because a
    throttle that outlives a failed send silently eats the retry, and the
    question the editor never hears about is the whole point of the feature.

    Retries on failure. send_editor_question_notification swallows its own
    exceptions and returns False, so the bool is the only failure signal
    there is; without this, one bad send lost the alert permanently. That is
    exactly what happened to the first two questions on 2026-08-27, when a
    memory-starved box pushed the SMTP call past the soft time limit.
    """
    from celery.exceptions import SoftTimeLimitExceeded
    from .models import EditorQuestionThread, EditorQuestionMessage
    from .notifications import send_editor_question_notification

    throttle_key = f'editor_question_notified:{thread_id}'
    if cache.get(throttle_key):
        logger.info(f"[ASK-EDITOR] alert for thread {thread_id} throttled")
        return {'sent': False, 'reason': 'throttled'}
    cache.set(throttle_key, 1, 15 * 60)

    try:
        thread = EditorQuestionThread.objects.select_related('user').get(id=thread_id)
        message = EditorQuestionMessage.objects.get(id=message_id)
    except (EditorQuestionThread.DoesNotExist, EditorQuestionMessage.DoesNotExist):
        logger.warning(f"[ASK-EDITOR] thread {thread_id} / message {message_id} vanished")
        return {'sent': False, 'reason': 'missing'}

    try:
        sent = send_editor_question_notification(thread, message)
    except SoftTimeLimitExceeded:
        # The send outlived the task. Release the claim so the retry is not
        # throttled out, then let it propagate - re-raising inside the
        # handler is what stops this being swallowed as a silent success.
        cache.delete(throttle_key)
        logger.error(f"[ASK-EDITOR] alert for thread {thread_id} hit the soft time limit")
        raise

    if not sent:
        cache.delete(throttle_key)
        logger.warning(
            f"[ASK-EDITOR] alert for thread {thread_id} failed; "
            f"retry {self.request.retries + 1}/{self.max_retries}"
        )
        raise self.retry(
            exc=RuntimeError(f'editor alert send failed for thread {thread_id}'),
            countdown=30 * (2 ** self.request.retries),
        )

    return {'sent': True}


# Seconds to wait before re-testing a failed credential check. Well inside the
# task's 280s soft limit even if every check fails and is retried.
CREDENTIAL_RECHECK_DELAY = 20

@shared_task(bind=True, time_limit=300, soft_time_limit=280, on_failure=log_task_failure)
def check_credentials_task(self, notify=True):
    """
    Weekly liveness check of every external credential, emailing on failure.

    These credentials all fail silently -- an expired DigitalOcean token stops
    GPU document processing with nothing but 401s in a log, a dead Anthropic key
    drops paying subscribers to the templated briefing because
    _generate_ai_briefing() swallows every exception, and a revoked SendGrid key
    still passes is_configured(), which only inspects the 'SG.' prefix. Without
    this, the first sign of a dead credential is a user noticing something is
    missing, or nobody noticing at all.

    See core/credential_checks.py for what each check does and why.
    """
    import time
    from core.credential_checks import run_checks, send_alert, format_report

    results = run_checks()
    failed = [r for r in results if r.failed]

    if failed:
        # Re-test ONLY what failed, once, after a pause. A weekly alert that
        # cries wolf over a transient DNS hiccup or a provider's 30-second blip
        # gets ignored, and an ignored alert is worse than no alert at all. A
        # credential that is genuinely dead fails both times; a network blip
        # does not. The names in `only` match CheckResult.name for every check.
        time.sleep(CREDENTIAL_RECHECK_DELAY)
        retried = {r.name: r for r in run_checks(only={r.name for r in failed})}
        recovered = sorted(n for n, r in retried.items() if not r.failed)
        if recovered:
            logger.warning('Credential checks recovered on retry, treating as transient: %s', ', '.join(recovered))
        results = [retried.get(r.name, r) for r in results]
        failed = [r for r in results if r.failed]

    # send_alert() builds its own subject; only the body is logged here.
    _, body = format_report(results)

    if failed:
        logger.error('Credential checks: %d FAILING\n%s', len(failed), body)
        if notify:
            send_alert(results)
    else:
        logger.info('Credential checks: all clear\n%s', body)

    return {
        'checked': len(results),
        'failed': len(failed),
        'failures': [{'name': r.name, 'detail': r.detail} for r in failed],
        'results': {r.name: r.status for r in results},
    }


# An existing job for the chosen URL older than this, relative to the release,
# holds a document that was in the corpus before the release announced it.
# The slack covers a site posting the report a few days ahead of its release.
_REPORT_JOB_PREDATES_DAYS = 30


def _report_job_conflict(job, flag):
    """
    Why an EXISTING job for the chosen URL must not close this flag, or ''.

    get_or_create returns a job created long before, and marking the flag
    processed against it abandons the new report for good: nothing re-hunts a
    processed flag, and the morning audit only reverts fresh ingestions. Copper
    Fox's flag #108 closed on its 2021 Van Dyke report this way, and Laramide's
    #232 on the 2025 Westmoreland MRE for a 2026 filing. A job that predates
    the release, or that already closed a flag for a release far apart from
    this one, holds some other event's document.
    """
    from datetime import timedelta

    from mcp_servers.report_hunter import FILING_GRACE_DAYS, FILING_WINDOW_DAYS

    release = flag.news_release.release_date
    if not release:
        return ''
    if job.created_at and (job.created_at.date()
                           < release - timedelta(days=_REPORT_JOB_PREDATES_DAYS)):
        return (f'existing job {job.id} was created {job.created_at:%Y-%m-%d}, '
                f'before this {release} release: an older document')
    span = timedelta(days=FILING_WINDOW_DAYS + FILING_GRACE_DAYS)
    for other in (job.source_report_flags.exclude(id=flag.id)
                  .select_related('news_release').defer('news_release__search_vector')):
        other_release = other.news_release.release_date
        if other_release and abs(other_release - release) > span:
            return (f'existing job {job.id} already closed flag {other.id} '
                    f'({other_release}), {abs(other_release - release).days} days from this release')
    return ''


@shared_task(bind=True, time_limit=3600, soft_time_limit=3480, on_failure=log_task_failure)
def hunt_technical_reports_task(self, flag_ids=None, max_companies=None, dry_run=False,
                                chain_discovery_limit=None):
    """
    Find the technical report each pending NewsReportFlag refers to.

    A flag marks a news release whose title mentions a report; the report itself
    is a separate document on the company's website. This task derives what to
    look for, searches the release page and then the company's technical and
    project pages, ranks candidates, and either queues the best one to the GPU
    or leaves a ranked shortlist for review. A pick only Jev made is held for
    a superuser's approval instead of queued (core/report_queue.py).

    Work is batched by company: 218 pending flags belong to 113 companies, so
    per-flag crawling would fetch the same sites twice over. Flags whose title
    implies no document (drill results, corporate actions, forward-looking
    statements) are filtered out before any browser starts.
    """
    from datetime import timedelta

    from core import report_decisions, report_hunt_digest, report_queue
    from core.models import NewsReportFlag, Project
    from core.security_utils import is_safe_url
    from mcp_servers.report_hunter import (
        AUTO_QUEUE_THRESHOLD,
        FILING_GRACE_DAYS,
        FILING_WINDOW_DAYS,
        HUNTABLE_CATEGORIES,
        HUNT_BACKOFF_DAYS,
        MAX_HUNT_ATTEMPTS,
        build_target,
        gather_company_candidates,
        head_size_mb,
        pick_auto_queue_candidate,
        rank_candidates,
    )

    now = timezone.now()
    today = today_et()  # Toronto's date: the box is UTC, a day ahead from 8 PM ET (2026-10-24)

    HUNT_STATE_FIELDS = [
        'document_category', 'project_name', 'hunt_status',
        'next_hunt_at', 'expected_filing_by',
    ]

    # Documents a superuser already rejected from the queue. Cancelling a job
    # returns its flag to review, so without this the next hunt would rank the
    # same top candidate, auto-queue it again, and the reviewer would cancel it
    # again — an endless loop that spends GPU time on every pass. A rejected URL
    # can still be picked by hand; it just never auto-queues. Loaded once and
    # shared with the approved picks' re-check; a dry run returns before
    # either, so it skips the query.
    rejected_urls = set() if dry_run else report_queue.cancelled_urls()

    # Before the flags are selected, on the scheduled sweep only: a hold
    # nobody decided on in APPROVAL_HOLD_DAYS goes back to 'found' (and is
    # crawled below, this run), and every pick a superuser approved is queued
    # now, so its job rides the droplet this night's batch spins up rather
    # than one of its own at the hour of the click.
    expired = []
    approved = []
    if not dry_run and not flag_ids:
        expired = report_queue.expire_stale_holds(now)
        approved = report_queue.queue_approved_picks(cancelled=rejected_urls)

    # A flag holding a Jev pick, awaiting approval or approved and not yet
    # queued, is never re-hunted, targeted or not: a re-hunt would rewrite
    # the pick a reviewer is about to approve. Rejecting the pick returns
    # the flag to 'found' with a fresh attempt.
    qs = NewsReportFlag.objects.filter(status='pending').exclude(
        hunt_status__in=report_queue.HELD_STATUSES
    ).select_related(
        'news_release__company'
    )
    if flag_ids:
        qs = qs.filter(id__in=flag_ids)
    else:
        # Never searched, or the backoff has elapsed.
        qs = qs.filter(
            Q(next_hunt_at__isnull=True) | Q(next_hunt_at__lte=now)
        ).exclude(hunt_status__in=['auto_queued', 'exhausted', 'not_expected'])

    stats = {
        'considered': 0, 'skipped_no_document': 0, 'companies_crawled': 0,
        'flags_hunted': 0, 'candidates_found': 0, 'auto_queued': 0,
        'awaiting_review': 0, 'not_found': 0, 'exhausted': 0,
        # Of auto_queued, how many were Jev's pick after the regex gates
        # blocked every candidate. jev_asked counts the flags handed to the
        # Jev step, so an open breaker or a failed call still counts: it is
        # attempts, not calls billed.
        'jev_asked': 0, 'jev_queued': 0,
        # Jev picks that cleared every gate and were held for a superuser
        # (JEV['REPORT_PICK_REQUIRE_APPROVAL']) instead of queued.
        'awaiting_approval': 0,
        # Approved picks queued at the start of this run, and those the
        # re-check sent back to awaiting approval; holds released after
        # APPROVAL_HOLD_DAYS; flags a reviewer changed while the run crawled
        # (left as the reviewer set them).
        'approved_queued': sum(1 for a in approved if a.queued),
        'approved_bounced': sum(1 for a in approved if not a.queued),
        'expired_holds': len(expired),
        'skipped_changed': 0,
    }

    # Triage first, so a company whose flags all lack a document never gets
    # crawled at all.
    by_company = {}
    # Project names for every company involved, in one query rather than one
    # per flag. Flags cluster heavily by company — 218 of them across 113
    # companies — so the per-flag lookup repeated the same query about twice
    # over for no benefit.
    flags = list(qs)
    # hunt_status as each flag was loaded: a hold or queue at the end of the
    # run is written only if the row still reads so (a reviewer may have
    # submitted, dismissed or approved it while the crawl ran).
    loaded_hunt_status = {f.id: f.hunt_status for f in flags}
    projects_by_company = {}
    company_ids = {f.news_release.company_id for f in flags}
    if company_ids:
        for cid, pname in Project.objects.filter(
                company_id__in=company_ids).values_list('company_id', 'name'):
            names = projects_by_company.setdefault(cid, [])
            if len(names) < 40:  # same per-company cap as before
                names.append(pname)

    for flag in flags:
        stats['considered'] += 1
        company = flag.news_release.company
        project_names = projects_by_company.get(company.id, [])
        target = build_target(flag, project_names)

        flag.document_category = target.category
        flag.project_name = target.project

        if flag.news_release.release_date:
            flag.expected_filing_by = (
                flag.news_release.release_date
                + timedelta(days=FILING_WINDOW_DAYS + FILING_GRACE_DAYS)
            )

        if target.category not in HUNTABLE_CATEGORIES:
            flag.hunt_status = 'not_expected'
            flag.next_hunt_at = None
            stats['skipped_no_document'] += 1
            if not dry_run:
                flag.save(update_fields=HUNT_STATE_FIELDS)
            continue

        # Give up once the filing window plus grace has passed with nothing
        # found. Continuing to crawl costs browser time for a report that was
        # either never filed or is not on the site. A flag with no attempt on
        # record gets one crawl whatever the date: report_queue.reject_pick,
        # expire_stale_holds and report_hunt_backlog --apply all set
        # hunt_attempts back to 0 so the flag is searched once more, since a
        # flag held for approval is dropped from every hunt and the report
        # may have been posted meanwhile; rejecting a pick after the window
        # closed used to mark the flag exhausted here without a crawl.
        window_closed = (
            flag.expected_filing_by
            and today > flag.expected_filing_by
            and flag.hunt_attempts > 0
        )
        if window_closed or flag.hunt_attempts >= MAX_HUNT_ATTEMPTS:
            flag.hunt_status = 'exhausted'
            flag.next_hunt_at = None
            stats['exhausted'] += 1
            if not dry_run:
                flag.save(update_fields=HUNT_STATE_FIELDS)
            continue

        by_company.setdefault(company.id, {'company': company, 'items': []})
        by_company[company.id]['items'].append((flag, target))

    if max_companies:
        by_company = dict(list(by_company.items())[:max_companies])

    logger.info(
        f"[HUNT] {stats['considered']} flag(s) considered, "
        f"{stats['skipped_no_document']} skipped as no-document, "
        f"{stats['exhausted']} exhausted, "
        f"{len(by_company)} company site(s) to crawl"
    )

    if dry_run:
        logger.info("[HUNT] Dry run - no crawling, no writes.")
        stats['companies_to_crawl'] = len(by_company)
        return stats

    # One line per auto-queued flag, and per Jev pick held for approval, for
    # the admin's morning digest (core/report_hunt_digest.py), sent after the
    # loop. The approved picks queued at the start, and the holds released,
    # go in first.
    digest = []
    for a in approved:
        if not a.queued:
            continue
        try:
            digest.append(report_hunt_digest.entry(
                a.flag, a.flag.news_release.company, a.target, a.pick, a.outcome.job,
                a.outcome.created, a.outcome.variant, approved_by=a.approver))
        except Exception as e:  # noqa: BLE001 - the digest is a report only
            logger.warning(f"[HUNT] Digest entry for approved flag {a.flag.id} failed: {e}")
    for x in expired:
        try:
            digest.append(report_hunt_digest.expired_entry(x.flag, x.url, x.days, x.bounced_on))
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[HUNT] Digest entry for expired flag {x.flag.id} failed: {e}")

    for entry in by_company.values():
        company = entry['company']
        targets = [t for _flag, t in entry['items']]
        try:
            per_flag = asyncio.run(
                gather_company_candidates(company.website or '', targets)
            )
            stats['companies_crawled'] += 1
        except Exception as e:
            logger.warning(f"[HUNT] Crawl failed for {company.name}: {e}")
            per_flag = {t.flag_id: [] for t in targets}

        for flag, target in entry['items']:
            stats['flags_hunted'] += 1
            # A document a superuser rejected for this flag at approval
            # (reject-pick) is never offered for it again: dropped before
            # ranking, so it does not take one of the five places either, and
            # carried on the stored shortlist, marked, so the rejection
            # survives this rewrite of it (report_queue.approval_rejections).
            # Matched on report_queue.rejection_key, which folds www/bare
            # host, http/https, case and query twins of one file: the raw
            # list here holds such twins (the release page and the reports
            # page link one PDF differently), and rank_candidates only folds
            # the query below.
            approval_rejected = report_queue.approval_rejections(flag.candidates)
            raw = per_flag.get(flag.id, [])
            if approval_rejected:
                raw = [c for c in raw if not report_queue.is_rejected(c, approval_rejected)]
            ranked = rank_candidates(raw, target)

            # Only keep candidates that pass the SSRF gate: a reviewer can
            # submit one with a single click, and the worker then fetches it.
            safe_ranked = []
            for cand in ranked:
                ok, _reason = is_safe_url(cand['url'])
                if ok:
                    safe_ranked.append(cand)

            flag.candidates = (safe_ranked + list(approval_rejected.values())
                               if approval_rejected else safe_ranked)
            flag.hunt_attempts += 1
            flag.last_hunt_at = now
            stats['candidates_found'] += len(safe_ranked)

            # hunt_attempts was just incremented, so subtract one to index the
            # schedule: attempt 1 waits HUNT_BACKOFF_DAYS[0]. Indexing on the
            # incremented value skipped the 1-day entry entirely — the first
            # re-check of a 'results' flag, whose report can be filed any day
            # inside its 45-day window, waited 3 days instead of 1 and the
            # documented 1/3/7/14/21/30 schedule started at 3.
            backoff_days = HUNT_BACKOFF_DAYS[
                min(flag.hunt_attempts - 1, len(HUNT_BACKOFF_DAYS) - 1)
            ]
            save_fields = HUNT_STATE_FIELDS + [
                'candidates', 'hunt_attempts', 'last_hunt_at',
            ]

            # The first candidate in rank order that clears every gate, not
            # just the leader. See pick_auto_queue_candidate.
            top = pick_auto_queue_candidate(safe_ranked, rejected_urls)
            # No candidate cleared the regex gates: Jev picks from the same
            # shortlist, and its pick must still clear the size, vintage,
            # filed-release evidence and document-kind gates
            # (core/report_decisions.py). Replayed on the 2026-09-28 backlog,
            # the 9 hand-labelled flags it would queue were all the right
            # report and it agreed with all 22 regex picks it was shown. Jev
            # off or failing leaves the flag 'found', as before.
            jev_decision = None
            if not top and safe_ranked and report_decisions.is_enabled():
                stats['jev_asked'] += 1
                try:
                    jev_decision = report_decisions.decide(
                        report_decisions.assess(target, safe_ranked), safe_ranked, target,
                        rejected_urls, size_lookup=head_size_mb)
                    report_decisions.annotate(safe_ranked, jev_decision)
                except Exception as e:  # noqa: BLE001 - the regex outcome stands
                    if type(e).__name__ == 'SoftTimeLimitExceeded':
                        raise
                    logger.warning(f"[HUNT] Jev pick failed for flag {flag.id}: {e}")
                    jev_decision = None
                if jev_decision is not None and jev_decision.pick is not None:
                    logger.info(
                        f"[HUNT] Jev pick for flag {flag.id}: {jev_decision.pick.choice} "
                        f"at {jev_decision.pick.confidence:.2f} -> {jev_decision.verdict} "
                        f"{'; '.join(jev_decision.reasons)}"
                    )
                if jev_decision is not None and jev_decision.queue:
                    top = jev_decision.candidate
            if top:
                by_jev = jev_decision is not None and jev_decision.queue
                # A pick only Jev made waits for a superuser (owner decision,
                # 2026-09-29): a queued job runs within minutes of this 04:00
                # hunt, so the morning digest came too late to stop a wrong
                # one. The existing-job checks still run first, creating
                # nothing, so only a pick that would have queued a job or
                # closed the flag on one is held.
                hold = by_jev and report_decisions.approval_required()
                try:
                    if hold:
                        outcome = report_queue.inspect_pick(flag, top, by_jev=True)
                    else:
                        reasons = '; '.join(top.get('score_reasons', []))
                        outcome = report_queue.queue_report_pick(
                            flag, target, top, company_name=company.name, by_jev=by_jev,
                            notes=(report_decisions.queue_note(jev_decision, top) if by_jev else
                                   f"Auto-queued by report hunter (score {top['score']}): {reasons}"),
                            save_fields=save_fields)
                    if outcome.flag_changed:
                        # A reviewer submitted or dismissed the flag while
                        # the run crawled: their row stands, nothing of this
                        # run's is written over it.
                        logger.warning(f"[REPORT-HUNT] flag {flag.id} changed under the hunt; "
                                       f"not saved ({outcome.conflict})")
                        stats['skipped_changed'] += 1
                        continue
                    if outcome.conflict:
                        # Left for a human, who sees the ranked candidates
                        # plus the old job's error and decides (the reasons
                        # are in report_queue._conflict).
                        logger.info(
                            f"[HUNT] Not auto-queueing flag {flag.id}: {outcome.conflict}"
                        )
                        if by_jev:
                            top['jev_verdict'] = f'passed the gates, not queued: {outcome.conflict}'
                        flag.hunt_status = 'found'
                        flag.next_hunt_at = now + timedelta(days=backoff_days)
                        stats['awaiting_review'] += 1
                        flag.save(update_fields=save_fields)
                        continue
                    if hold:
                        report_queue.hold_for_approval(flag, target, top, jev_decision, outcome)
                        # The schedule a 'found' flag gets: a rejected pick
                        # returns the flag to the hunt when it would have been
                        # due anyway.
                        flag.next_hunt_at = now + timedelta(days=backoff_days)
                        # Written only if the row still reads as it was
                        # loaded: a flag the reviewer submitted or dismissed
                        # meanwhile keeps their status, job and notes rather
                        # than getting this pick's URL and a phantom hold
                        # over them.
                        hold_fields = save_fields + report_queue.HOLD_FIELDS
                        written = NewsReportFlag.objects.filter(
                            id=flag.id, status='pending', hunt_status=loaded_hunt_status[flag.id],
                        ).update(**{f: getattr(flag, f) for f in hold_fields})
                        if not written:
                            logger.warning(f"[REPORT-HUNT] flag {flag.id} changed under the hunt; not saved")
                            stats['skipped_changed'] += 1
                            continue
                        stats['awaiting_approval'] += 1
                        logger.info(
                            f"[HUNT] AWAITING APPROVAL {company.name} "
                            f"score={top['score']} {top['url'][:90]} "
                            f"(Jev pick, confidence {jev_decision.pick.confidence:.2f})"
                        )
                        try:
                            digest.append(report_hunt_digest.entry(
                                flag, company, target, top, outcome.job, False, outcome.variant,
                                jev_decision, awaiting=True))
                        except Exception as e:  # noqa: BLE001 - the digest is a report only
                            logger.warning(f"[HUNT] Digest entry for flag {flag.id} failed: {e}")
                        continue
                    stats['auto_queued'] += 1
                    if by_jev:
                        stats['jev_queued'] += 1
                    logger.info(
                        f"[HUNT] AUTO-QUEUED {company.name} "
                        f"score={top['score']} {top['url'][:90]}"
                        + (f" (Jev pick, confidence {jev_decision.pick.confidence:.2f})" if by_jev else '')
                    )
                    # Its own guard: the flag is already closed, and the
                    # except below would write hunt_status 'found' over it.
                    try:
                        digest.append(report_hunt_digest.entry(
                            flag, company, target, top, outcome.job, outcome.created, outcome.variant,
                            jev_decision if by_jev else None))
                    except Exception as e:  # noqa: BLE001 - the digest is a report only
                        logger.warning(f"[HUNT] Digest entry for flag {flag.id} failed: {e}")
                    continue
                except Exception as e:
                    # The task's soft limit is not a queue failure: it must
                    # end the run, as the Jev step above lets it.
                    if type(e).__name__ == 'SoftTimeLimitExceeded':
                        raise
                    logger.error(f"[HUNT] Could not queue job for flag {flag.id}: {e}")
                    # annotate() wrote 'queued' and hold_for_approval
                    # 'awaiting approval' on the pick before the failure; the
                    # flag goes back to 'found', so must the pick, or the
                    # queue page reads 'queued' as "queued, then cancelled".
                    if by_jev or top.get('jev_verdict'):
                        top['jev_verdict'] = f'not queued: {type(e).__name__}: {str(e)[:120]}'
                    flag.hunt_status = 'found'
                    flag.next_hunt_at = now + timedelta(days=backoff_days)
                    stats['awaiting_review'] += 1
            elif safe_ranked:
                flag.hunt_status = 'found'
                flag.next_hunt_at = now + timedelta(days=backoff_days)
                stats['awaiting_review'] += 1
            else:
                flag.hunt_status = 'not_found'
                flag.next_hunt_at = now + timedelta(days=backoff_days)
                stats['not_found'] += 1

            flag.save(update_fields=save_fields)

    logger.info(f"[HUNT] Complete: {stats}")

    # The admin's morning list of the Jev picks waiting for approval and of
    # what the hunt queued. A queued job has usually run by the time this
    # arrives, which is why Jev picks are held rather than queued: the c17
    # audit does not revert a genuine report tied to the wrong event. Only the
    # scheduled sweep (no flag_ids: the 04:00 beat run) mails; a targeted
    # re-hunt is someone at a shell reading these stats. Nothing queued,
    # held or still waiting, no email.
    if not flag_ids:
        # Every pick still held from an earlier night, with how long: a hold
        # was listed in one digest only, and a missed email left it waiting
        # unseen until it expired.
        tonight = {e['flag_id'] for e in digest}
        for held in (NewsReportFlag.objects
                     .filter(status='pending', hunt_status__in=report_queue.HELD_STATUSES)
                     .exclude(id__in=tonight)
                     .select_related('news_release__company').defer('news_release__search_vector')
                     .order_by('last_hunt_at', 'id')):
            try:
                digest.append(report_hunt_digest.held_entry(held, today))
            except Exception as e:  # noqa: BLE001 - the digest is a report only
                logger.warning(f"[HUNT] Digest entry for held flag {held.id} failed: {e}")
    if digest and not flag_ids:
        try:
            from core.notifications import send_report_hunt_digest
            send_report_hunt_digest(digest, stats)
        except Exception as e:  # noqa: BLE001 - mail never fails the hunt
            logger.warning(f"[HUNT] Digest not sent: {e}")

    # Chain daily discovery behind the hunt rather than co-scheduling it on its
    # own cron. A fixed 4:30 start could not guarantee the shared droplet: on a
    # quiet night the hunter's one small job finishes by ~4:15, the droplet
    # self-destroys after 5 idle minutes, and discovery's jobs at ~4:35 pay a
    # SECOND spin-up — DigitalOcean bills the droplet by the hour, so that is
    # up to a full extra billed hour every day it happens. And on a long night
    # the cron fired while the hunt was still crawling, putting both browser
    # loads on the two-slot scrape queue at once. Dispatching here means
    # discovery starts the moment the hunt ends, every time, whatever the hunt
    # took — its gated finds land while the droplet is still working the
    # hunt's reports (a large NI 43-101 alone runs ~30 minutes), and a night
    # where neither finds anything spins no droplet at all.
    if chain_discovery_limit and not dry_run:
        auto_discover_and_process_documents_task.delay(limit=chain_discovery_limit)
        logger.info(f"[HUNT] Chained discovery for {chain_discovery_limit} companies")

    return stats


# ---------------------------------------------------------------------------
# Morning audit of overnight technical-report ingestions
# ---------------------------------------------------------------------------

# What an announcement sounds like, tested against the first ingested chunk.
# The URL/size gates run before ingestion and are blind to content; this runs
# after, when the document has told us what it is. An image-heavy news-release
# PDF ('2026-04-20-Cisco-MRE-vFINAL-1.pdf', clean filename, over the 2.5MB
# floor) got through both structural gates on 2026-09-05 and opened with
# "Q2 Metals Announces Inferred Mineral Resource Estimate on the Cisco
# Lithium Project" — while every genuine report ingested that night opened
# with report furniture: "NI 43-101 Technical Report", "Prepared for:",
# "Qualified Person".
_ANNOUNCE_VERB = _re.compile(
    r'\b(announces?|is\s+pleased\s+to\s+(?:announce|report)|'
    r'reports?\s+(?:results|positive|record|an?\s)|'
    # "ALDERON RELEASES POSITIVE PRELIMINARY ECONOMIC ASSESSMENT" (document
    # 440, a 2011 press release filed as a PEA) was kept for want of this
    # verb. Only with a results-shaped object, so a report's "further to its
    # news releases dated ..." does not count.
    r'releases\s+(?:positive|robust|results|updated?|initial|maiden|first|preliminary))',
    _re.IGNORECASE,
)
_ANNOUNCE_CORROBORATOR = _re.compile(
    r'\((?:TSX|TSXV|TSX\.V|CSE|NYSE|OTC|OTCQ[BX]|ASX|NASDAQ|FSE|NYSEA)\b'
    r'|news\s+release|press\s+release'
    r'|\b(?:british\s+columbia|ontario|alberta|quebec)\s*[-–—]',
    _re.IGNORECASE,
)
# A press-release dateline: "GRANDE PRAIRIE, ALBERTA (September 1, 2026):".
# Nothing in a technical report is formatted this way — reports carry
# "Effective Date: November 04, 2025" — so a dateline plus any corroborator is
# an announcement regardless of the headline verb. Added after Angkor's
# "REPORTS VISUAL COPPER MINERALIZATION" release slipped the verb list, whose
# objects (results/positive/record) don't cover drill-observation headlines.
_ANNOUNCE_DATELINE = _re.compile(
    r'\(\s*(?:january|february|march|april|may|june|july|august|september|'
    r'october|november|december)\s+\d{1,2},?\s+\d{4}\s*\)\s*:',
    _re.IGNORECASE,
)

# Report furniture, in two strengths. This broad set also turns up in a news
# release's closing paragraphs — "The PEA was prepared by Kappes, Cassiday",
# "## Qualified Persons", "Effective Date: December 10, 2024, Report Date:
# January 24, 2025" — and as an unconditional veto it kept Lahontan's three
# releases (documents 1004-1006), Koryx's (1893) and Cairo's (1813) in the
# corpus as technical reports. On a report it sits on the title page, ahead of
# anything announcement-like, so it now vetoes only when it comes first.
_REPORT_FURNITURE = _re.compile(
    r'prepared\s+(?:for|by)\s*:?|qualified\s+persons?|effective\s+date\s*:'
    r'|technical\s+report\s+on|report\s+date\s*:',
    _re.IGNORECASE,
)
# Structure no release carries: a colon-labelled title-page block, a contents
# page, a QP certificate. This vetoes wherever it appears. Replayed on all 331
# technical documents on file (2026-09-28), the two together flag exactly nine,
# all releases: 440, 1004-1006, 1813, 1893, 2347-2349.
_REPORT_STRUCTURE = _re.compile(
    r'prepared\s+(?:for|by)\s*:|table\s+of\s+contents|'
    r'certificate\s+of\s+(?:the\s+)?(?:qualified\s+person|author)|'
    r'date\s+and\s+signature',
    _re.IGNORECASE,
)

# An announcement is a few pages. Every genuine report ingested so far runs 30+
# chunks; the two announcement PDFs that slipped through ran 7 and 13. The
# ceiling means a long document can never be reverted by this task, whatever
# its first page sounds like.
_AUDIT_MAX_CHUNKS = 50

# Image-only guard: a map/figure PDF sails past every structural gate (Arizona
# Gold & Silver's 15MB 'BLM_Drill_Pad_Geology-2Jul2026.pdf' on 2026-09-10 —
# clean URL, over the size floor, nothing announcement-shaped) and Docling
# emits chunks that are nothing but '<!-- image -->' markers. Such a document
# is unsearchable and worthless in the corpus. Any genuine report carries tens
# of thousands of characters of text, so a floor this low can never touch one.
_AUDIT_MIN_TEXT_CHARS = 200
_IMAGE_MARKER = _re.compile(r'<!--\s*image\s*-->')


def _reads_as_announcement(first_chunk_text: str) -> bool:
    """True when a document's opening is a news release, not a report."""
    text = (first_chunk_text or '')[:3000]
    if _REPORT_STRUCTURE.search(text):
        return False
    if not _ANNOUNCE_CORROBORATOR.search(text):
        return False
    # An announce verb, or the dateline route: headline verbs vary endlessly
    # ("REPORTS VISUAL COPPER MINERALIZATION"), but the "CITY, PROVINCE
    # (Month DD, YYYY):" dateline plus a ticker or release marker does not.
    markers = [m.start() for m in (_ANNOUNCE_VERB.search(text),
                                   _ANNOUNCE_DATELINE.search(text)) if m]
    if not markers:
        return False
    furniture = _REPORT_FURNITURE.search(text)
    return not (furniture and furniture.start() < min(markers))


# The morning review list: signs that a document is probably not a technical
# report, but none safe to revert on — a revert cancels the job and a
# cancelled URL never re-queues, so a wrong one is permanent. These are
# reported for a person instead. Replayed on the 331 technical documents on
# file (2026-09-28) they list 15, and all but one (a 2004 diamond evaluation)
# are real problems: the Nalcor gas-well report (646 chunks), the AZGS paper
# (179), Wallbridge's ESG report (56), Scottie's assessment report (2,995),
# two labelled figures (1 and 2 chunks), three decks, the garbled-text Labola
# reports, the NI 43-101 instrument itself (bcsc.bc.ca), a 1987 study from a
# government blob store, and duplicate 3403. The old audit skipped everything
# over 50 chunks without a word.
_REPORT_IDENTITY = _re.compile(
    r'43[\s-]?101|technical\s+(?:report|review)|preliminary\s+economic|'
    r'feasibility|mineral\s+resources?|resource\s+estimat|mineral\s+reserves?|'
    r's-?k\s*-?1300|scoping\s+study|initial\s+assessment|qualified\s+persons?|'
    r'jorc|effective\s+date',
    _re.IGNORECASE,
)
_DECK_OPENING = _re.compile(
    r'this\s+presentation|(?:corporate|investor)\s+presentation|'
    r'presentation\s+and\s+webcast|(?<![a-z])(?:pea|project|company)\s+presentation',
    _re.IGNORECASE,
)
# Far past any genuine report on file: the longest run 774, 737 and 493 chunks.
_AUDIT_LONG_CHUNKS = 1500
_TECHNICAL_DOC_TYPES = ['ni43101', 'pea', 'technical_report']


def _technical_review_reasons(doc, texts, count) -> list:
    """Why `doc` should be looked at by a person; empty when nothing stands out.

    `texts` is at least the document's first chunk, in order."""
    from urllib.parse import unquote, urlparse

    from django.db.models import Count

    from mcp_servers.report_hunter import (
        NON_REPORT_HINT, _NEGATIVE_HINT, is_company_hosted)

    from .models import DocumentChunk

    reasons = []
    opening = ' '.join(texts[:3])
    if not _REPORT_IDENTITY.search(opening):
        reasons.append('names no report type, standard or qualified person '
                       'in its first three chunks')
    if _DECK_OPENING.search(texts[0][:3000]):
        reasons.append('opens like a slide deck')
    if count > _AUDIT_MAX_CHUNKS and _reads_as_announcement(texts[0]):
        reasons.append('opens like a news release but is too long to revert')
    basename = unquote(urlparse(doc.file_url or '').path.rsplit('/', 1)[-1]).lower()
    basename_norm = _re.sub(r'[^a-z0-9]+', ' ', basename)
    if any(p.search(basename_norm) for p in (NON_REPORT_HINT, _NEGATIVE_HINT)):
        reasons.append('filename reads as a figure, map, ESG, presentation, '
                       'financial or news file')
    website = getattr(doc.company, 'website', '') if doc.company_id else ''
    if not is_company_hosted(doc.file_url, website):
        reasons.append(f'hosted on {urlparse(doc.file_url).hostname}, not the '
                       f"company's domain")
    if count > _AUDIT_LONG_CHUNKS:
        reasons.append(f'{count} chunks, twice the longest genuine report')
    # Same file ingested twice under different URLs (RC Gold's
    # 'RC-Gold-Technical-Report-2025.pdf' and '...-2025-1.pdf', documents
    # 3402/3403). Skipped for an opening that is only image markers.
    if len(_IMAGE_MARKER.sub('', texts[0]).strip()) >= _AUDIT_MIN_TEXT_CHARS:
        twins = (Document.objects.filter(company_id=doc.company_id,
                                         document_type__in=_TECHNICAL_DOC_TYPES,
                                         id__lt=doc.id)
                 .annotate(n=Count('chunks')).filter(n=count)
                 .values_list('id', flat=True)[:20])
        for twin_id in twins:
            first = (DocumentChunk.objects.filter(document_id=twin_id)
                     .order_by('chunk_index').values_list('text', flat=True).first())
            if first == texts[0]:
                reasons.append(f'same chunk count and opening as document {twin_id}')
                break
    return reasons


def _revert_technical_document(doc, reason, actor='the morning ingestion audit'):
    """
    Undo an ingestion exactly the way the manual morning review did: the job
    is cancelled (which also bars the URL from ever auto-queueing again; the
    discovery task logs every later hit on it), any originating flag reopens
    with its ranked candidates intact, and the document and its chunks are
    deleted (ChromaDB follows via the DocumentChunk post_delete signal).
    Returns the deleted document's id.
    """
    from django.db import transaction

    from .models import NewsReportFlag

    with transaction.atomic():
        for job in DocumentProcessingJob.objects.filter(document_id=doc.id):
            job.status = 'cancelled'
            job.error_message = (
                f'Auto-reverted by {actor}: the document {reason}.'
                if actor == 'the morning ingestion audit' else
                f'Reverted by {actor}: the document {reason}.'
            )
            job.document = None
            job.save(update_fields=['status', 'error_message', 'document'])
            for flag in NewsReportFlag.objects.filter(processing_job=job):
                flag.status = 'pending'
                flag.hunt_status = 'found' if flag.candidates else 'not_found'
                flag.processing_job = None
                flag.report_url = ''
                flag.report_type = ''
                flag.reviewed_by = None
                flag.reviewed_at = None
                flag.review_notes = (
                    f'Reopened by {actor}: the auto-queued document '
                    f'{reason}. Candidates intact.'
                )
                flag.save()
                logger.warning(f"[AUDIT] Flag {flag.id} reopened")
        doc_id = doc.id  # captured first: delete() sets pk to None
        doc.delete()
    return doc_id


def _jev_document_kind(doc, texts, count):
    """(assessment, verdict) from Jev for one document (core/tech_doc_decisions.py).

    Asked for every document whatever its length: the regexes never look past
    50 chunks, which is where the ESG report (56), the AZGS paper (179) and
    the Nalcor well report (646) sat. The assessment is None, and the verdict
    'none', whenever Jev is off or fails; the regex audit then runs alone,
    exactly as before."""
    from . import tech_doc_decisions

    first = texts[0] if texts else ''
    # assess() catches only the failures it expects; anything else (an SDK
    # upgrade that rejects the question, say) must not take the regex reverts
    # down with it, so the fallback here is total.
    try:
        assessment = tech_doc_decisions.assess(
            doc.company.name if doc.company_id else '', doc.file_url, count,
            first, texts[1] if len(texts) > 1 else '')
        verdict = tech_doc_decisions.decide(
            assessment, count, max_revert_chunks=_AUDIT_MAX_CHUNKS,
            report_structure=bool(_REPORT_STRUCTURE.search(first[:3000])))
    except Exception as e:
        if type(e).__name__ == 'SoftTimeLimitExceeded':
            raise
        logger.warning(f"[AUDIT-JEV] Document {doc.id}: Jev path raised "
                       f"{type(e).__name__}: {e}")
        assessment = None
        verdict = tech_doc_decisions.TechDocVerdict(
            'none', f'Jev error {type(e).__name__}: {str(e)[:200]}')
    company = doc.company.name if doc.company_id else '?'
    if assessment is None:
        logger.info(f"[AUDIT-JEV] Document {doc.id} ({count} chunks, {company}): "
                    f"no answer ({verdict.reason}); the regex audit decides alone")
    else:
        log = logger.info if verdict.action == 'keep' else logger.warning
        log(f"[AUDIT-JEV] Document {doc.id} ({count} chunks, {company}): "
            f"{assessment.describe()} -> {verdict.action}: {verdict.reason}")
    return assessment, verdict


@shared_task(bind=True, time_limit=300, soft_time_limit=280, on_failure=log_task_failure)
def verify_overnight_technical_ingestions_task(self, hours=26, dry_run=False):
    """
    Morning self-audit: revert announcement PDFs that were ingested as reports.

    Scans technical documents created in the last `hours` and reads what the
    document actually says about itself. Two revert routes, both restricted
    to short documents: one whose chunks hold no searchable text beyond
    Docling's image markers (a map/figure PDF), and one whose first chunk
    opens like a news release — an announce verb plus a ticker or dateline,
    and none of a report's own furniture. Either is reverted exactly the way
    the manual morning review did it: the job is cancelled (which also bars
    the URL from ever auto-queueing again), any originating flag reopens with
    its ranked candidates intact, and the document and its chunks are deleted.
    The content is not lost to the platform; a news release belongs to the
    news pipeline, which covers it separately.

    Deliberately conservative in three ways: only short documents (a genuine
    report can never trip it past _AUDIT_MAX_CHUNKS), only when report
    furniture does not come first, and everything it does is loudly logged so
    the morning glance at /admin/document-queue shows exactly what happened.

    Everything it will not revert but should not stay unseen — no report
    identity, a deck, a figure-like or off-domain file, a duplicate, anything
    announcement-shaped over the chunk ceiling — is returned under 'review'
    and logged as [AUDIT-REVIEW], never changed.

    Jev also names every document's kind (core/tech_doc_decisions.py), logged
    as [AUDIT-JEV] with its probabilities and returned under 'jev'. The regex
    routes above run unchanged beside it. Jev adds its reason to the review
    list when it doubts a document is a technical report, and reverts on its
    own only when settings.JEV['TECH_DOC_AUTO_REVERT'] is on (off by default:
    a wrong revert is permanent, so a log-only period comes first) and only
    for a news release, deck or figure of 50 chunks or fewer.
    """
    from datetime import timedelta

    cutoff = timezone.now() - timedelta(hours=hours)
    candidates = Document.objects.filter(
        created_at__gte=cutoff,
        document_type__in=_TECHNICAL_DOC_TYPES,
    ).select_related('company')

    checked = 0
    reverted = []
    review = []
    jev_verdicts = []
    audit_started = time.monotonic()
    jev_time_budget = float(getattr(settings, 'JEV', {}).get('TECH_DOC_TIME_BUDGET_S', 150))
    for doc in candidates:
        checked += 1
        chunks = doc.chunks.order_by('chunk_index')
        count = chunks.count()
        if count == 0:
            continue
        # A long document is only ever reviewed, so its opening is enough.
        texts = [chunk.text or '' for chunk in
                 (chunks if count <= _AUDIT_MAX_CHUNKS else chunks[:3])]
        # Asked before either revert route, so a document the regexes delete
        # still leaves Jev's verdict in the log to compare against. Jev has a
        # time budget inside the task's 280 s soft limit: one call can take
        # 10 s plus a retry when the API is slow but answering (the breaker
        # only trips on failures), and running out of time must never cost a
        # document its regex revert (code review, 2026-09-29).
        if time.monotonic() - audit_started < jev_time_budget:
            assessment, verdict = _jev_document_kind(doc, texts, count)
        else:
            from . import tech_doc_decisions
            assessment = None
            verdict = tech_doc_decisions.TechDocVerdict(
                'none', f"Jev skipped: the audit's {jev_time_budget:.0f}s Jev budget is spent")
            logger.warning(f"[AUDIT-JEV] Document {doc.id}: {verdict.reason}; the regex audit decides alone")
        jev_entry = {'document': doc.id, 'chunks': count, 'action': verdict.action,
                     'would_revert': verdict.would_revert,
                     **(assessment.as_dict() if assessment is not None else {})}
        jev_verdicts.append(jev_entry)
        reason = None
        if count <= _AUDIT_MAX_CHUNKS:
            meaningful_chars = sum(
                len(_IMAGE_MARKER.sub('', text).strip()) for text in texts
            )
            if meaningful_chars < _AUDIT_MIN_TEXT_CHARS:
                reason = (
                    f'contains no searchable text ({meaningful_chars} chars '
                    f'beyond image markers) — an image-only map or figure PDF'
                )
            elif _reads_as_announcement(texts[0]):
                reason = 'opens like a news release, not a technical report'
        # Jev's own route. decide() returns 'revert' only with AUTO_REVERT on
        # and a release, deck or figure of <= _AUDIT_MAX_CHUNKS at
        # p(technical_report) <= TECH_DOC_REVERT with no report structure on
        # its first page; with it off (the default) the same case is a review.
        if reason is None and verdict.action == 'revert':
            reason = (f'was named {assessment.kind} by Jev '
                      f'(p(technical_report)={assessment.p_report:.2f})')

        if reason is None:
            reasons = _technical_review_reasons(doc, texts, count)
            if verdict.action == 'review':
                reasons.append(verdict.reason)
            if reasons:
                entry = {'document': doc.id, 'chunks': count,
                         'reasons': reasons, 'url': doc.file_url}
                if assessment is not None:
                    entry['jev'] = jev_entry
                review.append(entry)
                logger.warning(
                    f"[AUDIT-REVIEW] Document {doc.id} ({count} chunks, "
                    f"{doc.company.name}): {'; '.join(reasons)}. "
                    f"Opens {texts[0][:90]!r} url={doc.file_url}"
                )
            continue

        jev_note = (f'Jev: {assessment.describe()}' if assessment is not None
                    else 'Jev: no answer')
        if verdict.action == 'keep':
            jev_note += ' (Jev disagrees: it reads as a technical report)'
        logger.warning(
            f"[AUDIT] Document {doc.id} ({count} chunks) {reason}: "
            f"{texts[0][:90]!r} url={doc.file_url}. {jev_note}"
        )
        if dry_run:
            reverted.append(doc.id)
            continue
        reverted.append(_revert_technical_document(doc, reason))

    would_revert = [v['document'] for v in jev_verdicts if v['would_revert']]
    logger.info(f"[AUDIT] Checked {checked} overnight technical documents, "
                f"reverted {len(reverted)}: {reverted or 'none'}; "
                f"{len(review)} for review: {[r['document'] for r in review] or 'none'}; "
                f"Jev answered {sum(v['action'] != 'none' for v in jev_verdicts)}"
                f"/{len(jev_verdicts)}, would revert {would_revert or 'none'}")
    return {'checked': checked, 'reverted': reverted, 'review': review,
            'jev': jev_verdicts, 'dry_run': dry_run}


@shared_task(bind=True, time_limit=900, soft_time_limit=840, on_failure=log_task_failure)
def drill_opening_catchup_task(self, limit: int = 300):
    """
    Jev's second question for drill-typed releases the headline question
    scored under the threshold: does the headline with the opening of the
    stored text report new results of the company's own drilling
    (core.drill_opening, NewsRelease.jev_drill_opening; the drill rows' and
    the card's gate). Asked once a text is stored, newest first, at most
    `limit` a night; about US$0.00004 a release.
    """
    from celery.exceptions import SoftTimeLimitExceeded
    from core import drill_opening

    try:
        out = drill_opening.catch_up(limit=limit)
    except SoftTimeLimitExceeded:
        logger.warning("[DRILL-OPENING] soft time limit; answers so far are written")
        return {'soft_time_limit': True}
    logger.info(f"[DRILL-OPENING] {out}")
    return out


@shared_task(bind=True, time_limit=1800, soft_time_limit=1740, on_failure=log_task_failure)
def jev_release_type_catchup_task(self, days: int = 14, max_calls: int = 300, time_budget: int = 1500):
    """
    Classify recent releases that were stored without a Jev answer.

    A release is stored with release_type_source='' when Jev was down or its
    breaker open during the scrape, or when an onboarding task's JevBudget was
    spent. Without this, nothing asks about those rows again: the scrape
    classifies only at creation. Runs jev_release_type_backfill --apply over
    rows stored in the last `days` days, at most `max_calls` of them a night;
    the rest wait for the next night. The command backs up every row it
    changes, never creates flags, and never touches a 'manual' row.

    `time_budget` (seconds, below the 1740 s soft limit) makes the command
    stop asking between calls when the API is slow but still answering, write
    the batch it has and report the rows left; the soft limit is only the
    backstop, and reaching it ends the task with a summary, not a FAILURE
    (code review 3, E3).
    """
    from io import StringIO
    from celery.exceptions import SoftTimeLimitExceeded
    from django.core.management import call_command
    from django.core.management.base import CommandError
    from core import jev

    if not jev.is_enabled():
        logger.info("[JEV-CATCHUP] Jev is off; nothing to do")
        return {'skipped': 'jev disabled'}
    out = StringIO()

    def tail():
        return [line for line in out.getvalue().strip().splitlines() if line.strip()][-4:]

    try:
        # batch=50: each batch is backed up and written as soon as it is
        # answered, so whatever stops the run loses at most the batch in
        # flight, and the command writes even that one before it hands the
        # soft limit back.
        call_command('jev_release_type_backfill', apply=True, created_within_days=days,
                     limit=max_calls, max_calls=max_calls, batch=50, time_budget=time_budget,
                     stdout=out)
    except CommandError as e:
        logger.warning(f"[JEV-CATCHUP] {e}")
        return {'error': str(e)[:300]}
    except SoftTimeLimitExceeded:
        logger.warning("[JEV-CATCHUP] soft time limit; rows decided so far were written per batch")
        lines = tail()
        for line in lines:
            logger.info(f"[JEV-CATCHUP] {line}")
        return {'soft_time_limit': True, 'output': lines}
    lines = tail()
    for line in lines:
        logger.info(f"[JEV-CATCHUP] {line}")
    return {'output': lines}


@shared_task(bind=True, time_limit=3300, soft_time_limit=3240, on_failure=log_task_failure)
def summarize_news_releases_task(self, submit: bool = True, limit: int = 2000,
                                 wait_minutes: int = 45):
    """
    Keep NewsRelease.summary current (core/news_summaries.py).

    Runs after the 3 AM embed task has fetched bodies for the week's new
    releases: applies any batch that ended since the last run, then submits
    everything that has text and no summary, then waits for it. A batch that
    outlives the wait is picked up by the next run (or the 6:30 AM apply-only
    run), so nothing is lost and nothing is resubmitted.

    `limit` is a safety ceiling, not a target: a normal day is ~20 rows, a
    backfill crawl can add hundreds, and 2,000 at batch pricing is about $17.
    """
    import time
    from core import news_summaries as ns

    result = {'applied_first': ns.apply_pending()}
    if not submit:
        return result

    rows = list(ns.candidates(limit=limit))
    requests, skipped, chars = ns.prepare(rows)
    result['candidates'] = len(rows)
    result['skipped_short'] = skipped
    result['estimate'] = ns.estimate_cost(len(requests), chars)
    if not requests:
        return result

    batches = ns.submit(requests, note='daily task')
    result['batches'] = [b.batch_id for b in batches]
    deadline = time.time() + wait_minutes * 60
    remaining = {b.batch_id for b in batches}
    while remaining and time.time() < deadline:
        time.sleep(60)
        for b in batches:
            if b.batch_id in remaining and ns.refresh_status(b) == 'ended':
                result[b.batch_id] = ns.apply(b)
                remaining.discard(b.batch_id)
    result['still_running'] = sorted(remaining)
    logger.info("[NEWS SUMMARY] daily task: %s", result)
    return result


@shared_task(bind=True, max_retries=2, retry_backoff=True, retry_backoff_max=900,
             time_limit=900, soft_time_limit=840, on_failure=log_task_failure)
def import_guides_task(self):
    """
    Refresh the assistant's copy of the educational guides.

    Runs `manage.py import_guides`: the sitemap decides which pages are
    guides, each rendered page is fetched from the live site, and only guides
    whose text hash changed are re-embedded into guide_chunks. frontend/
    deploy.sh runs the same command after each deploy; this nightly run
    (import-guides-daily) covers deploys that bypassed the script.
    """
    from io import StringIO
    from django.core.management import call_command

    out, err = StringIO(), StringIO()
    call_command('import_guides', stdout=out, stderr=err)
    summary = out.getvalue().strip().splitlines()[-1] if out.getvalue().strip() else ''
    if err.getvalue().strip():
        logger.warning("[GUIDES] import_guides stderr: %s", err.getvalue().strip())
    logger.info("[GUIDES] %s", summary)
    return {'summary': summary, 'stderr': err.getvalue().strip()[:2000]}


@shared_task(bind=True, time_limit=600, soft_time_limit=580, on_failure=log_task_failure)
def flush_expired_tokens_task(self):
    """Weekly: delete expired rows from the JWT blacklist tables.

    rest_framework_simplejwt.token_blacklist keeps an OutstandingToken per
    refresh token issued and a BlacklistedToken per rotation; nothing removes
    them once the token has expired. Wraps simplejwt's own management command.
    """
    from io import StringIO
    from django.core.management import call_command
    before = None
    try:
        from rest_framework_simplejwt.token_blacklist.models import OutstandingToken
        before = OutstandingToken.objects.count()
    except Exception:  # the app's tables are not there yet: nothing to flush
        pass
    out = StringIO()
    call_command('flushexpiredtokens', stdout=out)
    after = OutstandingToken.objects.count() if before is not None else None
    logger.info("[JWT] flushexpiredtokens: outstanding %s -> %s", before, after)
    return {'before': before, 'after': after}


# Financial-document pipeline tasks live in their own module. Importing it
# here is what registers them with Celery: autodiscovery only imports
# core.tasks, and the task names are core.tasks_financials.*.
from . import tasks_financials  # noqa: E402,F401
# Information circulars (core/tasks_circulars.py), same arrangement.
from . import tasks_circulars  # noqa: E402,F401
# Insider-activity pipeline (core/tasks_insiders.py), same arrangement.
from . import tasks_insiders  # noqa: E402,F401
# Management tab (core/tasks_management.py), same arrangement.
from . import tasks_management  # noqa: E402,F401
# JMI indexes (core/tasks_indexes.py), same arrangement.
from . import tasks_indexes  # noqa: E402,F401
# Release bodies, financing hygiene, the Socrates quality mail: same
# arrangement. Without these three lines the worker answered the first
# body fetch with "unregistered task" on 2026-10-14.
from . import tasks_news_bodies  # noqa: E402,F401
# News-crawl health check, daily (core/tasks_news_health.py).
from . import tasks_news_health  # noqa: E402,F401
from . import tasks_financing_hygiene  # noqa: E402,F401
from . import tasks_socrates  # noqa: E402,F401
# Share counts from the exchange, weekly (core/tasks_share_counts.py).
from . import tasks_share_counts  # noqa: E402,F401
# Per-company backfill after onboarding (core/tasks_onboarding.py).
from . import tasks_onboarding  # noqa: E402,F401
# Daily watchlist alerts digest (core/tasks_alerts.py).
from . import tasks_alerts  # noqa: E402,F401
# Data-export abuse alerts (core/tasks_exports.py).
from . import tasks_exports  # noqa: E402,F401
# Service and dealer directory (core/tasks_services.py). Missing on the
# 2026-11-09 deploy: the first onboarding run sat at "queued" because the
# workers did not know the task.
from . import tasks_services  # noqa: E402,F401
# The /advertise media kit's monthly audience snapshot (core/tasks_advertising.py).
from . import tasks_advertising  # noqa: E402,F401
# Weekly list of wire releases not on file (core/tasks_wire_watch.py).
from . import tasks_wire_watch  # noqa: E402,F401
# The Adjective Assay's sweep, every 30 minutes (core/tasks_assay.py).
from . import tasks_assay  # noqa: E402,F401
# Phrase of the Week's Friday draft (core/tasks_phrase.py).
from . import tasks_phrase  # noqa: E402,F401
# The Unimpressed mark's hourly sweep (core/tasks_terms_mark.py).
from . import tasks_terms_mark  # noqa: E402,F401
# What readers ask Socrates: the notices about a company not on file, the
# nightly cases and Monday's proposals (core/tasks_reader_questions.py).
from . import tasks_reader_questions  # noqa: E402,F401
# Resource figures from technical reports, nightly (core/tasks_resources.py).
# Missing from 2026-12-06 to 12-07: beat sent the 3:20 AM task and no worker
# knew it, so nothing was read (core/tests_beat_registered.py since).
from . import tasks_resources  # noqa: E402,F401
# The IndexNow sitemap sweep, hourly at :35 (core/tasks_indexnow.py).
from . import tasks_indexnow  # noqa: E402,F401
# The projects' stored provinces checked, Sundays (core/tasks_project_locations.py).
from . import tasks_project_locations  # noqa: E402,F401
# Each company's US trading symbol read from its releases, Sundays (core/tasks_us_listing.py).
from . import tasks_us_listing  # noqa: E402,F401
# The monthly financing report, frozen on the month's first trading day (core/tasks_financing_month.py).
from . import tasks_financing_month  # noqa: E402,F401
# The links on the site's own pages, read on Sundays (core/tasks_link_check.py).
from . import tasks_link_check  # noqa: E402,F401
