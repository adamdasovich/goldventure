"""The JMI's year in review (core/index_year_review.py): build, store, publish.

    python manage.py index_year_review --year 2026                   # print every figure, write nothing
    python manage.py index_year_review --year 2026 --checks F.json   # and write the checks to a file
    python manage.py index_year_review --year 2026 --through 2026-12-29 --apply   # store the snapshot
    python manage.py index_year_review --year 2026 --publish         # the page goes public (owner's call)
    python manage.py index_year_review --year 2026 --unpublish

A dry run is the default. --apply stores the snapshot /indexes/<year> shows,
noindex and unlinked until --publish; it refuses to replace a published
snapshot without --force. --publish and --unpublish change only the switch
(no figures are rebuilt). Each write drops the page's cached copy on both
frontend instances (core/frontend_cache.py).
"""
import json
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core import frontend_cache
from core.index_year_review import build
from core.models import IndexYearReview


def _pct(v):
    return '-' if v is None else f"{v * 100:+.1f}%"


class Command(BaseCommand):
    help = "Build (dry run), store (--apply) or publish (--publish) the JMI's year in review."

    def add_arguments(self, parser):
        parser.add_argument('--year', type=int, required=True)
        parser.add_argument('--through', help='last close covered, YYYY-MM-DD (default: the latest in the year)')
        parser.add_argument('--apply', action='store_true', help='store the snapshot (default is a dry run)')
        parser.add_argument('--force', action='store_true', help='replace a published snapshot')
        parser.add_argument('--checks', help='write the checks as JSON to this file')
        switch = parser.add_mutually_exclusive_group()
        switch.add_argument('--publish', action='store_true', help='make the stored page public')
        switch.add_argument('--unpublish', action='store_true', help='take the page back to a draft')

    def handle(self, *args, **opts):
        year = opts['year']
        if opts['publish'] or opts['unpublish']:
            return self._switch(year, publish=opts['publish'])

        through = None
        if opts['through']:
            try:
                through = date.fromisoformat(opts['through'])
            except ValueError:
                raise CommandError('--through must be YYYY-MM-DD')
        try:
            snapshot, checks = build(year, through)
        except ValueError as exc:
            raise CommandError(str(exc))
        self._print(snapshot, checks)
        if opts['checks']:
            with open(opts['checks'], 'w', encoding='utf-8') as fh:
                json.dump({'snapshot': snapshot, 'checks': checks}, fh, indent=1, ensure_ascii=False, default=str)
            self.stdout.write(f"checks written to {opts['checks']}")
        if not opts['apply']:
            self.stdout.write('dry run; add --apply to store it')
            return

        row = IndexYearReview.objects.filter(year=year).first()
        if row and row.is_published and not opts['force']:
            raise CommandError('the published snapshot would be replaced; add --force')
        row = row or IndexYearReview(year=year)
        row.through = date.fromisoformat(snapshot['through'])
        row.snapshot = snapshot
        row.checks = checks
        row.generated_at = timezone.now()
        row.save()
        self.stdout.write(self.style.SUCCESS(
            f"stored: {row} ({'published' if row.is_published else 'draft: noindex, unlinked'})"))
        self._revalidate(year)

    def _switch(self, year: int, publish: bool):
        row = IndexYearReview.objects.filter(year=year).first()
        if row is None:
            raise CommandError(f'no snapshot for {year}; build it with --apply first')
        row.is_published = publish
        row.published_at = timezone.now() if publish else None
        row.save(update_fields=['is_published', 'published_at', 'updated_at'])
        self.stdout.write(self.style.SUCCESS(f"{row}: {'published' if publish else 'back to a draft'}"))
        self._revalidate(year)

    def _revalidate(self, year: int):
        result = frontend_cache.revalidate([f'/indexes/{year}', '/indexes', '/sitemap.xml',
                                            '/sitemaps/sitemap/indexes.xml'])
        self.stdout.write(f"frontend cache: {'dropped on both instances' if result['ok'] else result}")

    def _print(self, s: dict, checks: dict):
        w = self.stdout.write
        w(f"JMI {s['year']} in review, through {s['through']}")
        w('\n== levels (change live since its live_from; base to live_from reconstructed)')
        for r, c in zip(s['levels'], checks['levels']):
            w(f"  {r['code']}: base {r['base'] and r['base']['level']} on {r['base_date']}, "
              f"live {r['live'] and (r['live']['date'], r['live']['level'])}, "
              f"end {r['end']['date']} {r['end']['level']} ({r['end']['status']}), "
              f"live {_pct(r['change_live'])}, reconstructed {_pct(r['change_reconstructed'])}, "
              f"low {r['low'] and (r['low']['date'], r['low']['level'])}, "
              f"high {r['high'] and (r['high']['date'], r['high']['level'])}, "
              f"{r['members']} members{' (equal-weighted)' if r['equal_weighted'] else ''}")
            w(f"    read again: {c}")
        m = s['contributors']
        w('\n== what moved the master since it went live')
        if m:
            w(f"  {m['from']} to {m['to']}: {m['level_from']} -> {m['level_to']}, change {m['change_points']} "
              f"points, members explain {m['explained_points']}; held left out {m['held_left_out']}")
            for k in ('up', 'down'):
                for i in m[k]:
                    w(f"  {k:4} {i['ticker'] or '-':6} {i['points']:+.2f}  price {_pct(i['price_change'])}  {i['name']}")
        f = s['financings']
        fc = checks['financings']
        w(f"\n== financings closed {f['from']} to {f['to']}")
        w(f"  equity {f['equity']['rounds']} rounds C${f['equity']['amount']:,.0f} at {f['equity']['companies']} "
          f"companies; other kinds {f['other']['rounds']} rounds C${f['other']['amount']:,.0f}")
        for t in f['other_types']:
            w(f"    {t['label']}: {t['rounds']} C${t['amount']:,.0f}")
        for r in f['by_metal']:
            w(f"  {r['label']:24} equity {r['equity_rounds']:4} C${r['equity_amount']:>16,.0f} "
              f"{r['equity_companies']:4} cos | other {r['other_rounds']:3} C${r['other_amount']:>16,.0f}")
        w(f"  sql all {fc['sql_all']} / grouped {fc['grouped_all']}")
        w(f"  sql equity {fc['sql_equity']} / grouped {fc['grouped_equity']}")
        w(f"  left out: {fc['left_out']}")
        w('  largest rows:')
        for r in fc['largest']:
            w(f"    #{r['id']} {r['ticker'] or '-':6} {r['type']:18} C${r['amount']:>16,.0f} closed {r['closed']} "
              f"{r['metal']} {r['company']} {r['release']}")
        rp = s['reports']
        rc = checks['reports']
        w(f"\n== technical reports dated {rp['from']} to {rp['to']}")
        w(f"  {rp['reports']} at {rp['companies']} companies, {rp['by_type']}; undated on file {rp['undated_on_file']}; "
          f"sql count {rc['sql_count']}, copies counted once {len(rc['copies_counted_once'])}")
        for r in rp['by_metal']:
            w(f"  {r['label']:24} {r['reports']:4} reports {r['companies']:4} companies")
        w(f"  copies counted once: {rc['copies_counted_once']}")
        w(f"  same company, same date, counted apart: {rc['same_company_same_date_counted_apart']}")
