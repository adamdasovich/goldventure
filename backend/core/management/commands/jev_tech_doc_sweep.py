"""Ask Jev what kind of document every technical document on file is.

Read-only. The morning audit (verify_overnight_technical_ingestions_task) only
sees the last 26 hours, so it never looks at what was ingested before it
learned to ask Jev: on 2026-09-28 that included 12 releases and decks from
before the audit existed, the NI 43-101 instrument itself and the documents
the regexes never read past 50 chunks. This runs the audit's own question
(core/tech_doc_decisions.py) over the whole corpus and prints the documents
sorted by p(technical_report), lowest first, with the class, the confidence
and what the audit would do with the verdict at the current thresholds.

One Jev call per document, about 2.8k input tokens: the 331 documents on
file took 925k tokens, about $0.04. Nothing is written; to remove a document, pick its id
from this listing and use `manage.py audit_technical_corpus --apply --ids`.

    manage.py jev_tech_doc_sweep                    # every technical document
    manage.py jev_tech_doc_sweep --since 2026-09-05
    manage.py jev_tech_doc_sweep --ids 3354 3432
"""
from collections import Counter
from datetime import datetime

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count
from django.utils import timezone

from core import jev
from core import tech_doc_decisions as tdd
from core.models import Document, DocumentChunk
from core.tasks import _AUDIT_MAX_CHUNKS, _REPORT_STRUCTURE, _TECHNICAL_DOC_TYPES


class Command(BaseCommand):
    help = ("Read-only: ask Jev the morning audit's document-kind question about every technical "
            "document and list them by p(technical_report).")

    def add_arguments(self, parser):
        parser.add_argument('--ids', type=int, nargs='+', action='extend',
                            help='Only these document ids')
        parser.add_argument('--since', help='Only documents created on or after YYYY-MM-DD')
        parser.add_argument('--limit', type=int, default=500,
                            help='Stop after this many Jev calls (default 500)')

    def handle(self, *args, **opts):
        if not jev.is_enabled():
            raise CommandError('Jev is not configured (TYPESAFE_API_KEY / JEV_ENABLED); nothing to sweep.')

        qs = (Document.objects.filter(document_type__in=_TECHNICAL_DOC_TYPES)
              .select_related('company').annotate(n=Count('chunks')).order_by('id'))
        if opts['ids']:
            qs = qs.filter(id__in=opts['ids'])
        if opts['since']:
            since = timezone.make_aware(datetime.strptime(opts['since'], '%Y-%m-%d'))
            qs = qs.filter(created_at__gte=since)

        rows, unanswered, calls, tokens = [], [], 0, 0
        for doc in qs:
            if doc.n == 0:
                continue
            if calls >= opts['limit']:
                self.stdout.write(self.style.WARNING(f"Stopped at --limit {opts['limit']} calls."))
                break
            texts = list(DocumentChunk.objects.filter(document_id=doc.id)
                         .order_by('chunk_index').values_list('text', flat=True)[:2])
            first = texts[0] or ''
            calls += 1
            assessment = tdd.assess(doc.company.name, doc.file_url, doc.n, first,
                                    texts[1] if len(texts) > 1 else '')
            if assessment is None:
                unanswered.append(doc.id)
                continue
            tokens += assessment.input_tokens
            verdict = tdd.decide(assessment, doc.n, max_revert_chunks=_AUDIT_MAX_CHUNKS,
                                 report_structure=bool(_REPORT_STRUCTURE.search(first[:3000])))
            rows.append((doc, assessment, verdict))

        rows.sort(key=lambda r: (r[1].p_report, r[0].id))
        keep_at, revert_at, auto_revert = tdd.thresholds()
        self.stdout.write(
            f"{len(rows)} documents answered, {len(unanswered)} unanswered; thresholds keep >= "
            f"{keep_at:.2f}, revert <= {revert_at:.2f}, auto-revert {'ON' if auto_revert else 'off'}.\n"
            f"Sorted by p(technical_report); 'would revert' = every revert condition holds.\n")
        for doc, a, v in rows:
            action = 'WOULD REVERT' if v.would_revert else v.action
            self.stdout.write(
                f"{a.p_report:5.2f}  {a.kind:<29} conf={a.confidence:.2f}  {action:<12} "
                f"{doc.id:>5}  {doc.created_at:%Y-%m-%d}  chunks={doc.n:<5} "
                f"{doc.company.name[:26]:<26}  {tdd.filename_of(doc.file_url)[:70]}")

        by_kind = Counter(a.kind for _, a, _ in rows)
        by_action = Counter('would revert' if v.would_revert else v.action for _, _, v in rows)
        self.stdout.write(f"\nBy kind: {dict(by_kind.most_common())}")
        self.stdout.write(f"By audit action: {dict(by_action.most_common())}")
        if unanswered:
            self.stdout.write(self.style.WARNING(f"No answer from Jev for: {unanswered}"))
        self.stdout.write(f"{calls} Jev calls, {tokens:,} input tokens "
                          f"(about ${tokens * 0.042 / 1_000_000:.4f}). Nothing was changed.")
