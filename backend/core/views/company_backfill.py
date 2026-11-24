"""
The onboarding checklist for one company: what every pipeline holds for it
now, and a button to fill in the rest (core/tasks_onboarding.py).
"""

import logging

from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from ..permissions import IsStaffOrSuperUser

logger = logging.getLogger(__name__)


@api_view(['GET', 'POST'])
@permission_classes([IsStaffOrSuperUser])
def company_backfill(request, company_id):
    """
    GET  /api/admin/companies/<id>/backfill/   live counts per pipeline and
         the last backfill run's report.
    POST /api/admin/companies/<id>/backfill/   run the backfill again, now.
         Body: {"steps": [...]} for a subset (names in
         core.tasks_onboarding.STEPS); {"ticker_symbol", "exchange"} to set
         the listing first, for a company the scraper found no ticker for.
         409 while a run is waiting or running (tasks_onboarding.busy):
         until 2026-11-23 only the button stopped a second run, so a second
         tab or a direct call queued another.
    """

    from django.db.models import Count
    from core.models import (
        Company, CompanyPerson, Document, DocumentProcessingJob, FinancialDocument,
        InsiderCoverageState, InsiderFiling, NewsChunk, NewsRelease, NewsReleaseFlag,
        NewsReportFlag, Project, StockPrice,
    )
    from core.tasks_onboarding import (
        STEPS, backfill_company_task, busy, clear_queued, mark_queued, report_for,
    )

    try:
        company = Company.objects.get(id=company_id, is_deleted=False)
    except Company.DoesNotExist:
        return Response({'error': 'Company not found'}, status=status.HTTP_404_NOT_FOUND)

    def already(state):
        return Response({
            'error': f'A backfill for {company.name} is already {state}; '
                     'the checklist updates when it finishes.',
            'report': report_for(company.id),
        }, status=status.HTTP_409_CONFLICT)

    queued = None
    if request.method == 'POST' and busy(company.id):
        return already(busy(company.id) or 'waiting')
    if request.method == 'POST':
        ticker = (request.data.get('ticker_symbol') or '').strip().upper()
        exchange = (request.data.get('exchange') or '').strip().lower()
        fields = []
        # The listing can be SET here, never changed: a company already
        # under a symbol has that symbol's price history, and moving it is
        # fix_listing's job (name check with TMX, history backed up and
        # replaced, the index divisor corrected). Writing a new ticker here
        # would append the new symbol's closes onto the old one's.
        # A blank field may be filled; a stored one may not be changed. (The
        # scraper stores the ticker as the page spells it, so compare
        # case-blind: the form sends it upper-cased.)
        if (ticker and company.ticker_symbol and ticker != company.ticker_symbol.upper()) or (
                exchange and company.exchange and exchange != company.exchange):
            return Response({
                'error': f'{company.name} is already listed as {company.exchange.upper() or "?"}: '
                         f'{company.ticker_symbol or "?"}; move a listing with manage.py fix_listing',
            }, status=status.HTTP_400_BAD_REQUEST)
        if ticker and not company.ticker_symbol:
            company.ticker_symbol = ticker[:10]
            fields.append('ticker_symbol')
        if exchange and not company.exchange:
            valid = {k for k, _ in Company.EXCHANGE_CHOICES}
            if exchange not in valid:
                return Response({'error': f'exchange must be one of {sorted(valid)}'},
                                status=status.HTTP_400_BAD_REQUEST)
            company.exchange = exchange
            fields.append('exchange')
        # Onboarding wrote status='private' when either was missing, and the
        # share-count walk, the insider fetch and the index universe all
        # select on a public status; with both set now, the company is listed.
        if fields and company.ticker_symbol and company.exchange and company.status == 'private':
            company.status = 'public'
            fields.append('status')
        if fields:
            company.save(update_fields=fields + ['updated_at'])
        steps = request.data.get('steps') or None
        if steps is not None:
            unknown = [s for s in steps if s not in STEPS]
            if unknown:
                return Response({'error': f'unknown steps {unknown}'}, status=status.HTTP_400_BAD_REQUEST)
        # Marked before the enqueue, so a worker that starts at once writes
        # its 'running' report over the mark and not the other way round.
        # The mark is taken atomically: a second request that got past the
        # check above at the same moment loses here.
        if not mark_queued(company.id):
            return already(busy(company.id) or 'waiting')
        try:
            task = backfill_company_task.apply_async(kwargs={
                'company_id': company.id, 'steps': steps, 'wait_for_news': False,
            })
        except Exception:
            clear_queued(company.id)
            raise
        queued = task.id
        logger.info(f"[BACKFILL] {request.user.username} queued {task.id} for company {company.id}"
                    f"{' (set ' + ', '.join(fields) + ')' if fields else ''}")

    releases = NewsRelease.objects.filter(company=company)
    people = CompanyPerson.objects.filter(company=company, is_current=True, last_seen_at__isnull=False)
    projects = Project.objects.filter(company=company, is_active=True)
    latest_price = StockPrice.objects.filter(company=company).order_by('-date').first()
    insider_state = InsiderCoverageState.objects.filter(company=company).first()
    report_flags = NewsReportFlag.objects.filter(news_release__company=company)
    doc_jobs = DocumentProcessingJob.objects.filter(company_name=company.name)

    def by(qs, field):
        return {k or '': n for k, n in qs.values_list(field).annotate(n=Count('id'))}

    data = {
        'company': {
            'id': company.id, 'name': company.name, 'slug': company.slug,
            'ticker_symbol': company.ticker_symbol, 'exchange': company.exchange,
            'website': company.website, 'description_chars': len(company.description or ''),
            'ceo_name': company.ceo_name, 'cfo_name': company.cfo_name,
            'shares_outstanding': company.shares_outstanding,
            'shares_outstanding_source': company.shares_outstanding_source,
            'shares_outstanding_as_of': company.shares_outstanding_as_of,
            'current_price': company.current_price, 'market_cap_usd': company.market_cap_usd,
            'index_commodity': company.index_commodity,
            'created_at': company.created_at,
        },
        'exchanges': [k for k, _ in Company.EXCHANGE_CHOICES],
        'prices': {
            'closes': StockPrice.objects.filter(company=company).count(),
            'latest_date': latest_price.date if latest_price else None,
            'latest_close': latest_price.close_price if latest_price else None,
        },
        'insiders': {
            'filings': InsiderFiling.objects.filter(company=company).count(),
            'state': getattr(insider_state, 'status', None) if insider_state else None,
            'last_fetch_at': insider_state.last_fetch_at if insider_state else None,
        },
        'news': {
            'releases': releases.count(),
            'with_body': releases.exclude(full_text='').count(),
            'with_summary': releases.exclude(summary='').count(),
            'linked_to_project': releases.filter(project__isnull=False).count(),
            'oldest': releases.order_by('release_date').values_list('release_date', flat=True).first(),
            'newest': releases.order_by('-release_date').values_list('release_date', flat=True).first(),
            'chunks': NewsChunk.objects.filter(news_release__company=company).count(),
        },
        'financing_flags': by(NewsReleaseFlag.objects.filter(news_release__company=company), 'status'),
        'report_flags': {
            'by_status': by(report_flags, 'status'),
            'by_hunt': by(report_flags, 'hunt_status'),
        },
        'documents': {
            'processed': Document.objects.filter(company=company).count(),
            'jobs': by(doc_jobs, 'status'),
        },
        'financial_documents': {
            'catalogued': FinancialDocument.objects.filter(company=company).count(),
            'hunted': hasattr(company, 'financial_hunt_state'),
        },
        'management': {
            'people': people.count(),
            'read': hasattr(company, 'management_scrape_state'),
        },
        'projects': {
            'count': projects.count(),
            'with_country': projects.exclude(country='').exclude(country__iexact='unknown').count(),
            'with_coordinates': projects.filter(latitude__isnull=False, longitude__isnull=False).count(),
            'flagship': projects.filter(is_flagship=True).count(),
        },
        'steps': STEPS,
        'report': report_for(company.id),
        'queued_task': queued,
    }
    return Response(data)
