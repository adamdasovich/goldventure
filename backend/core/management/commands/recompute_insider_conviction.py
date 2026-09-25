"""
Recompute the insider conviction score for every listed company.

    python manage.py recompute_insider_conviction
    python manage.py recompute_insider_conviction --company-id 12

The nightly fetch keeps scores current for companies it visits; run this
after changing core/insider_conviction.py or after a price backfill.
"""

from collections import Counter

from django.core.management.base import BaseCommand

from core.insider_conviction import label_for, store_conviction
from core.models import InsiderCoverageState
from core.tasks_insiders import invalidate_summary_cache


class Command(BaseCommand):
    help = 'Recompute insider conviction scores'

    def add_arguments(self, parser):
        parser.add_argument('--company-id', type=int)

    def handle(self, *args, **opts):
        # Every state row, whatever its verdict: a company that lost coverage
        # must not keep yesterday's score.
        qs = InsiderCoverageState.objects.select_related('company')
        if opts['company_id']:
            qs = qs.filter(company_id=opts['company_id'])
        labels = Counter()
        n = 0
        for state in qs.iterator(chunk_size=200):
            result = store_conviction(state, state.company)
            state.save(update_fields=['conviction_score', 'conviction', 'conviction_at'])
            labels[label_for(result['score']) if result else 'no trades'] += 1
            n += 1
        invalidate_summary_cache()
        self.stdout.write(self.style.SUCCESS(f'{n} companies scored'))
        for label, count in labels.most_common():
            self.stdout.write(f'  {label:<16} {count}')
