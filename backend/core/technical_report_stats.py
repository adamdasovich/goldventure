"""
NI 43-101 technical reports on file, for the NI 43-101 guide (SEO plan of
2026-12-09: the guide into the top 5 for "ni 43-101", 840 searches a month
in Canada, at 10.8 to 13.6 before).

The counting is the year in review's (core/index_year_review.reports):
the report types `ni43101`, `pea` and `technical_report`, by the date each
report carries, and a copy (the same company and date, chunk counts within
COPY_CHUNK_SLACK) counted once. Here over the 12 months to today (Toronto's
day), plus what is on file at any date, and the newest reports.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import timedelta

from django.db.models import Count

from core.index_year_review import COPY_CHUNK_SLACK, REPORT_TYPES
from core.trading_calendar import today_et

WINDOW_DAYS = 365
RECENT = 8
TYPE_LABELS = {
    'ni43101': 'NI 43-101 technical report',
    'pea': 'Preliminary economic assessment',
    'technical_report': 'Technical report',
}


def _once(rows):
    """Rows in order, a copy of one already kept left out."""
    kept, kept_on = [], defaultdict(list)
    for d in rows:
        key = (d.company_id, d.document_date)
        if any(d.n_chunks and k.n_chunks and abs(k.n_chunks - d.n_chunks) <= COPY_CHUNK_SLACK
               for k in kept_on[key]):
            continue
        kept_on[key].append(d)
        kept.append(d)
    return kept


def summary(today=None) -> dict:
    from core.models import Document

    today = today or today_et()
    since = today - timedelta(days=WINDOW_DAYS)
    base = (Document.objects.filter(document_type__in=REPORT_TYPES, is_public=True,
                                    company__is_active=True)
            .annotate(n_chunks=Count('chunks')))
    on_file = _once(base.filter(document_date__isnull=False, document_date__lte=today)
                    .order_by('document_date', 'id'))
    undated = base.filter(document_date__isnull=True).count()
    in_window = [d for d in on_file if d.document_date > since]
    by_type = defaultdict(int)
    for d in in_window:
        by_type[d.document_type] += 1
    newest = sorted(on_file, key=lambda d: (d.document_date, d.id), reverse=True)[:RECENT]
    from core.models import Company, Project
    names = {c.id: c for c in Company.objects.filter(id__in={d.company_id for d in newest})}
    # The stored title is often the file's name; the page names the project
    # the report is linked to instead, where one is.
    projects = dict(Project.objects.filter(id__in={d.project_id for d in newest if d.project_id})
                    .values_list('id', 'name'))
    return {
        'as_of': today.isoformat(),
        'since': (since + timedelta(days=1)).isoformat(),
        'reports_on_file': len(on_file) + undated,
        'companies_on_file': len({d.company_id for d in on_file}
                                 | set(base.filter(document_date__isnull=True)
                                       .values_list('company_id', flat=True))),
        'reports_in_window': len(in_window),
        'companies_in_window': len({d.company_id for d in in_window}),
        'in_window_by_type': [{'type': t, 'label': TYPE_LABELS[t], 'reports': by_type[t]}
                              for t in REPORT_TYPES if by_type.get(t)],
        'recent': [{
            'document_id': d.id,
            'title': d.title,
            'type': d.document_type,
            'type_label': TYPE_LABELS[d.document_type],
            'project': projects.get(d.project_id),
            'date': d.document_date.isoformat(),
            'company': {
                'id': d.company_id,
                'name': names[d.company_id].name,
                'slug': names[d.company_id].slug or None,
                'ticker': names[d.company_id].ticker_symbol or None,
                'exchange': names[d.company_id].exchange or None,
            },
        } for d in newest],
    }
