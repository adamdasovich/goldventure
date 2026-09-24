"""Run the Claude terms extraction over pending news flags in bulk, so the
review queue shows each flag's stage (announcement / upsize / tranche /
final closing) before anyone opens a form.

    manage.py extract_financing_terms                 # count and cost estimate only
    manage.py extract_financing_terms --apply         # run on pending flags without terms
    manage.py extract_financing_terms --apply --limit 50
    manage.py extract_financing_terms --apply --flag 1646 --refresh

Billable: each fresh extraction is one Opus-tier call, roughly 3-8k input
tokens and under 1k output, so a few cents a release. The dry run prints
the count and an estimate; nothing is called without --apply.
"""
import time

from django.core.management.base import BaseCommand

from core import financing_extraction as extraction
from core.models import NewsReleaseFlag

# Rough per-release cost at Opus-5 list prices (5k in @ $5/M, 800 out @ $25/M).
EST_COST_PER_RELEASE = 0.045


class Command(BaseCommand):
    help = 'Extract financing terms from flagged releases with Claude (pre-fills the review forms)'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Actually call the model')
        parser.add_argument('--limit', type=int, default=200)
        parser.add_argument('--flag', type=int, action='append', help='Specific flag id(s)')
        parser.add_argument('--refresh', action='store_true', help='Re-run flags that already have terms')
        parser.add_argument('--status', default='pending', help="Flag status to process (default 'pending')")

    def handle(self, *args, **opts):
        qs = NewsReleaseFlag.objects.select_related('news_release__company').order_by('-flagged_at')
        if opts['flag']:
            qs = qs.filter(id__in=opts['flag'])
        else:
            qs = qs.filter(status=opts['status'])
            if not opts['refresh']:
                qs = qs.filter(extracted_terms__isnull=True)
        flags = list(qs[: opts['limit']])

        self.stdout.write(f'{len(flags)} flag(s) to extract (model {extraction.EXTRACTION_MODEL}); '
                          f'estimated cost about ${len(flags) * EST_COST_PER_RELEASE:.2f}')
        if not opts['apply']:
            self.stdout.write('Dry run. Re-run with --apply to call the model.')
            return

        done = failed = 0
        for flag in flags:
            t0 = time.monotonic()
            try:
                terms, cached = extraction.extract_for_flag(flag, refresh=opts['refresh'])
            except Exception as exc:  # keep going; one bad page must not stop the batch
                failed += 1
                self.stderr.write(f'  #{flag.id} {flag.news_release.company.name[:30]}: FAILED {exc}')
                continue
            done += 1
            warn = f' [{len(terms.get("warnings") or [])} warning(s)]' if terms.get('warnings') else ''
            self.stdout.write(
                f'  #{flag.id:<5} {flag.news_release.company.name[:28]:<28} '
                f'{terms["stage"]:<16} {terms.get("total_amount") or "-":>14} '
                f'conf {terms["confidence"]:.2f}{warn} ({time.monotonic() - t0:.1f}s{", cached" if cached else ""})'
            )
        self.stdout.write(self.style.SUCCESS(f'{done} extracted, {failed} failed'))
