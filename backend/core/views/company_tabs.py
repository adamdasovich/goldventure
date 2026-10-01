"""
Company profile tabs: Management and Financial Statements.

  company_management             GET /api/companies/<id>/management/
                                 The people core/tasks_management.py read
                                 off the company's website, grouped
                                 management / board / technical / advisor.
  company_financial_statements   GET /api/companies/<id>/financial-statements/
                                 The filings the financial pipeline
                                 catalogued, newest period first, plus cash
                                 and working capital from the latest
                                 balance sheet it could read.

Both are Prospector features, free for everyone while BETA_FREE_ACCESS is on
(resolve_effective_tier short-circuits). Below Prospector the payload keeps
its shape and the frontend renders what survived beside an unlock banner:
everyone's name, title and group, with the first FREE_PREVIEW_COUNT people
in full; the filings of the latest FREE_PREVIEW_COUNT periods with links;
the balance-sheet date without its figures.
"""

import logging
import re

from django.core.cache import cache
from django.db.models import F
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from core.entitlements import FREE_PREVIEW_COUNT, meets_tier, resolve_effective_tier
from core.models import Company, CompanyPerson, FinancialDocument, ManagementScrapeState

logger = logging.getLogger(__name__)

# Management first, then the board, as every team page orders them.
GROUP_ORDER = {'management': 0, 'board': 1, 'technical': 2, 'advisor': 3}
LOCKED_PERSON_FIELDS = ('credentials', 'biography', 'photo_url', 'linkedin_url')


def _company_or_404(request, company_id):
    """The same companies the profile endpoint serves (CompanyViewSet):
    active, not deleted, and approved unless the caller is a superuser."""
    qs = Company.objects.filter(pk=company_id, is_active=True, is_deleted=False)
    if not (request.user and request.user.is_superuser):
        qs = qs.filter(approval_status='approved')
    company = qs.only('id', 'name', 'slug', 'ticker_symbol', 'exchange', 'website').first()
    if not company:
        return None, Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)
    return company, None


def _gate_meta(request, locked_count: int) -> dict:
    entitled = meets_tier(request.user)
    return {
        'is_locked': not entitled,
        'required_tier': 'prospector',
        'preview_count': FREE_PREVIEW_COUNT,
        'locked_count': 0 if entitled else locked_count,
        'user_tier': resolve_effective_tier(request.user),
    }


@api_view(['GET'])
@permission_classes([AllowAny])
def company_management(request, company_id):
    from core.management_extraction import group_of

    company, missing = _company_or_404(request, company_id)
    if missing:
        return missing

    rows = list(CompanyPerson.displayed(company.id).order_by('display_order', 'full_name'))
    people = [{
        'id': p.id,
        'name': p.full_name,
        'title': p.title,
        'credentials': p.credentials,
        'group': group_of(p),
        'is_director': p.is_director,
        'biography': p.biography,
        'photo_url': p.photo_url,
        'linkedin_url': p.linkedin_url,
        'source_url': p.source_url,
        'is_locked': False,
    } for p in rows]
    people.sort(key=lambda p: GROUP_ORDER.get(p['group'], 9))

    meta = _gate_meta(request, max(0, len(people) - FREE_PREVIEW_COUNT))
    if meta['is_locked']:
        for person in people[FREE_PREVIEW_COUNT:]:
            for field in LOCKED_PERSON_FIELDS:
                person[field] = None
            person['is_locked'] = True

    state = ManagementScrapeState.objects.filter(company=company).first()
    return Response({
        'company': {'id': company.id, 'name': company.name, 'slug': company.slug,
                    'website': company.website},
        'people': people,
        'last_checked': state.last_crawl_at if state else None,
        'source_urls': (state.team_urls if state else []) or [],
        # Public news, so outside the gate.
        'recent_changes': _recent_management_news(company.id),
        **meta,
    })


