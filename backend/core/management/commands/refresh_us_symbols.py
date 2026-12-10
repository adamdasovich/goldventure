"""
Read each company's US trading symbol (OTCQX, OTCQB, OTCID, OTC Pink, or a
US exchange) from its own stored releases (core/us_listing.py) and set
Company.us_symbol / us_market.

    manage.py refresh_us_symbols                 # dry run: what would be set, changed, cleared
    manage.py refresh_us_symbols --company 2     # one company, with its verdict
    manage.py refresh_us_symbols --apply         # write
    manage.py refresh_us_symbols --apply --no-revalidate   # write, cached pages left (before a deploy)

A dry run writes nothing. A symbol an editor typed in the Django admin
(us_symbol_source 'admin') is never changed. Runs weekly
(tasks_us_listing, Sundays 5:55 AM ET).
"""

from django.core.management.base import BaseCommand

from core.models import Company
from core.us_listing import label, read_company, refresh


class Command(BaseCommand):
    help = "Read companies' US trading symbols from their releases."

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int, action='append', dest='companies')
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--no-revalidate', action='store_true',
                            help='leave the cached pages (a frontend deploy follows)')

    def handle(self, *args, **opts):
        companies = None
        if opts.get('companies'):
            companies = Company.objects.filter(pk__in=opts['companies'])
            for company in companies:
                v = read_company(company)
                said = (f"{label(v.market)}: {v.symbol} in {v.releases} of {v.listing_releases} "
                        f"releases with a listing line, newest {v.seen_on}" if v.found else v.reason)
                self.stdout.write(f"  {company.id} {company.name}: {said}"
                                  + (f" (also read: {v.others})" if v.others else ''))
        report = refresh(companies=companies, apply=opts['apply'])
        self.stdout.write(
            f"read {report['read']}, a US symbol for {report['found']}; "
            f"set {len(report['set'])}, changed {len(report['changed'])}, "
            f"cleared {len(report['cleared'])}, editor-held {report['kept_admin']}"
            + (' (written)' if opts['apply'] else ' (dry run, nothing written)'))
        for kind in ('changed', 'cleared'):
            for row in report[kind]:
                self.stdout.write(f"  {kind}: {row}")
        for row in report['one_release']:
            self.stdout.write(f"  one release only: {row}")
        if (opts['apply'] and not opts['no_revalidate']
                and (report['set'] or report['changed'] or report['cleared'])):
            from core import frontend_cache
            ids = [row[0] for row in report['set'] + report['changed'] + report['cleared']]
            self.stdout.write(frontend_cache.summary(frontend_cache.revalidate_companies(ids)))
