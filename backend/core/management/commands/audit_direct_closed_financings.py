"""List rounds a reviewer recorded as closed straight from a flag whose
release was not a closing. Read-only.

"Closed financing created directly from flag" is the note on 348 flags
(2026-09-28). The step the reviewer meant is not stored, and some were
announcements or upsizes (Kingfisher flag 487, "Announces C$20 Million
Bought Deal", is financing #87, closed the day it was announced), which
leaves closed rows dated by an announcement and the flag labels unusable
for training the step question. 254 of the 348 have no extraction, so
Claude's full-text stage cannot be compared yet; this prints the command
that reads them (billable, about $0.045 a release).

    manage.py audit_direct_closed_financings
    manage.py audit_direct_closed_financings --ids    # unread ids as --flag arguments

Nothing is changed. Fix a row through the review form or
repair_financing_records.
"""
from django.core.management.base import BaseCommand

from core.management.commands.supersede_recorded_flags import CLOSING_RE
from core.models import NewsReleaseFlag

NOTE = 'Closed financing created directly from flag'
NOT_CLOSINGS = ('announcement', 'upsize', 'tranche_closing')
EST_COST_PER_RELEASE = 0.045


class Command(BaseCommand):
    help = 'List closed rounds recorded from a release that was not a closing (read-only)'

    def add_arguments(self, parser):
        parser.add_argument('--ids', action='store_true', help='Print only the unread flag ids, space-separated')

    def handle(self, *args, **opts):
        flags = list(
            NewsReleaseFlag.objects
            .filter(review_notes__startswith=NOTE, created_financing__isnull=False,
                    created_financing__is_deleted=False)
            .select_related('news_release__company', 'created_financing')
            .defer('news_release__search_vector')
            .order_by('news_release__company__name', 'news_release__release_date')
        )
        read_wrong, unread_titles, unread = [], [], []
        same_day = 0
        for flag in flags:
            fin = flag.created_financing
            if fin.closing_date and fin.closing_date == flag.news_release.release_date:
                same_day += 1
            stage = (flag.extracted_terms or {}).get('stage')
            if stage in NOT_CLOSINGS:
                read_wrong.append(flag)
            elif stage is None:
                unread.append(flag)
                if not CLOSING_RE.search(flag.news_release.title or ''):
                    unread_titles.append(flag)

        if opts['ids']:
            # In the form extract_financing_terms takes (--flag is repeatable).
            self.stdout.write(' '.join(f'--flag {f.id}' for f in unread))
            return

        def line(flag):
            fin = flag.created_financing
            stage = (flag.extracted_terms or {}).get('stage') or 'unread'
            return (f'  flag #{flag.id:<5} -> #{fin.id:<4} {flag.news_release.company.name[:24]:<24} '
                    f'released {flag.news_release.release_date} closed {fin.closing_date} '
                    f'{stage:<15} {flag.news_release.title[:70]}')

        self.stdout.write(f'Claude read the release as an earlier step ({len(read_wrong)}):')
        for flag in read_wrong:
            self.stdout.write(line(flag))
        self.stdout.write(f'Unread, and the title names no closing ({len(unread_titles)}):')
        for flag in unread_titles:
            self.stdout.write(line(flag))
        self.stdout.write(
            f'\n{len(flags)} live rounds recorded closed straight from a flag; {same_day} closed on the '
            f'release date; {len(unread)} flags unread.'
        )
        if unread:
            self.stdout.write(
                f'Reading the unread ones costs about ${len(unread) * EST_COST_PER_RELEASE:.2f}: '
                f'python manage.py extract_financing_terms --apply --browser --limit {len(unread)} '
                f'$(python manage.py audit_direct_closed_financings --ids)'
            )
