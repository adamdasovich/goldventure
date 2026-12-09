"""
Re-classify stored press releases with Jev: the historical backfill for
roadmap c01 (board item b10).

Every release the scrapers create from 2026-09-29 gets one Jev call at
creation (core/release_type_decisions.py). The 18,570 rows stored before then
carry whatever type the keyword rules gave them when they were scraped: on
production 28 of 80 random recent rows differ from today's keyword
classifier. That includes the company-name collision that typed all 27
Discovery Silver and 12 of 12 King Copper Discovery releases drill_results,
which still ranks both at 100% drill results on the public signal page.

Each row is sent exactly the c01 call (release_type_decisions.assess:
headline and company name, five questions), and the command stores what c01
would have stored at creation:

    Jev's type, when its confidence clears JEV['RELEASE_TYPE_MIN_CONFIDENCE']
        release_type_source='jev'
    otherwise today's keyword type (classify_release_type with the name)
        release_type_source='keywords'
    is_material from the type and Jev's reports_result (decide())
    Jev's own answer in the jev_* columns either way

No NewsReleaseFlag is created: flags cover the last 7/90 days, and these
releases are history. Since 2026-12-08 the three financing answers of a
fresh call are written (--apply) onto the release's flag when the flag has
none: a flag raised while Jev was down otherwise kept no jev_* values until
jev_backfill_flags was run by hand.

    manage.py jev_release_type_backfill --limit 200                 # dry run, 200 rows
    manage.py jev_release_type_backfill --max-calls 20000           # dry run, every row
    manage.py jev_release_type_backfill --apply --max-calls 20000   # write

How it stays safe:
  * Dry run by default; --apply writes.
  * Rows that already have a release_type_source are skipped unless --force,
    except a 'keywords' row with no Jev answer (jev_release_type blank),
    which the pre-2026-09-29 code stored when Jev never answered.
    'crawler' rows are never retyped, because in c01 the crawler's own type
    wins. A 'manual' row (a hand edit in the admin) is never selected, not
    even by --force or --ids.
  * --ids 1,2,3 names the rows to re-ask whatever their source ('manual'
    aside): what resync_company_releases and repair_release_titles_dates
    print after they retitle a classified row.
  * --time-budget SECONDS stops asking between calls once that much time has
    passed, writes the batch it has, and reports how many rows are left for
    the next run (0 = no budget). The nightly catch-up passes 1500 s, under
    its 1740 s soft time limit; the soft limit itself still writes the batch
    in flight before it propagates.
  * --apply writes data_backups/jev_release_type_backfill-<timestamp>.json
    before each batch goes to the database: every changed row, with its old
    and new values. Each batch is one transaction, and each UPDATE applies
    only if the row still holds the values that were read.
  * Jev unavailable (no key, JEV_ENABLED=false, or the circuit breaker opens
    after three consecutive failures): the command writes the rows it had
    already decided and stops, printing where to resume. A single failed
    call leaves its row untouched for the next run.
  * Resumable. An --apply run skips the rows it has already written. Every
    Jev answer is appended to data_backups/jev_release_type_backfill-
    answers.jsonl, and a later run reuses it while the title, company name
    and question text are unchanged. A dry run followed by --apply therefore
    pays for one pass, and --apply writes exactly what the dry run showed.
    --after-id N restarts after row N.
  * --max-calls (default 500) refuses a run that needs more new calls, and
    the refusal prints the cost and runtime.

Cost and runtime, measured on production 2026-09-29 over 228 calls with
this wording: mean 0.161 s per call, mean 1,872 input tokens at $0.042 per
million. All 18,570 rows are therefore about $1.46 and about 55 minutes
serial with the database work. A second pass from the answer cache makes no
calls and takes a few minutes.

Baseline shift: once a row has a release_type_source, the signal page
(core/views/market_quality.py) stops counting it as hard news when it is not
material. The summary prints the 90- and 365-day hard-news and financing
shares of the processed rows before and after.
"""
import argparse
import hashlib
import json
import os
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core import financing_decisions, jev, release_signals
from core import release_type_decisions as rtd
from core.models import NewsRelease
from core.news_classification import classify_release_type

from ._release_backup import default_backup_dir

COMMAND = 'jev_release_type_backfill'
ANSWERS_FILE = f'{COMMAND}-answers.jsonl'
FIELDS = ('release_type', 'is_material', 'release_type_source', 'jev_release_type',
          'jev_release_type_confidence', 'jev_reports_result', 'jev_management_change', 'jev_model')
