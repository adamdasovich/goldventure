"""
Ask every preset question the site offers for Ask Socrates and say which
ones do not answer well (core/socrates_presets.py).

    manage.py check_socrates_presets                       # dry run: the list, what would be asked, the estimate
    manage.py check_socrates_presets --list                # dry run, every question printed
    manage.py check_socrates_presets --ask                 # ask them all (BILLABLE)
    manage.py check_socrates_presets --ask --new           # only questions with no result on file
    manage.py check_socrates_presets --ask --failed        # only those that did not pass last time
    manage.py check_socrates_presets --ask --surface guide # one surface (repeatable); --id for one preset
    manage.py check_socrates_presets --report              # the newest run on file, again

Dry run by default, and the dry run never calls the model. --ask does: each
question is a real answer on the Anthropic account (cents to about half a
dollar each; a full run of about 115 was estimated at US$9 to US$25 on
2026-11-27). It stops at --max-cost (US$25), at the first out-of-credit
error, and after three failures in a row. Its answers are labelled
`preset_check` in the cost ledger and do not count toward the readers' web
budget. Nothing is saved as a dialogue.

Run it as the service user, at a quiet hour, with the output kept:
`runuser -u goldventure -- venv/bin/python manage.py check_socrates_presets --ask`.
"""

from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Ask every Ask Socrates preset and report the ones that do not pass (dry run unless --ask)'

    def add_arguments(self, parser):
        parser.add_argument('--ask', action='store_true', help='Ask the questions (calls the model; billable)')
        parser.add_argument('--list', action='store_true', help='Print every question that would be asked')
        parser.add_argument('--surface', action='append', help='Only this surface (repeatable): guide, tool page, ...')
        parser.add_argument('--id', action='append', dest='ids', help='Only this preset id (repeatable)')
        parser.add_argument('--new', action='store_true', help='Only questions with no result on file')
        parser.add_argument('--failed', action='store_true', help='Only questions that did not pass last time')
        parser.add_argument('--limit', type=int, help='At most this many questions')
        parser.add_argument('--max-cost', default=None, help='Stop once the run has spent this many US dollars (25)')
        parser.add_argument('--company', type=int, help='The sample company for wordings with a blank (38)')
        parser.add_argument('--out', help='Directory of the result files')
        parser.add_argument('--report', action='store_true', help='Print the newest run on file and ask nothing')
        parser.add_argument('--allow-reduced-web', action='store_true',
                            help='Ask even when the cost governor has the web tools reduced or off')

    def handle(self, *args, **opts):
        from core import socrates_presets as sp
        from core.models import Company, User

        say = self.stdout.write
        directory = sp.results_dir(opts.get('out'))

        if opts['report']:
            files = sp.run_files(directory)
            if not files:
                raise CommandError(f'no run on file in {directory}')
            import json
            for line in sp.render(json.loads(files[-1].read_text(encoding='utf-8'))):
                say(line)
            say(f'\n{files[-1]}')
            return

        try:
            max_cost = Decimal(str(opts['max_cost'])) if opts['max_cost'] is not None else sp.DEFAULT_MAX_COST
        except InvalidOperation as e:
            raise CommandError(f"--max-cost: not a number: {opts['max_cost']}") from e
        if max_cost <= 0:
            raise CommandError('--max-cost must be above zero')

        presets = sp.load_presets()
        company_id = opts.get('company') or sp.SAMPLE_COMPANY_ID
        company = Company.objects.filter(pk=company_id).first()
        values = sp.sample_values(company) if company else {}
        # A chip's own sample (SAMPLE_COMPANY_FOR), unless --company names one
        # for the whole run.
        samples = {}
        if not opts.get('company'):
            own = {cid: Company.objects.filter(pk=cid).first() for cid in set(sp.SAMPLE_COMPANY_FOR.values())}
            samples = {pid: (cid, sp.sample_values(own[cid]))
                       for pid, cid in sp.SAMPLE_COMPANY_FOR.items() if own.get(cid)}
        asks, skipped = sp.plan(presets, values, company.id if company else None, samples)
        previous = sp.last_results(directory)
        chosen = sp.select(asks, surfaces=opts.get('surface'), ids=opts.get('ids'), previous=previous,
                           only_new=opts['new'], only_failed=opts['failed'], limit=opts.get('limit'))

        by_surface = {}
        for p in presets:
            by_surface[p.surface] = by_surface.get(p.surface, 0) + 1
        say(f'{len(presets)} presets on the list: ' + ', '.join(f'{s} {n}' for s, n in sorted(by_surface.items())))
        say(f'{len(asks)} distinct questions (the same words in two places are asked once); '
            f'{len(previous)} have a result on file in {directory}')
        if company:
            say(f'Sample company for wordings with a blank: {company.name} (id {company.id})')
            for name in ('title', 'date', 'terms', 'type', 'announced', 'person', 'index', 'report', 'section'):
                say(f'  {{{name}}}: ' + (sp._cut(values[name], 110) if name in values else 'NOTHING ON FILE'))
        else:
            say(f'Sample company {company_id} is not on file: wordings with a blank cannot be asked')
        for pid, (cid, v) in sorted(samples.items()):
            say(f'  {pid} has its own sample: {v.get("company")} (id {cid})')
        if skipped:
            say(f'{len(skipped)} presets cannot be worded and will not be asked:')
            for p, missing in skipped:
                say(f'  {p.id}: nothing to put in {{{missing}}}')

        say('')
        say(f'{len(chosen)} questions selected'
            + (' (only new)' if opts['new'] else '') + (' (only failed last time)' if opts['failed'] else '')
            + (f" (surface {', '.join(opts['surface'])})" if opts.get('surface') else '')
            + (f" (id {', '.join(opts['ids'])})" if opts.get('ids') else ''))
        if opts['list'] or (opts['ask'] and len(chosen) <= 12):
            for a in chosen:
                last = previous.get(a.key)
                state = (f"last: {last.get('verdict')} {last.get('seconds', 0):.0f}s" if last else 'never asked')
                say(f"  {', '.join(a.presets)}" + (f' [company {a.company_id}]' if a.company_id else ''))
                say(f'    {sp._cut(a.question, 200)}  ({state})')

        est = sp.estimate(len(chosen)) if chosen else None
        if est:
            say(f"Estimate from the last 28 days' {est['answers_on_file']} answers: about US${est['cost']:.2f} "
                f"(US${est['cost_high']:.2f} if each cost what the dearest tenth did), "
                f"{est['minutes']:.0f} to {est['minutes_high']:.0f} minutes. Cap US${max_cost}.")
        elif chosen:
            say(f'No answers in the ledger to estimate from. Cap US${max_cost}.')

        user = User.objects.filter(is_superuser=True, is_active=True).order_by('id').first()
        # The answer a free reader would get: with the web tools only when a
        # reader has them, and then only while the governor has them at full.
        try:
            with_web, why_not = sp.reader_gets_web()
        except Exception as e:  # noqa: BLE001 -- a dry run must still print the list
            with_web, why_not = False, f'{type(e).__name__}: {e}'
        level, reason = self._web_level(user) if with_web else ('off', why_not)
        say(f"Asked as: {'user ' + str(user.id) if user else 'NO ACTIVE SUPERUSER'}. "
            + (f"Web tools, as a reader has them: {level}{' (' + reason + ')' if reason else ''}"
               if with_web else f'Without the web tools, as a reader is today: {why_not}'))

        if not opts['ask']:
            say('\nDry run: nothing was asked. --ask asks them (billable).')
            return
        if not chosen:
            say('\nNothing to ask.')
            return
        if user is None:
            raise CommandError('no active superuser to ask as')
        if with_web and level != 'full' and not opts['allow_reduced_web']:
            raise CommandError(
                f'the web tools are {level} for readers right now ({reason or "see /admin/socrates-costs"}): the '
                'run would not show what a reader usually gets. Wait for the budget to turn over, or pass '
                '--allow-reduced-web.')

        path = directory / f'presets-{datetime.now():%Y%m%d-%H%M%S}.json'
        say(f'\nAsking {len(chosen)} questions; results in {path}\n')
        meta = {
            'sample_company': {'id': company.id, 'name': company.name} if company else None,
            'web_tools': with_web, 'web_level_at_start': level, 'filters': {
                'surface': opts.get('surface'), 'ids': opts.get('ids'), 'new': opts['new'],
                'failed': opts['failed'], 'limit': opts.get('limit')},
            'skipped': [{'id': p.id, 'missing': missing} for p, missing in skipped],
        }

        def report(line):
            say(line)
            self.stdout.flush()

        result = sp.run(chosen, user=user, path=path, max_cost=max_cost, meta=meta, report=report,
                        ask_fn=lambda u, a: sp.ask_one(u, a, web_tools=with_web))
        say('')
        for line in sp.render(result):
            say(line)
        say(f'\n{path}')

    @staticmethod
    def _web_level(user):
        """What the cost governor gives the asking account right now."""
        if user is None:
            return 'off', 'no account'
        try:
            from claude_integration.client_optimized import web_tools_enabled
            from core.socrates_costs import web_policy
            if not web_tools_enabled():
                return 'off', 'SOCRATES_WEB_TOOLS is off in .env'
            policy = web_policy(user)
            return policy.level, getattr(policy, 'reason', '') or ''
        except Exception as e:  # noqa: BLE001 -- a dry run must still print the list
            return 'unknown', f'{type(e).__name__}: {e}'
