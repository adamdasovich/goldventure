"""Hand repairs to Financing rows and their flag links, one named row at a time.

The 2026-09-28 survey found rounds that no rule can repair unattended:

- the same round recorded twice (Aldebaran #52/#89, Kingfisher #71/#87,
  T2 #234/#246, Sonoro #223/#225/#240, Honey Badger #195/#233, Lara
  #171/#242): one survives, the other is soft-deleted;
- reviewers' links to the wrong round (Fitzroy flag 696 on placement #192
  while #243 is the warrant exercise recorded from the same URL; Intrepid
  701 on #162 while #241 is; Star Copper 703 on #173 while #239 is; Pan
  Global 1121, a C$7.2M placement, on #212, a C$1.15M warrant exercise);
- aggregator sites filed as issuers (Metals Group, Ore Group), whose rows
  duplicate or misplace other issuers' rounds and whose ticker collides.

Every change is named on the command line; nothing is inferred. Dry run by
default: it prints each row before and after. --apply writes a JSON backup
of every row it will touch to backend/data_backups/ first.

    manage.py repair_financing_records --find-duplicates
    manage.py repair_financing_records --merge 89:52 --merge 225:223
    manage.py repair_financing_records --link 696:243 --reopen 1121
    manage.py repair_financing_records --move 270:216 --drop 470 --dismiss 1152
    manage.py repair_financing_records ... --apply

--merge KEEP:DROP   flag links, the source flag and amendments move to KEEP;
                    DROP gets a 'supersede' amendment and is soft-deleted.
                    Structures stay with DROP (KEEP has its own). Amendment
                    amounts are not reconciled: a moved upsize or close
                    keeps DROP's figures (89:52 would show a $35M step
                    beside the $40M close), and the dry run lists them.
--move FIN:COMPANY  the round belongs to another company.
--drop FIN          soft-delete a round that is nobody's (a 'supersede'
                    amendment says why). Refused while a flag still links
                    to it unless that flag is named with --link / --reopen /
                    --dismiss in the same run (or --leave-linked-flags).
--link FLAG:FIN     the flag belongs to that round (reviewed_financing).
--reopen FLAG       back to pending with no round, for the reviewer.
--dismiss FLAG      reviewed_false_positive with no round. DismissedNewsURL
                    is not written: the release may be a financing of
                    someone else (an aggregator's repost).
--clear-ticker COMPANY  blank a ticker that belongs to another company.

Rounds that carry investor rows (subscription agreements, transactions,
interests, aggregates) are refused for --merge and --drop: those rows
PROTECT their round and belong to a person, not to a cleanup.
"""
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.forms.models import model_to_dict
from django.utils import timezone

from core.models import Company, Financing, FinancingAmendment, NewsReleaseFlag

INVESTOR_RELATIONS = ('subscription_agreements', 'investment_transactions', 'investment_interests')


def write_backup(command: str, payload: dict) -> Path:
    folder = Path(settings.BASE_DIR) / 'data_backups'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{command}-{timezone.now():%Y%m%dT%H%M%S}.json'
    path.write_text(json.dumps(payload, indent=1, default=str, ensure_ascii=False), encoding='utf-8')
    return path


def row(obj) -> dict:
    data = model_to_dict(obj)
    data['id'] = obj.id
    return data


def _pair(value: str, what: str) -> tuple[int, int]:
    try:
        a, b = value.split(':')
        return int(a), int(b)
    except ValueError:
        raise CommandError(f'{what} takes two ids as A:B, got {value!r}')


def investor_rows(financing: Financing) -> list[str]:
    found = []
    for rel in INVESTOR_RELATIONS:
        manager = getattr(financing, rel, None)
        if manager is not None and manager.exists():
            found.append(f'{manager.count()} {rel}')
    if hasattr(financing, 'aggregate_data'):  # False when there is no row
        found.append('aggregate_data')
    # The public GET /investment-interest/aggregate/<id>/ creates this row
    # for any round a visitor opens, so its existence alone says nothing
    # (2026-09-28: 5 of the 13 rounds in the proposed merges had one, all at
    # zero); it matters only while it counts someone's interest.
    if hasattr(financing, 'interest_aggregate') and financing.interest_aggregate.total_interest_count:
        found.append(f'interest_aggregate ({financing.interest_aggregate.total_interest_count} interested)')
    return found


def _fin(fid: int) -> Financing:
    f = Financing.objects.select_related('company').filter(id=fid).first()
    if f is None:
        raise CommandError(f'Financing #{fid} does not exist')
    return f


