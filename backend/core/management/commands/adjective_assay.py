"""The Adjective Assay (core/adjective_assay.py) by hand.

  manage.py adjective_assay                     dry run: how many rows are due
  manage.py adjective_assay --apply             score every due row (the backfill)
  manage.py adjective_assay --release ID        print one release's assay, hits and all
  manage.py adjective_assay --cutoffs           the band edges in use

Run as the service user. The sweep (tasks_assay.score_releases_task) does
the same for 800 rows every 30 minutes.
"""
from django.core.management.base import BaseCommand

from core import adjective_assay as aa


class Command(BaseCommand):
    help = "Score release texts with the Adjective Assay (dry run by default)."

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--release', type=int)
        parser.add_argument('--cutoffs', action='store_true')
        parser.add_argument('--batch', type=int, default=1000)

    def handle(self, *args, **opts):
        from core.models import NewsRelease
        if opts['cutoffs']:
            self.stdout.write(f"version {aa.VERSION}, cutoffs (50th, 80th, 95th): {aa.cutoffs()}")
            return
        if opts['release']:
            r = NewsRelease.objects.get(id=opts['release'])
            names = aa.names_for([r.company_id]).get(r.company_id, ())
            res = aa.assay(r.full_text or '', r.title or '', names, aa.labs_on_file())
            data = res.as_dict()
            self.stdout.write(f"R{r.id} {r.title}")
            self.stdout.write(f"score {data['score']}  P {data['promotion']}  E {data['evidence']}  "
                              f"figures {data['figures']}  table rows {data['table_rows']}  QP {data['qp']}  "
                              f"lab {data['lab']}  QA/QC {data['qaqc']}  words {data['words']} "
                              f"(scored {data['body_words']})  band {aa.band_info(res.score)}")
            for h in res.hits:
                at = h.start
                src = r.title if h.where == 'headline' else res.body
                self.stdout.write(f"  {h.label:20} x{h.weight}  ...{src[max(0, at - 70):at + len(h.text) + 70]}...")
            return
        due = NewsRelease.objects.filter(aa.due_q()).count()
        self.stdout.write(f"due: {due}")
        if not opts['apply']:
            self.stdout.write('Dry run: --apply scores them.')
            return
        done = 0
        while True:
            counts = aa.score_rows(limit=opts['batch'])
            done += counts['rows']
            self.stdout.write(f"  {counts}  ({done} so far)")
            if counts['rows'] < opts['batch']:
                break
        self.stdout.write(f"cutoffs now: {aa.cutoffs()}")
