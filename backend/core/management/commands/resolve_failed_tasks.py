"""
Mark pending FailedTaskLog rows whose cause has been fixed as 'ignored'.

    python manage.py resolve_failed_tasks                        # dry run, defaults below
    python manage.py resolve_failed_tasks --apply
    python manage.py resolve_failed_tasks --task core.tasks.X --exception ValueError --apply

Defaults are the backlog of 2026-09-28: 709 pending rows from
core.tasks.scrape_mining_news_task, DataError (583, "value too long for type
character varying(200)": a scraped URL longer than NewsArticle's 200-character
URLFields) and InterfaceError (126, "connection already closed" on the scrape's
executor thread). Both causes are fixed in mcp_servers/news_scraper.py. Rows
are kept, with a review note, not deleted; --apply writes
backend/data_backups/resolve_failed_tasks-<timestamp>.json first, with each
row's id and prior status, review_notes, reviewed_at and reviewed_by.
"""
import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from django.db.models import Count
from django.utils import timezone

from core.models import FailedTaskLog

DEFAULT_TASK = 'core.tasks.scrape_mining_news_task'
DEFAULT_EXCEPTIONS = ['DataError', 'InterfaceError']
DEFAULT_NOTE = ('Cause fixed 2026-09-28: over-length article URLs are skipped or trimmed, '
                'one bad article no longer fails the job, and stale connections are closed '
                'before the first query (mcp_servers/news_scraper.py).')


def write_backup(payload) -> Path:
    folder = Path(settings.BASE_DIR) / 'data_backups'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'resolve_failed_tasks-{timezone.now():%Y%m%dT%H%M%S}.json'
    path.write_text(json.dumps(payload, indent=1, default=str, ensure_ascii=False), encoding='utf-8')
    return path


class Command(BaseCommand):
    help = "Mark fixed FailedTaskLog rows as ignored, with a note (dry run unless --apply)."

    def add_arguments(self, parser):
        parser.add_argument('--task', default=DEFAULT_TASK, help=f'Task name (default {DEFAULT_TASK})')
        parser.add_argument('--exception', action='append', default=None,
                            help=f"Exception type; repeatable (default {' and '.join(DEFAULT_EXCEPTIONS)})")
        parser.add_argument('--before', default=None,
                            help='Only rows created before this date (YYYY-MM-DD), e.g. the deploy date')
        parser.add_argument('--note', default=DEFAULT_NOTE, help='review_notes text')
        parser.add_argument('--apply', action='store_true', help='Write, after a JSON backup')

    def handle(self, *args, **opts):
        exceptions = opts['exception'] or DEFAULT_EXCEPTIONS
        qs = FailedTaskLog.objects.filter(status='pending', task_name=opts['task'],
                                          exception_type__in=exceptions)
        if opts['before']:
            qs = qs.filter(created_at__date__lt=opts['before'])
        counts = list(qs.values_list('exception_type').annotate(n=Count('id')).order_by('-n'))
        total = sum(n for _, n in counts)
        self.stdout.write(f"{total} pending row(s) for {opts['task']}: "
                          + (', '.join(f'{e} {n}' for e, n in counts) or 'none'))
        if not total:
            return
        if not opts['apply']:
            self.stdout.write("Dry run. Re-run with --apply to mark them 'ignored'.")
            return
        # Every field --apply overwrites, so the backup is a full restore.
        rows = list(qs.values('id', 'status', 'review_notes', 'reviewed_at', 'reviewed_by_id'))
        ids = [r['id'] for r in rows]
        path = write_backup({'task': opts['task'], 'exceptions': exceptions, 'rows': rows})
        self.stdout.write(f"Backup: {path}")
        n = FailedTaskLog.objects.filter(id__in=ids).update(
            status='ignored', review_notes=opts['note'], reviewed_at=timezone.now())
        self.stdout.write(self.style.SUCCESS(f"{n} row(s) marked ignored."))
