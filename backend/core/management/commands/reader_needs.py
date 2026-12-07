"""
Reader Needs from the command line (core/reader_needs.py).

    manage.py reader_needs                      what a cases run would label (no model call)
    manage.py reader_needs --apply              label the unlabelled questions and file them (billed)
    manage.py reader_needs --weekly             the needs that qualify for a proposal (no model call)
    manage.py reader_needs --weekly --apply     this week's proposals (billed)
    manage.py reader_needs --board              the needs and the latest proposals on file
    manage.py reader_needs --import-trial FILE  store a trial's labels, needs and proposals

A dry run by default. Run as the service user. The first run over every
question on file was the trial of 2026-12-07 (US$1.25, written to
/var/lib/goldventure/reader_needs_trial_2026_12_07.json by the trial script,
which stored nothing): --import-trial puts its results in the tables so the
same questions are not labelled, and billed, a second time.
"""

import json

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone


class Command(BaseCommand):
    help = 'Reader Needs: label reader questions, file them under needs, propose changes. Dry run by default.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Call the model and write (billed).')
        parser.add_argument('--weekly', action='store_true', help="The proposals run instead of the cases run.")
        parser.add_argument('--limit', type=int, default=200, help='Most questions to label in one run.')
        parser.add_argument('--board', action='store_true', help='Print the needs and proposals on file.')
        parser.add_argument('--import-trial', dest='trial', help="A trial's JSON to store.")
        parser.add_argument('--force', action='store_true', help='Import over cases already on file.')

    def handle(self, *args, **opts):
        from core import reader_needs
        say = self.stdout.write
        if opts['trial']:
            return self._import(opts['trial'], opts['force'])
        if opts['board']:
            return self._board()
        if opts['weekly']:
            counts = reader_needs.run_weekly(apply=opts['apply'], report=say)
        else:
            counts = reader_needs.run_cases(limit=opts['limit'], apply=opts['apply'], report=say)
        say(json.dumps(counts, default=str))
        if not opts['apply']:
            say('Dry run: nothing was sent to the model and nothing written. --apply does both.')

    def _board(self):
        from core import reader_needs
        data = reader_needs.board()
        say = self.stdout.write
        say(f"{len(data['needs'])} needs; proposals of the week of {data['week']}: {len(data['proposals'])}; "
            f"cost in 30 days US${data['cost_30_days_usd']:.2f}")
        for n in data['needs']:
            s = n['stats']
            flags = ' '.join(x for x in (n['status'] if n['status'] != 'open' else '', n['backlog']) if x)
            say(f"  {n['id']:>3} {n['kind']:<10} asked {s['questions']:>3} readers {s['readers']:>3} "
                f"unserved {s['unserved']:>3} typed readers {s['typed_unserved_readers']:>2}  {n['phrase']}"
                + (f"  [{flags}]" if flags else ''))
        for p in data['proposals']:
            say(f"\n  {p['title']} (effort {p['effort']}; need {p['need']['id']})")
            say(f"    {p['backlog_line']}")

    def _import(self, path, force):
        from core import reader_needs, reader_questions
        from core.models import ReaderCase, ReaderNeed, ReaderNeedsRun, ReaderProposal

        try:
            with open(path, encoding='utf-8') as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise CommandError(f'Could not read {path}: {exc}')
        if data.get('version') != reader_needs.VERSION:
            raise CommandError(f"The trial is version {data.get('version')}, the code {reader_needs.VERSION}.")
        if ReaderCase.objects.exists() and not force:
            raise CommandError('Cases are already on file; --force imports over them.')

        rows = {r['turn_id']: r for r in reader_questions.build_rows()}
        labels = {int(t): label for t, label in (data.get('labels') or {}).items()}
        need_of = {}
        made = stored = 0
        with transaction.atomic():
            for n in data.get('needs') or []:
                need = ReaderNeed.objects.create(phrase=n['phrase'][:200], kind=n['kind'])
                made += 1
                for turn_id in n.get('turn_ids') or []:
                    need_of[int(turn_id)] = need
            case_of = {}
            for turn_id, label in labels.items():
                row = rows.get(turn_id)
                if row is None:
                    continue  # the dialogue was deleted since the trial
                need = need_of.get(turn_id)
                case, _ = ReaderCase.objects.update_or_create(
                    turn_id=turn_id,
                    defaults={'user_id': row['user_id'], 'asked_at': row['asked_at'], 'origin': row['origin'],
                              'facts': reader_questions.facts_of(row), 'want': label['want'],
                              'intent': label['intent'], 'served': label['served'], 'reason': label['reason'],
                              'disputes_data': label['disputes_data'], 'language': label['language'],
                              'need': need, 'model': data.get('model') or reader_needs.MODEL,
                              'version': reader_needs.VERSION})
                case_of[turn_id] = case
                stored += 1
            needs = {n['id']: n for n in reader_needs.needs_with_cases()}
            week = reader_needs._monday()
            proposals = 0
            for p in data.get('proposals') or []:
                cited = [case_of[t] for t in p.get('case_ids') or [] if t in case_of]
                if not cited or cited[0].need_id is None:
                    continue
                need = needs[cited[0].need_id]
                row = {'title': p['title'], 'smallest_change': p['smallest_change'], 'effort': p['effort']}
                ReaderProposal.objects.update_or_create(
                    week=week, need_id=need['id'],
                    defaults={'title': p['title'][:160], 'what_exists': p['what_exists'],
                              'smallest_change': p['smallest_change'], 'effort': p['effort'],
                              'case_ids': [c.id for c in cited],
                              'questions': need['stats']['unserved'],
                              'readers': need['stats']['unserved_readers'],
                              'backlog_line': reader_needs.backlog_line(row, need),
                              'on_backlog': (p.get('on_backlog') or '')[:300]})
                proposals += 1
            usage = data.get('usage') or {}
            ReaderNeedsRun.objects.create(
                kind='import', cases=stored, calls=usage.get('calls') or 0,
                input_tokens=usage.get('input_tokens') or 0, output_tokens=usage.get('output_tokens') or 0,
                cost_usd=usage.get('cost_usd') or 0, model=data.get('model') or '',
                note=f"trial of {timezone.localtime(timezone.now()):%Y-%m-%d} imported from {path}"[:300])
        self.stdout.write(f"Stored {stored} cases under {made} needs and {proposals} proposals for the week "
                          f"of {week}.")
