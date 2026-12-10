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
closing.

A flag read as a final closing is linked only as a copy of a closing
already on file (`recorded_round`): same company, a closed round whose
closing date is within 21 days of the release, the same amount within 2%,
and, since 2026-12-10, not when the flag's prices are all other than the
round's (then it is held, named). Any other final closing is left for the
reviewer, who records the round from it.

The first round to close after the release is only a candidate: see
`rejection()`. A rejected flag is held back for the reviewer, never
linked to the next round along. An unread flag is held when the candidate
was announced more than UNREAD_ANNOUNCED_AFTER_DAYS after the release.
"""
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from typing import Optional

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from core.financing_lifecycle import date_from_linked_announcement
from core.models import Financing, NewsReleaseFlag

CLOSING_RE = re.compile(r'\b(clos(e|es|ed|ing)|complet(e|es|ed|ion)|final tranche)\b', re.I)
EARLIER_STAGES = ('announcement', 'upsize', 'tranche_closing')

# An earlier step's amount often differs from the closed total (Tudor Gold
# announced $8M and closed $11.5M) and its price can move (Tudor $0.95 to
# $0.80; Sterling and Li-FT repriced too), so neither alone rules a round
# out. Both at once is what the 2026-09-25/26 run got wrong: Oroco's C$3.6M
# at $0.20 went to a C$23M bought deal at $0.38, Lahontan's $2M at $0.15 to
# $13.6M at $0.41, Wealth's $5M at $0.12 to $1.6M at $0.08.
AMOUNT_RATIO_RANGE = (Decimal('0.5'), Decimal('3'))

# A flag nobody has read (no stage: a found-late flag, which gets no automatic
# read, or one raised while the auto-read was off) has no price or amount to
# check, so the dates are all there is. Such a release cannot be a step of a
# round announced more than a month after it. On the night of 2026-12-06 the
# hygiene run linked 181 unread found-late flags (releases of 2024-12 to
# 2025-12) to rounds of 2025-26 whose own announcement came 46 to 300+ days
# later, the 2025 rounds not yet being on file. Replayed over the 179 links on
# file on 2026-12-08: 30 days holds none of the 17 unread links that stand
# (Pacific Ridge's round was announced 22 days after its release, so 21 would
# have held it) and every wrong one. A read flag is left to the price and
# amount check: eight good September links had rounds recorded from their
# closing release, announced 31 to 50 days after the flag.
UNREAD_ANNOUNCED_AFTER_DAYS = 30

# A headline about a loan or credit facility, or a notes offering, is not a
# step of an equity round. Replayed over the 1,922 flags linked to a round on
# 2026-12-08, these words with no placement word beside them refused three
# links, all wrong: Bunker Hill's silver loan facility and Osisko
# Development's US$450M Appian facility on equity rounds (unread, linked by
# date alone), and Galleon's non-binding debt term sheet on a placement.
# Broader words (debentures, royalty, stream, "project financing") refused
# right links too: a company named "... Royalties", a debenture conversion
# option beside a placement, a project package that included a bought deal.
FACILITY_RE = re.compile(r'\b(loan|credit|financing|debt) facilit(y|ies)\b|\bterm loan\b|'
                         r'\bsenior (secured )?notes\b|\bnotes offering\b', re.I)
EQUITY_RE = re.compile(r'\b(private placement|placement|bought deal|life offering|flow[- ]through|units?|'
                       r'public offering|equity financing)\b', re.I)


def facility_headline(title: str) -> bool:
    """A loan / credit facility or notes headline with no placement word
    beside it: not a step of an equity round. The review page's round
    suggestion (`match_round` in core/views/news_flags.py) asks the same."""
    title = title or ''
    return bool(FACILITY_RE.search(title)) and not EQUITY_RE.search(title)


def _decimal(value) -> Optional[Decimal]:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return d if d.is_finite() and d > 0 else None


def flag_prices(terms: dict) -> set:
    return {p.normalize() for p in (_decimal(s.get('price')) for s in terms.get('structures') or []) if p}


def round_prices(financing: Financing) -> set:
    prices = {s.price.normalize() for s in financing.structures.all() if s.price}
    if financing.price_per_share:
        prices.add(financing.price_per_share.normalize())
    return prices


def unread_reads_as_closing(flag: NewsReleaseFlag) -> bool:
    """For a flag no one has read: whether its release is a closing (or cash
    received), which the earlier-step link must never take. Jev's
    financing_step on the release at its gate decides (since 2026-12-08;
    1,500 read flags replayed, release_signals); without it the closing
    words do, which also caught "Completes Drill Program and Announces
    Placement" and held "Closes First Tranche" back with real closings."""
    from core.release_signals import CLOSING_STEPS, financing_step
    step = financing_step(getattr(flag.news_release, 'jev_signals', None))
    if step:
        return step in CLOSING_STEPS
    return bool(CLOSING_RE.search(flag.news_release.title or ''))


