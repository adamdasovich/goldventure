"""
Report the catalogue rows the pipeline is not sure about, with the inputs
needed to reproduce each one, and export them as parser test cases.

    # Everything flagged, grouped by flag then company
    python manage.py financial_quirks

    # One company, or one flag
    python manage.py financial_quirks --company-name "1911 Gold"
    python manage.py financial_quirks --flag period_unknown --limit 50

    # Write the flagged rows as test cases (expected = what the parser said;
    # correct them by hand and set "verified": true)
    python manage.py financial_quirks --export-cases core/test_data/financial_hunter_cases.json

    # Include soft flags (kind_from_context, low_score, period_end_inferred)
    python manage.py financial_quirks --soft

The loop this supports:
  1. this report shows a quirk and its inputs;
  2. `--export-cases` (or the [QUIRK] log line) becomes a case in
     core/test_data/financial_hunter_cases.json with the right expectation;
  3. the parser is fixed until `manage.py test core.tests_financials` passes;
  4. `manage.py reclassify_financial_documents --apply` re-reads the stored
     rows with the fixed parser — no crawl — and clears the flags.
"""

import json
from collections import defaultdict

from django.core.management.base import BaseCommand, CommandError

from core.financial_quirks import FLAG_DESCRIPTIONS, HARD_FLAGS, case_from_row
from core.models import Company, FinancialDocument, FinancialHuntState


class Command(BaseCommand):
    help = 'Report flagged financial-document rows with their reproduction inputs'

    def add_arguments(self, parser):
        parser.add_argument('--company-id', type=int)
        parser.add_argument('--company-name', type=str)
        parser.add_argument('--flag', type=str, choices=sorted(FLAG_DESCRIPTIONS))
        parser.add_argument('--soft', action='store_true', help='Include rows with only soft flags')
        parser.add_argument('--limit', type=int, default=200)
        parser.add_argument('--export-cases', type=str, metavar='PATH',
                            help='Write the rows as JSON test cases (merged into an existing file)')

    def handle(self, *args, **opts):
        qs = FinancialDocument.objects.select_related('company').exclude(review_flags=[])
        if not opts['soft']:
            qs = qs.filter(needs_review=True)
        if opts.get('company_id'):
            qs = qs.filter(company_id=opts['company_id'])
        if opts.get('company_name'):
            ids = list(Company.objects.filter(name__icontains=opts['company_name']).values_list('id', flat=True))
            if not ids:
                raise CommandError(f"No company matches '{opts['company_name']}'")
            qs = qs.filter(company_id__in=ids)
        if opts.get('flag'):
            qs = qs.filter(review_flags__contains=[opts['flag']])
        rows = list(qs.order_by('company__name', '-fiscal_year', '-fiscal_quarter')[:opts['limit']])
        if not rows:
            self.stdout.write(self.style.SUCCESS('No flagged rows.'))
            return

        fye = {
            s.company_id: (s.fiscal_year_end_month, s.fiscal_year_end_day)
            for s in FinancialHuntState.objects.filter(company_id__in={r.company_id for r in rows})
        }

        by_flag = defaultdict(int)
        for r in rows:
            for f in r.review_flags:
                by_flag[f] += 1
        self.stdout.write(self.style.MIGRATE_HEADING(f'{len(rows)} flagged row(s)'))
        for f, n in sorted(by_flag.items(), key=lambda kv: -kv[1]):
            hard, desc = FLAG_DESCRIPTIONS.get(f, (False, ''))
            self.stdout.write(f"  {n:>4}  {f:<22} {'hard' if hard else 'soft'}  {desc}")

        current = None
        for r in rows:
            if r.company_id != current:
                current = r.company_id
                m, d = fye.get(r.company_id, (None, None))
                self.stdout.write(self.style.MIGRATE_HEADING(
                    f'\n{r.company.name}  (year-end {m}/{d})'))
            hard = [f for f in r.review_flags if f in HARD_FLAGS]
            soft = [f for f in r.review_flags if f not in HARD_FLAGS]
            self.stdout.write(
                f"  #{r.id:<6} {r.status:<10} {r.doc_kind:<12} {r.period_label:<14} "
                f"score={r.classification_score:<4} {','.join(hard)}"
                + (f"  ({','.join(soft)})" if soft else '')
            )
            self.stdout.write(f"          text={r.link_text!r}")
            self.stdout.write(f"          url={r.source_url}")
            if r.context_text:
                self.stdout.write(f"          context={r.context_text[:160]!r}")

        if opts.get('export_cases'):
            path = opts['export_cases']
            existing = []
            try:
                with open(path, encoding='utf-8') as fh:
                    existing = json.load(fh)
            except FileNotFoundError:
                pass
            known = {(c.get('text'), c.get('url')) for c in existing}
            added = 0
            for r in rows:
                if (r.link_text, r.source_url) in known:
                    continue
                m, d = fye.get(r.company_id, (None, None))
                existing.append(case_from_row(r, m, d))
                added += 1
            with open(path, 'w', encoding='utf-8') as fh:
                json.dump(existing, fh, indent=2, default=str)
                fh.write('\n')
            self.stdout.write(self.style.SUCCESS(
                f'\n{added} case(s) added to {path} ({len(existing)} total). '
                f'Correct each "expected" block and set "verified": true; '
                f'the data-driven test then enforces it.'))
