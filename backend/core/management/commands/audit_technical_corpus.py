"""List technical documents that are probably not technical reports.

The morning audit (verify_overnight_technical_ingestions_task) only looks back
26 hours and, before 2026-09-28, skipped everything over 50 chunks without a
word, so what it missed is still in the corpus the assistant retrieves from.
Replayed over the 331 technical documents on file that day, its rules find:

  would revert (announcement-shaped, <= 50 chunks): 440 (Alderon release),
    1004-1006 (Lahontan releases), 1813 (Cairo release), 1893 (Koryx
    release), 2347-2349 (Resouro ASX announcements)
  for review (15): the Nalcor gas-well report (3770, 646 chunks), the AZGS
    paper (3510), Wallbridge's ESG report (3411), Scottie's assessment report
    (3354, 2,995 chunks), two labelled figures (3499, 3506), decks (751, 1573,
    2343), the NI 43-101 instrument itself (2380, bcsc.bc.ca), Nord's 1987
    study from a government blob store (3365), the garbled-text Labola reports
    (1504/1505), a duplicate (3403 of 3402), and one false alarm (100, a 2004
    diamond evaluation).

Not listed, because no rule can tell: historic reports kept under current
companies (3432 Cameco 1999, 3767 Lara 2004), superseded versions of a
report (3384 is a near-copy of 823), and another company's report on a
company's own site (3379, Maple Gold's Douay report under Globex).

Nothing here decides. The default is a read-only listing; --apply reverts
ONLY the ids you name, the same way the audit does (job cancelled so the URL
never re-queues, flag reopened with candidates, document and chunks deleted,
ChromaDB vectors removed by the post_delete signal). Deleting a document does
not touch ResourceEstimate / EconomicStudy rows, which link by report_url; the
listing counts them so they can be checked by hand.

    manage.py audit_technical_corpus                        # everything; dry run
    manage.py audit_technical_corpus --since 2026-09-05
    manage.py audit_technical_corpus --ids 440 1004 1005    # just these
    manage.py audit_technical_corpus --apply --ids 440 1004 --reason "is a news release"

--apply writes data_backups/audit_technical_corpus-<timestamp>.json first:
every document row, all its chunks (text and chroma_id), its jobs and their
flags — what a restore needs to put the rows back and re-embed them.
"""
import json
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Count
from django.forms.models import model_to_dict
from django.utils import timezone

from core.models import (
    Document, DocumentChunk, DocumentProcessingJob, EconomicStudy,
    NewsReportFlag, ResourceEstimate,
)
from core.tasks import (
    _AUDIT_MAX_CHUNKS, _AUDIT_MIN_TEXT_CHARS, _IMAGE_MARKER,
    _TECHNICAL_DOC_TYPES, _reads_as_announcement, _revert_technical_document,
    _technical_review_reasons,
)

ACTOR = 'a manual corpus review (audit_technical_corpus)'


def backup_dir() -> Path:
    return Path(settings.BASE_DIR) / 'data_backups'


def assess(doc, count):
    """(revert_reason or None, review_reasons) for one document, as the
    morning audit would judge it with no time window."""
    chunks = doc.chunks.order_by('chunk_index')
    texts = [c.text or '' for c in (chunks if count <= _AUDIT_MAX_CHUNKS else chunks[:3])]
    if not texts:
        return None, ['has no chunks']
    if count <= _AUDIT_MAX_CHUNKS:
        meaningful = sum(len(_IMAGE_MARKER.sub('', t).strip()) for t in texts)
        if meaningful < _AUDIT_MIN_TEXT_CHARS:
            return (f'contains no searchable text ({meaningful} chars beyond '
                    f'image markers)'), []
        if _reads_as_announcement(texts[0]):
            return 'opens like a news release, not a technical report', []
    return None, _technical_review_reasons(doc, texts, count)


