"""Make NewsReleaseFlag.created_financing and Financing.source_news_flag agree.

The old "Create New Financing" path linked them in a second request after
the round was created, so a failed second request left a flag with no
financing (still pending) or a financing with no flag; 25 flags pointed at a
round that did not point back as of 2026-09-24.

    manage.py repair_flag_financing_links           # report
    manage.py repair_flag_financing_links --apply   # fix the safe cases

Safe to fix automatically: a flag whose financing has NO source flag (set
the back-link). Reported only: a flag whose financing names a DIFFERENT
flag (two releases for one round; both links are legitimate, the financing
keeps the first) and a reviewed_financing flag whose financing was
soft-deleted (it is hidden from the queue since 0085; nothing to repair).
"""
from django.core.management.base import BaseCommand

from core.models import NewsReleaseFlag


class Command(BaseCommand):
    help = 'Report and repair flag <-> financing link drift'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **opts):
        fixable, other_flag, deleted, orphaned = [], [], [], []

        for flag in NewsReleaseFlag.objects.filter(created_financing__isnull=False).select_related('created_financing'):
            f = flag.created_financing
            if f.is_deleted:
                deleted.append(flag)
            elif f.source_news_flag_id is None:
                fixable.append(flag)
            elif f.source_news_flag_id != flag.id:
                other_flag.append(flag)

        for flag in NewsReleaseFlag.objects.filter(status='reviewed_financing', created_financing__isnull=True):
            orphaned.append(flag)

        self.stdout.write(f'{len(fixable)} financing(s) missing the back-link to their flag')
        self.stdout.write(f'{len(other_flag)} flag(s) whose financing names another flag (left alone)')
        self.stdout.write(f'{len(deleted)} flag(s) pointing at a soft-deleted financing (hidden from the queue)')
        self.stdout.write(f'{len(orphaned)} reviewed_financing flag(s) with no financing at all')
        for flag in orphaned:
            self.stdout.write(f'  flag #{flag.id} {flag.news_release.company.name[:30]}: {flag.news_release.title[:70]}')

        if not opts['apply']:
            self.stdout.write('Dry run. Re-run with --apply to set the missing back-links.')
            return
        n = 0
        for flag in fixable:
            f = flag.created_financing
            f.source_news_flag = flag
            f.save(update_fields=['source_news_flag'])
            n += 1
        self.stdout.write(self.style.SUCCESS(f'{n} back-link(s) set'))