def rejection(flag: NewsReleaseFlag, candidate: Financing) -> Optional[str]:
    """Why `candidate` cannot be taken as the round `flag` was a step of,
    or None when nothing rules it out."""
    terms = flag.extracted_terms or {}
    d0 = flag.news_release.release_date
    title = flag.news_release.title or ''
    if facility_headline(title) and candidate.financing_type in Financing.EQUITY_TYPES:
        return f'a facility or notes headline, and #{candidate.id} is an equity round'
    if not terms.get('stage') and candidate.announced_date and \
            (candidate.announced_date - d0).days > UNREAD_ANNOUNCED_AFTER_DAYS:
        return (f'not read, and #{candidate.id} was announced {candidate.announced_date}, '
                f'{(candidate.announced_date - d0).days} days after this release')
    ours, theirs = flag_prices(terms), round_prices(candidate)
    total = _decimal(terms.get('total_amount'))
    if ours and theirs and not (ours & theirs) and total and candidate.amount_raised_usd:
        ratio = candidate.amount_raised_usd / total
        low, high = AMOUNT_RATIO_RANGE
        if not low <= ratio <= high:
            return (f'price {"/".join(map(str, sorted(ours)))} vs {"/".join(map(str, sorted(theirs)))} '
                    f'and amount {ratio:.2f}x')
    # Another round announced after this release and before the candidate
    # closed: the release may be a step of that one, or of a round never
    # recorded, and the closing order cannot say which. On the 2026-09-28
    # data 8 of the 195 superseded links fail this (Sonoro's 2025-10-17
    # upsize went to #147, closed 2025-12-31, past #501 announced 10-22).
    between = (
        Financing.objects
        .filter(company_id=candidate.company_id, is_deleted=False,
                announced_date__gt=d0,
                announced_date__lt=candidate.closing_date)
        .exclude(id=candidate.id).order_by('announced_date', 'id').first()
    )
    if between is not None:
        return (f'round #{between.id} was announced {between.announced_date}, '
                f'after this release and before #{candidate.id} closed')
    return None


def earlier_step_round(flag: NewsReleaseFlag, window: timedelta) -> tuple[Optional[Financing], Optional[str]]:
    """The closed round an announcement / upsize / tranche flag was a step of:
    the first to close within `window` after the release, unless
    `rejection()` rules it out. (None, None) when no round closed in the
    window; (None, reason) when the first one was rejected."""
    d0 = flag.news_release.release_date
    candidate = (
        Financing.objects
        .filter(company_id=flag.news_release.company_id, is_closed=True, is_deleted=False,
                closing_date__gte=d0, closing_date__lte=d0 + window)
        .prefetch_related('structures').order_by('closing_date', 'id').first()
    )
    if candidate is None:
        return None, None
    why = rejection(flag, candidate)
    if why is not None:
        return None, f'#{candidate.id} (closed {candidate.closing_date}): {why}'
    return candidate, None


