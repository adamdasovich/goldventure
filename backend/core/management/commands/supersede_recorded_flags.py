"""Close out queued announcement / upsize / tranche flags whose round is
already recorded as a closed financing.

The backlog holds the early releases of rounds whose CLOSING release was
flagged and reviewed months ago: the closed financing exists, and these
flags carry nothing it lacks. They are marked reviewed_financing and
linked to that financing (so the flag says which round it belonged to),
with a note saying why. That is not a false-positive dismissal: the
release was a financing, and DismissedNewsURL is left alone.

    manage.py supersede_recorded_flags            # list what would be linked
    manage.py supersede_recorded_flags --apply

A flag qualifies when the company has a closed, non-deleted financing whose
closing date falls within --window-days (default 240) after the flag's
release date, and the flag's stage (as Claude read it) is announcement,
upsize or tranche_closing, or it was not read and its title is not a
closing. Flags read as a final closing are never touched: those are the
ones the reviewer records from.
"""
import re
from datetime import timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.models import Financing, NewsReleaseFlag

CLOSING_RE = re.compile(r'\b(clos(e|es|ed|ing)|complet(e|es|ed|ion)|final tranche)\b', re.I)
EARLIER_STAGES = ('announcement', 'upsize', 'tranche_closing')


class Command(BaseCommand):
    help = 'Mark queued early-step flags reviewed when their round is already a closed financing'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--window-days', type=int, default=240)
        parser.add_argument('--company', type=int, action='append')

    def handle(self, *args, **opts):
        window = timedelta(days=opts['window_days'])
        qs = NewsReleaseFlag.objects.filter(status='pending').select_related('news_release__company').order_by(
            'news_release__company__name', 'news_release__release_date',
        )
        if opts['company']:
            qs = qs.filter(news_release__company_id__in=opts['company'])

        matches = []
        for flag in qs:
            terms = flag.extracted_terms or {}
            stage = terms.get('stage')
            if stage == 'other':
                continue
            d0 = flag.news_release.release_date
            company = flag.news_release.company

            if stage == 'final_closing':
                # A closing already on file: same company, closing date
                # within three weeks, same amount within 2%. Anything looser
                # (a different amount nearby) is the reviewer's call; the
                # close form shows it.
                amount = Decimal(terms['total_amount']) if terms.get('total_amount') else None
                if amount is None:
                    continue
                financing = None
                for cand in Financing.objects.filter(
                    company=company, is_closed=True, is_deleted=False,
                    closing_date__gte=d0 - timedelta(days=21), closing_date__lte=d0 + timedelta(days=21),
                ):
                    if abs(cand.amount_raised_usd - amount) <= max(Decimal('1'), amount * Decimal('0.02')):
                        financing = cand
                        break
                if financing is None:
                    continue
                matches.append((flag, financing))
                continue

            if stage is None and CLOSING_RE.search(flag.news_release.title or ''):
                continue
            if stage is not None and stage not in EARLIER_STAGES:
                continue
            financing = (
                Financing.objects.filter(
                    company=company, is_closed=True, is_deleted=False,
                    closing_date__gte=d0, closing_date__lte=d0 + window,
                )
                .order_by('closing_date')
                .first()
            )
            if financing is None:
                continue
            matches.append((flag, financing))

        for flag, fin in matches:
            self.stdout.write(
                f'  #{flag.id:<5} {flag.news_release.company.name[:26]:<26} {flag.news_release.release_date}  '
                f'{(flag.extracted_terms or {}).get("stage") or "unread":<16} -> financing #{fin.id} '
                f'closed {fin.closing_date} ${fin.amount_raised_usd:,.0f}  | {flag.news_release.title[:50]}'
            )
        self.stdout.write(f'{len(matches)} flag(s) belong to a round already recorded')
        if not opts['apply']:
            self.stdout.write('Dry run. Re-run with --apply to mark them reviewed and link them.')
            return

        now = timezone.now()
        with transaction.atomic():
            for flag, fin in matches:
                flag.status = 'reviewed_financing'
                flag.reviewed_at = now
                flag.created_financing = fin
                flag.review_notes = (
                    f'Superseded: this round is already recorded as financing #{fin.id} '
                    f'(closed {fin.closing_date}, ${fin.amount_raised_usd:,.2f})'
                )
                flag.save(update_fields=['status', 'reviewed_at', 'created_financing', 'review_notes'])
        self.stdout.write(self.style.SUCCESS(f'{len(matches)} flag(s) marked reviewed and linked'))
