"""
Company profile extras: data the platform already holds that had no page.

  company_reports       GET /api/companies/<id>/reports/
                        The company's processed technical reports (NI 43-101
                        and PEA documents the GPU pipeline chunked), newest
                        first, with the project each one is filed under.
  company_mda           GET /api/companies/<id>/mda/
                        Liquidity, risks, share data and outlook from the
                        latest processed MD&A, as the section classifier
                        (core/financial_sections.py) marked them. The text is
                        withheld below Prospector, like the balance-sheet
                        figures on the same tab (core/views/company_tabs.py).
  company_similar       GET /api/companies/<id>/similar/
                        Up to six companies whose company_profiles vector
                        (description, tagline, projects) is nearest to this
                        one's. Cached a day; any Chroma failure is an empty
                        list, never an error.
  project_disclosures   GET /api/companies/<id>/projects/<project_id>/disclosures/
                        The releases (NewsRelease.project) and documents
                        filed under one project, for its page. 404 when the
                        project is not the company's.
  project_pages         GET /api/project-pages/
                        Every active project of a listed company with the
                        counts its page's index rule reads, for the sitemap.

All read-only and public; only the MD&A text is gated.
"""

import logging
import re
import threading

from django.core.cache import cache
from django.db.models import Count, Exists, F, Max, OuterRef, Q
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.company_scope import live_companies
from core.entitlements import meets_tier
from core.models import (
    Document, DocumentChunk, EconomicStudy, FinancialDocument,
    FinancialDocumentSection, NewsRelease, Project, ResourceEstimate,
)
from core.views.company_tabs import _company_or_404

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Technical reports on file
# ---------------------------------------------------------------------------

# Document types the technical-report pipeline writes. 'pea' and
# 'technical_report' are not in Document.DOCUMENT_TYPES, but the report
# hunter stores them (core/tasks.py _TECHNICAL_DOC_TYPES).
TECHNICAL_REPORT_TYPES = ('ni43101', 'pea', 'technical_report')
TECHNICAL_REPORT_LABELS = {
    'ni43101': 'NI 43-101 technical report',
    'pea': 'Preliminary economic assessment',
    'technical_report': 'Technical report',
}
REPORTS_LIMIT = 20


def _has_chunks():
    """A document is processed once the GPU worker has stored its chunks."""
    return Exists(DocumentChunk.objects.filter(document_id=OuterRef('pk')))


def _one_per_url(docs, limit):
    """The first row per file_url: the same PDF is often stored twice (a
    re-queued job, a second hunt), and a list showing it twice reads as two
    reports."""
    seen, out = set(), []
    for d in docs:
        if d.file_url in seen:
            continue
        seen.add(d.file_url)
        out.append(d)
        if len(out) >= limit:
            break
    return out


@api_view(['GET'])
@permission_classes([AllowAny])
def company_reports(request, company_id):
    company, missing = _company_or_404(request, company_id)
    if missing:
        return missing

    docs = _one_per_url(Document.objects
                        .filter(company_id=company.id, is_public=True, document_type__in=TECHNICAL_REPORT_TYPES)
                        .filter(_has_chunks())
                        .select_related('project')
                        .order_by(F('document_date').desc(nulls_last=True), '-id')[:REPORTS_LIMIT * 2],
                        REPORTS_LIMIT)
    return Response([{
        'id': d.id,
        'title': d.title,
        'document_type': d.document_type,
        'document_type_label': TECHNICAL_REPORT_LABELS.get(d.document_type, 'Technical report'),
        'document_date': d.document_date,
        'url': d.file_url,
        # An inactive project has no page to link to.
        'project': ({'id': d.project.id, 'name': d.project.name}
                    if d.project_id and d.project.is_active else None),
    } for d in docs])


# ---------------------------------------------------------------------------
# MD&A excerpts
# ---------------------------------------------------------------------------

# The four sections a reader asks about first, in the order the tab shows
# them. Labels are written to read inside a sentence ("... say about risk
# factors?"), not as the classifier's "MD&A: ..." admin labels.
MDA_SECTIONS = (
    ('mda_liquidity', 'Liquidity and capital resources'),
    ('mda_risks', 'Risk factors'),
    ('mda_share_data', 'Outstanding share data'),
    ('mda_outlook', 'Outlook and subsequent events'),
)
MDA_TEXT_LIMIT = 1500
# Chunks read per section range: a risk-factors section can run to dozens
# of chunks, and the excerpt stops at MDA_TEXT_LIMIT characters anyway.
MDA_CHUNKS_PER_RANGE = 4
MDA_CACHE_S = 60 * 60 * 24

