"""Read the site's hand-written pages and ask for every internal link on them
(core/link_check.py is the rule). Read-only; exits 1 on a broken link.

    manage.py check_page_links                         # the sitemap's pages on the live site
    manage.py check_page_links /guides/x /methods      # only these pages
    manage.py check_page_links --base http://localhost:3100 /guides/x
    manage.py check_page_links --max-seconds 240       # stop reading at a time limit
    manage.py check_page_links --pages                 # list the pages it would read, ask nothing
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core import link_check


class Command(BaseCommand):
    help = 'Check that the internal links on the site\'s own pages answer 200'

    def add_arguments(self, parser):
        parser.add_argument('paths', nargs='*', help='Pages to read; default: chosen from the sitemap')
        parser.add_argument('--base', default='', help='Site to read (default: settings.SITE_URL)')
        parser.add_argument('--max-seconds', type=float, default=None, dest='max_seconds')
        parser.add_argument('--pages', action='store_true', help='List the pages and stop')
        parser.add_argument('--no-redirects', action='store_true', dest='no_redirects',
                            help='Leave the redirects out of the report')

    def handle(self, *args, **opts):
        base = (opts['base'] or settings.SITE_URL).rstrip('/')
        pages = [p if p.startswith('/') else '/' + p for p in opts['paths']] or None
        if opts['pages']:
            if pages is None:
                from urllib.parse import urlsplit
                fetch = link_check.http_fetch(base)
                status, xml = fetch('/sitemap.xml', True)
                if status != 200:
                    raise CommandError(f'/sitemap.xml answered {status or "nothing"} on {base}')
                xml = link_check.read_children(xml, fetch)
                pages = link_check.pick_pages(link_check.sitemap_paths(xml, urlsplit(base).netloc))
            for p in pages:
                self.stdout.write(p)
            self.stdout.write(f'{len(pages)} pages')
            return
        report = link_check.run(base, pages=pages, max_seconds=opts['max_seconds'])
        for line in report.lines(redirects=not opts['no_redirects']):
            self.stdout.write(line)
        if not report.ok:
            raise CommandError('broken links (listed above)')
