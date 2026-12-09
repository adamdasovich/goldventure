"""
Ask Jev the further per-release questions (core/release_signals.py) for
releases stored before they existed, or answered under another VERSION, and
write the answers to NewsRelease.jev_signals. Nothing else is written.

New releases get these answers in the one call made at creation (and the
nightly catch-up for a release Jev missed); this is for the history and for
a wording change (bump release_signals.VERSION, then run it again).

A dry run (the default) counts the rows and estimates the cost; --apply
asks and writes. Each call carries only these questions over the same
{company, headline} state, about 1,990 input tokens (2026-12-08 replay:
4,866 calls, 9.7M tokens, US$0.41, 152 s with four threads).

    manage.py jev_signals_backfill                      # dry run, every row due
    manage.py jev_signals_backfill --shown-only         # rows the public lists show
    manage.py jev_signals_backfill --apply --limit 500
    manage.py jev_signals_backfill --apply --ids 123,456

Undo: the ids written are saved in data_backups (jev_signals_backfill-*.json);
set jev_signals back to null for them.
"""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from django.core.management.base import BaseCommand
from django.db.models import Q

from core import jev, release_signals
from core.models import NewsRelease

from ._release_backup import default_backup_dir

PRICE_PER_MTOK = 0.042
EST_TOKENS = 1990


def _due() -> Q:
    """No answer (an empty column: filter(jev_signals=None) would match a
    JSON null, not SQL NULL), or one of another version."""
    return Q(jev_signals__isnull=True) | (Q(jev_signals__isnull=False) & ~Q(jev_signals__v=release_signals.VERSION))


class Command(BaseCommand):
    help = "Ask Jev the further per-release questions for releases that have no answer (dry run by default)"

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Ask and write; without it, count only')
        parser.add_argument('--limit', type=int, default=None)
        parser.add_argument('--ids', type=str, default='', help='Comma-separated release ids')
        parser.add_argument('--shown-only', action='store_true',
                            help='Only rows the public lists show (NewsRelease.shown_q)')
        parser.add_argument('--threads', type=int, default=4)
        parser.add_argument('--time-budget', type=float, default=None, help='Seconds; stop asking after')

    def _queryset(self, opts):
        qs = (NewsRelease.objects.exclude(title='')
              .filter(_due()))
        if opts['ids']:
            qs = qs.filter(id__in=[int(x) for x in opts['ids'].split(',') if x.strip()])
        if opts['shown_only']:
            qs = qs.filter(NewsRelease.shown_q())
        return qs.order_by('-release_date', '-id')

    def handle(self, *args, **opts):
        qs = self._queryset(opts)
        ids = list(qs.values_list('id', flat=True)[:opts['limit']] if opts['limit'] else qs.values_list('id', flat=True))
        est = len(ids) * EST_TOKENS * PRICE_PER_MTOK / 1e6
        self.stdout.write(f'{len(ids)} release(s) without answers under version {release_signals.VERSION}; '
                          f'about US${est:.2f} and {len(ids) * 0.13 / max(opts["threads"], 1) / 60:.0f} min '
                          f'with {opts["threads"]} threads.')
        if not opts['apply'] or not ids:
            if not opts['apply']:
                self.stdout.write('Dry run. Re-run with --apply to ask and write.')
            return
        if not jev.is_enabled():
            self.stderr.write('Jev is not configured (TYPESAFE_API_KEY / JEV_ENABLED); nothing asked.')
            return

        rows = {r['id']: r for r in NewsRelease.objects.filter(id__in=ids).values('id', 'title', 'company__name', 'company__former_names')}
        t0 = time.monotonic()
        written, failed, tokens = [], 0, 0

        def ask(rid):
            if opts['time_budget'] and time.monotonic() - t0 >= opts['time_budget']:
                return rid, None, 0, 'budget'
            if jev.breaker_open():
                return rid, None, 0, 'breaker'
            r = rows[rid]
            state = {'company': jev.label_of(r['company__name'], r['company__former_names'] or '') or 'the company', 'headline': r['title'].strip()}
            resp = jev.ask(state, release_signals.questions(), purpose='signals_backfill')
            if resp is None:
                return rid, None, 0, 'failed'
            return rid, release_signals.parse(resp), int(getattr(resp.usage, 'input_tokens', 0) or 0), ''

        stopped = ''
        with ThreadPoolExecutor(max_workers=max(1, opts['threads'])) as pool:
            batch = []
            for n, (rid, signals, used, why) in enumerate(pool.map(ask, ids), 1):
                tokens += used
                if why in ('budget', 'breaker'):
                    stopped = stopped or why
                    continue
                if signals is None:
                    failed += 1
                    continue
                batch.append((rid, signals))
                if len(batch) >= 200:
                    written += self._write(batch)
                    batch = []
                if n % 1000 == 0:
                    self.stdout.write(f'  {n}/{len(ids)} asked, {len(written)} written, {failed} failed, '
                                      f'{tokens} tokens, {time.monotonic() - t0:.0f} s')
            written += self._write(batch)

        path = default_backup_dir() / f'jev_signals_backfill-{datetime.now():%Y%m%d-%H%M%S}.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({'command': 'jev_signals_backfill', 'version': release_signals.VERSION,
                                    'restore': 'set jev_signals to null for these ids', 'ids': written}))
        self.stdout.write(f'{len(written)} written, {failed} failed'
                          + (f', stopped ({stopped})' if stopped else '')
                          + f'; {tokens} input tokens (US${tokens * PRICE_PER_MTOK / 1e6:.3f}), '
                            f'{time.monotonic() - t0:.0f} s. Ids saved in {path}.')

    def _write(self, batch) -> list:
        """Each row only while it still has no answer of this version."""
        done = []
        for rid, signals in batch:
            n = (NewsRelease.objects.filter(pk=rid)
                 .filter(_due())
                 .update(jev_signals=signals))
            if n:
                done.append(rid)
        return done