_TABLE_RULE = re.compile(r'^\s*\|?\s*:?-{3,}')
_HTML_COMMENT = re.compile(r'<!--.*?-->', re.DOTALL)


def _plain(text):
    """Docling markdown as plain text: no heading marks, bold markers, image
    comments or table rules; a table row becomes its cells joined by ' · '."""
    lines = []
    for raw in _HTML_COMMENT.sub('', text or '').splitlines():
        line = raw.strip()
        if _TABLE_RULE.match(line):
            continue
        if line.startswith('|'):
            cells = [c.strip() for c in line.strip('|').split('|')]
            line = ' · '.join(c for c in cells if c)
        line = re.sub(r'^#+\s*', '', line).replace('**', '')
        lines.append(line)
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


def _trim(text, limit=MDA_TEXT_LIMIT):
    """(text, truncated): cut at the last sentence end before `limit`, else
    the last space, so an excerpt never stops mid-word."""
    if len(text) <= limit:
        return text, False
    head = text[:limit]
    cut = max(head.rfind('. '), head.rfind('.\n'))
    if cut < limit // 2:
        cut = head.rfind(' ')
    if cut <= 0:
        cut = limit - 1
    return head[:cut + 1].rstrip() + ' …', True


def _mda_sections(fd):
    """[{section_type, label, heading, text, truncated}] for the sections of
    MDA_SECTIONS the document has, ungated."""
    types = [t for t, _ in MDA_SECTIONS]
    ranges = {}
    for s in (FinancialDocumentSection.objects
              .filter(financial_document=fd, section_type__in=types)
              .order_by('order', 'first_chunk_index')):
        ranges.setdefault(s.section_type, []).append(s)

    out = []
    for section_type, label in MDA_SECTIONS:
        parts = []
        heading = ''
        for s in ranges.get(section_type, []):
            heading = heading or s.heading
            parts.extend(DocumentChunk.objects
                         .filter(document_id=fd.document_id,
                                 chunk_index__gte=s.first_chunk_index,
                                 chunk_index__lte=s.last_chunk_index)
                         .order_by('chunk_index')
                         .values_list('text', flat=True)[:MDA_CHUNKS_PER_RANGE])
        text = _plain('\n\n'.join(parts))
        # The section's own heading is the label's job.
        first, _, rest = text.partition('\n')
        if heading and first.strip().lower() == heading.strip().lower():
            text = rest.strip()
        if not text:
            continue
        text, truncated = _trim(text)
        out.append({'section_type': section_type, 'label': label, 'heading': heading,
                    'text': text, 'truncated': truncated})
    return out


@api_view(['GET'])
@permission_classes([AllowAny])
def company_mda(request, company_id):
    company, missing = _company_or_404(request, company_id)
    if missing:
        return missing

    locked = not meets_tier(request.user)
    types = [t for t, _ in MDA_SECTIONS]
    has_sections = Exists(FinancialDocumentSection.objects.filter(
        financial_document_id=OuterRef('pk'), section_type__in=types))
    # nulls_last: Postgres sorts NULL first on a descending period_end.
    fd = (FinancialDocument.objects
          .filter(company_id=company.id, status='processed', document__isnull=False)
          .filter(has_sections)
          .order_by(F('period_end').desc(nulls_last=True), F('processed_at').desc(nulls_last=True), '-id')
          .first())
    if fd is None:
        return Response({'document': None, 'sections': [], 'is_locked': locked})

    # Keyed on the row's version: a reprocess rewrites its sections.
    key = f'company-mda:{fd.id}:{fd.updated_at.timestamp()}'
    sections = cache.get(key)
    if sections is None:
        try:
            sections = _mda_sections(fd)
            ttl = MDA_CACHE_S
        except Exception:
            # Not cached for the day: a passing database error must not
            # blank the tab until tomorrow.
            logger.exception('MD&A sections failed for financial document %s', fd.id)
            sections, ttl = [], 5 * 60
        cache.set(key, sections, ttl)

    document = {
        'id': fd.document_id,
        'title': fd.display_title(),
        'period_end': fd.period_end,
        'period_label': fd.period_label,
        'source_url': fd.source_url,
    }
    return Response({
        'document': document,
        'sections': [{**s, 'text': None if locked else s['text'], 'document': document} for s in sections],
        'is_locked': locked,
    })


# ---------------------------------------------------------------------------
# Similar companies
# ---------------------------------------------------------------------------

