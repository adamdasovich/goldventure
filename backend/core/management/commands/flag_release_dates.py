"""Flag releases whose stored date and dateline say different years.

    manage.py flag_release_dates                 # dry run: list them
    manage.py flag_release_dates --apply         # open a flag on each
    manage.py flag_release_dates --company 128   # one company

Only reads, unless --apply, which writes ReleaseDateFlag rows and nothing
else: no release date is changed here (core/release_date_flags.py). The
flags are read and settled in the Django admin, "Release date flags".
"""
from collections import Counter

from django.core.management.base import BaseCommand
from django.db.models import Q

from core.models import NewsRelease
from core.release_date_flags import scan


class Command(BaseCommand):
    help = "List (or, with --apply, flag) releases whose stored year and dateline year differ."

    def add_arguments(self, parser):
        parser.add_argument('--company', type=int, action='append', default=[])
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **opts):
        qs = (NewsRelease.objects.exclude(Q(full_text__isnull=True) | Q(full_text=''))
              .select_related('company').only('id', 'company_id', 'company__name', 'title', 'url',
                                              'release_date', 'full_text'))
        if opts['company']:
            qs = qs.filter(company_id__in=opts['company'])
        out = scan(qs.iterator(chunk_size=500), apply=opts['apply'])
        found = out['found']
        by_company = Counter(r.company.name for r, _d, _a in found)
        self.stdout.write(f"{len(found)} releases whose stored year and dateline year differ, at "
                          f"{len(by_company)} companies; already flagged {out['already_flagged']}; "
                          f"{'flagged now ' + str(out['flagged']) if opts['apply'] else 'dry run, nothing written'}")
        self.stdout.write('  by company: ' + ', '.join(f'{n} {c}' for n, c in by_company.most_common(15)))
        for r, dateline, at_address in found[:60]:
            self.stdout.write(f"  {r.id:6} {r.company.name[:24]:24} stored {r.release_date} dateline {dateline}"
                              f"{' address ' + str(at_address) if at_address else ''} | {r.title[:70]}")