def recorded_round(flag: NewsReleaseFlag, window: timedelta) -> tuple[Optional[Financing], Optional[str]]:
    """The closed round this flag belongs to, whatever its status: what
    --apply would link it to. (None, reason) when a candidate was rejected;
    audit_superseded_flags replays the links already made through this."""
    terms = flag.extracted_terms or {}
    stage = terms.get('stage')
    if stage == 'other':
        return None, None
    d0 = flag.news_release.release_date

    if stage == 'final_closing':
        # A closing already on file: same company, closing date within three
        # weeks, same amount within 2%, and no price of the flag's against a
        # round whose prices are all others. Anything looser (a different
        # amount nearby) is the reviewer's call; the close form shows it.
        # The price test since 2026-12-10: Athena closed a C$2M unit round at
        # C$0.20 on 11-23 (#563) and a C$2M flow-through round at C$0.26 on
        # 12-09 (#815, then open), and the second closing would have been
        # linked to the first round as its copy.
        amount = _decimal(terms.get('total_amount'))
        if amount is None:
            return None, None
        ours = flag_prices(terms)
        held = None
        for cand in Financing.objects.filter(
            company_id=flag.news_release.company_id, is_closed=True, is_deleted=False,
            closing_date__gte=d0 - timedelta(days=21), closing_date__lte=d0 + timedelta(days=21),
        ).prefetch_related('structures').order_by('closing_date', 'id'):
            if cand.amount_raised_usd is not None and \
                    abs(cand.amount_raised_usd - amount) <= max(Decimal('1'), amount * Decimal('0.02')):
                theirs = round_prices(cand)
                if ours and theirs and not (ours & theirs):
                    held = held or (f'#{cand.id} (closed {cand.closing_date}): same amount, price '
                                    f'{"/".join(map(str, sorted(ours)))} vs {"/".join(map(str, sorted(theirs)))}')
                    continue
                return cand, None
        return None, held

    if stage is None and unread_reads_as_closing(flag):
        return None, None
    if stage is not None and stage not in EARLIER_STAGES:
        return None, None
    return earlier_step_round(flag, window)


class Command(BaseCommand):
    help = 'Mark queued early-step flags reviewed when their round is already a closed financing'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--window-days', type=int, default=240)
        parser.add_argument('--company', type=int, action='append')

    def handle(self, *args, **opts):
        window = timedelta(days=opts['window_days'])
        qs = (NewsReleaseFlag.objects.filter(status='pending').select_related('news_release__company')
              .defer('news_release__search_vector').order_by(
            'news_release__company__name', 'news_release__release_date',
        ))
        if opts['company']:
            qs = qs.filter(news_release__company_id__in=opts['company'])

        matches = []
        held = []
        for flag in qs:
            financing, why = recorded_round(flag, window)
            if financing is not None:
                matches.append((flag, financing))
            elif why:
                held.append((flag, why))

        for flag, fin in matches:
            self.stdout.write(
                f'  #{flag.id:<5} {flag.news_release.company.name[:26]:<26} {flag.news_release.release_date}  '
                f'{(flag.extracted_terms or {}).get("stage") or "unread":<16} -> financing #{fin.id} '
                f'closed {fin.closing_date} ${fin.amount_raised_usd:,.0f}  | {flag.news_release.title[:50]}'
            )
        for flag, why in held:
            self.stdout.write(
                f'  held #{flag.id:<5} {flag.news_release.company.name[:26]:<26} '
                f'{flag.news_release.release_date}  {why}'
            )
        self.stdout.write(f'{len(matches)} flag(s) belong to a round already recorded')
        if held:
            self.stdout.write(f'{len(held)} flag(s) held back for the reviewer: the first round to close does not fit')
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
            # Date each round once all its links are in, so the earliest dates it.
            for fin in {fin.id: fin for _flag, fin in matches}.values():
                dated = date_from_linked_announcement(fin)
                if dated:
                    self.stdout.write(f'  financing #{fin.id} announced {dated["announced_date"]}')
        self.stdout.write(self.style.SUCCESS(f'{len(matches)} flag(s) marked reviewed and linked'))