SIMILAR_LIMIT = 6
SIMILAR_CACHE_S = 60 * 60 * 24
# A failure is cached too, briefly: a stopped chromadb.service must not
# turn every profile render into another attempt.
SIMILAR_FAILURE_CACHE_S = 10 * 60
# chromadb's HttpClient sends with no timeout at all (httpx timeout=None),
# so a hung server would hold a gunicorn worker. The query runs in a daemon
# thread and the request stops waiting after this many seconds.
SIMILAR_TIMEOUT_S = 3


# What one profile request may take before the lookup thread gives up, so
# a hung Chroma frees the thread instead of holding it until the server
# recovers. The profile client is its own (core.chroma_client: one per read
# timeout), so this bounds nothing else in the worker.
PROFILE_READ_TIMEOUT_S = 10


def _query_profiles(company_id, n):
    """Company ids nearest to this company's profile vector, nearest first."""
    from core.chroma_client import chroma_client

    # One client per worker (a new HttpClient per call is kept by chromadb
    # for the life of the process), bounded, built after a bounded heartbeat.
    client = chroma_client(read_timeout=PROFILE_READ_TIMEOUT_S)
    # No embedding function: the query is the stored vector, so nothing is
    # embedded here and the model never loads in a web worker.
    collection = client.get_collection('company_profiles', embedding_function=None)
    own = collection.get(ids=[f'company_{company_id}_profile'], include=['embeddings'])
    embeddings = own.get('embeddings')
    if embeddings is None or len(embeddings) == 0:
        return []
    vector = [float(x) for x in embeddings[0]]
    result = collection.query(query_embeddings=[vector], n_results=n, include=['metadatas'])
    ids = []
    for meta in (result.get('metadatas') or [[]])[0]:
        try:
            cid = int((meta or {}).get('company_id'))
        except (TypeError, ValueError):
            continue
        if cid != company_id and cid not in ids:
            ids.append(cid)
    return ids


# A hung Chroma leaves each lookup's thread blocked in the HTTP client (for
# up to PROFILE_READ_TIMEOUT_S), and the failure cache is per company, so
# every other company page rendered would start one more. Two bounds: at
# most SIMILAR_MAX_INFLIGHT lookups per worker at once, and after a timeout
# Chroma is skipped for every company for SIMILAR_FAILURE_CACHE_S.
SIMILAR_MAX_INFLIGHT = 2
_similar_slots = threading.BoundedSemaphore(SIMILAR_MAX_INFLIGHT)
CHROMA_UNAVAILABLE_KEY = 'similar-companies:chroma-unavailable'


def _nearest_company_ids(company_id, n):
    # Imported before the clock starts: a worker's first import of chromadb
    # takes seconds, which is not the server being slow.
    import chromadb  # noqa: F401

    if cache.get(CHROMA_UNAVAILABLE_KEY):
        raise TimeoutError('company_profiles marked unavailable after a recent timeout')
    if not _similar_slots.acquire(blocking=False):
        raise TimeoutError('earlier company_profiles lookups are still running')

    box = {}

    def work():
        try:
            box['ids'] = _query_profiles(company_id, n)
        except Exception as exc:  # noqa: BLE001 - reported by the caller
            box['error'] = exc
        finally:
            _similar_slots.release()

    thread = threading.Thread(target=work, name=f'similar-companies-{company_id}', daemon=True)
    try:
        thread.start()
    except Exception:
        _similar_slots.release()
        raise
    thread.join(SIMILAR_TIMEOUT_S)
    if thread.is_alive():
        cache.set(CHROMA_UNAVAILABLE_KEY, True, SIMILAR_FAILURE_CACHE_S)
        raise TimeoutError(f'company_profiles query took over {SIMILAR_TIMEOUT_S}s')
    if 'error' in box:
        raise box['error']
    return box['ids']


def _similar_rows(ids):
    """The listed companies among `ids`, in that order, with the flagship's commodity."""
    companies = {c.id: c for c in live_companies()
                 .filter(id__in=ids)
                 .only('id', 'name', 'slug', 'ticker_symbol', 'exchange')}
    flagships = Project.flagships_for(companies.keys())
    rows = []
    for cid in ids:
        c = companies.get(cid)
        if c is None:
            continue
        flagship = flagships.get(cid)
        rows.append({
            'id': c.id,
            'name': c.name,
            'slug': c.slug or None,
            'ticker': c.ticker_symbol or '',
            'exchange': c.exchange or '',
            'commodity': flagship.primary_commodity if flagship else '',
        })
        if len(rows) >= SIMILAR_LIMIT:
            break
    return rows


