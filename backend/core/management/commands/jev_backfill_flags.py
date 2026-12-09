"""
Fill the jev_* columns on financing flags that were created before Jev ran
(or while it was unavailable). Writes probability, type, stage and model on
each flag; never creates, removes or emails a flag, and never changes status.

    manage.py jev_backfill_flags                 # pending flags with no verdict
    manage.py jev_backfill_flags --all-statuses  # reviewed ones too
    manage.py jev_backfill_flags --dry-run
"""
import time

from django.core.management.base import BaseCommand, CommandError

from core import jev
from core.financing_decisions import assess
from core.jev import company_label

PRICE_PER_MTOK = 0.042


class Command(BaseCommand):
    help = "Write Jev's verdict onto financing flags that predate it (no status or flag changes)"

    def add_arguments(self, parser):
        parser.add_argument('--all-statuses', action='store_true', help='Include reviewed flags, not just pending')
        parser.add_argument('--limit', type=int, default=None)
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **opts):
        from core.models import NewsReleaseFlag

        qs = (NewsReleaseFlag.objects.filter(jev_probability__isnull=True)
              .select_related('news_release', 'news_release__company')
              .defer('news_release__search_vector')
              .order_by('-flagged_at'))
        if not opts['all_statuses']:
            qs = qs.filter(status='pending')
        if opts['limit']:
            qs = qs[:opts['limit']]
        flags = list(qs)
        self.stdout.write(f"{len(flags)} flags without a Jev verdict"
                          f" (~${len(flags) * 150 / 1e6 * PRICE_PER_MTOK:.4f})")
        if opts['dry_run'] or not flags:
            return
        if not jev.is_enabled():
            raise CommandError('Jev is not configured (TYPESAFE_API_KEY missing or JEV_ENABLED=false)')

        done = failed = tokens = 0
        t0 = time.monotonic()
        for flag in flags:
            release = flag.news_release
            a = assess(title=release.title, company_name=company_label(release.company))
            if a is None:
                failed += 1
                continue
            flag.jev_probability = round(a.probability, 4)
            flag.jev_financing_type = a.financing_type
            flag.jev_stage = a.stage
            flag.jev_model = a.model[:60]
            flag.save(update_fields=['jev_probability', 'jev_financing_type', 'jev_stage', 'jev_model'])
            done += 1
            tokens += a.input_tokens
        self.stdout.write(
            f"updated {done}, failed {failed}, {tokens:,} input tokens "
            f"(${tokens / 1e6 * PRICE_PER_MTOK:.4f}), {time.monotonic() - t0:.0f}s"
        )