RECENT_CHANGES_DAYS = 180
RECENT_CHANGES_LIMIT = 3
RECENT_CHANGES_CACHE_S = 60 * 60
# Postgres-side pre-filter: every stem is_management_news can match on, with
# no \b (PostgreSQL reads it as a backspace). A superset, so the Python test
# still decides; it only keeps a year of a busy issuer's releases off the wire.
_CHANGE_STEMS = (r'(appoint|resign|step|retir|succes|departure|nomm|nomination|mission|name|elect|'
                 r'welcom|hire|promot|join|strengthen|add|expand|bolster|change|transition|renewal)')
# French appointment wording ('nommé' and 'nommée' included: é is a word
# character, so \bnomme\b alone never matched them).
_FRENCH_APPOINTMENT = re.compile(
    r"\b(?:nomm[eé]e?s?|au\s+poste\s+de|d[ée]mission(?:ne)?|conseil\s+d['’]administration)\b",
    re.IGNORECASE)


def _recent_management_news(company_id):
    """
    The company's latest releases announcing a management or board change
    (is_management_news, the nightly news trigger's test), newest first.
    Bilingual issuers publish the French and English release together; the
    French copy is dropped when an English one is within a day. Cached an
    hour per company and newest release, so a new release shows at once and
    a reclassified one within the hour.
    """
    from datetime import timedelta

    from django.db.models import Q
    from django.utils import timezone

    from core.models import NewsRelease
    from core.reports.scoring import looks_french
    from core.tasks_management import is_management_news

    newest_id = (NewsRelease.objects.filter(company_id=company_id)
                 .order_by('-id').values_list('id', flat=True).first())
    if newest_id is None:
        return []
    key = f'company-management-news:{company_id}:{newest_id}'
    cached = cache.get(key)
    if cached is not None:
        return cached

    since = timezone.localdate() - timedelta(days=RECENT_CHANGES_DAYS)
    rows = (NewsRelease.objects.filter(company_id=company_id, release_date__gte=since)
            .filter(Q(release_type='management') | Q(title__iregex=_CHANGE_STEMS))
            .only('id', 'title', 'release_type', 'release_date', 'url')
            .order_by('-release_date', '-id')[:300])
    def french(title):
        # looks_french needs two function words plus an accent, and an
        # appointment title has one: "Midland nomme ... au poste de
        # Vice-Président Exploration".
        return looks_french(title) or bool(_FRENCH_APPOINTMENT.search(title or ''))

    matches = [r for r in rows if is_management_news(r.title, r.release_type)]
    english_days = {r.release_date for r in matches if not french(r.title)}
    one_day = timedelta(days=1)
    # Only a French copy with an English management release within a day of
    # it goes; two different English announcements on one day both stay.
    picked = [r for r in matches
              if not (french(r.title) and ({r.release_date - one_day, r.release_date,
                                            r.release_date + one_day} & english_days))]
    result = [{'id': r.id, 'title': r.title, 'release_date': r.release_date, 'url': r.url}
              for r in picked[:RECENT_CHANGES_LIMIT]]
    cache.set(key, result, RECENT_CHANGES_CACHE_S)
    return result