@api_view(['GET'])
@permission_classes([AllowAny])
def company_similar(request, company_id):
    company, missing = _company_or_404(request, company_id)
    if missing:
        return missing

    key = f'company-similar:{company.id}'
    cached = cache.get(key)
    if cached is not None:
        return Response(cached)
    try:
        # Twice the limit: inactive, unapproved and deleted companies keep
        # their vectors and are dropped after the query.
        rows = _similar_rows(_nearest_company_ids(company.id, SIMILAR_LIMIT * 2 + 1))
        ttl = SIMILAR_CACHE_S
    except Exception as exc:  # noqa: BLE001 - an empty block, never a 500
        logger.warning('Similar companies unavailable for company %s: %s', company.id, exc)
        rows, ttl = [], SIMILAR_FAILURE_CACHE_S
    cache.set(key, rows, ttl)
    return Response(rows)


# ---------------------------------------------------------------------------
# Project pages
# ---------------------------------------------------------------------------

PROJECT_RELEASES_LIMIT = 40
PROJECT_DOCUMENTS_LIMIT = 30
PROJECT_PAGES_CACHE_S = 10 * 60
DOCUMENT_TYPE_LABELS = {**dict(Document.DOCUMENT_TYPES), **TECHNICAL_REPORT_LABELS}


@api_view(['GET'])
@permission_classes([AllowAny])
def project_owner(request, project_id):
    """
    GET /api/project-owner/<project_id>/ -> {project_id, company_id}; 404 for
    an unknown or inactive project.

    For frontend/proxy.ts, which only needs to know whose project an id is
    before the project route renders: it used to fetch the full
    ProjectDetailSerializer payload (resources, studies) for that, and the
    route then fetched it again. Cached an hour, as the proxy caches it.
    """
    key = f'project-owner:{project_id}'
    company_id = cache.get(key)
    if company_id is None:
        company_id = (Project.objects.filter(pk=project_id, is_active=True)
                      .values_list('company_id', flat=True).first())
        if company_id is None:
            return Response({'error': 'Project not found'}, status=status.HTTP_404_NOT_FOUND)
        cache.set(key, company_id, 3600)
    return Response({'project_id': project_id, 'company_id': company_id})


@api_view(['GET'])
@permission_classes([AllowAny])
def project_disclosures(request, company_id, project_id):
    company, missing = _company_or_404(request, company_id)
    if missing:
        return missing
    project = (Project.objects.filter(pk=project_id, company_id=company.id, is_active=True)
               .only('id', 'name').first())
    if project is None:
        return Response({'error': 'Project not found'}, status=status.HTTP_404_NOT_FOUND)

    releases = NewsRelease.objects.filter(company_id=company.id, project_id=project.id)
    documents = Document.objects.filter(company_id=company.id, project_id=project.id, is_public=True)
    # Of two copies of one PDF, the processed one is listed.
    listed = _one_per_url(documents.annotate(processed=_has_chunks())
                          .order_by(F('document_date').desc(nulls_last=True), F('processed').desc(), '-id')
                          [:PROJECT_DOCUMENTS_LIMIT * 2],
                          PROJECT_DOCUMENTS_LIMIT)
    return Response({
        'project': {'id': project.id, 'name': project.name},
        'release_count': releases.count(),
        'releases': [{
            'id': r['id'],
            'title': r['title'],
            'release_date': r['release_date'],
            'release_type': r['release_type'],
            'url': r['url'],
            'summary': (r['summary'] or '')[:400],
        } for r in releases.order_by('-release_date', '-id')
            .values('id', 'title', 'release_date', 'release_type', 'url', 'summary')[:PROJECT_RELEASES_LIMIT]],
        # order_by() clears Meta.ordering, which DISTINCT would otherwise
        # add to the select and count dates instead of PDFs.
        'document_count': documents.order_by().values('file_url').distinct().count(),
        'documents': [{
            'id': d.id,
            'title': d.title,
            'document_type': d.document_type,
            'document_type_label': DOCUMENT_TYPE_LABELS.get(d.document_type, 'Document'),
            'document_date': d.document_date,
            'url': d.file_url,
            'processed': d.processed,
        } for d in listed],
    })


def _counts_by_project(qs, date_field):
    """{project_id: (rows, newest date)} for one table, one grouped query."""
    return {r['project_id']: (r['n'], r['latest'])
            for r in qs.values('project_id').annotate(n=Count('id'), latest=Max(date_field))}


def _num(v):
    return float(v) if v is not None else None


