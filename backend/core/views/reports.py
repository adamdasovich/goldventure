"""
Public archive endpoints for the Friday weekly industry report.

Routes (mounted under /api/reports/weekly/):
- GET /api/reports/weekly/             -> list (week_ending, generated_at, urls)
- GET /api/reports/weekly/<YYYY-MM-DD>/      -> rendered HTML
- GET /api/reports/weekly/<YYYY-MM-DD>/pdf/  -> PDF download
- GET /api/reports/weekly/latest/      -> HTML for the most recent completed report
"""

from __future__ import annotations

from datetime import date

from django.conf import settings
from django.http import FileResponse, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_GET

from core.models import Company, MonthlyFinancingReport, WeeklyIndustryReport
from core.reports.insider_activity import public_insider_view


def _public_url(path: str) -> str:
    """The address a reader can open for an API path: the site's own, from
    settings.SITE_URL, never the host of the request that asked. The report
    pages are rendered on the server, which asks the API at its loopback
    address; built with `request.build_absolute_uri`, `pdf_url` and
    `html_url` then read `http://localhost:8000/...`, which was every "PDF"
    link on the Weekly Snapshot pages until 2026-12-09 and stayed in a
    report page's data after the pages began building the path themselves
    (2026-12-10)."""
    return f"{settings.SITE_URL.rstrip('/')}{path}"


def _serialize(report: WeeklyIndustryReport, request) -> dict:
    week = report.week_ending.isoformat()
    base = _public_url('/api/reports/weekly/')
    return {
        'week_ending': week,
        'status': report.status,
        'generated_at': report.generated_at.isoformat() if report.generated_at else None,
        'has_pdf': bool(report.pdf_file),
        'html_url': f'{base}{week}/',
        'pdf_url': f'{base}{week}/pdf/' if report.pdf_file else None,
    }


@require_GET
def weekly_report_list(request):
    """Index of completed weekly reports, newest first."""
    qs = WeeklyIndustryReport.objects.filter(status='completed').order_by('-week_ending')
    return JsonResponse({
        'count': qs.count(),
        'reports': [_serialize(r, request) for r in qs[:52]],  # one year
    })


@xframe_options_sameorigin
@require_GET
def weekly_report_detail(request, week_ending: str):
    """Render the report HTML for a given week_ending date (YYYY-MM-DD).

    `xframe_options_sameorigin` overrides the project-wide DENY default so
    the frontend's /reports/weekly/<date>/ page can iframe-embed the report.
    nginx also adds X-Frame-Options: SAMEORIGIN — without this override,
    Django emits DENY and Chrome refuses the iframe due to conflicting
    values.
    """
    try:
        wk = date.fromisoformat(week_ending)
    except ValueError:
        return HttpResponse('Invalid date — expected YYYY-MM-DD', status=400)

    report = get_object_or_404(
        WeeklyIndustryReport, week_ending=wk, status='completed',
    )
    return HttpResponse(report.html or '<h1>Report not yet rendered</h1>',
                        content_type='text/html; charset=utf-8')


@require_GET
def weekly_report_pdf(request, week_ending: str):
    """Stream the report PDF for a given week_ending date."""
    try:
        wk = date.fromisoformat(week_ending)
    except ValueError:
        return HttpResponse('Invalid date — expected YYYY-MM-DD', status=400)

    report = get_object_or_404(
        WeeklyIndustryReport, week_ending=wk, status='completed',
    )
    if not report.pdf_file:
        return HttpResponse('PDF not available for this week', status=404)

    return FileResponse(
        report.pdf_file.open('rb'),
        content_type='application/pdf',
        as_attachment=False,
        filename=f'goldventure-weekly-{wk.isoformat()}.pdf',
    )


# ---------------------------------------------------------------------------
# Weekly Financing Roundup — native, crawlable JSON for the Next.js pages.
#
# Reuses the financings slice already frozen into each report's data_snapshot
# by the Friday generator (core.reports.weekly_industry.get_financings_in_window),
# so there is no new job — this only *exposes* existing data as SEO-native pages
# instead of the iframe'd HTML report.
# ---------------------------------------------------------------------------

def _financings_summary(snapshot: dict | None) -> dict:
    """Lightweight per-week summary for the roundup index."""
    fin = (snapshot or {}).get('financings') or {}
    by_commodity = fin.get('by_commodity') or []
    top = max(by_commodity, key=lambda c: c.get('amount_usd', 0), default=None)
    return {
        'count': fin.get('count', 0) or 0,
        'total_amount_usd': fin.get('total_amount_usd', 0) or 0,
        'top_commodity': (top or {}).get('commodity'),
    }