def _latest_balance_sheet(company_id):
    """
    Cash and working capital from the newest processed statement whose
    balance sheet reads; the next two are tried when it does not (a dash on
    the newest beats a stale figure only when nothing newer is readable).
    Cached per document version: the extraction reads chunks from Postgres.
    """
    from core.reports.financial_filings import extract_statement_metrics

    candidates = (FinancialDocument.objects
                  .filter(company_id=company_id, status='processed',
                          doc_kind__in=('annual_fs', 'interim_fs'),
                          sections__section_type='balance_sheet')
                  .distinct()
                  .order_by(F('period_end').desc(nulls_last=True), '-processed_at')[:3])
    for fd in candidates:
        key = f'company-balance-sheet:{fd.id}:{fd.updated_at.timestamp()}'
        figures = cache.get(key)
        if figures is None:
            try:
                m = extract_statement_metrics(fd)
            except Exception:
                logger.exception('Balance-sheet figures failed for financial document %s', fd.id)
                m = {}
            figures = {k: m.get(k) for k in ('cash', 'working_capital', 'total_current_assets',
                                             'total_current_liabilities', 'currency')}
            cache.set(key, figures, 60 * 60 * 24)
        if figures.get('cash') is None and figures.get('working_capital') is None:
            continue
        return {
            'filing_id': fd.id,
            'period_end': fd.period_end,
            'period_label': fd.period_label,
            'doc_kind': fd.doc_kind,
            'doc_kind_label': fd.get_doc_kind_display(),
            'source_url': fd.source_url,
            **figures,
        }
    return None


@api_view(['GET'])
@permission_classes([AllowAny])
def company_financial_statements(request, company_id):
    company, missing = _company_or_404(request, company_id)
    if missing:
        return missing

    rows = (FinancialDocument.public_filings(company.id)
            .only('id', 'doc_kind', 'fiscal_year', 'fiscal_quarter', 'period_end',
                  'includes_mda', 'source_url', 'status')
            .order_by(F('period_end').desc(nulls_last=True), F('fiscal_year').desc(nulls_last=True),
                      F('fiscal_quarter').desc(nulls_last=True), 'doc_kind', 'id'))
    labels = dict(FinancialDocument.DOC_KIND_CHOICES)
    filings = [{
        'id': fd.id,
        'doc_kind': fd.doc_kind,
        'doc_kind_label': labels.get(fd.doc_kind, fd.doc_kind),
        'fiscal_year': fd.fiscal_year,
        'fiscal_quarter': fd.fiscal_quarter,
        'period_end': fd.period_end,
        'period_label': fd.period_label,
        'is_annual': fd.is_annual,
        'includes_mda': fd.includes_mda,
        'source_url': fd.source_url,
        'is_locked': False,
    } for fd in rows]

    latest = _latest_balance_sheet(company.id)

    # One period per label, unless the label carries two different period
    # ends: after a year-end change Heliostar's "Q3 2025" is both Dec 31, 2024
    # and Sep 30, 2025. A statement dated and its MD&A undated (no learned
    # year-end yet) stay one period. The panel groups by this key and the gate
    # counts by it, so the two cannot disagree.
    ends_by_label = {}
    for f in filings:
        if f['period_end']:
            ends_by_label.setdefault(f['period_label'], set()).add(f['period_end'])
    for f in filings:
        split = len(ends_by_label.get(f['period_label'], ())) > 1
        f['period_key'] = f"{f['period_label']}|{f['period_end'] if split and f['period_end'] else ''}"

    # The gate counts periods, not rows: a quarter is a statement plus an MD&A.
    periods = []
    for f in filings:
        if f['period_key'] not in periods:
            periods.append(f['period_key'])
    free_periods = set(periods[:FREE_PREVIEW_COUNT])
    locked_rows = [f for f in filings if f['period_key'] not in free_periods]
    meta = _gate_meta(request, len(locked_rows))
    if meta['is_locked']:
        for f in locked_rows:
            f['source_url'] = None
            f['is_locked'] = True
        if latest:
            for k in ('cash', 'working_capital', 'total_current_assets', 'total_current_liabilities'):
                latest[k] = None
            # The strip's link is the filing's PDF: withheld unless that
            # filing is one of the free periods' (the newest processed
            # statement can be older than they are).
            free_ids = {f['id'] for f in filings if not f['is_locked']}
            if latest['filing_id'] not in free_ids:
                latest['source_url'] = None
                latest['filing_id'] = None

    return Response({
        'company': {'id': company.id, 'name': company.name, 'slug': company.slug,
                    'website': company.website},
        'filings': filings,
        'latest_balance_sheet': latest,
        **meta,
    })