PRICE_PER_MTOK = 0.042
EST_TOKENS = 1872       # mean input tokens per call, 228 production calls, 2026-09-29
EST_SECONDS = 0.18      # per row: 0.161 s mean call plus the database work


def question_fingerprint() -> str:
    """Changes whenever any question text of the combined call changes."""
    text = json.dumps([
        rtd.RELEASE_TYPE_INSTRUCTIONS, rtd.RELEASE_TYPES, rtd.REPORTS_RESULT_INSTRUCTIONS,
        rtd.MANAGEMENT_CHANGE_INSTRUCTIONS,
        financing_decisions.IS_FINANCING_INSTRUCTIONS, financing_decisions.FINANCING_TYPE_INSTRUCTIONS,
        financing_decisions.FINANCING_TYPES, financing_decisions.FINANCING_STAGE_INSTRUCTIONS,
        financing_decisions.FINANCING_STAGES, getattr(settings, 'JEV', {}).get('MODEL', 'jev-latest'),
        # The further questions ride the same call (2026-12-08); a cached
        # answer from before them carries no signals.
        release_signals.CHOICES, release_signals.IDENTITY_QUESTIONS, release_signals.VERSION,
    ], sort_keys=True)
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:16]


def answer_key(title: str, company: str, fingerprint: str) -> str:
    return hashlib.sha1(json.dumps([title, company, fingerprint]).encode('utf-8')).hexdigest()


class AnswerCache:
    """Jev's release-type answers by (row id, answer_key), one JSON line each."""

    def __init__(self, path):
        self.path = Path(path) if path else None
        self.entries = {}
        self._fh = None
        if self.path and self.path.exists():
            with open(self.path, encoding='utf-8') as fh:
                for line in fh:
                    try:
                        e = json.loads(line)
                        self.entries[(e['id'], e['key'])] = e
                    except (ValueError, KeyError, TypeError):
                        continue   # a line cut short when a run was killed

    def get(self, row_id, key):
        e = self.entries.get((row_id, key))
        if e is None:
            return None
        return rtd.ReleaseAssessment(model=e['model'], input_tokens=0, release_type=e['release_type'],
                                     confidence=e['confidence'], reports_result=e['reports_result'],
                                     management_change=e.get('management_change'),
                                     signals=e.get('signals'))

    def put(self, row_id, key, a):
        e = {'id': row_id, 'key': key, 'model': a.model, 'release_type': a.release_type,
             'confidence': a.confidence, 'reports_result': a.reports_result,
             'management_change': a.management_change, 'signals': a.signals,
             'input_tokens': a.input_tokens, 'asked_at': timezone.now().isoformat()}
        self.entries[(row_id, key)] = e
        if self.path is None:
            return
        if self._fh is None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(self.path, 'a', encoding='utf-8')
        self._fh.write(json.dumps(e) + '\n')
        self._fh.flush()

    def close(self):
        if self._fh is not None:
            self._fh.close()
            self._fh = None


def _counts_as_hard(release_type, is_material, source) -> bool:
    """The signal page's rule (core/views/market_quality.signal_to_noise)."""
    return release_type in rtd.RESULT_RELEASE_TYPES and not (is_material is False and source != '')


def parse_ids(value) -> list:
    """--ids as a list of ints, from the command line ('1,2') or call_command (a list)."""
    if not value:
        return []
    if isinstance(value, str):
        value = value.split(',')
    try:
        return sorted({int(str(v).strip()) for v in value if str(v).strip()})
    except ValueError:
        raise CommandError(f'--ids must be a comma-separated list of row ids, not {value!r}')


