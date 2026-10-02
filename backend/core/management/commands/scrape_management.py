"""
Read companies' team pages for the Management tab, outside the nightly run.

    # Free: which pages would be read and what Claude would cost
    python manage.py scrape_management --company 42 --company barrick-gold
    python manage.py scrape_management --all

    # Billed, nothing written: what Claude reads from them
    python manage.py scrape_management --company 42 --preview

    # Write it
    python manage.py scrape_management --company 42 --apply
    python manage.py scrape_management --all --apply       # a whole pass (~$13)

    # What tonight's run would read, news triggers first (--apply runs it)
    python manage.py scrape_management --due

    # Where every company stands
    python manage.py scrape_management --status

The default is a dry run, as for every billable command here: pages are
fetched (no cost) and the Claude call is estimated, not made. --force re-reads
pages whose text is unchanged. A company switched off in admin is never read.

The nightly task (core.tasks_management.refresh_management_task, 1:30 AM ET)
visits what is due on its own. Docs: docs/MANAGEMENT_DATA.md.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Sum

from core.models import Company, ManagementScrapeState


class Command(BaseCommand):
    help = 'Read team pages for the Management tab (dry run with a cost estimate unless --apply)'

    def add_arguments(self, parser):
        parser.add_argument('--company', action='append', default=[],
                            help='Company id or slug; repeatable')
        parser.add_argument('--all', action='store_true', help='Every eligible company, due or not')
        parser.add_argument('--due', action='store_true',
                            help="What tonight's run would read (its own plan, news triggers first)")
        parser.add_argument('--limit', type=int, default=None)
        parser.add_argument('--apply', action='store_true', help='Call Claude and write the people')
        parser.add_argument('--preview', action='store_true',
                            help='Call Claude (billed) and print the people; write nothing')
        parser.add_argument('--force', action='store_true',
                            help='Call Claude even when the page text is unchanged')
        parser.add_argument('--status', action='store_true', help='Summary of every company')

    def handle(self, *args, **opts):
        if opts['status']:
            return self._status()
        if opts['apply'] and opts['preview']:
            raise CommandError('--apply or --preview, not both')

        from django.utils import timezone

        from core.tasks_management import (
            RunLock, eligible_companies, plan_run, pipeline_config, refresh_company,
        )

        mode = 'apply' if opts['apply'] else 'preview' if opts['preview'] else 'dry run'
        # A bulk write is a run: never alongside the nightly one, which would
        # read the same due companies. Taken before the sweep writes anything.
        run_lock = RunLock('command') if mode == 'apply' and (opts['due'] or opts['all']) else None
        if run_lock and not run_lock.acquire():
            raise CommandError('A management run is in progress; try again when it ends')
        crawler = None
        totals = {'calls': 0, 'in': 0, 'out': 0, 'cost': 0.0, 'people': 0}
        try:
            if opts['company']:
                companies = [self._company(ref) for ref in opts['company']]
            elif opts['all']:
                companies = list(eligible_companies().order_by('id'))
            elif opts['due']:
                cfg = dict(pipeline_config())
                if opts['limit']:
                    cfg['MAX_COMPANIES_PER_RUN'] = opts['limit']
                triggered, companies = plan_run(timezone.now(), cfg, dry_run=not opts['apply'])
                if triggered:
                    self.stdout.write(f'{len(triggered)} company(ies) brought due by management news')
            else:
                raise CommandError('Name --company, --all, --due or --status')
            if opts['limit']:
                companies = companies[:opts['limit']]

            # One browser for several companies, as the nightly run does.
            if len(companies) > 1:
                from mcp_servers.management_scraper import SharedCrawler
                crawler = SharedCrawler()
            for company in companies:
                if run_lock and not run_lock.renew():
                    raise CommandError('Lost the management run lock to another run; stopping')
                try:
                    result = refresh_company(company, force=opts['force'], dry_run=mode == 'dry run',
                                             preview=mode == 'preview', crawler=crawler)
                except Exception as e:
                    self.stderr.write(f'{company.id} {company.name}: ERROR {e}')
                    continue
                self._print(company, result)
                if result.get('usage'):
                    totals['calls'] += 1
                    totals['in'] += result['usage']['input_tokens']
                    totals['out'] += result['usage']['output_tokens']
                    totals['cost'] += result['cost_usd']
                totals['people'] += len(result.get('people') or [])
        finally:
            if crawler is not None:
                crawler.close()
            if run_lock:
                run_lock.release()

        self.stdout.write('')
        what = 'estimated Claude call(s)' if mode == 'dry run' else 'Claude call(s)'
        self.stdout.write(
            f"{len(companies)} companies, {totals['calls']} {what}, "
            f"{totals['in']:,} in / {totals['out']:,} out tokens, ~${totals['cost']:.2f}, "
            f"{totals['people']} people ({mode}{'' if mode == 'apply' else ': nothing written'})"
        )

    def _company(self, ref):
        qs = Company.objects.filter(pk=int(ref)) if str(ref).isdigit() else Company.objects.filter(slug=ref)
        company = qs.first()
        if not company:
            raise CommandError(f'No company {ref!r}')
        return company

    def _print(self, company, result):
        self.stdout.write(self.style.MIGRATE_HEADING(f"\n{company.id} {company.name}  [{result['outcome']}] "
                                                     f"{result.get('result', '')}"))
        for p in result.get('pages') or []:
            self.stdout.write(f"  page  {p['url']}  ({p['chars']:,} chars, {p['roles']} role words)")
        for person in result.get('people') or []:
            extras = [x for x, on in (('bio', person['biography']), ('photo', person['photo_url']),
                                      ('linkedin', person['linkedin_url'])) if on]
            board = ' +board' if person['is_director'] and person['group'] != 'board' else ''
            self.stdout.write(f"  {person['group']:<10}{board:<7} {person['full_name']}"
                              f"{', ' + person['credentials'] if person['credentials'] else ''}"
                              f" | {person['title'] or '-'}  {' '.join(extras)}")
        for d in (result.get('dropped') or [])[:10]:
            self.stdout.write(self.style.WARNING(f'  dropped {d}'))
        if result.get('usage'):
            u = result['usage']
            label = 'estimate' if u.get('estimated') else u['model']
            self.stdout.write(f"  {label}: {u['input_tokens']:,} in / {u['output_tokens']:,} out, "
                              f"~${result['cost_usd']:.3f}")
        if result.get('save'):
            self.stdout.write(f"  saved: {result['save']}")

    def _status(self):
        from core.models import CompanyPerson
        from core.tasks_management import eligible_companies

        eligible = eligible_companies().count()
        rows = dict(ManagementScrapeState.objects.values_list('status').annotate(n=Count('id')))
        self.stdout.write(f'{eligible} eligible companies; {sum(rows.values())} checked')
        for status, label in ManagementScrapeState.STATUS_CHOICES:
            if rows.get(status):
                self.stdout.write(f'  {label:<60} {rows[status]}')
        off = ManagementScrapeState.objects.filter(enabled=False).count()
        if off:
            self.stdout.write(f'  {"Switched off in admin":<60} {off}')
        shown = CompanyPerson.objects.filter(is_current=True, last_seen_at__isnull=False)
        self.stdout.write(f"{shown.count()} people shown across "
                          f"{shown.values('company').distinct().count()} companies")
        tokens = ManagementScrapeState.objects.aggregate(i=Sum('input_tokens'), o=Sum('output_tokens'))
        self.stdout.write(f"Last call per company, summed: {tokens['i'] or 0:,} in / {tokens['o'] or 0:,} out")