def _flag(fid: int) -> NewsReleaseFlag:
    f = NewsReleaseFlag.objects.select_related('news_release__company').filter(id=fid).first()
    if f is None:
        raise CommandError(f'Flag #{fid} does not exist')
    return f


def describe(f: Financing) -> str:
    amount = f'${f.amount_raised_usd:,.0f}' if f.amount_raised_usd is not None else 'no amount'
    return (f'#{f.id} {f.company.name[:24]} {f.financing_type} {f.status}{" DELETED" if f.is_deleted else ""} '
            f'announced {f.announced_date} closed {f.closing_date} {amount}')


class Command(BaseCommand):
    help = 'Merge, move, drop Financing rows and relink flags, each named explicitly (dry run unless --apply)'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--merge', action='append', default=[], metavar='KEEP:DROP')
        parser.add_argument('--move', action='append', default=[], metavar='FIN:COMPANY')
        parser.add_argument('--drop', action='append', default=[], type=int, metavar='FIN')
        parser.add_argument('--link', action='append', default=[], metavar='FLAG:FIN')
        parser.add_argument('--reopen', action='append', default=[], type=int, metavar='FLAG')
        parser.add_argument('--dismiss', action='append', default=[], type=int, metavar='FLAG')
        parser.add_argument('--clear-ticker', action='append', default=[], type=int, metavar='COMPANY')
        parser.add_argument('--allow-cross-company', action='store_true',
                            help='Let --merge / --link join rows of different companies (aggregator cleanup)')
        parser.add_argument('--leave-linked-flags', action='store_true',
                            help='Let --drop delete a round whose flags are not also named with --link/--reopen/--dismiss')
        parser.add_argument('--find-duplicates', action='store_true',
                            help='List likely duplicate rounds (read-only) and exit')

    def handle(self, *args, **opts):
        if opts['find_duplicates']:
            return self.find_duplicates()

        merges = [_pair(v, '--merge') for v in opts['merge']]
        moves = [_pair(v, '--move') for v in opts['move']]
        links = [_pair(v, '--link') for v in opts['link']]
        if not (merges or moves or opts['drop'] or links or opts['reopen'] or opts['dismiss'] or opts['clear_ticker']):
            raise CommandError('Nothing named. See --help, or --find-duplicates to list candidates.')
        cross = opts['allow_cross_company']
        named_flags = {flag_id for flag_id, _ in links} | set(opts['reopen']) | set(opts['dismiss'])
        dropping = set(opts['drop']) | {drop_id for _, drop_id in merges}

        # ---- validate and describe everything before touching anything
        backup = {'financings': {}, 'flags': {}, 'amendments': {}, 'companies': {}}
        plan = []

        def keep_fin(f):
            backup['financings'].setdefault(f.id, row(f))

        def keep_flag(fl):
            backup['flags'].setdefault(fl.id, row(fl))
            for f in Financing.objects.filter(source_news_flag=fl):
                keep_fin(f)  # may lose its source flag below

        for keep_id, drop_id in merges:
            keep, drop = _fin(keep_id), _fin(drop_id)
            if keep.id == drop.id:
                raise CommandError(f'--merge {keep_id}:{drop_id} names one row twice')
            if keep.is_deleted or drop.is_deleted or keep.id in dropping:
                raise CommandError(f'--merge {keep_id}:{drop_id}: a deleted or dropped row cannot take part')
            if keep.company_id != drop.company_id and not cross:
                raise CommandError(f'--merge {keep_id}:{drop_id}: different companies (pass --allow-cross-company)')
            blockers = investor_rows(drop)
            if blockers:
                raise CommandError(f'--merge {keep_id}:{drop_id}: #{drop_id} has {", ".join(blockers)}')
            flags = list(NewsReleaseFlag.objects.filter(created_financing=drop))
            amendments = list(FinancingAmendment.objects.filter(financing=drop))
            keep_fin(keep), keep_fin(drop)
            for fl in flags:
                keep_flag(fl)
            for a in amendments:
                backup['amendments'].setdefault(a.id, row(a))
            plan.append(('merge', keep, drop, flags, amendments))
            self.stdout.write(f'merge  keep {describe(keep)}\n       drop {describe(drop)}\n'
                              f'       moves flags {[f.id for f in flags]}, amendments {[a.id for a in amendments]}'
                              f'{", source flag #" + str(drop.source_news_flag_id) if keep.source_news_flag_id is None and drop.source_news_flag_id else ""}')
            for a in amendments:
                if a.kind in ('upsize', 'downsize', 'tranche', 'close'):
                    self.stdout.write(f'       note: amendment #{a.id} ({a.kind}, {a.previous_amount} -> {a.new_amount}) '
                                      f'moves as is; #{keep.id} is ${keep.amount_raised_usd or 0:,.0f}')

        for fin_id, company_id in moves:
            fin = _fin(fin_id)
            company = Company.objects.filter(id=company_id).first()
            if company is None:
                raise CommandError(f'--move {fin_id}:{company_id}: company {company_id} does not exist')
            keep_fin(fin)
            plan.append(('move', fin, company))
            self.stdout.write(f'move   {describe(fin)}\n       to company {company.id} {company.name}')

        for fin_id in opts['drop']:
            fin = _fin(fin_id)
            if fin.is_deleted:
                raise CommandError(f'--drop {fin_id}: already deleted')
            blockers = investor_rows(fin)
            if blockers:
                raise CommandError(f'--drop {fin_id}: has {", ".join(blockers)}')
            keep_fin(fin)
            linked = list(NewsReleaseFlag.objects.filter(created_financing=fin).values_list('id', flat=True))
            # A reviewed flag left on a deleted round drops out of the queue
            # with nothing recorded for it.
            unnamed = [i for i in linked if i not in named_flags]
            if unnamed and not opts['leave_linked_flags']:
                raise CommandError(f'--drop {fin_id}: flags {unnamed} still link to it; name each with '
                                   f'--link / --reopen / --dismiss (or pass --leave-linked-flags)')
            plan.append(('drop', fin))
            self.stdout.write(f'drop   {describe(fin)}\n       flags still linked to it: {linked or "none"}')

        for flag_id, fin_id in links:
            flag, fin = _flag(flag_id), _fin(fin_id)
            if fin.is_deleted or fin.id in dropping:
                raise CommandError(f'--link {flag_id}:{fin_id}: #{fin_id} is deleted or being dropped')
            if fin.company_id != flag.news_release.company_id and not cross:
                raise CommandError(f'--link {flag_id}:{fin_id}: different companies (pass --allow-cross-company)')
            keep_flag(flag), keep_fin(fin)
            if flag.created_financing_id:
                keep_fin(_fin(flag.created_financing_id))
            plan.append(('link', flag, fin))
            self.stdout.write(f'link   flag #{flag.id} ({flag.status}, now #{flag.created_financing_id}) '
                              f'{flag.news_release.title[:60]}\n       to {describe(fin)}')

        for kind, ids in (('reopen', opts['reopen']), ('dismiss', opts['dismiss'])):
            for flag_id in ids:
                flag = _flag(flag_id)
                keep_flag(flag)
                if flag.created_financing_id:
                    keep_fin(_fin(flag.created_financing_id))
                plan.append((kind, flag))
                self.stdout.write(f'{kind:<7}flag #{flag.id} ({flag.status}, now #{flag.created_financing_id}) '
                                  f'{flag.news_release.company.name[:24]}: {flag.news_release.title[:60]}')

        for company_id in opts['clear_ticker']:
            company = Company.objects.filter(id=company_id).first()
            if company is None:
                raise CommandError(f'--clear-ticker {company_id}: no such company')
            backup['companies'].setdefault(company.id, row(company))
            plan.append(('clear_ticker', company))
            self.stdout.write(f'ticker company {company.id} {company.name}: {company.ticker_symbol!r} -> ""')

        if not opts['apply']:
            self.stdout.write(f'Dry run: {len(plan)} change(s). Re-run with --apply to write them after a backup.')
            return

        path = write_backup('repair_financing_records', backup)
        self.stdout.write(f'Backup: {path}')
        note = f'repair_financing_records {timezone.localdate()}'
        today = timezone.localdate()
        now = timezone.now()
        counts = defaultdict(int)
        with transaction.atomic():
            for step in plan:
                kind = step[0]
                if kind == 'merge':
                    _, keep, drop, flags, amendments = step
                    NewsReleaseFlag.objects.filter(id__in=[f.id for f in flags]).update(created_financing=keep)
                    FinancingAmendment.objects.filter(id__in=[a.id for a in amendments]).update(financing=keep)
                    if keep.source_news_flag_id is None and drop.source_news_flag_id:
                        keep.source_news_flag_id = drop.source_news_flag_id
                        keep.save(update_fields=['source_news_flag'])
                    FinancingAmendment.objects.create(
                        financing=drop, kind='supersede', previous_amount=drop.amount_raised_usd,
                        new_amount=None, effective_date=today,
                        notes=f'Duplicate of financing #{keep.id} ({note})',
                    )
                    drop.soft_delete()
                elif kind == 'move':
                    _, fin, company = step
                    fin.company = company
                    fin.save(update_fields=['company'])
                elif kind == 'drop':
                    fin = step[1]
                    FinancingAmendment.objects.create(
                        financing=fin, kind='supersede', previous_amount=fin.amount_raised_usd,
                        new_amount=None, effective_date=today,
                        notes=f'Removed: not a round of {fin.company.name} ({note})',
                    )
                    fin.soft_delete()
                elif kind == 'link':
                    _, flag, fin = step
                    flag.status = 'reviewed_financing'
                    flag.created_financing = fin
                    flag.reviewed_at = flag.reviewed_at or now
                    flag.review_notes = f'Linked to financing #{fin.id} ({note}); was: {flag.review_notes}'[:2000]
                    flag.save(update_fields=['status', 'created_financing', 'reviewed_at', 'review_notes'])
                    if fin.source_news_flag_id is None:
                        fin.source_news_flag = flag
                        fin.save(update_fields=['source_news_flag'])
                elif kind in ('reopen', 'dismiss'):
                    flag = step[1]
                    was = flag.created_financing_id
                    flag.created_financing = None
                    if kind == 'reopen':
                        flag.status = 'pending'
                        flag.reviewed_at = None
                        flag.reviewed_by = None
                        flag.review_notes = f'Reopened ({note}), was linked to #{was}: {flag.review_notes}'[:2000]
                    else:
                        flag.status = 'reviewed_false_positive'
                        flag.reviewed_at = now
                        flag.review_notes = f'Not a round of this company ({note}), was linked to #{was}: {flag.review_notes}'[:2000]
                    flag.save(update_fields=['status', 'created_financing', 'reviewed_at', 'reviewed_by', 'review_notes'])
                elif kind == 'clear_ticker':
                    company = step[1]
                    company.ticker_symbol = ''
                    company.save(update_fields=['ticker_symbol'])
                counts[kind] += 1
            # A round whose source flag was just moved off it must not keep
            # pointing at that flag.
            moved = [s[1].id for s in plan if s[0] in ('link', 'reopen', 'dismiss')]
            for fin in Financing.objects.filter(source_news_flag_id__in=moved):
                if not NewsReleaseFlag.objects.filter(id=fin.source_news_flag_id, created_financing=fin).exists():
                    fin.source_news_flag = None
                    fin.save(update_fields=['source_news_flag'])
                    counts['source flag cleared'] += 1
        from django.core.cache import cache
        cache.delete('hero_section_data')  # the homepage open-financings teaser
        self.stdout.write(self.style.SUCCESS('Applied: ' + ', '.join(f'{k} {v}' for k, v in counts.items())))

    def find_duplicates(self):
        """Pairs of live rounds of one company that look like one round:
        the same release URL, or closed within 30 days of each other with
        amounts within 25% or a price in common (30, not 21: Honey Badger
        #195/#233 and Lara #171/#242 closed 22 days apart). A list for a
        human; nothing is merged from it."""
        by_company = defaultdict(list)
        for f in Financing.objects.filter(is_deleted=False).select_related('company').prefetch_related('structures'):
            by_company[f.company_id].append(f)
        pairs = []
        for rounds in by_company.values():
            rounds.sort(key=lambda f: f.id)
            for i, a in enumerate(rounds):
                pa = {s.price for s in a.structures.all() if s.price} | ({a.price_per_share} if a.price_per_share else set())
                for b in rounds[i + 1:]:
                    pb = {s.price for s in b.structures.all() if s.price} | ({b.price_per_share} if b.price_per_share else set())
                    same_price = bool(pa & pb)
                    close_a, close_b = a.closing_date or a.announced_date, b.closing_date or b.announced_date
                    near = close_a and close_b and abs((close_a - close_b).days) <= 30
                    amounts = a.amount_raised_usd and b.amount_raised_usd and \
                        min(a.amount_raised_usd, b.amount_raised_usd) / max(a.amount_raised_usd, b.amount_raised_usd) >= Decimal('0.75')
                    same_url = a.press_release_url and a.press_release_url.rstrip('/') == (b.press_release_url or '').rstrip('/')
                    if same_url or (near and (amounts or same_price)):
                        pairs.append((a, b, 'same url' if same_url else ('same price' if same_price else 'amount')))
        for a, b, why in pairs:
            self.stdout.write(f'{why:<10} {describe(a)}\n{"":<10} {describe(b)}')
        self.stdout.write(f'{len(pairs)} candidate pair(s). Nothing changed.')