class Command(BaseCommand):
    help = "Re-classify stored releases with Jev, as c01 does for new ones (dry run unless --apply)"

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write changes (default: dry run)')
        parser.add_argument('--since', type=date.fromisoformat, default=None,
                            help='Only releases dated on/after YYYY-MM-DD')
        parser.add_argument('--company-id', type=int, default=None)
        parser.add_argument('--created-within-days', type=int, default=None,
                            help='Only releases stored in the last N days (the nightly catch-up uses 14)')
        parser.add_argument('--limit', type=int, default=None, help='At most this many rows')
        parser.add_argument('--batch', type=int, default=200,
                            help='Rows per batch; with --apply each batch is backed up, then written '
                                 'in one transaction (default 200)')
        parser.add_argument('--force', action='store_true',
                            help="Also re-ask rows that already have a release_type_source "
                                 "('crawler' rows are never retyped)")
        parser.add_argument('--after-id', type=int, default=0, help='Resume: only rows with a higher id')
        parser.add_argument('--ids', default=None,
                            help="Comma-separated row ids to re-ask whatever their source "
                                 "('manual' rows are still skipped)")
        parser.add_argument('--time-budget', type=float, default=0.0, dest='time_budget',
                            help='Stop asking after this many seconds, write the batch in hand and '
                                 'report the rows left (0 = no budget)')
        parser.add_argument('--max-calls', type=int, default=500,
                            help='Refuse a run that needs more new Jev calls than this (default 500)')
        parser.add_argument('--no-cache', action='store_true',
                            help='Ask Jev for every row; do not read or add to the answer cache')
        parser.add_argument('--samples', type=int, default=3, help='Example titles per type change')
        parser.add_argument('--backup-dir', default=None, help=argparse.SUPPRESS)

    # ------------------------------------------------------------------ rows

    def _queryset(self, opts):
        # A hand edit ('manual') is final: no selection reaches it (B8).
        qs = NewsRelease.objects.exclude(title='').exclude(release_type_source='manual')
        ids = parse_ids(opts.get('ids'))
        if ids:
            # Named rows, whatever their source: the retry hint of resync and
            # repair prints exactly the rows they retitled (A7).
            qs = qs.filter(id__in=ids)
        elif opts['force']:
            qs = qs.exclude(release_type_source='crawler')
        else:
            # Also 'keywords' rows with no Jev answer: before the 2026-09-29
            # fix, decide() stored 'keywords' when Jev never answered, so
            # such a row looks classified but no model has seen it. None on
            # production that day; this keeps the backfill and the nightly
            # catch-up from skipping any written before the fix deployed
            # (code review 2, finding 1).
            qs = qs.filter(Q(release_type_source='')
                           | Q(release_type_source='keywords', jev_release_type=''))
        if opts['since']:
            qs = qs.filter(release_date__gte=opts['since'])
        if opts['company_id']:
            qs = qs.filter(company_id=opts['company_id'])
        if opts.get('created_within_days') is not None:
            qs = qs.filter(created_at__gte=timezone.now() - timedelta(days=opts['created_within_days']))
        if opts['after_id']:
            qs = qs.filter(id__gt=opts['after_id'])
        return qs

    # ------------------------------------------------------------------ run

    def handle(self, *args, **opts):
        if opts['batch'] < 1:
            raise CommandError('--batch must be at least 1')
        if float(opts.get('time_budget') or 0) < 0:
            raise CommandError('--time-budget must be 0 (none) or a number of seconds')
        opts['ids'] = parse_ids(opts.get('ids'))
        backup_dir = Path(opts['backup_dir']) if opts['backup_dir'] else default_backup_dir()
        cache = AnswerCache(None if opts['no_cache'] else backup_dir / ANSWERS_FILE)
        fingerprint = question_fingerprint()
        min_conf, rr_cut = rtd.thresholds()

        # The plan: which rows, and how many need a new call.
        meta = [(i, t, jev.label_of(n or '', f or '')) for i, t, n, f in self._queryset(opts).order_by('id')
                .values_list('id', 'title', 'company__name', 'company__former_names')]
        if opts['limit'] is not None:
            meta = meta[:max(opts['limit'], 0)]
        ids = [m[0] for m in meta]
        need = sum(1 for i, t, c in meta if cache.get(i, answer_key(t, c or '', fingerprint)) is None)
        cost = need * EST_TOKENS * PRICE_PER_MTOK / 1e6
        seconds = need * EST_SECONDS + (len(ids) - need) * 0.01
        estimate = f'~${cost:.2f}' if cost >= 1 else f'~${cost:.4f}'
        estimate += f', ~{seconds / 60:.0f} min' if seconds >= 120 else f', ~{seconds:.0f} s'
        which = (f" (--ids: {len(opts['ids'])} rows named, whatever their source)" if opts['ids']
                 else ' (--force: rows already classified included)' if opts['force']
                 else ' (not yet classified)')
        self.stdout.write(
            f"{'APPLY' if opts['apply'] else 'Dry run'}: {len(ids)} releases selected{which}; "
            f"{len(ids) - need} answers cached, {need} new Jev calls needed "
            f"({estimate}). Gate {min_conf:.2f}, reports_result {rr_cut:.2f}; questions {fingerprint}.")
        if not ids:
            self.stdout.write('Nothing to do.')
            return
        if need > opts['max_calls']:
            raise CommandError(f'{need} new Jev calls needed ({estimate}) but '
                               f'--max-calls is {opts["max_calls"]}. Re-run with --max-calls {need}, or narrow '
                               f'the run with --limit / --since / --company-id.')
        if need and not jev.is_enabled():
            raise CommandError(f'Jev is not configured (TYPESAFE_API_KEY missing or JEV_ENABLED=false) and '
                               f'{need} rows have no cached answer. Nothing was changed.')

        run = _Run(self, opts, cache, fingerprint, backup_dir)
        try:
            run.go(ids)
        finally:
            cache.close()
        run.report()


