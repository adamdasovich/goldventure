"""Set Financing.is_life where the source release says the round was a LIFE
offering. Reviewable: prints the matches, writes nothing without --apply.

    manage.py backfill_life_flag            # list candidates
    manage.py backfill_life_flag --apply    # set is_life=True on them

Matches the word LIFE (upper case, whole word) or the phrase "listed issuer
financing exemption" in the flag's release title or the financing notes.
"""
import re

from django.core.management.base import BaseCommand
from django.db.models import Q

from core.models import Financing

# The acronym must be upper case: "life of mine" and "shelf life" are not it.
LIFE_ACRONYM_RE = re.compile(r'\bLIFE\b')
LIFE_PHRASE_RE = re.compile(r'listed issuer financing exemption', re.I)


def mentions_life(text: str) -> bool:
    if not text:
        return False
    return bool(LIFE_ACRONYM_RE.search(text) or LIFE_PHRASE_RE.search(text))


class Command(BaseCommand):
    help = 'Set is_life on financings whose source release names the LIFE exemption'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write the flag; otherwise list only')

    def handle(self, *args, **opts):
        qs = (
            Financing.objects.filter(is_deleted=False, is_life=False)
            .filter(Q(financing_type__in=Financing.EQUITY_TYPES))
            .select_related('company', 'source_news_flag__news_release')
            .defer('source_news_flag__news_release__search_vector')
        )
        hits = []
        for f in qs:
            title = ''
            if f.source_news_flag_id and f.source_news_flag.news_release_id:
                title = f.source_news_flag.news_release.title or ''
            if mentions_life(title) or mentions_life(f.notes):
                hits.append((f, title))

        for f, title in hits:
            self.stdout.write(f'#{f.id:<5} {f.company.name[:36]:<36} {f.announced_date}  {title[:80]}')
        self.stdout.write(f'{len(hits)} financing(s) name the LIFE exemption')

        if not opts['apply']:
            self.stdout.write('Dry run. Re-run with --apply to set is_life=True.')
            return
        n = Financing.objects.filter(id__in=[f.id for f, _ in hits]).update(is_life=True)
        self.stdout.write(self.style.SUCCESS(f'is_life set on {n} financing(s)'))
