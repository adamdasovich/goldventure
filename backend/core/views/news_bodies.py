"""
Admin: release bodies. GET /api/admin/news-bodies/ is the board (coverage
by age, outcomes by status, the companies with text-less releases);
POST .../fetch/ retries one release or one company with a browser;
POST .../sweep/ runs the nightly sweep now.
"""

from datetime import timedelta

from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.models import NewsChunk, NewsRelease
from core.news_bodies import BODY_STATUS_LABELS, FINAL, MAX_ATTEMPTS, missing_body_queryset
from core.permissions import IsSuperUser


class SocratesQualityViewSet(viewsets.ViewSet):
    """GET /api/admin/socrates-quality/?days=7: the weekly report's numbers."""
    permission_classes = [IsSuperUser]

    def list(self, request):
        from core.socrates_quality import quality_stats, render_report
        stats = quality_stats(days=int(request.query_params.get('days', 7)))
        stats['text'] = render_report(stats)
        return Response(stats)


class NewsBodiesViewSet(viewsets.ViewSet):
    permission_classes = [IsSuperUser]

    def list(self, request):
        today = timezone.localtime().date()
        days = int(request.query_params.get('days', 30))
        window = NewsRelease.objects.filter(release_date__gte=today - timedelta(days=days))

        coverage = []
        for lo, hi in ((0, 1), (2, 7), (8, 30), (31, 90)):
            qs = NewsRelease.objects.filter(release_date__lte=today - timedelta(days=lo),
                                            release_date__gte=today - timedelta(days=hi))
            n = qs.count()
            coverage.append({
                'bucket': f'{lo}-{hi} days', 'releases': n,
                'with_text': qs.exclude(full_text='').count(),
                'with_summary': qs.exclude(summary='').count(),
                # Exists, not .distinct(): DISTINCT over whole release rows,
                # full text included, ran past 30 s for the 31-90 day bucket.
                'with_chunks': qs.filter(Exists(NewsChunk.objects.filter(news_release=OuterRef('pk')))).count(),
            })

        by_status = [
            {'status': st or 'new', 'label': BODY_STATUS_LABELS.get(st, st), 'count': n}
            for st, n in window.order_by().values_list('body_status').annotate(n=Count('id')).order_by('-n')
        ]
        missing = window.filter(full_text='').exclude(url='')
        companies = (missing.values('company_id', 'company__name', 'company__ticker_symbol')
                     .annotate(missing=Count('id'),
                               final=Count('id', filter=Q(body_status__in=FINAL)),
                               exhausted=Count('id', filter=Q(body_attempts__gte=MAX_ATTEMPTS) & ~Q(body_status__in=FINAL)))
                     .order_by('-missing')[:200])
        releases = [{
            'id': r.id, 'company_id': r.company_id, 'company': r.company.name,
            'date': r.release_date.isoformat(), 'title': r.title, 'url': r.url,
            'status': r.body_status or 'new', 'label': BODY_STATUS_LABELS.get(r.body_status, r.body_status),
            'attempts': r.body_attempts,
            'checked_at': r.body_checked_at.isoformat() if r.body_checked_at else None,
        } for r in missing.select_related('company').order_by('-release_date', '-id')[:300]]
        return Response({
            'days': days,
            'window_releases': window.count(),
            'window_with_text': window.exclude(full_text='').count(),
            'missing': missing.count(),
            'retryable': missing_body_queryset(days=days).count(),
            'coverage': coverage,
            'by_status': by_status,
            'companies': list(companies),
            'releases': releases,
        })

    @action(detail=False, methods=['post'])
    def fetch(self, request):
        """{release_id} or {company_id, days?}: enqueue browser fetches, final outcomes included.
        A single release's retry also overrides a summariser verdict on it
        (the admin asked for that page); a company's batch does not."""
        from core.tasks_news_bodies import fetch_release_body_task
        release_id = request.data.get('release_id')
        company_id = request.data.get('company_id')
        if release_id:
            if not NewsRelease.objects.filter(id=release_id).exists():
                return Response({'error': 'No such release'}, status=status.HTTP_404_NOT_FOUND)
            fetch_release_body_task.apply_async(args=[int(release_id)],
                                                kwargs={'force': True, 'override_verdict': True})
            return Response({'enqueued': 1})
        if company_id:
            days = int(request.data.get('days', 90))
            ids = list(missing_body_queryset(days=days, company_id=int(company_id), include_final=True)
                       .values_list('id', flat=True)[:100])
            for i, rid in enumerate(ids):
                fetch_release_body_task.apply_async(args=[rid], kwargs={'force': True}, countdown=i * 4)
            return Response({'enqueued': len(ids)})
        return Response({'error': 'release_id or company_id required'}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['post'])
    def paste(self, request):
        """{release_id, text, url?}: store a body the admin read in a browser."""
        from core.news_bodies import store_pasted_body
        release = NewsRelease.objects.filter(id=request.data.get('release_id')).select_related('company').first()
        if release is None:
            return Response({'error': 'No such release'}, status=status.HTTP_404_NOT_FOUND)
        text = (request.data.get('text') or '').strip()
        if len(text) < 200:
            return Response({'error': 'Paste the release text (at least 200 characters)'},
                            status=status.HTTP_400_BAD_REQUEST)
        url = (request.data.get('url') or '').strip()
        if url:
            from core.security_utils import is_safe_url
            ok, why = is_safe_url(url)
            if not ok:
                return Response({'error': f'URL refused: {why}'}, status=status.HTTP_400_BAD_REQUEST)
        reason = store_pasted_body(release, text, url)
        if reason:
            return Response({'error': f'Not stored: {reason}'}, status=status.HTTP_400_BAD_REQUEST)
        return Response({'stored': True, 'release_id': release.id, 'chars': len(text)})

    @action(detail=False, methods=['post'])
    def sweep(self, request):
        from core.tasks_news_bodies import fetch_missing_release_bodies_task
        days = int(request.data.get('days', 30))
        fetch_missing_release_bodies_task.delay(days=days)
        return Response({'started': True, 'days': days})