class Command(BaseCommand):
    help = ("List technical documents the morning audit would revert or send to "
            "review, across the whole corpus. --apply --ids reverts named ids only.")

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true',
                            help='Revert the documents named by --ids (after a JSON backup).')
        parser.add_argument('--ids', type=int, nargs='+', action='extend',
                            help='Only these document ids (required with --apply)')
        parser.add_argument('--since', help='Only documents created on or after YYYY-MM-DD')
        parser.add_argument('--company', type=int, nargs='+', action='extend',
                            help='Only these company ids')
        parser.add_argument('--reason', default='was judged not to be a technical report',
                            help='Recorded on the cancelled job and reopened flags')

    def handle(self, *args, **opts):
        if opts['apply'] and not opts['ids']:
            raise CommandError('--apply reverts only documents named with --ids; '
                               'run without --apply to list candidates first.')

        qs = (Document.objects.filter(document_type__in=_TECHNICAL_DOC_TYPES)
              .select_related('company').annotate(n=Count('chunks')).order_by('id'))
        if opts['ids']:
            qs = qs.filter(id__in=opts['ids'])
        if opts['company']:
            qs = qs.filter(company_id__in=opts['company'])
        if opts['since']:
            since = timezone.make_aware(datetime.strptime(opts['since'], '%Y-%m-%d'))
            qs = qs.filter(created_at__gte=since)

        docs = list(qs)
        revert, review = [], []
        for doc in docs:
            revert_reason, reasons = assess(doc, doc.n)
            if revert_reason:
                revert.append((doc, revert_reason))
            elif reasons:
                review.append((doc, reasons))

        self.stdout.write(f"{len(docs)} technical documents checked: {len(revert)} the "
                          f"audit would revert, {len(review)} for review.")
        for title, rows in (('WOULD REVERT', revert), ('FOR REVIEW', review)):
            self.stdout.write(f"\n{title}")
            for doc, why in rows:
                self._describe(doc, why if isinstance(why, str) else '; '.join(why))

        if not opts['apply']:
            self.stdout.write(self.style.WARNING(
                "\nDry run: nothing changed. Reverting deletes published documents, "
                "so pick ids by hand and pass them with --apply --ids."))
            return

        targets = [d for d in docs if d.id in set(opts['ids'])]
        missing = sorted(set(opts['ids']) - {d.id for d in targets})
        if missing:
            self.stdout.write(self.style.WARNING(f"Not technical documents, skipped: {missing}"))
        if not targets:
            return

        payload = {'documents': [], 'chunks': [], 'jobs': [], 'flags': []}
        for doc in targets:
            payload['documents'].append(model_to_dict(doc) | {
                'id': doc.id, 'created_at': doc.created_at, 'updated_at': doc.updated_at})
            payload['chunks'].extend(DocumentChunk.objects.filter(document_id=doc.id)
                                     .order_by('chunk_index').values())
            jobs = list(DocumentProcessingJob.objects.filter(document_id=doc.id).values())
            payload['jobs'].extend(jobs)
            payload['flags'].extend(NewsReportFlag.objects.filter(
                processing_job_id__in=[j['id'] for j in jobs]).values())
        backup_dir().mkdir(parents=True, exist_ok=True)
        path = backup_dir() / f'audit_technical_corpus-{timezone.now():%Y%m%d-%H%M%S}.json'
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, default=str, ensure_ascii=False)
        self.stdout.write(f"Backup: {path} ({len(payload['documents'])} documents, "
                          f"{len(payload['chunks'])} chunks, {len(payload['jobs'])} jobs, "
                          f"{len(payload['flags'])} flags)")

        done = [_revert_technical_document(doc, opts['reason'], actor=ACTOR) for doc in targets]
        self.stdout.write(self.style.SUCCESS(
            f"Reverted {len(done)} document(s): {done}. Their jobs are cancelled, so the "
            f"URLs will not re-queue; linked flags are reopened."))

    def _describe(self, doc, why):
        first = (doc.chunks.order_by('chunk_index').values_list('text', flat=True).first() or '')
        head = ' '.join(first.split())[:90]
        jobs = list(DocumentProcessingJob.objects.filter(document_id=doc.id)
                    .values_list('id', flat=True))
        flags = NewsReportFlag.objects.filter(processing_job_id__in=jobs).count()
        resources = ResourceEstimate.objects.filter(report_url=doc.file_url).count()
        studies = EconomicStudy.objects.filter(report_url=doc.file_url).count()
        self.stdout.write(
            f"  {doc.id:>5}  {doc.created_at:%Y-%m-%d}  {doc.company.name[:26]:<26}  "
            f"chunks={doc.n:<5} jobs={jobs or '-'} flags={flags} "
            f"resource_rows={resources} study_rows={studies}\n"
            f"         {why}\n         opens {head!r}\n         {doc.file_url}"
        )
