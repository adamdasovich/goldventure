"""
Hide stored industry-news articles that are sponsored content or podcasts.

    python manage.py hide_promoted_news_articles                 # dry run: counts and titles
    python manage.py hide_promoted_news_articles --apply         # is_visible=False, after a backup
    python manage.py hide_promoted_news_articles --restore PATH  # undo from a backup (with --apply)

The scraper now stores these hidden (mcp_servers.news_scraper.is_promotional).
This applies the same rule to what is already stored: on 2026-09-28 it
matched 168 of 2,097 articles (sponsored titles, podcasts, The Northern
Miner's paid 'JV' items), all on the homepage feed as news, and 'sponsored'
was a weekly-report theme. Rows are hidden, never deleted.
--apply writes backend/data_backups/hide_promoted_news_articles-<ts>.json with
each changed id first; --restore makes those ids visible again.
"""
import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core.models import NewsArticle


def write_backup(payload) -> Path:
    folder = Path(settings.BASE_DIR) / 'data_backups'
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'hide_promoted_news_articles-{timezone.now():%Y%m%dT%H%M%S}.json'
    path.write_text(json.dumps(payload, indent=1, default=str, ensure_ascii=False), encoding='utf-8')
    return path


class Command(BaseCommand):
    help = 'Hide sponsored/JV/podcast NewsArticle rows (dry run unless --apply).'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Write, after a JSON backup')
        parser.add_argument('--restore', default=None, help='Backup file whose ids to make visible again')
        parser.add_argument('--show', type=int, default=25, help='Titles to list in the dry run')

    def handle(self, *args, **opts):
        if opts['restore']:
            return self._restore(opts['restore'], opts['apply'])

        # Imported here: the scraper module pulls in crawl4ai at import time.
        from mcp_servers.news_scraper import is_promotional

        # Older rows kept the card's category list in `summary` rather than
        # `tags` ('Latest Videos,News,Promoted Content,VideoSeptember 4, 2026'),
        # so its comma-separated parts count as tags here.
        hits = [
            (a_id, title, url)
            for a_id, title, url, tags, summary in NewsArticle.objects.filter(is_visible=True)
            .values_list('id', 'title', 'url', 'tags', 'summary').iterator()
            if is_promotional(title, url, (tags if isinstance(tags, list) else [])
                              + [p.strip() for p in (summary or '').split(',')])
        ]
        self.stdout.write(f"{len(hits)} visible article(s) are sponsored content or podcasts.")
        for a_id, title, url in hits[:opts['show']]:
            self.stdout.write(f"  #{a_id} {title[:110]}")
        if not hits:
            return
        if not opts['apply']:
            self.stdout.write('Dry run. Re-run with --apply to hide them.')
            return
        path = write_backup({'hidden_ids': [h[0] for h in hits],
                             'titles': {h[0]: h[1] for h in hits}})
        self.stdout.write(f"Backup: {path}")
        n = NewsArticle.objects.filter(id__in=[h[0] for h in hits]).update(is_visible=False)
        self.stdout.write(self.style.SUCCESS(f"{n} article(s) hidden."))

    def _restore(self, path, apply):
        try:
            ids = json.loads(Path(path).read_text(encoding='utf-8'))['hidden_ids']
        except (OSError, ValueError, KeyError) as exc:
            raise CommandError(f'Cannot read {path}: {exc}')
        n = NewsArticle.objects.filter(id__in=ids, is_visible=False).count()
        if not apply:
            self.stdout.write(f"{n} article(s) would be made visible again. Re-run with --apply.")
            return
        n = NewsArticle.objects.filter(id__in=ids, is_visible=False).update(is_visible=True)
        self.stdout.write(self.style.SUCCESS(f"{n} article(s) visible again."))
