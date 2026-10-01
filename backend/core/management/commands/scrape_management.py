"""
Read companies' team pages for the Management tab, outside the nightly run.

    # What a company's team pages look like, free: crawl only, no Claude
    python manage.py scrape_management --company 42 --crawl-only

    # What Claude would read from them (one billed call each), writing nothing
    python manage.py scrape_management --company 42 --company barrick-gold

    # Write it
    python manage.py scrape_management --company 42 --apply

    # The whole first pass instead of waiting ~10 nights (billed; dry run
    # first with --limit to see the per-company cost)
    python manage.py scrape_management --all --apply

    # Where every company stands
    python manage.py scrape_management --status

A dry run (the default) makes the Claude call unless the page text is
unchanged since the last read, so it costs what --apply costs; --crawl-only
is the free look. --force re-reads pages whose text is unchanged.

The nightly task (core.tasks_management.refresh_management_task, 1:30 AM ET)
visits what is due on its own. Docs: docs/MANAGEMENT_DATA.md.
"""

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count, Sum

from core.models import Company, ManagementScrapeState


class Command(BaseCommand):
    help = 'Read team pages with Claude for the Management tab (dry run unless --apply)'

    def add_arguments(self, parser):
        parser.add_argument('--company', action='append', default=[],
                            help='Company id or slug; repeatable')
        parser.add_argument('--all', action='store_true',
                            help='Every eligible company, due or not')
        parser.add_argument('--due', action='store_true',
                            help='What the nightly run would select')
        parser.add_argument('--limit', type=int, default=None)
        parser.add_argument('--apply', action='store_true', help='Write the people')
        parser.add_argument('--force', action='store_true',
                            help='Call Claude even when the page text is unchanged')
        parser.add_argument('--crawl-only', action='store_true',
                            help='Find and render the pages; no Claude call, nothing written')
        parser.add_argument('--status', action='store_true', help='Summary of every company')

    def handle(self, *args, **opts):
        if opts['status']:
            return self._status()

        from core.tasks_management import eligible_companies, pipeline_config, select_companies
        from django.utils import timezone

        if opts['company']:
            companies = [self._company(ref) for ref in opts['company']]
        elif opts['all']:
            companies = list(eligible_companies().order_by('id'))
        elif opts['due']:
            # As the nightly run does: the news sweep first (recorded only
            # with --apply), its companies ahead of the monthly queue.
            from core.tasks_management import sweep_management_news
            now = timezone.now()
            limit = opts['limit'] or pipeline_config()['MAX_COMPANIES_PER_RUN']
            news_ids = [t['company_id'] for t in sweep_management_news(now, dry_run=not opts['apply'])]
            if news_ids:
                self.stdout.write(f'{len(news_ids)} company(ies) brought due by management news')
            queued = select_companies(now, None, limit)
            by_id = {c.id: c for c in eligible_companies().filter(id__in=news_ids)}
            companies = [by_id[i] for i in news_ids if i in by_id]
            companies += [c for c in queued if c.id not in by_id]
            companies = companies[:limit]
        else:
            raise CommandError('Name --company, --all, --due or --status')
        if opts['limit']:
            companies = companies[:opts['limit']]

        if opts['crawl_only']:
            return self._crawl_only(companies)

        from core.tasks_management import refresh_company
        dry_run = not opts['apply']
        totals = {'calls': 0, 'in': 0, 'out': 0, 'cost': 0.0, 'people': 0}
        for company in companies:
            try:
                result = refresh_company(company, force=opts['force'], dry_run=dry_run)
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

        self.stdout.write('')
        self.stdout.write(
            f"{len(companies)} companies, {totals['calls']} Claude call(s), "
            f"{totals['in']:,} in / {totals['out']:,} out tokens, ~${totals['cost']:.2f}, "
            f"{totals['people']} people{'' if opts['apply'] else ' (dry run: nothing written)'}"
        )
        if totals['calls']:
            self.stdout.write(f"Per call: ~${totals['cost'] / totals['calls']:.3f}")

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
            self.stdout.write(f"  {u['model']}: {u['input_tokens']:,} in / {u['output_tokens']:,} out, "
                              f"~${result['cost_usd']:.3f}")
        if result.get('save'):
            self.stdout.write(f"  saved: {result['save']}")

    def _crawl_only(self, companies):
        import asyncio
        from mcp_servers.management_scraper import gather_team_pages

        total_chars = 0
        for company in companies:
            state = ManagementScrapeState.objects.filter(company=company).first()
            crawl = asyncio.run(gather_team_pages(company.website, state.team_url_override if state else ''))
            self.stdout.write(self.style.MIGRATE_HEADING(
                f"\n{company.id} {company.name}  {company.website}  "
                f"({crawl.pages_fetched} loads, reached={crawl.reached_site})"))
            for p in crawl.pages:
                self.stdout.write(f"  page  {p.url}  ({len(p.text):,} chars, {p.role_hits} role words, "
                                  f"{len(p.images)} images, {len(p.linkedin)} linkedin)")
            if not crawl.pages:
                self.stdout.write('  no team page; tried: ' + ', '.join(crawl.tried[:8]))
            total_chars += crawl.total_chars
        # ~4 characters a token for English prose.
        self.stdout.write(f"\n{total_chars:,} chars of page text, ~{total_chars // 4:,} input tokens")

    def _status(self):
        eligible = Company.objects.filter(is_active=True, is_deleted=False).exclude(website='').count()
        rows = dict(ManagementScrapeState.objects.values_list('status').annotate(n=Count('id')))
        self.stdout.write(f'{eligible} eligible companies; {sum(rows.values())} checked')
        for status, label in ManagementScrapeState.STATUS_CHOICES:
            if rows.get(status):
                self.stdout.write(f'  {label:<40} {rows[status]}')
        from core.models import CompanyPerson
        shown = CompanyPerson.objects.filter(is_current=True, last_seen_at__isnull=False)
        self.stdout.write(f"{shown.count()} people shown across "
                          f"{shown.values('company').distinct().count()} companies")
        tokens = ManagementScrapeState.objects.aggregate(i=Sum('input_tokens'), o=Sum('output_tokens'))
        self.stdout.write(f"Last call per company, summed: {tokens['i'] or 0:,} in / {tokens['o'] or 0:,} out")
