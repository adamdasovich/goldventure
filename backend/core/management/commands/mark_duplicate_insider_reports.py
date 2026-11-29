"""Mark insider filings that report a trade another filing already stands for.

    manage.py mark_duplicate_insider_reports                  # dry run, every company
    manage.py mark_duplicate_insider_reports --company 113    # one company
    manage.py mark_duplicate_insider_reports --apply

The rule is core/insider_duplicates.py. The nightly fetch keeps the flag
current for each company it visits; this is the backfill and the replay
after a rule change. --apply writes data_backups/mark_duplicate_insider_reports-
<timestamp>.json (the ids marked and cleared) first, then drops every cached
company summary so the profile, the board and Socrates read the new sums.
"""
from collections import Counter, defaultdict
from decimal import Decimal

from django.core.management.base import BaseCommand

from core.insider_duplicates import mark
from core.management.commands._release_backup import write_backup
from core.models import InsiderFiling


class Command(BaseCommand):
    help = 'Mark insider filings that report a trade another filing already stands for (dry run by default).'

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int, action='append', default=None, help='Company id (repeatable)')
        parser.add_argument('--apply', action='store_true', help='Write the flags (default: dry run).')
        parser.add_argument('--show', type=int, default=15, help='Largest groups to print (default 15)')

    def handle(self, *args, **opts):
        w = self.stdout.write
        out = mark(opts['company'], apply=False)
        w(f"{out['filings']:,} filings at {out['companies']} companies: {out['duplicates']:,} report a trade "
          f"another filing stands for; to mark {out['to_mark']:,}, to clear {out['to_clear']:,}.")
        ids = out['marked_ids'] + out['cleared_ids']
        if ids:
            rows = list(InsiderFiling.objects.filter(id__in=out['marked_ids'])
                        .values('id', 'company_id', 'company__name', 'transaction_date', 'amount', 'unit_price',
                                'market_value', 'category', 'insider_name', 'relationship', 'ownership_type',
                                'price_currency'))
            by_cat = Counter(r['category'] for r in rows)
            value = sum((r['market_value'] or Decimal(0)) for r in rows
                        if (r['price_currency'] or 'CAD') == 'CAD' and r['amount'] > 0)
            w(f"  to mark by category: {dict(by_cat)}; acquisitions among them C${value:,.0f} "
              f"(counted more than once until now)")
            groups = defaultdict(list)
            for r in rows:
                groups[(r['company__name'], r['transaction_date'], r['amount'], r['unit_price'])].append(r)
            w(f"  largest of {len(groups)} trades with filings to mark:")
            for (name, day, amount, price), rs in sorted(
                    groups.items(), key=lambda kv: -sum((r['market_value'] or 0) for r in kv[1]))[:opts['show']]:
                w(f"    {name[:28]:28s} {day} {amount:,.0f} @ {price} : {len(rs)} filing(s) to mark, "
                  f"C${sum((r['market_value'] or 0) for r in rs):,.0f}")
                for r in rs[:4]:
                    w(f"        {r['id']} {r['insider_name'][:34]!r} {r['relationship']!r} {r['ownership_type']}")
                if len(rs) > 4:
                    w(f"        ... {len(rs) - 4} more")
        if not opts['apply']:
            w(self.style.WARNING('Dry run: nothing written. Re-run with --apply.'))
            return
        if not ids:
            w('Nothing to change.')
            return
        path = write_backup('mark_duplicate_insider_reports', {
            'marked': out['marked_ids'], 'cleared': out['cleared_ids']})
        w(f"Backup written: {path}")
        done = mark(opts['company'], apply=True)
        from core.tasks_insiders import invalidate_summary_cache
        gen = invalidate_summary_cache()
        w(self.style.SUCCESS(f"Marked {done['to_mark']:,}, cleared {done['to_clear']:,}; "
                             f"company summaries dropped (generation {gen})."))
