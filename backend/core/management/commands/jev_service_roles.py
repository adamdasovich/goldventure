"""
Put existing service mentions to Jev (core.service_mentions.jev_role_probability)
and keep its probability on the row (ServiceMention.jev_role_p). New mentions
are asked when they are saved; this is for the rows saved before 2026-12-08.

    manage.py jev_service_roles                    # dry run: counts
    manage.py jev_service_roles --apply            # pending 0.6 rows: ask, keep p,
                                                   # confirm >= 0.92, reject < 0.1
    manage.py jev_service_roles --confirmed --apply
                                                   # confirmed rows: ask and keep p
                                                   # only; those under 0.1 are listed
                                                   # for a person, never changed

A status change is backed up first (data_backups/jev_service_roles-*.json,
id and status before); the undo is setting them back.
"""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from django.core.management.base import BaseCommand
from django.utils import timezone

from core import jev
from core.models.services import ServiceMention
from core.service_mentions import jev_role_probability, jev_role_status, mention_window

from ._release_backup import default_backup_dir


class Command(BaseCommand):
    help = 'Ask Jev about existing service mentions (dry run by default)'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--confirmed', action='store_true',
                            help='Confirmed rows instead of the pending queue: keep p, list doubtful ones')
        parser.add_argument('--limit', type=int, default=None)
        parser.add_argument('--threads', type=int, default=4)

    def handle(self, *args, **opts):
        if opts['confirmed']:
            qs = ServiceMention.objects.filter(status='confirmed', source='release')
        else:
            qs = ServiceMention.objects.filter(status='pending', source='release',
                                               confidence__lt=ServiceMention.CONFIRM_THRESHOLD)
        qs = qs.filter(jev_role_p__isnull=True, news_release__isnull=False).order_by('id')
        rows = list(qs.select_related('provider', 'company', 'news_release')[:opts['limit']] if opts['limit']
                    else qs.select_related('provider', 'company', 'news_release'))
        self.stdout.write(f"{len(rows)} {'confirmed' if opts['confirmed'] else 'pending 0.6'} mention(s) not yet "
                          f"asked; about US${len(rows) * 700 * 0.042 / 1e6:.3f}.")
        if not opts['apply'] or not rows:
            if not opts['apply']:
                self.stdout.write('Dry run. Re-run with --apply to ask.')
            return
        if not jev.is_enabled():
            self.stderr.write('Jev is not configured; nothing asked.')
            return
        inputs = {m.id: (jev.company_label(m.company), m.provider.name, m.role,
                         mention_window(m.news_release.full_text or '', m.evidence)) for m in rows}
        t0 = time.monotonic()
        with ThreadPoolExecutor(max_workers=max(1, opts['threads'])) as pool:
            answers = dict(zip(inputs, pool.map(lambda k: jev_role_probability(*inputs[k]), inputs)))
        changes, doubtful, asked = [], [], 0
        for m in rows:
            p = answers.get(m.id)
            if p is None:
                continue
            asked += 1
            ServiceMention.objects.filter(pk=m.pk, jev_role_p__isnull=True).update(jev_role_p=round(p, 4))
            if opts['confirmed']:
                if p < 0.1:
                    doubtful.append((m, p))
                continue
            status = jev_role_status(p, m.confidence, trusted=False)
            if status in ('confirmed', 'rejected'):
                changes.append((m, status, p))
        if changes:
            path = default_backup_dir() / f'jev_service_roles-{datetime.now():%Y%m%d-%H%M%S}.json'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({'restore': "set each id's status back to 'pending', reviewed_at null",
                                        'rows': [{'id': m.id, 'status': m.status, 'to': s, 'p': p}
                                                 for m, s, p in changes]}))
            now = timezone.now()
            for m, status, p in changes:
                ServiceMention.objects.filter(pk=m.pk, status='pending').update(status=status, reviewed_at=now)
            self.stdout.write(f'Backup: {path}')
        tally = {s: sum(1 for _m, x, _p in changes if x == s) for s in ('confirmed', 'rejected')}
        self.stdout.write(f'{asked} asked in {time.monotonic() - t0:.0f} s; {tally}.')
        for m, status, p in changes:
            self.stdout.write(f'  {status:<9} {p:.2f} {m.role:<14} {m.provider.name[:24]:<24} '
                              f'{m.company.name[:20]:<20} | {(m.evidence or "")[:90]}')
        if doubtful:
            self.stdout.write(f'\n{len(doubtful)} confirmed mention(s) Jev reads as not that work (p < 0.1), '
                              'for a person (/admin/service-providers):')
            for m, p in doubtful:
                self.stdout.write(f'  #{m.id} {p:.2f} {m.role:<14} {m.provider.name[:24]:<24} '
                                  f'{m.company.name[:20]:<20} | {(m.evidence or "")[:90]}')
