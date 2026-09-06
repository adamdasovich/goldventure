"""Release the daily scrape batch lock for a deliberate early re-run.

The lock is held for the estimated duration of the staggered batch (see
scrape_all_companies_news_task) so a second trigger cannot start a duplicate
batch mid-run. When an operator KNOWS the batch is done or dead and wants to
re-trigger early, this releases it explicitly instead of waiting out the TTL
or poking redis by hand.
"""
from django.core.cache import cache
from django.core.management.base import BaseCommand

LOCK_KEY = 'scrape_all_companies_news_lock'


class Command(BaseCommand):
    help = 'Release the scrape_all_companies_news batch lock (for deliberate early re-runs).'

    def handle(self, *args, **options):
        holder = cache.get(LOCK_KEY)
        if holder is None:
            self.stdout.write('Lock is not held; nothing to release.')
            return
        cache.delete(LOCK_KEY)
        self.stdout.write(self.style.SUCCESS(
            f'Released batch lock (was held by task {holder}).'
        ))
