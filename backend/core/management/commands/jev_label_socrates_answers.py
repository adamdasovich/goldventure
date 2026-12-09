"""
Jev's reading of Socrates answers saved before 2026-12-08
(core.tasks_socrates.label_socrates_turn_task): the outcome, a view on a
stock, a disputed figure, kept on SocratesTurn.jev_labels, and `negative`
set from the outcome. New answers are labelled after each save.

    manage.py jev_label_socrates_answers           # dry run: count
    manage.py jev_label_socrates_answers --apply   # ask and write (~US$0.0003 an answer)

Undo for `negative`: the phrase regex's reading (socrates_quality.is_negative)
of each turn's content; the ids written are printed.
"""
from django.core.management.base import BaseCommand

from core.models import SocratesTurn


class Command(BaseCommand):
    help = "Label saved Socrates answers with Jev (dry run by default)"

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--limit', type=int, default=None)

    def handle(self, *args, **opts):
        from core.tasks_socrates import label_socrates_turn_task
        ids = list(SocratesTurn.objects.filter(role='assistant', jev_labels__isnull=True)
                   .exclude(content='').order_by('id').values_list('id', flat=True))
        if opts['limit']:
            ids = ids[:opts['limit']]
        self.stdout.write(f'{len(ids)} answer(s) without Jev labels.')
        if not opts['apply']:
            self.stdout.write('Dry run. Re-run with --apply to ask and write.')
            return
        before = dict(SocratesTurn.objects.filter(id__in=ids).values_list('id', 'negative'))
        outcomes = {}
        for i in ids:
            outcomes[i] = label_socrates_turn_task(i)
        after = dict(SocratesTurn.objects.filter(id__in=ids).values_list('id', 'negative'))
        changed = [i for i in ids if before.get(i) != after.get(i)]
        tally = {}
        for o in outcomes.values():
            tally[o] = tally.get(o, 0) + 1
        self.stdout.write(f'Outcomes: {tally}. negative changed on {len(changed)}: {changed}')
