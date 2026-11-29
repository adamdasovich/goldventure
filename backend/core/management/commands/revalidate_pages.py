"""Drop the frontend's cached renders of a company's pages after a data fix.

    manage.py revalidate_pages --company 267 [--company 284]
    manage.py revalidate_pages --path /news/gold --path /indexes

Each pm2 instance is asked in turn until all have confirmed
(core/frontend_cache.py). Writes nothing but the frontend's cache.
"""
from django.core.management.base import BaseCommand, CommandError

from core.frontend_cache import company_paths, revalidate
from core.models import Company


class Command(BaseCommand):
    help = "Drop the frontend's cached pages of companies (or of given paths) on every pm2 instance."

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int, action='append', default=[], help='Company id (repeatable)')
        parser.add_argument('--path', action='append', default=[], help='A path or route pattern (repeatable)')

    def handle(self, *args, **opts):
        paths = list(opts['path'])
        for cid in opts['company']:
            company = Company.objects.filter(id=cid).first()
            if company is None:
                raise CommandError(f'no company {cid}')
            paths += company_paths(company)
        paths = list(dict.fromkeys(paths))
        if not paths:
            raise CommandError('nothing to revalidate: pass --company or --path')
        result = revalidate(paths)
        self.stdout.write(f"{len(paths)} paths; instances confirmed {result['instances']} in {result['calls']} "
                          f"calls{'; ' + result['error'] if result['error'] else ''}")
        for p in paths:
            self.stdout.write(f'  {p}')
        if not result['ok']:
            raise CommandError('not every instance confirmed: the pages may still be cached somewhere')
