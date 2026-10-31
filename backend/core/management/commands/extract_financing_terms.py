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
        parser.add_argument(
            '--renormalise', action='store_true',
            help='No API call: re-run normalise() over every cached raw answer (after a normaliser fix)',
        )
        parser.add_argument(
            '--browser', action='store_true',
            help='Fall back to a headless browser when the plain fetch yields no text (5-15 s and a browser per page)',
        )
        parser.add_argument(
            '--title-only', action='store_true',
            help="Only flags whose cached read was from the title/summary (source == 'summary'); implies --refresh",
        )

    def handle(self, *args, **opts):
        if opts['renormalise']:
            return self.renormalise(opts)
        qs = (NewsReleaseFlag.objects.select_related('news_release__company')
              .defer('news_release__search_vector').order_by('-flagged_at'))
        if opts['flag']:
            qs = qs.filter(id__in=opts['flag'])
        else:
            qs = qs.filter(status=opts['status'])
        # --title-only narrows to cached title-only reads and always re-runs
        # them, with or without --flag; otherwise the operator would see
        # cached results printed as if they had been redone.
        if opts['title_only']:
            opts['refresh'] = True
            qs = qs.filter(extracted_terms__source='summary')
        elif not opts['flag'] and not opts['refresh']:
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
                terms, cached = extraction.extract_for_flag(
                    flag, refresh=opts['refresh'], allow_browser=opts['browser'],
                )
            except Exception as exc:  # keep going; one bad page must not stop the batch
                failed += 1
                self.stderr.write(f'  #{flag.id} {flag.news_release.company.name[:30]}: FAILED {exc}')
                continue
            done += 1
            warn = f' [{len(terms.get("warnings") or [])} warning(s)]' if terms.get('warnings') else ''
            self.stdout.write(
                f'  #{flag.id:<5} {flag.news_release.company.name[:28]:<28} '
                f'{terms["stage"]:<16} {terms.get("total_amount") or "-":>14} '
                f'conf {terms["confidence"]:.2f}{warn} '
                f'[{terms.get("source", "?")}] ({time.monotonic() - t0:.1f}s{", cached" if cached else ""})'
            )
            self.stdout.flush()
        self.stdout.write(self.style.SUCCESS(f'{done} extracted, {failed} failed'))

    def renormalise(self, opts):
        qs = (NewsReleaseFlag.objects.filter(extracted_terms__isnull=False)
              .select_related('news_release__company').defer('news_release__search_vector'))
        if opts['flag']:
            qs = qs.filter(id__in=opts['flag'])
        changed = same = skipped = 0
        for flag in qs.iterator():
            before = {k: v for k, v in (flag.extracted_terms or {}).items() if k != 'raw'}
            terms = extraction.renormalise_flag(flag)
            if terms is None:
                skipped += 1
                continue
            after = {k: v for k, v in terms.items() if k != 'raw'}
            if after == before:
                same += 1
            else:
                changed += 1
        self.stdout.write(self.style.SUCCESS(
            f'renormalised: {changed} changed, {same} unchanged, {skipped} without a cached raw answer'
        ))
