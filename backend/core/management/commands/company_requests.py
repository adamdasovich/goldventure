"""
Companies readers asked Socrates for that are not on file
(core/company_requests.py).

    manage.py company_requests                    the requests on file
    manage.py company_requests --backfill         what the stored answers would add (dry run)
    manage.py company_requests --backfill --apply rebuild the list from them; nothing is mailed
    manage.py company_requests --refresh          settle the ones whose company is on file now

Run as the service user. The backfill is for the first deploy: every look-up
that failed before 2026-12-07 becomes a request with its own dates, so the
Gaps tab of /admin/socrates-questions opens on the names readers have already
asked for. It refuses to run twice.
"""

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Company names Socrates could not resolve: list, backfill from stored answers, refresh.'

    def add_arguments(self, parser):
        parser.add_argument('--backfill', action='store_true')
        parser.add_argument('--apply', action='store_true', help='With --backfill: write the requests.')
        parser.add_argument('--refresh', action='store_true')

    def handle(self, *args, **opts):
        from core import company_requests
        say = self.stdout.write
        if opts['backfill']:
            counts = company_requests.backfill(apply=opts['apply'], report=say)
            say(f"{counts['companies']} companies from {counts['look_ups']} failed look-ups in "
                f"{counts['answers']} answers" + ('' if opts['apply'] else ' (dry run: nothing written)'))
            return
        if opts['refresh']:
            say(str(company_requests.refresh_open(report=say)))
            return
        rows = company_requests.list_requests()
        say(f"{len(rows)} requests; {sum(1 for r in rows if r['status'] == 'new')} waiting for a decision")
        for r in rows:
            hint = f"  {company_requests.hint_words(r['hint_kind'])}: {r['hint']['name']}" if r['hint'] else ''
            say(f"  {r['id']:>4} {r['status']:<9} {r['label']:<34} readers {r['readers']:>2} "
                f"look-ups {r['misses']:>2} last {r['last_asked_at'][:10]}{hint}")