def _enrich_items_with_slug(items: list[dict]) -> list[dict]:
    """Add company_slug to each item so the frontend can build canonical
    /companies/{id}-{slug} links. Done at serve time so it works for older
    snapshots frozen before slug was tracked."""
    ids = {i.get('company_id') for i in items if i.get('company_id')}
    slugs = dict(Company.objects.filter(id__in=ids).values_list('id', 'slug'))
    for i in items:
        i['company_slug'] = slugs.get(i.get('company_id'))
    return items


@require_GET
def weekly_financings_list(request):
    """Index of weeks that had financings, newest first — for the roundup hub.

    Weeks with zero financings are omitted so we never link to a thin page.
    """
    qs = (
        WeeklyIndustryReport.objects
        .filter(status='completed')
        .defer('html')
        .order_by('-week_ending')
    )
    weeks = []
    for report in qs[:52]:  # one year
        summary = _financings_summary(report.data_snapshot)
        if summary['count'] == 0:
            continue
        weeks.append({
            'week_ending': report.week_ending.isoformat(),
            'generated_at': report.generated_at.isoformat() if report.generated_at else None,
            **summary,
        })
    return JsonResponse({'count': len(weeks), 'weeks': weeks})


@require_GET
def weekly_financings_detail(request, week_ending: str):
    """Full financings breakdown for one week — items, totals, and the
    by-type / by-commodity aggregations, with company slugs enriched in."""
    try:
        wk = date.fromisoformat(week_ending)
    except ValueError:
        return JsonResponse({'error': 'Invalid date — expected YYYY-MM-DD'}, status=400)

    report = get_object_or_404(
        WeeklyIndustryReport, week_ending=wk, status='completed',
    )
    snapshot = report.data_snapshot or {}
    fin = snapshot.get('financings') or {}
    items = _enrich_items_with_slug(list(fin.get('items') or []))

    return JsonResponse({
        'week_ending': wk.isoformat(),
        'window_start': snapshot.get('window_start'),
        'window_end': snapshot.get('window_end'),
        'count': fin.get('count', 0) or 0,
        'total_amount_usd': fin.get('total_amount_usd', 0) or 0,
        'by_type': fin.get('by_type') or [],
        'by_commodity': fin.get('by_commodity') or [],
        'items': items,
    })


# ---------------------------------------------------------------------------
# Monthly financing report (core/financing_month.py, 2026-12-09): the frozen
# snapshot of a month's closed rounds, for /reports/financings/<YYYY-MM>.
# Routed before the weekly <str:week_ending> pattern, which would take
# "monthly" for a week.
# ---------------------------------------------------------------------------

def _monthly_report(month: str):
    """(report, error response). `latest` is the newest month on file."""
    from core import financing_month as fm

    if month == 'latest':
        report = MonthlyFinancingReport.objects.order_by('-month').first()
        if report is None:
            return None, JsonResponse({'error': 'No monthly financing report yet'}, status=404)
        return report, None
    try:
        year, mon = fm.parse_month(month)
    except ValueError:
        return None, JsonResponse({'error': 'Invalid month: expected YYYY-MM'}, status=400)
    report = MonthlyFinancingReport.objects.filter(month=date(year, mon, 1)).first()
    if report is None:
        return None, JsonResponse({'error': 'No report for that month'}, status=404)
    return report, None


@require_GET
def monthly_financings_list(request):
    """The months with a report, newest first."""
    from core import financing_month as fm

    months = []
    for report in MonthlyFinancingReport.objects.order_by('-month')[:60]:
        data = report.data or {}
        equity = data.get('equity') or {}
        months.append({
            'month': data.get('month') or report.month.strftime('%Y-%m'),
            'label': data.get('label') or report.month.strftime('%B %Y'),
            'equity_rounds': equity.get('rounds', 0),
            'equity_amount': equity.get('amount', 0),
            'generated_at': fm.toronto_iso(report.generated_at),
            'revised_at': fm.toronto_iso(report.revised_at),
        })
    return JsonResponse({'count': len(months), 'months': months})


@require_GET
def monthly_financings_detail(request, month: str):
    """One month's snapshot with its title and summary sentences."""
    from core import financing_month as fm

    report, error = _monthly_report(month)
    if error:
        return error
    return JsonResponse(fm.public_payload(report))