def _resource_counts():
    """{project_id: (rows, newest report date)} counted the way the project
    page shows them (resourceRows in the page): tonnes above zero, exact
    duplicates once. Raw rows put pages whose only estimates were empty or
    repeated into the sitemap, and the page then marked itself noindex."""
    out = {}
    seen = set()
    rows = (ResourceEstimate.objects
            .filter(project__is_active=True, tonnes__gt=0)
            .values_list('project_id', 'category', 'tonnes', 'effective_date',
                         'gold_grade_gpt', 'silver_grade_gpt', 'copper_grade_pct',
                         'report_date'))
    for pid, category, tonnes, effective, au, ag, cu, reported in rows:
        key = (pid, category, _num(tonnes), effective, _num(au), _num(ag), _num(cu))
        if key in seen:
            continue
        seen.add(key)
        n, latest = out.get(pid, (0, None))
        out[pid] = (n + 1, max(d for d in (latest, reported) if d) if (latest or reported) else None)
    return out


@api_view(['GET'])
@permission_classes([AllowAny])
def project_pages(request):
    key = 'project-pages:v2'
    cached = cache.get(key)
    if cached is not None:
        return Response(cached)

    listed = Q(company__is_active=True, company__is_deleted=False, company__approval_status='approved')
    projects = (Project.objects.filter(listed, is_active=True)
                .values('id', 'name', 'company_id', 'company__slug', 'company__name')
                .order_by('company_id', 'id'))
    resources = _resource_counts()
    studies = _counts_by_project(EconomicStudy.objects.filter(project__is_active=True), 'release_date')
    # Only a release filed under the company's own project, as the page lists them.
    releases = _counts_by_project(
        NewsRelease.objects.filter(project__isnull=False, company_id=F('project__company_id')), 'release_date')
    documents = _counts_by_project(
        Document.objects.filter(project__isnull=False, is_public=True, company_id=F('project__company_id')),
        'document_date')

    rows = []
    for p in projects:
        pid = p['id']
        counts = {name: table.get(pid, (0, None))
                  for name, table in (('resources', resources), ('studies', studies),
                                      ('releases', releases), ('documents', documents))}
        # The page changes when a release, document or estimate is filed under
        # the project, so the newest of those dates is its honest lastmod.
        dates = [latest for _, latest in counts.values() if latest]
        rows.append({
            'id': pid,
            'name': p['name'],
            'company_id': p['company_id'],
            'company_slug': p['company__slug'] or None,
            'company_name': p['company__name'],
            **{name: n for name, (n, _) in counts.items()},
            'lastmod': max(dates) if dates else None,
        })
    payload = {'projects': rows}
    cache.set(key, payload, PROJECT_PAGES_CACHE_S)
    return Response(payload)


NEARBY_PROJECTS_LIMIT = 6


@api_view(['GET'])
@permission_classes([AllowAny])
def project_nearby(request, project_id):
    """GET /api/projects/<id>/nearby/: other companies' active projects with
    the same primary commodity in the same verified province (SEO plan of
    2026-12-09, project pages' related projects). Only verified locations
    on both sides (Project.location_verified, core/project_locations.py):
    an unverified province is the error the check was built to keep out."""
    from django.db.models import Count

    project = (Project.objects.filter(pk=project_id, is_active=True, company__is_active=True,
                                      company__is_deleted=False)
               .only('id', 'company_id', 'primary_commodity', 'country', 'province_state',
                     'location_verified').first())
    if project is None:
        return Response({'error': 'Project not found'}, status=status.HTTP_404_NOT_FOUND)
    if not (project.location_verified and project.province_state and project.primary_commodity
            and project.primary_commodity not in ('other', 'multi_metal')):
        return Response({'province': None, 'nearby': []})
    rows = (Project.objects.filter(
                is_active=True, location_verified=True,
                primary_commodity=project.primary_commodity,
                country=project.country, province_state=project.province_state,
                company__is_active=True, company__is_deleted=False,
                company__approval_status='approved')
            .exclude(company_id=project.company_id)
            .select_related('company')
            .annotate(n_resources=Count('resources'))
            .order_by('-n_resources', '-is_flagship', 'name')[:NEARBY_PROJECTS_LIMIT])
    return Response({
        'province': project.province_state,
        'commodity': project.primary_commodity,
        'nearby': [{
            'id': p.id,
            'name': p.name,
            'project_stage': p.project_stage,
            'has_resources': p.n_resources > 0,
            'company': {
                'id': p.company_id,
                'name': p.company.name,
                'slug': p.company.slug or None,
                'ticker': p.company.ticker_symbol or None,
                'exchange': p.company.exchange or None,
            },
        } for p in rows],
    })
