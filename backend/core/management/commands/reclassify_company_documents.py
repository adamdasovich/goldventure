"""
Type the CompanyDocument rows filed as 'other' whose file name says what they are.

    manage.py reclassify_company_documents            # dry run: counts and samples
    manage.py reclassify_company_documents --apply    # write, after a JSON backup

On 2026-09-28, 10,824 of 17,848 scraped CompanyDocument rows were 'other':
statements, MD&As, AIFs and news releases behind a link reading "VIEW", whose
file name ("Q32024_FS.pdf", "MDA-YE-2024.pdf", "2021-aif-vlcl.pdf") was the
only clue and was never read. The scraper's classifier now reads it
(company_scraper.filing_type_from_filename); this applies the same function to
the rows already stored.

Only 'other' rows change, and only to annual_report, quarterly_report,
financial_report or news_release -- types that queue no GPU processing and
are not shown in the company header (which reads presentation, fact_sheet and
ni43101). The backup (backend/data_backups/reclassify_company_documents-
<timestamp>.json) holds every changed row's id, old and new type.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.models import CompanyDocument
from mcp_servers.company_scraper import filing_type_from_filename

ALLOWED = {'annual_report', 'quarterly_report', 'financial_report', 'news_release'}


def plan_changes() -> list[dict]:
    changes = []
    rows = CompanyDocument.objects.filter(document_type='other').only(
        'id', 'title', 'source_url',
    ).order_by('id')
    for doc in rows.iterator(chunk_size=2000):
        new = filing_type_from_filename(f"{doc.title or ''} {doc.source_url or ''}".lower())
        if new in ALLOWED:
            changes.append({'id': doc.id, 'old': 'other', 'new': new,
                            'title': (doc.title or '')[:80], 'url': (doc.source_url or '')[-90:]})
    return changes


class Command(BaseCommand):
    help = "Re-type 'other' company documents from their file names."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Write the changes (after a JSON backup). Default is a dry run.')
        parser.add_argument('--samples', type=int, default=5,
                            help='Samples to print per new type (default 5).')

    def handle(self, *args, **opts):
        changes = plan_changes()
        by_type = Counter(c['new'] for c in changes)
        for new_type, n in by_type.most_common():
            self.stdout.write(f'  other -> {new_type:18s} {n}')
            for c in [c for c in changes if c['new'] == new_type][:opts['samples']]:
                self.stdout.write(f"      {c['id']:>6} {c['title'][:40]!r:44s} {c['url']}")
        self.stdout.write(f'\n{len(changes)} document(s) to re-type.')

        if not opts['apply']:
            self.stdout.write(self.style.NOTICE('Dry run - nothing written. Re-run with --apply.'))
            return
        if not changes:
            return

        folder = Path(settings.BASE_DIR) / 'data_backups'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"reclassify_company_documents-{timezone.now():%Y%m%dT%H%M%S}.json"
        path.write_text(json.dumps(changes, indent=1, ensure_ascii=False), encoding='utf-8')
        self.stdout.write(f'Backup: {path}')

        written = 0
        with transaction.atomic():
            for new_type in by_type:
                ids = [c['id'] for c in changes if c['new'] == new_type]
                for start in range(0, len(ids), 1000):
                    written += CompanyDocument.objects.filter(
                        id__in=ids[start:start + 1000], document_type='other',
                    ).update(document_type=new_type)
        self.stdout.write(self.style.SUCCESS(f'{written} document(s) re-typed.'))
