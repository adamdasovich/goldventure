"""The Unimpressed mark (core/terms_mark.py) by hand.

  manage.py terms_marks                    dry run: every mark the rules give today, and what would change
  manage.py terms_marks --apply            store them (what the hourly sweep does)
  manage.py terms_marks --financing ID     print one round's reading, mark or not

Run as the service user. The sweep (tasks_terms_mark.refresh_terms_marks_task)
does the same every hour at :40.
"""
from django.core.management.base import BaseCommand

from core import terms_mark as tm


class Command(BaseCommand):
    help = "Read every live equity round's terms for the Unimpressed mark (dry run by default)."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--financing', type=int)

    def handle(self, *args, **opts):
        if opts['financing']:
            rounds = tm._rounds(financing_ids=[opts['financing']])
            marks = tm.compute(rounds)
            mark = marks.get(opts['financing'])
            fin = next((r for r in rounds if r.id == opts['financing']), None)
            if fin is None:
                self.stdout.write("Not a live equity round (deleted, cancelled, or not equity).")
                return
            self.stdout.write(f"#{fin.id} {fin.company.name} {fin.financing_type} {fin.status} "
                              f"announced {fin.announced_date} closed {fin.closing_date}")
            if not mark:
                self.stdout.write("No mark: fewer than two triggers hold (or no release, or counts that do not agree).")
                return
            self.stdout.write(mark['tooltip'])
            for t in mark['triggers']:
                self.stdout.write(f"  - {t['text']} {t['detail']}")
            return
        rounds = tm._rounds()
        marks = tm.compute(rounds)
        by_id = {r.id: r for r in rounds}
        for fid, mark in sorted(marks.items(), key=lambda kv: by_id[kv[0]].announced_date, reverse=True):
            if mark:
                fin = by_id[fid]
                self.stdout.write(f"#{fid} {fin.company.name} ({fin.announced_date}): {mark['tooltip']}")
        counts = tm.refresh(apply=opts['apply'])
        verb = 'stored' if opts['apply'] else 'would change'
        self.stdout.write(f"{counts['rounds']} rounds read, {counts['marked']} marked; {counts['changed']} {verb}, "
                          f"{counts['cleared']} stale cleared{'' if opts['apply'] else ' (dry run)'}.")
