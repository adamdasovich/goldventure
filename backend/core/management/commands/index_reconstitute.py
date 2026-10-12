"""
Quarterly reconstitution of the JMI indexes: the proposal, and its apply.

    python manage.py index_reconstitute                               # proposal as of today, dry run
    python manage.py index_reconstitute --reference-date 2026-12-11   # the second Friday
    python manage.py index_reconstitute --reference-date 2026-12-11 --effective-date 2026-12-18 --apply

The dry run prints additions, deletions, weights, flagged share counts and
the companies no sub-index can take. --apply closes the current spells after
the effective date's close, opens the new ones from the next trading day,
snapshots share counts and rescales the divisor. The effective date must
already have a calculated value.
"""

from datetime import date

from django.core.management.base import BaseCommand, CommandError

from core.index_calc import (
    apply_reconstitution, bump_index_cache, ensure_definitions, incumbents_by_index, is_trading_day,
    propose, run_lock, today_et,
)
from core.models import IndexEvent, IndexValue


class Command(BaseCommand):
    help = 'Propose (and with --apply, apply) a quarterly reconstitution of the JMI indexes'

    def add_arguments(self, parser):
        parser.add_argument('--reference-date', help='Data as of this close (default: today)')
        parser.add_argument('--effective-date', help='Applied after this close (required with --apply)')
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--full', action='store_true', help='List every member, not only changes')

    def handle(self, *args, **opts):
        defs = ensure_definitions()
        ref = date.fromisoformat(opts['reference_date']) if opts['reference_date'] else today_et()
        eff = date.fromisoformat(opts['effective_date']) if opts['effective_date'] else None
        if opts['apply']:
            if eff is None:
                raise CommandError('--apply needs --effective-date')
            if not is_trading_day(eff):
                raise CommandError(f'{eff} is not a trading day')
            if not IndexValue.objects.filter(index=defs[0], date=eff).exists():
                raise CommandError(f'no value on {eff}; run index_calculate --date {eff} first')
            if IndexEvent.objects.filter(index=defs[0], date=eff, kind='reconstitution').exists():
                raise CommandError(f'a reconstitution is already recorded on {eff}')

        proposals = propose(ref, incumbents_by_index(eff or ref, defs), defs)
        for code, p in proposals.items():
            self.stdout.write(self.style.MIGRATE_HEADING(
                f'{p.index.name}: {len(p.members)} members, {p.weighting}-weighted'
                f'{", TOO SMALL to calculate" if p.too_small else ""}'))
            for a in p.adds:
                self.stdout.write(f"  + {a['ticker']:<8} {a['name'][:40]:<40} {float(a['weight']) * 100:5.2f}%  {a['commodity'] or '-'} ({a['commodity_how']})")
            for d in p.drops:
                self.stdout.write(f"  - {d['name'][:40]:<40} {d['reason']}")
            if opts['full']:
                for m in p.members:
                    self.stdout.write(f"    {m['ticker']:<8} {m['name'][:40]:<40} {float(m['weight']) * 100:5.2f}%  cap {float(m['cap']) / 1e6:8.1f}M")
            for f in p.flags:
                self.stdout.write(self.style.WARNING(f"  ! {f['name'][:40]:<40} {f['flag']}"))
            for c in p.commodity_changes:
                self.stdout.write(self.style.WARNING(
                    f"  ~ {c['name'][:40]:<40} {c['from'] or '-'} -> {c['to'] or '-'} ({c['how']})"))

        if not opts['apply']:
            self.stdout.write('dry run; nothing written')
            return
        with run_lock(f'review {eff.isoformat()}') as acquired:
            if not acquired:
                raise CommandError('another index run holds the lock; try again in a minute')
            apply_reconstitution(proposals, eff)
        bump_index_cache()
        self.stdout.write(self.style.SUCCESS(f'applied; new spells start {eff} + 1 trading day'))