@require_GET
def monthly_financings_csv(request, month: str):
    """The month's summary as a CSV download (CC BY 4.0, said in its first
    lines, which start with # so a reader's import can skip them)."""
    import csv

    from core import financing_month as fm

    report, error = _monthly_report(month)
    if error:
        return error
    figures = report.data or {}
    key = figures.get('month') or report.month.strftime('%Y-%m')
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="junior-mining-financings-{key}.csv"'
    response.write('\ufeff')  # Excel reads UTF-8 only with the mark
    writer = csv.writer(response)
    year, mon = report.month.year, report.month.month
    # The notes are plain lines (2026-12-09): through the csv writer a line
    # with a comma is quoted and no longer starts with #.
    for line in (
        f"Junior Mining Financings, {figures.get('label', key)}",
        f"Source: Junior Mining Intelligence, {fm.page_url(year, mon)}",
        f"Figures as recorded on {figures.get('as_of', '')}; amounts in Canadian dollars",
        'Licence: CC BY 4.0, https://creativecommons.org/licenses/by/4.0/ (credit the source with a link)',
    ):
        response.write(f'# {line}\r\n')
    for row in fm.csv_rows(figures):
        writer.writerow(row)
    return response


def _refresh_material_releases(items: list[dict]) -> list[dict]:
    """Summaries and project links are written after the Friday freeze
    (only 13 of 84 material releases carried a summary when the 2026-09-18
    snapshot was taken), so read the current values at serve time."""
    from core.models import NewsRelease
    ids = [i.get('release_id') for i in items if i.get('release_id')]
    if not ids:
        return items
    current = {
        r['id']: r for r in NewsRelease.objects.filter(id__in=ids)
        .values('id', 'summary', 'project__name')
    }
    for i in items:
        row = current.get(i.get('release_id'))
        if not row:
            continue
        if row['summary']:
            i['summary'] = row['summary']
        if row['project__name']:
            i['project_name'] = row['project__name']
    return items


@require_GET
def weekly_report_data(request, week_ending: str):
    """
    GET /api/reports/weekly/<YYYY-MM-DD>/data/ — the frozen data_snapshot
    plus the narrative, as JSON for the Next.js page (which replaced the
    iframe on 2026-09-22). Company slugs and release summaries are refreshed
    at serve time; everything else is exactly what the generator froze.

    `latest` is accepted in place of a date.
    """
    if week_ending == 'latest':
        report = (
            WeeklyIndustryReport.objects
            .filter(status='completed').defer('html').order_by('-week_ending').first()
        )
        if not report:
            return JsonResponse({'error': 'No weekly reports yet'}, status=404)
    else:
        try:
            wk = date.fromisoformat(week_ending)
        except ValueError:
            return JsonResponse({'error': 'Invalid date — expected YYYY-MM-DD'}, status=400)
        report = get_object_or_404(
            WeeklyIndustryReport.objects.defer('html'), week_ending=wk, status='completed',
        )

    data = dict(report.data_snapshot or {})
    # Snapshots refreshed before 2026-09-22 carry the collector's per-company
    # working map; the page never reads it.
    if isinstance(data.get('breadth'), dict):
        data['breadth'] = {k: v for k, v in data['breadth'].items() if k != 'returns'}
    # This endpoint has no authentication and its page is statically cached,
    # so the insider lists go out at the free-tier depth the insider
    # endpoints enforce. Without this the report published eight net buyers
    # and four net sellers where /api/insiders/recent/ shows three of each.
    if isinstance(data.get('insider_activity'), dict):
        data['insider_activity'] = public_insider_view(data['insider_activity'])
    data['generated_at'] = report.generated_at.isoformat() if report.generated_at else None
    data['has_pdf'] = bool(report.pdf_file)
    data['pdf_url'] = (
        _public_url(f'/api/reports/weekly/{report.week_ending.isoformat()}/pdf/')
        if report.pdf_file else None
    )
    data['executive_summary'] = report.executive_summary

    fin = data.get('financings') or {}
    if fin.get('items'):
        fin['items'] = _enrich_items_with_slug(list(fin['items']))
    data['material_releases'] = _refresh_material_releases(list(data.get('material_releases') or []))

    # Older snapshots predate company_slug on movers and developments.
    for key in ('stock_movers', 'top_developments'):
        rows = data.get(key) or []
        if rows and not rows[0].get('slug'):
            for r in _enrich_items_with_slug(rows):
                r['slug'] = r.pop('company_slug', '') or ''

    return JsonResponse(data)


@xframe_options_sameorigin
@require_GET
def weekly_report_latest(request):
    """Convenience: render the most recent completed report."""
    report = (
        WeeklyIndustryReport.objects
        .filter(status='completed')
        .order_by('-week_ending')
        .first()
    )
    if not report:
        return HttpResponse('No weekly reports yet', status=404)
    return HttpResponse(report.html or '<h1>Report not yet rendered</h1>',
                        content_type='text/html; charset=utf-8')
