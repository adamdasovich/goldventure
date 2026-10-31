"""Re-check the links supersede_recorded_flags made before it checked them.

The 2026-09-25/26 runs linked 195 flags to "the first closed round within
240 days" with no price, amount or date-order test, and marked them
reviewed. A wrong link hides a financing that was never recorded: Oroco's
C$3.6M at $0.20 went to a C$23M bought deal at $0.38, Lahontan's $2M at
$0.15 to $13.6M at $0.41, Wealth's $5M at $0.12 to $1.6M at $0.08.

This replays every 'Superseded:' link through the rule the command uses
now (supersede_recorded_flags.recorded_round) and sorts them:

    confirmed  the rule picks the same round
    relink     the rule picks a different round (usually one recorded
               after the run, e.g. Silver Tiger 1402: #155 -> #421)
    reopen     the rule rejects the round and picks none

    manage.py audit_superseded_flags                 # report only
    manage.py audit_superseded_flags --apply         # reopen + relink
    manage.py audit_superseded_flags --apply --no-relink   # reopen both groups

--apply writes a JSON backup of every flag it changes to
backend/data_backups/ first. Reopened flags go back to pending with no
round, for the reviewer; no Financing row is created, changed or deleted.
"""
from datetime import timedelta

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.management.commands.repair_financing_records import row, write_backup
from core.management.commands.supersede_recorded_flags import recorded_round
from core.models import NewsReleaseFlag


class Command(BaseCommand):
    help = "Replay 'Superseded:' flag links through the checked rule; reopen or relink the ones it rejects"

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--no-relink', action='store_true',
                            help='With --apply, reopen the relink group too instead of moving its links')
        parser.add_argument('--window-days', type=int, default=240)
        parser.add_argument('--company', type=int, action='append')

    def handle(self, *args, **opts):
        window = timedelta(days=opts['window_days'])
        qs = (NewsReleaseFlag.objects
              .filter(status='reviewed_financing', review_notes__startswith='Superseded:')
              .select_related('news_release__company', 'created_financing')
              .defer('news_release__search_vector')
              .order_by('news_release__company__name', 'news_release__release_date', 'id'))
        if opts['company']:
            qs = qs.filter(news_release__company_id__in=opts['company'])

        confirmed, relink, reopen = [], [], []
        for flag in qs:
            pick, why = recorded_round(flag, window)
            if pick is not None and pick.id == flag.created_financing_id:
                confirmed.append(flag)
            elif pick is not None:
                relink.append((flag, pick))
            else:
                reopen.append((flag, why or 'no recorded round fits (stage or window)'))

        def head(flag):
            t = flag.extracted_terms or {}
            return (f'#{flag.id:<5} {flag.news_release.company.name[:24]:<24} {flag.news_release.release_date} '
                    f'{(t.get("stage") or "unread"):<15} ${t.get("total_amount") or "?"}')

        self.stdout.write(f'relink ({len(relink)}):')
        for flag, pick in relink:
            self.stdout.write(f'  {head(flag)}  #{flag.created_financing_id} -> #{pick.id} '
                              f'(closed {pick.closing_date}, ${pick.amount_raised_usd:,.0f})')
        self.stdout.write(f'reopen ({len(reopen)}):')
        for flag, why in reopen:
            self.stdout.write(f'  {head(flag)}  was #{flag.created_financing_id}: {why}')
        self.stdout.write(f'{len(confirmed)} confirmed, {len(relink)} relink, {len(reopen)} reopen')
        if not opts['apply']:
            self.stdout.write('Dry run. --apply reopens and relinks them after a backup.')
            return

        if opts['no_relink']:
            reopen += [(flag, f'the checked rule picks #{pick.id} instead') for flag, pick in relink]
            relink = []
        path = write_backup('audit_superseded_flags', {
            'flags': [row(f) for f, _ in relink] + [row(f) for f, _ in reopen],
        })
        self.stdout.write(f'Backup: {path}')

        stamp = f'audit_superseded_flags {timezone.localdate()}'
        with transaction.atomic():
            for flag, pick in relink:
                was = flag.created_financing_id
                flag.created_financing = pick
                flag.review_notes = (
                    f'Superseded: this round is already recorded as financing #{pick.id} '
                    f'(closed {pick.closing_date}, ${pick.amount_raised_usd:,.2f}); '
                    f'relinked from #{was} by {stamp}'
                )
                flag.save(update_fields=['created_financing', 'review_notes'])
            for flag, why in reopen:
                was = flag.created_financing_id
                flag.status = 'pending'
                flag.created_financing = None
                flag.reviewed_at = None
                flag.reviewed_by = None
                flag.review_notes = f'Reopened by {stamp}: link to #{was} failed the check ({why})'[:2000]
                flag.save(update_fields=['status', 'created_financing', 'reviewed_at', 'reviewed_by', 'review_notes'])
        self.stdout.write(self.style.SUCCESS(f'{len(relink)} relinked, {len(reopen)} reopened'))
