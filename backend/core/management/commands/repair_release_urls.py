"""
Repair the URL of releases whose page was 'not found' (core/news_bodies.py).

    manage.py repair_release_urls                   # dry run: which alternates answer
    manage.py repair_release_urls --days 200 --apply   # store the body at the working URL
    manage.py repair_release_urls --company 123 --apply

Most 'not found' rows are the crawl's own mis-resolved links (/<slug> for
/news/<slug>, a bare host that now redirects to www). The dry run fetches
each row's alternates and prints the first that serves the release; --apply
runs fetch_and_store_body, which now repairs the URL itself and stores the
body. Reads only in the dry run; both forms fetch pages.

    manage.py repair_release_urls --recrawl [--apply] [--browser]

--recrawl is for the rows no alternate answers: a site that moved its
releases (Copper Fox to /news/<id>, Silver Bow to /news/<slug>) or links them
to a newswire. It re-crawls each company's listing with the news crawler,
matches each row by normalised title (and the date within three days), and
takes the crawl's URL, which may be a newswire copy when that is what the
listing links. Newswire search pages are not an option: GlobeNewswire and
ACCESS Newswire answer the droplet with 403 even for release pages, and the
others' searches are empty for an exact title (probed 2026-10-17).
"""
from collections import Counter

from django.core.management.base import BaseCommand

from core.news_bodies import alternate_urls, fetch_and_store_body


class Command(BaseCommand):
    help = "Find a working URL for 'not found' releases and store their bodies (dry run unless --apply)"

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=200)
        parser.add_argument('--limit', type=int, default=400)
        parser.add_argument('--company', type=int)
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--recrawl', action='store_true',
                            help="Re-crawl each company's listing and match rows by title")
        parser.add_argument('--browser', action='store_true',
                            help='With --recrawl --apply: allow the browser fallback for the body fetch')

    def handle(self, *args, **opts):
        from datetime import timedelta
        from django.utils import timezone
        from core.models import NewsRelease
        from core.financing_extraction import ExtractionError, fetch_release_text
        from mcp_servers.news_content_processor import NewsContentProcessor

        cutoff = timezone.localtime().date() - timedelta(days=opts['days'])
        qs = (NewsRelease.objects.filter(full_text='', body_status='not_found', release_date__gte=cutoff)
              .exclude(url='').select_related('company').order_by('-release_date', '-id'))
        if opts['company']:
            qs = qs.filter(company_id=opts['company'])
        rows = list(qs[:opts['limit']])
        self.stdout.write(f"{qs.count()} 'not found' releases since {cutoff}; taking {len(rows)}")
        if opts['recrawl']:
            return self.recrawl(rows, apply=opts['apply'], allow_browser=opts['browser'])
        if opts['apply']:
            outcomes = Counter()
            for r in rows:
                outcomes[fetch_and_store_body(r, allow_browser=False, count_attempt=False)] += 1
            self.stdout.write('Outcomes: ' + ', '.join(f'{k}={v}' for k, v in sorted(outcomes.items())))
            return
        processor = NewsContentProcessor()
        found = 0
        for r in rows:
            hit = None
            for alt in alternate_urls(r):
                try:
                    text = fetch_release_text(alt)
                except (ExtractionError, Exception):
                    continue
                if processor._body_rejection('news_release', r.id, r.company, r.title, text) is None:
                    hit = alt
                    break
            if hit:
                found += 1
            self.stdout.write(f"  {r.release_date} {r.company.name[:24]:<24} {r.title[:50]:<50} -> {hit or 'no alternate'}")
        self.stdout.write(f'Dry run: {found} of {len(rows)} have a working alternate. Re-run with --apply to store.')

    def recrawl(self, rows, apply: bool, allow_browser: bool):
        import asyncio
        from collections import defaultdict
        from datetime import date, timedelta
        from django.db.models import F
        from core.models import NewsRelease
        from core.news_bodies import fetch_and_store_body
        from mcp_servers.news_release_storage import _title_key
        from mcp_servers.website_crawler import crawl_news_releases

        by_company = defaultdict(list)
        for r in rows:
            by_company[r.company].append(r)
        outcomes = Counter()
        matched_total = 0
        for company, its in sorted(by_company.items(), key=lambda kv: -len(kv[1])):
            oldest = min(r.release_date for r in its)
            months = max(3, (date.today() - oldest).days // 30 + 2)
            self.stdout.write(f"{company.name}: {len(its)} rows, crawling {months} months from {company.website}")
            loop = asyncio.new_event_loop()
            try:
                items, successful_url = loop.run_until_complete(asyncio.wait_for(
                    crawl_news_releases(url=company.website, months=months,
                                        custom_news_url=company.news_url or None,
                                        cached_news_url=company.last_working_news_url or None),
                    timeout=300))
            except Exception as exc:  # noqa: BLE001
                self.stdout.write(f"  crawl failed: {type(exc).__name__}: {str(exc)[:120]}")
                continue
            finally:
                loop.close()
            if apply and successful_url and successful_url != company.last_working_news_url:
                company.last_working_news_url = successful_url
                company.save(update_fields=['last_working_news_url'])
            index = defaultdict(list)
            for it in items or []:
                key = _title_key(it.get('title', ''))
                if len(key) >= 25:
                    index[key].append(it)
            self.stdout.write(f"  crawl returned {len(items or [])} items ({len(index)} titles)")
            for r in its:
                key = _title_key(r.title)
                hits = list(index.get(key, []))
                if not hits:
                    for k, v in index.items():
                        if len(key) >= 25 and (k.endswith(key) or key.endswith(k)):
                            hits.extend(v)
                hit = None
                for it in hits:
                    d = it.get('date')
                    try:
                        close = abs((date.fromisoformat(d) - r.release_date).days) <= 3 if d else True
                    except ValueError:
                        close = True
                    if close and it.get('url') and it['url'] != r.url:
                        hit = it['url']
                        break
                self.stdout.write(f"  {r.release_date} {r.title[:56]:<56} -> {hit or 'no match'}")
                if not hit:
                    outcomes['no match'] += 1
                    continue
                matched_total += 1
                if apply:
                    NewsRelease.objects.filter(id=r.id).update(url=hit)
                    r.url = hit
                    outcomes[fetch_and_store_body(r, allow_browser=allow_browser, count_attempt=False)] += 1
        if apply:
            self.stdout.write('Outcomes: ' + ', '.join(f'{k}={v}' for k, v in sorted(outcomes.items())))
        else:
            self.stdout.write(f'Dry run: {matched_total} of {len(rows)} rows match a crawled item. '
                              'Re-run with --recrawl --apply to store.')

