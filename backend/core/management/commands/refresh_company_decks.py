"""
Find each company's current corporate presentation and fact sheet on its own
site and queue the ones not on file, or changed since (core/company_decks.py).

The backfill of 2026-11-30: the decks on file were read once at onboarding
(median 301 days old), and 58 active companies had a deck link never
processed. The nightly discovery keeps them current from then on; this is
for all companies at once, or one.

A dry run by default: it reads the sites (the home page and up to seven
investor pages, plainly, a second apart, then each chosen PDF), prints what
it would queue and the GPU cost, and with --plan writes the decisions to a
JSON file. --apply with --from-plan writes that plan (the rows' hashes and
the jobs) without reading the sites again; --apply alone reads and writes as
it goes. Jobs are left pending for the GPU orchestrator, which starts a
droplet on its batch days (Mon/Wed/Fri from 05:00 Toronto, 15 minutes after
the last job queued) or at once when 10 are pending.

    manage.py refresh_company_decks [--company ID[,ID]] [--limit N] [--plan FILE]
    manage.py refresh_company_decks --from-plan FILE --apply
"""

import json
import time
from datetime import datetime, timezone as dt_timezone

from django.core.management.base import BaseCommand, CommandError

from core import company_decks
from core.models import Company

PLAN_MAX_AGE_H = 24


class Command(BaseCommand):
    help = "Find each company's current deck and fact sheet and queue the new or changed ones (dry run by default)."

    def add_arguments(self, parser):
        parser.add_argument('--company', default='', help='Company id(s), comma-separated')
        parser.add_argument('--limit', type=int, default=0)
        parser.add_argument('--types', default=','.join(company_decks.DECK_TYPES),
                            help='presentation,fact_sheet')
        parser.add_argument('--plan', default='', help='Write the decisions to this JSON file')
        parser.add_argument('--from-plan', default='', help='Apply a plan written by an earlier dry run')
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--pause', type=float, default=company_decks.FINDER_PAUSE_S)

    def handle(self, *args, **opts):
        if opts['from_plan']:
            return self._apply_plan(opts['from_plan'], opts['apply'])
        types = tuple(t.strip() for t in opts['types'].split(',') if t.strip() in company_decks.DECK_TYPES)
        companies = Company.objects.filter(is_active=True, is_deleted=False, approval_status='approved',
                                           website__isnull=False).exclude(website='').order_by('id')
        if opts['company']:
            ids = [int(i) for i in opts['company'].split(',') if i.strip()]
            companies = Company.objects.filter(id__in=ids).order_by('id')
        if opts['limit']:
            companies = companies[:opts['limit']]
        companies = list(companies)
        mode = 'APPLY' if opts['apply'] else 'DRY RUN'
        self.stdout.write(f'{mode}: {len(companies)} companies, types {", ".join(types)}')

        plan, all_decisions = [], []
        started = time.monotonic()
        for n, company in enumerate(companies, 1):
            try:
                result = company_decks.refresh_company(company, pause=opts['pause'], types=types)
            except Exception as exc:  # noqa: BLE001 - one site is not the run
                self.stdout.write(f'[{n}/{len(companies)}] #{company.id} {company.name}: ERROR {exc}')
                continue
            for d in result['decisions']:
                if opts['apply']:
                    d['job_id'] = company_decks.apply(company, d)
                all_decisions.append(d)
            plan.append(result)
            self._print_company(n, len(companies), result)
            if opts['plan'] and n % 10 == 0:
                self._write_plan(opts['plan'], plan)
        if opts['plan']:
            self._write_plan(opts['plan'], plan)
        self._summary(all_decisions, plan, time.monotonic() - started, opts['apply'])

    def _print_company(self, n, total, result):
        head = f'[{n}/{total}] #{result["company_id"]} {result["company"]}'
        if not result['decisions']:
            why = '; '.join(result['notes'][:2]) or f'no deck link on {len(result["pages_read"])} pages read'
            self.stdout.write(f'{head}: nothing ({why})')
            return
        for d in result['decisions']:
            stored = (f' | on file #{d["stored_document_id"]} dated {d["stored_date"]} processed {d["stored_on"]}'
                      if d.get('stored_document_id') else '')
            job = f' -> job {d["job_id"]}' if d.get('job_id') else ''
            self.stdout.write(f'{head}: {d["type"]} {d["action"].upper()}{job} ({d["reason"]}) '
                              f'dated {d.get("deck_date")} (cover {d["cover_date"]}) {d["bytes"] // 1024} KB'
                              f'{stored} | {d["title"][:60]}\n    {d["url"]}')

    def _summary(self, decisions, plan, seconds, applied):
        counts = {}
        for d in decisions:
            key = (d['type'], d['action'])
            counts[key] = counts.get(key, 0) + 1
        self.stdout.write(f'\n{len(plan)} companies read in {seconds / 60:.1f} min; '
                          f'{sum(1 for p in plan if not p["decisions"])} with no deck found')
        for (doc_type, action), count in sorted(counts.items()):
            self.stdout.write(f'  {doc_type:<13} {action:<17} {count}')
        gpu_s, dollars = company_decks.gpu_estimate(decisions)
        queued = sum(1 for d in decisions if d['action'] in company_decks.QUEUING_ACTIONS)
        verb = 'queued' if applied else 'would queue'
        self.stdout.write(f'{verb} {queued} jobs: ~{gpu_s / 3600:.1f} GPU hours, ~US${dollars} '
                          f'(medians {company_decks.GPU_SECONDS} s a job, US${company_decks.GPU_DOLLARS_PER_HOUR}/h)')

    @staticmethod
    def _write_plan(path, plan):
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump({'written_at': datetime.now(dt_timezone.utc).isoformat(), 'companies': plan}, fh, indent=1)

    def _apply_plan(self, path, apply_changes):
        with open(path, encoding='utf-8') as fh:
            data = json.load(fh)
        age_h = (datetime.now(dt_timezone.utc) - datetime.fromisoformat(data['written_at'])).total_seconds() / 3600
        if age_h > PLAN_MAX_AGE_H:
            raise CommandError(f'The plan is {age_h:.0f} hours old (at most {PLAN_MAX_AGE_H}): run the dry run again.')
        decisions = [d for p in data['companies'] for d in p['decisions']]
        companies = Company.objects.in_bulk({d['company_id'] for d in decisions})
        mode = 'APPLY' if apply_changes else 'DRY RUN'
        self.stdout.write(f'{mode} from {path} ({age_h:.1f} h old): {len(decisions)} decisions')
        for d in decisions:
            company = companies.get(d['company_id'])
            if company is None:
                continue
            if apply_changes:
                d['job_id'] = company_decks.apply(company, d)
            if d['action'] in company_decks.QUEUING_ACTIONS:
                job = f' -> job {d["job_id"]}' if d.get('job_id') else ''
                self.stdout.write(f'  #{company.id} {company.name}: {d["type"]} {d["action"]}{job} {d["url"]}')
        self._summary(decisions, data['companies'], 0, apply_changes)
