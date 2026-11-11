"""
Find service companies and dealers named in stored releases and financings.

    python manage.py extract_service_mentions                    # dry run, 12 months, every firm
    python manage.py extract_service_mentions --provider 7       # one firm
    python manage.py extract_service_mentions --company 432 --days 730
    python manage.py extract_service_mentions --apply

Regex only (core/service_mentions.py), no model calls, no cost. A dry run
counts what would be written, by firm and role; --apply writes
ServiceMention rows (a rejected one is never revived).
"""

from django.core.management.base import BaseCommand

from core.models.services import ServiceProvider
from core.service_mentions import extract


class Command(BaseCommand):
    help = 'Extract service-company and dealer mentions from stored releases (dry run by default)'

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=365)
        parser.add_argument('--company', type=int, default=None)
        parser.add_argument('--provider', type=int, action='append', default=None,
                            help='Firm id; repeat for several')
        parser.add_argument('--apply', action='store_true', help='Write mentions (default: dry run)')
        parser.add_argument('--reclassify', action='store_true',
                            help='Re-read stored mentions with the current role rules and move changed roles')

    def handle(self, *args, **opts):
        if opts['reclassify']:
            from core.service_mentions import reclassify
            r = reclassify(provider_ids=opts['provider'], apply=opts['apply'])
            names = dict(ServiceProvider.objects.values_list('id', 'name'))
            self.stdout.write(f"{r['releases']:,} releases with stored mentions re-read")
            for (pid, old, new), n in sorted(r['moved'].items(), key=lambda kv: -kv[1]):
                self.stdout.write(f'  {n:5}  {names.get(pid, pid)}: {old} -> {new}')
            if opts['apply']:
                self.stdout.write(self.style.SUCCESS(f"Deleted {r['deleted']} wrong-role rows, wrote {r['created']}."))
            else:
                self.stdout.write('Dry run. Re-run with --apply to write.')
            if r['deleted'] or r['created']:
                from core.service_directory import bump_cache
                bump_cache()
            return
        s = extract(days=opts['days'], company_id=opts['company'], provider_ids=opts['provider'],
                    apply=opts['apply'])
        names = dict(ServiceProvider.objects.filter(id__in=list(s['by_provider'])).values_list('id', 'name'))
        self.stdout.write(f"{s['patterns']} aliases over {s['releases']:,} releases and "
                          f"{s['financings']} financings: {s['found']:,} mentions")
        rows = sorted(s['by_provider'].items(), key=lambda kv: -sum(kv[1].values()))
        for pid, roles in rows:
            detail = ', '.join(f'{r} {n}' for r, n in sorted(roles.items(), key=lambda kv: -kv[1]))
            self.stdout.write(f'  {sum(roles.values()):5}  {names.get(pid, pid)}: {detail}')
        if opts['apply']:
            self.stdout.write(self.style.SUCCESS(f"Wrote {s['created']} new, updated {s['updated']}."))
        else:
            self.stdout.write('Dry run. Re-run with --apply to write.')
