"""Find the closing release for rounds whose closing was never flagged.

The review queue holds announcements (and upsizes, and tranches) of rounds
that closed months ago, but the closing release itself was not caught by
the keyword flagger. This looks for it: for every pending flag whose stage
is announcement / upsize / tranche_closing and whose company has no
pending final-closing flag, scan the company's stored releases for a later
closing-worded release, read it with Claude, and flag it when it is a
final closing (or a tranche closing). The queue then shows the closing,
"+ Add Closed Financing" on it creates the closed record, and the earlier
flags are dismissed as superseded.

    manage.py backfill_closing_flags                 # list candidates and the cost
    manage.py backfill_closing_flags --apply         # read and flag
    manage.py backfill_closing_flags --apply --browser --limit 40

Billable: one Opus-tier call per candidate release (a few cents each).
Releases already flagged in any status, or dismissed earlier, are skipped.
A new flag is created WITH its terms, so the automatic extraction task
does not run a second call on it.
"""
import re
import time
from datetime import timedelta

from django.core.management.base import BaseCommand

from core import financing_extraction as extraction
from core.models import DismissedNewsURL, NewsRelease, NewsReleaseFlag

CLOSING_WORDS = re.compile(r'\b(clos(e|es|ed|ing)|complet(e|es|ed|ion)|final tranche|second tranche|third tranche)\b', re.I)
FINANCING_WORDS = re.compile(
    r'(placement|financing|offering|tranche|bought deal|\bLIFE\b|units?|flow[\s-]*through|'
    r'subscription|proceeds|shares)', re.I,
)
# Words that make a "closes" headline something else.
NOT_A_ROUND = re.compile(r'\b(acquisition|transaction|merger|arrangement|purchase agreement|sale of|option agreement|earn-in|drill|assay)\b', re.I)


def reads_as_closing(release) -> bool:
    """Whether a release is worth an Opus read as a closing. Jev's
    financing_step on the release at its gate decides when there is one
    (2026-12-08): a tranche or final closing is read; anything else
    (cash from warrants is not a round's closing) is not, which spares a read on "Fully Subscribed" or
    "To Close" headlines the words take. Without an answer, the words:
    closing and financing words, and none of NOT_A_ROUND (which also turned
    away "Closes Private Placement to Fund Drill Program")."""
    from core.release_signals import financing_step
    step = financing_step(getattr(release, 'jev_signals', None))
    if step:
        return step in ('tranche_closing', 'final_closing')
    title = release.title or ''
    return bool(CLOSING_WORDS.search(title) and FINANCING_WORDS.search(title)) and not NOT_A_ROUND.search(title)


EST_COST_PER_RELEASE = 0.045
FOLLOW_STAGES = ('announcement', 'upsize', 'tranche_closing')


class Command(BaseCommand):
    help = 'Flag the closing releases of rounds whose announcement is in the queue but whose closing is not'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--limit', type=int, default=100, help='Most candidate releases to read')
        parser.add_argument('--window-days', type=int, default=240, help='How long after the announcement a closing may come')
        parser.add_argument('--browser', action='store_true', help='Browser fallback for unreadable pages')
        parser.add_argument('--company', type=int, action='append', help='Restrict to company id(s)')

    def handle(self, *args, **opts):
        pending = list(
            NewsReleaseFlag.objects.filter(status='pending')
            .select_related('news_release__company')
            .defer('news_release__search_vector')
            .order_by('news_release__release_date')
        )
        by_company = {}
        for f in pending:
            by_company.setdefault(f.news_release.company_id, []).append(f)

        candidates = []  # (release, the flag it would close out)
        seen_release_ids = set()
        for cid, flags in by_company.items():
            if opts['company'] and cid not in opts['company']:
                continue
            stages = {(f.extracted_terms or {}).get('stage') for f in flags}
            if 'final_closing' in stages:
                continue  # the queue already has the closing; step 1 handles it
            openers = [f for f in flags if (f.extracted_terms or {}).get('stage') in FOLLOW_STAGES]
            if not openers:
                continue
            first = openers[0]
            company = first.news_release.company
            start = first.news_release.release_date
            end = start + timedelta(days=opts['window_days'])
            later = (
                NewsRelease.objects.filter(company=company, release_date__gt=start, release_date__lte=end)
                .filter(financing_flag__isnull=True)
                .order_by('release_date')
            )
            for r in later:
                if r.id in seen_release_ids:
                    continue
                title = r.title or ''
                if not reads_as_closing(r):
                    continue
                # With the release date: a closing reads like the upsize
                # dismissed weeks before it (Clean Air, +43 days).
                similar, _ = DismissedNewsURL.is_similar_to_dismissed(
                    company=company, url=r.url, title=title, release_date=r.release_date,
                )
                if similar:
                    continue
                seen_release_ids.add(r.id)
                candidates.append((r, first))

        candidates = candidates[: opts['limit']]
        self.stdout.write(
            f'{len(candidates)} candidate closing release(s) for {len({f.news_release.company_id for _, f in candidates})} '
            f'compan(ies); estimated cost about ${len(candidates) * EST_COST_PER_RELEASE:.2f}'
        )
        for r, f in candidates:
            self.stdout.write(f'  {r.company.name[:28]:<28} {r.release_date}  {r.title[:80]}')
        if not opts['apply']:
            self.stdout.write('Dry run. Re-run with --apply to read and flag them.')
            return

        flagged = other = failed = 0
        for r, first in candidates:
            t0 = time.monotonic()
            try:
                terms = extraction.extract_release(r, allow_browser=opts['browser'])
            except Exception as exc:
                failed += 1
                self.stderr.write(f'  {r.company.name[:28]}: FAILED {exc}')
                continue
            stage = terms.get('stage')
            if stage in ('final_closing', 'tranche_closing'):
                NewsReleaseFlag.objects.get_or_create(
                    news_release=r,
                    defaults={
                        'detected_keywords': ['closing'],
                        'status': 'pending',
                        'detection_source': 'keywords',
                        'extracted_terms': terms,
                        'extracted_at': extraction.timezone.now(),
                        'extraction_model': (terms.get('model') or '')[:60],
                    },
                )
                flagged += 1
                self.stdout.write(
                    f'  FLAGGED {r.company.name[:26]:<26} {stage:<16} {terms.get("total_amount") or "-":>14} '
                    f'conf {terms["confidence"]:.2f} ({time.monotonic() - t0:.1f}s)  {r.title[:60]}'
                )
            else:
                other += 1
                self.stdout.write(f'  skipped {r.company.name[:26]:<26} read as {stage}: {r.title[:60]}')
            self.stdout.flush()
        self.stdout.write(self.style.SUCCESS(f'{flagged} closing(s) flagged, {other} read as something else, {failed} failed'))
