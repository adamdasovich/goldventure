"""LIFE marks, read from the releases (core/life_flags.py is the rule and the
story of 2026-12-09).

    manage.py backfill_life_flag                          # list the rounds to read
    manage.py backfill_life_flag --ids 12,34              # dry run: what marking them would write
    manage.py backfill_life_flag --ids 12,34 --apply      # set is_life on those rounds
    manage.py backfill_life_flag --not-life 56 --reason "The LIFE offering is round #57." --apply

A listed round is one to READ: its release names the Listed Issuer Financing
Exemption, or a flag of its was read as LIFE, and the round is not marked.
About two in five such rounds are not LIFE rounds (the exemption is another
round's, or was dropped before closing), so nothing is marked without ids:
a bare --apply is refused. `--not-life` writes a "LIFE read <day>" line into
the notes, and the round is not listed again.

Run --apply as the service user (it writes a backup under data_backups/).
"""

from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from core import life_flags
from core.models import Financing
from core.trading_calendar import today_et

from ._release_backup import write_backup


def _ids(raw):
    try:
        return sorted({int(x) for x in (raw or '').replace(' ', '').split(',') if x})
    except ValueError:
        raise CommandError(f'not a list of financing ids: {raw!r}')


class Command(BaseCommand):
    help = 'List the equity rounds whose releases name the LIFE exemption and are not marked; mark by id'

    def add_arguments(self, parser):
        parser.add_argument('--ids', default='', help='Financing ids to mark as LIFE rounds, comma-separated')
        parser.add_argument('--not-life', default='', dest='not_life',
                            help='Financing ids read and found not to be LIFE rounds, comma-separated')
        parser.add_argument('--reason', default='', help='Why the --not-life rounds are not LIFE rounds')
        parser.add_argument('--apply', action='store_true', help='Write; otherwise a dry run')

    def handle(self, *args, **opts):
        mark_ids, settle_ids = _ids(opts['ids']), _ids(opts['not_life'])
        if set(mark_ids) & set(settle_ids):
            raise CommandError('the same id is in --ids and --not-life')
        if opts['apply'] and not (mark_ids or settle_ids):
            raise CommandError(
                'Nothing is marked without ids: a listed round is one to read, and about two in five '
                'are not LIFE rounds. Read the list, then --ids and/or --not-life with --apply.')
        if settle_ids and not opts['reason'].strip():
            raise CommandError('--not-life needs --reason (it is written into the notes)')

        if not (mark_ids or settle_ids):
            return self._list()

        wanted = mark_ids + settle_ids
        rounds = {f.id: f for f in Financing.objects.filter(id__in=wanted).select_related('company')}
        for fid in wanted:
            f = rounds.get(fid)
            if f is None:
                raise CommandError(f'#{fid}: no such financing')
            if f.is_deleted:
                raise CommandError(f'#{fid}: deleted')
            if f.financing_type not in Financing.EQUITY_TYPES:
                raise CommandError(f'#{fid}: {f.financing_type} is not an equity round')
            if f.is_life:
                raise CommandError(f'#{fid}: already marked')

        found = {c['financing'].id: c for c in life_flags.candidates(wanted)}
        today = today_et()
        for fid in mark_ids:
            c = found.get(fid)
            release = c['releases'][0]['release_id'] if c and c['releases'] else None
            where = f'R{release}' if release else 'no tied release names it: marked on your reading'
            self.stdout.write(f'mark     #{fid:<5} {rounds[fid].company.name[:36]:<36} {where}')
        for fid in settle_ids:
            self.stdout.write(f'not LIFE #{fid:<5} {rounds[fid].company.name[:36]:<36} {opts["reason"].strip()}')

        if not opts['apply']:
            self.stdout.write('Dry run. Re-run with --apply to write.')
            return

        path = write_backup('backfill_life_flag', [
            {'id': f.id, 'is_life': f.is_life, 'notes': f.notes} for f in rounds.values()])
        self.stdout.write(f'backup: {path}')
        with transaction.atomic():
            for fid in mark_ids:
                c = found.get(fid)
                release = c['releases'][0]['release_id'] if c and c['releases'] else None
                life_flags.mark(rounds[fid], release, today)
            for fid in settle_ids:
                life_flags.settle(rounds[fid], opts['reason'], today)
        self.stdout.write(self.style.SUCCESS(
            f'is_life set on {len(mark_ids)} round(s); {len(settle_ids)} read and left unmarked'))

        if mark_ids:
            cache.delete(f'financing_stats:life:v1:{today.isoformat()}')
            cache.delete('hero_section_data')
            try:
                from core.frontend_cache import revalidate, revalidate_companies, summary
                companies = sorted({rounds[i].company_id for i in mark_ids})
                self.stdout.write('company pages: ' + summary(revalidate_companies(companies)))
                revalidate(['/closed-financings', '/financial-hub', '/guides/life-offerings-explained'])
            except Exception as exc:  # noqa: BLE001 - the marks are written; the pages follow within the hour
                self.stdout.write(f'cached pages not dropped ({exc})')
            self.stdout.write(
                'A round closed in a month already reported changes that month\'s LIFE line: '
                'manage.py financing_month_report --month YYYY-MM (dry run), then --apply --force.')

    def _list(self):
        rows = life_flags.candidates()
        for c in rows:
            f = c['financing']
            closing = f.closing_date.isoformat() if f.closing_date else 'open'
            amount = f'C${f.amount_raised_usd:,.0f}' if f.amount_raised_usd is not None else ''
            self.stdout.write(
                f'#{f.id:<5} {f.company.name[:36]:<36} {f.status:<9} announced {f.announced_date} '
                f'closed {closing} {amount}')
            if c['flags_read_as_life']:
                self.stdout.write(f'       flags read as LIFE: {c["flags_read_as_life"]}')
            for r in c['releases']:
                self.stdout.write(f'       R{r["release_id"]} {r["date"]} {r["title"][:90]}')
                for s in r['sentences']:
                    self.stdout.write(f'         > {s}')
        self.stdout.write(f'{len(rows)} unmarked equity round(s) to read')
        self.stdout.write(
            'Read each: is the exemption this round\'s own, in whole or in part? Then '
            '--ids ... --apply for the LIFE rounds and --not-life ... --reason "..." --apply for the rest.')