class _Run:
    """One pass over the selected ids, batch by batch."""

    def __init__(self, cmd, opts, cache, fingerprint, backup_dir):
        self.cmd, self.opts, self.cache, self.fp = cmd, opts, cache, fingerprint
        self.out = cmd.stdout.write
        self.backup_dir = backup_dir
        self.backup_path = None
        self.backup_rows = []
        self.stats = Counter()
        self.before_types, self.after_types = Counter(), Counter()
        self.transitions = Counter()
        self.samples = defaultdict(list)
        self.conf = Counter()
        self.public = Counter()
        self.stopped = ''
        self.rows_left = 0          # selected rows not reached when the run stopped early
        self.soft_limit = None      # SoftTimeLimitExceeded caught mid-batch, re-raised after the write
        self.time_budget = float(opts.get('time_budget') or 0)
        self.last_id = opts['after_id'] or 0
        self.tokens = 0
        self.call_seconds = 0.0
        self.t0 = time.monotonic()
        today = timezone.localtime().date()
        self.windows = {'90d': today - timedelta(days=90), '365d': today - timedelta(days=365)}

    def go(self, ids):
        batch = self.opts['batch']
        n_batches = (len(ids) + batch - 1) // batch
        for b, start in enumerate(range(0, len(ids), batch), 1):
            chunk = ids[start:start + batch]
            decided, unreached = self._decide_batch(chunk)
            written = raced = 0
            if self.opts['apply'] and decided:
                self._backup(decided)
                written, raced = self._write(decided)
                self.stats['written'] += written
                self.stats['changed_underneath'] += raced
            done = self.stats['asked'] + self.stats['cached']
            rate = self.call_seconds / self.stats['asked'] if self.stats['asked'] else 0.0
            left = len(ids) - (start + len(chunk))
            self.out(f'  batch {b}/{n_batches} ids {chunk[0]}-{chunk[-1]}: {done} rows so far '
                     f'({self.stats["asked"]} asked, {self.stats["cached"]} cached, {self.stats["failed"]} failed); '
                     f'{len(decided)} to change in this batch'
                     + (f', {written} written' + (f', {raced} changed underneath' if raced else '')
                        if self.opts['apply'] else '')
                     + (f'; {rate:.2f} s/call, ~{left * max(rate, 0.01) / 60:.0f} min left' if left else ''))
            if self.stopped:
                self.rows_left = left + unreached
                if self.soft_limit is not None:
                    # The batch in hand is written; the limit belongs to the task.
                    raise self.soft_limit
                break

    def _decide_batch(self, chunk):
        """
        Answers for one batch: ([(row, old values, new values)] that differ,
        rows of the batch not reached because the run stopped).
        """
        rows = list(self.cmd._queryset(self.opts).filter(id__in=chunk).select_related('company')
                    .only('id', 'title', 'release_date', 'company__name', 'company__former_names', *FIELDS).order_by('id'))
        decided = []
        unreached = i = 0
        try:
            for i, r in enumerate(rows):
                company = jev.company_label(r.company) if r.company_id else ''
                key = answer_key(r.title, company, self.fp)
                a = self.cache.get(r.id, key)
                if a is not None:
                    self.stats['cached'] += 1
                else:
                    if not jev.is_enabled() or jev.breaker_open():
                        self.stopped = ('Jev became unavailable (disabled, or its circuit breaker is open '
                                        f'after {jev.BREAKER_FAILURES} consecutive failures)')
                        unreached = len(rows) - i
                        break
                    if self.time_budget and time.monotonic() - self.t0 >= self.time_budget:
                        # Checked between calls only, so a slow API ends the
                        # run here and never at the task's soft limit (E3).
                        self.stopped = (f'time budget ({self.time_budget:.0f} s) spent after '
                                        f'{self.stats["asked"]} calls')
                        unreached = len(rows) - i
                        break
                    t = time.monotonic()
                    a = rtd.assess(r.title, company)
                    self.call_seconds += time.monotonic() - t
                    self.stats['asked'] += 1
                    if a is None:
                        # One failure leaves the row as it is for the next run;
                        # three in a row open the breaker and end this one.
                        self.stats['failed'] += 1
                        if jev.breaker_open():
                            self.stopped = (f'Jev circuit breaker opened after {jev.BREAKER_FAILURES} '
                                            'consecutive failed calls')
                            unreached = len(rows) - i - 1
                            break
                        continue
                    self.tokens += a.input_tokens
                    self._flag_answers(r, a)
                    if not a.release_type:
                        self.stats['unreadable'] += 1
                        continue
                    self.cache.put(r.id, key, a)
                keyword = classify_release_type(r.title, company)
                decision = rtd.decide(a, keyword)
                new = rtd.release_fields(a, decision)
                old = {f: getattr(r, f) for f in FIELDS}
                self._tally(r, old, new, a)
                self.last_id = r.id
                # jev_signals is written with the rest but is not one of the
                # compared FIELDS: the race check filters on them, and
                # filter(json=None) matches a JSON null, not an empty column.
                if any(old[f] != v for f, v in new.items() if f in old):
                    decided.append((r, old, new))
        except KeyboardInterrupt:
            self.stopped = 'interrupted'
            unreached = len(rows) - i
        except Exception as exc:
            # Celery's soft time limit, raised inside the call in flight
            # (core/jev.py re-raises it by name). Held so go() writes what
            # this batch decided, then raised again for the task (E3).
            if type(exc).__name__ != 'SoftTimeLimitExceeded':
                raise
            self.stopped = 'soft time limit'
            self.soft_limit = exc
            unreached = len(rows) - i
        return decided, unreached

    def _tally(self, r, old, new, a):
        s = self.stats
        s['decided'] += 1
        s['source_' + new['release_type_source']] += 1
        self.before_types[old['release_type']] += 1
        self.after_types[new['release_type']] += 1
        c = a.confidence
        self.conf['<0.5' if c < 0.5 else '0.5-0.75' if c < 0.75 else '0.75-0.9' if c < 0.9 else '>=0.9'] += 1
        if old['release_type'] != new['release_type']:
            s['type_changed'] += 1
            pair = (old['release_type'], new['release_type'])
            self.transitions[pair] += 1
            if len(self.samples[pair]) < self.opts['samples']:
                self.samples[pair].append(f'#{r.id} {r.title[:100]}')
        if old['is_material'] != new['is_material']:
            s['material_on' if new['is_material'] else 'material_off'] += 1
        if (old['release_type'], old['is_material']) == (new['release_type'], new['is_material']):
            s['provenance_only'] += 1
        for name, since in self.windows.items():
            if r.release_date and r.release_date >= since:
                self.public[name + '_n'] += 1
                self.public[name + '_hard_before'] += _counts_as_hard(
                    old['release_type'], old['is_material'], old['release_type_source'])
                self.public[name + '_hard_after'] += _counts_as_hard(
                    new['release_type'], new['is_material'], new['release_type_source'])
                self.public[name + '_fin_before'] += old['release_type'] == 'financing'
                self.public[name + '_fin_after'] += new['release_type'] == 'financing'

    # ------------------------------------------------------------------ write

    def _backup(self, decided):
        """Rewrite this run's backup file with every row changed so far, before the write."""
        self.backup_rows.extend(
            {'id': r.id, 'company_id': r.company_id, 'title': r.title, 'before': old, 'after': new}
            for r, old, new in decided)
        if self.backup_path is None:
            self.backup_dir.mkdir(parents=True, exist_ok=True)
            self.backup_path = self.backup_dir / f'{COMMAND}-{datetime.now():%Y%m%d-%H%M%S-%f}.json'
        payload = {
            'command': COMMAND,
            'created': timezone.now().isoformat(),
            'options': {k: (v.isoformat() if isinstance(v, date) else v) for k, v in self.opts.items()
                        if k in ('since', 'company_id', 'limit', 'batch', 'force', 'after_id', 'ids',
                                 'created_within_days', 'time_budget')},
            'fields': list(FIELDS),
            'restore': "Set each row's 'before' values; skip a row whose current values no longer "
                       "equal 'after' (something changed it since).",
            'rows': self.backup_rows,
        }
        tmp = self.backup_path.with_name(self.backup_path.name + '.tmp')
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, cls=DjangoJSONEncoder, indent=1, ensure_ascii=False)
        os.replace(tmp, self.backup_path)

    def _flag_answers(self, r, a):
        """The financing answers of a fresh call onto the release's flag,
        when it has none (--apply only)."""
        f = a.financing
        if f is None or not self.opts['apply']:
            return
        from core.models import NewsReleaseFlag
        n = NewsReleaseFlag.objects.filter(news_release_id=r.id, jev_model='').update(
            jev_probability=round(f.probability, 4), jev_financing_type=f.financing_type,
            jev_stage=f.stage, jev_model=f.model[:60])
        self.stats['flag_answers'] += n

    def _write(self, decided):
        """One transaction; each UPDATE only if the row still holds what was read."""
        written = raced = 0
        with transaction.atomic():
            for r, old, new in decided:
                n = (NewsRelease.objects.filter(pk=r.pk, title=r.title, **old).update(**new))
                written += n
                raced += 1 - n
        return written, raced

    # ------------------------------------------------------------------ report

    def report(self):
        w, s = self.out, self.stats
        elapsed = time.monotonic() - self.t0
        w(f'\n{s["decided"]} releases decided ({s["source_jev"]} typed by Jev at or above the gate, '
          f'{s["source_keywords"]} kept the keyword type); {s["asked"]} Jev calls, {s["cached"]} answers '
          f'from the cache, {s["failed"]} failed, {s["unreadable"]} unreadable. {self.tokens} input tokens '
          f'(${self.tokens * PRICE_PER_MTOK / 1e6:.4f}); {elapsed:.1f} s in all'
          + (f', {self.call_seconds / s["asked"]:.3f} s per call' if s['asked'] else '')
          + (f', {elapsed / s["decided"]:.3f} s per row' if s['decided'] else '') + '.')
        w('Confidence of the release_type answer: '
          + ', '.join(f'{k} {self.conf[k]}' for k in ('<0.5', '0.5-0.75', '0.75-0.9', '>=0.9')))
        if s['flag_answers']:
            w(f"{s['flag_answers']} financing flag(s) given the call's financing answers (they had none).")

        w(f'\nPer type, decided rows before -> after:')
        for t in sorted(set(self.before_types) | set(self.after_types),
                        key=lambda t: -(self.before_types[t] + self.after_types[t])):
            b, a = self.before_types[t], self.after_types[t]
            w(f'  {t or "(blank)":16s} {b:6d} -> {a:6d}  ({a - b:+d})')
        w(f'Type changes: {s["type_changed"]}; is_material on {s["material_on"]}, off {s["material_off"]}; '
          f'provenance only (type and materiality unchanged) {s["provenance_only"]}.')
        for (old, new), n in self.transitions.most_common():
            w(f'  {n:6d}  {old or "(blank)"} -> {new}')
            for line in self.samples[(old, new)]:
                w(f'            {line}')

        for name in ('90d', '365d'):
            n = self.public[name + '_n']
            if n:
                w(f'Signal page, decided rows dated in the last {name} ({n}): hard news '
                  f'{100.0 * self.public[name + "_hard_before"] / n:.1f}% now, '
                  f'{100.0 * self.public[name + "_hard_after"] / n:.1f}% after; financing '
                  f'{100.0 * self.public[name + "_fin_before"] / n:.1f}% now, '
                  f'{100.0 * self.public[name + "_fin_after"] / n:.1f}% after.')

        if self.stopped:
            if self.opts['apply'] and not self.opts['force']:
                how = 'Re-run the same command to continue: rows already written are skipped.'
            elif not self.opts['apply'] and not self.opts['no_cache']:
                how = ('Re-run the same command to continue: answers already received come from the '
                       'cache without a call.')
            else:
                how = f'Re-run with --after-id {self.last_id} to continue.'
            w(self.cmd.style.WARNING(
                f'\nStopped early: {self.stopped}; {self.rows_left} rows left for the next run. '
                f'Last row decided: id {self.last_id}. {how}'))
        if self.opts['apply']:
            if self.backup_path:
                w(f'Backup written: {self.backup_path}')
            w(self.cmd.style.SUCCESS(
                f'Updated {s["written"]} releases'
                + (f'; {s["changed_underneath"]} were changed by something else between read and write '
                   f'and were left alone' if s['changed_underneath'] else '') + '.'))
        else:
            w(self.cmd.style.WARNING('Dry run: nothing written. Re-run with --apply to write '
                                     '(cached answers are reused).'))
