"""
Classify (or re-classify) the sections of processed financial documents and
re-index their chunks in ChromaDB with section metadata.

    # Everything the finalize task would pick up, in this process
    python manage.py classify_financial_sections

    # One document, by Document id or FinancialDocument id
    python manage.py classify_financial_sections --document-id 4521
    python manage.py classify_financial_sections --financial-id 88

    # Re-run over already-processed rows (after a classifier change)
    python manage.py classify_financial_sections --reprocess --limit 200

    # Show the ranges the classifier would produce, write nothing
    python manage.py classify_financial_sections --document-id 4521 --dry-run --show

Builds a RAGManager for the ChromaDB upsert, so run it on the server inside
the venv, not under the 850M default Celery worker.
"""

from django.core.management.base import BaseCommand, CommandError

from core.models import FinancialDocument


class Command(BaseCommand):
    help = 'Classify statement / MD&A sections of processed financial documents and index them'

    def add_arguments(self, parser):
        parser.add_argument('--document-id', type=int, help='Document id')
        parser.add_argument('--financial-id', type=int, help='FinancialDocument id')
        parser.add_argument('--reprocess', action='store_true',
                            help='Include rows already marked processed')
        parser.add_argument('--limit', type=int, default=100)
        parser.add_argument('--dry-run', action='store_true')
        parser.add_argument('--show', action='store_true', help='Print the section ranges')
        parser.add_argument('--no-chroma', action='store_true',
                            help='Write sections and titles but skip the ChromaDB upsert')

    def handle(self, *args, **opts):
        from core.financial_sections import classify_chunks
        from core.tasks_financials import _chroma_collection, finalize_one, pipeline_config

        qs = FinancialDocument.objects.filter(document__isnull=False).select_related('document', 'company')
        if opts.get('document_id'):
            qs = qs.filter(document_id=opts['document_id'])
        elif opts.get('financial_id'):
            qs = qs.filter(id=opts['financial_id'])
        elif not opts['reprocess']:
            qs = qs.filter(status__in=['queued', 'discovered'])
        rows = list(qs.order_by('-updated_at')[:opts['limit']])
        if not rows:
            raise CommandError('No matching financial documents with a linked Document')

        if opts['show']:
            for fd in rows:
                chunks = list(fd.document.chunks.order_by('chunk_index')
                              .values_list('chunk_index', 'section_title', 'text'))
                self.stdout.write(self.style.MIGRATE_HEADING(
                    f"\n{fd.company.name} — {fd.display_title()} (document {fd.document_id}, "
                    f"{len(chunks)} chunks)"))
                for r in classify_chunks(chunks, fd.doc_kind):
                    self.stdout.write(f"  [{r['first_chunk_index']:>3}-{r['last_chunk_index']:<3}] "
                                      f"{r['section_type']:<18} {r['heading'][:70]}")

        collection = None if (opts['dry_run'] or opts['no_chroma']) else _chroma_collection()
        cfg = pipeline_config()
        outcomes = {}
        for fd in rows:
            tag = finalize_one(fd, collection, cfg, dry_run=opts['dry_run'])
            outcomes[tag] = outcomes.get(tag, 0) + 1
            self.stdout.write(f"  {fd.id:>6} {fd.company.name[:30]:<30} {fd.period_label:<10} {tag}")
        self.stdout.write(self.style.SUCCESS(f"Outcomes: {outcomes}"))
