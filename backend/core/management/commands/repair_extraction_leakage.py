"""Repair records that stored a tool call's own markup as data.

Claude occasionally serialises the rest of its call into the string value
it is writing, so a financing's `lead_agent` holds

    Canaccord Genuity</parameter><parameter name="use_of_proceeds">Proceeds will...

and `use_of_proceeds` holds the next fragment. Every value is a valid
string, so it passed validation, reached the database and rendered on
/closed-financings. core.financing_extraction.repair_leaked_params undoes
it for new reads; this replays the same repair over what is already stored.

    manage.py repair_extraction_leakage            # list what would change
    manage.py repair_extraction_leakage --apply

Financings (lead_agent / use_of_proceeds / notes) and the cached
`NewsReleaseFlag.extracted_terms` are both repaired. Nothing is re-read
from the model, so this costs nothing.
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from core.financing_extraction import LEAKED_PARAM_RE, STRAY_MARKUP_RE, repair_leaked_params
from core.models import Financing, NewsReleaseFlag

FIELDS = ('lead_agent', 'use_of_proceeds', 'notes')


def _contaminated(value) -> bool:
    """Both shapes: a leaked parameter pair, and a lone closing tag left
    behind ("</antml>"), which repair_leaked_params also strips."""
    return isinstance(value, str) and bool(
        LEAKED_PARAM_RE.search(value) or STRAY_MARKUP_RE.search(value)
    )


class Command(BaseCommand):
    help = "Undo tool-call markup stored in financing text fields and cached extraction terms"

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--limit', type=int, default=0, help='Most records to touch (0 = all)')

    def handle(self, *args, **opts):
        fin_changes, flag_changes = [], []

        for f in Financing.objects.all():
            if not any(_contaminated(getattr(f, name)) for name in FIELDS):
                continue
            before = {name: getattr(f, name) or '' for name in FIELDS}
            after, repaired = repair_leaked_params(before)
            if after != before:
                fin_changes.append((f, before, after, repaired))

        for flag in (NewsReleaseFlag.objects.filter(extracted_terms__isnull=False)
                     .select_related('news_release__company').defer('news_release__search_vector')):
            terms = flag.extracted_terms or {}
            if not any(_contaminated(terms.get(name)) for name in FIELDS):
                continue
            raw = terms.get('raw') or {}
            new_raw, _ = repair_leaked_params(raw) if raw else ({}, [])
            fixed = {name: terms.get(name) or '' for name in FIELDS}
            fixed, repaired = repair_leaked_params(fixed)
            flag_changes.append((flag, terms, fixed, new_raw, repaired))

        if opts['limit']:
            fin_changes = fin_changes[: opts['limit']]
            flag_changes = flag_changes[: opts['limit']]

        for f, before, after, repaired in fin_changes[:20]:
            self.stdout.write(f'  financing #{f.id} {f.company.name[:24]} {"(deleted)" if f.is_deleted else ""} {repaired}')
            for name in repaired:
                self.stdout.write(f'      {name}: {before.get(name, "")[:70]!r}')
                self.stdout.write(f'        -> {after.get(name, "")[:70]!r}')
        self.stdout.write(f'{len(fin_changes)} financing(s) and {len(flag_changes)} flag(s) to repair')
        if not opts['apply']:
            self.stdout.write('Dry run. Re-run with --apply.')
            return

        with transaction.atomic():
            for f, _before, after, _repaired in fin_changes:
                for name in FIELDS:
                    setattr(f, name, after.get(name, '') or '')
                f.save(update_fields=list(FIELDS) + ['updated_at'])
            for flag, terms, fixed, new_raw, _repaired in flag_changes:
                updated = dict(terms)
                updated.update(fixed)
                if new_raw:
                    # Keep the cache self-consistent: the raw answer drives
                    # `--renormalise`, so repair it too.
                    updated['raw'] = new_raw
                flag.extracted_terms = updated
                flag.save(update_fields=['extracted_terms'])
        self.stdout.write(self.style.SUCCESS(
            f'repaired {len(fin_changes)} financing(s) and {len(flag_changes)} flag(s)'
        ))
