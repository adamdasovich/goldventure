"""Release-body tracking on news_releases, and full-text GIN indexes on
news_releases.full_text and document_chunks.text.

The indexes let the keyword searches (the news_search tool's keyword mode,
the people tool, the technical-report BM25 arm) find a name or a rare term
through an index instead of a sequential scan (3-4 s a term on the
284 MB chunk table, measured 2026-10-14). Built CONCURRENTLY, so the
scrapers keep writing while they build.
"""
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.operations import AddIndexConcurrently
from django.contrib.postgres.search import SearchVector
from django.db import migrations, models


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ('core', '0111_news_chunk_fts_index'),
    ]

    operations = [
        migrations.AddField(
            model_name='newsrelease',
            name='body_status',
            field=models.CharField(
                blank=True, default='', max_length=12,
                choices=[('', 'Not tried'), ('stored', 'Stored'), ('short', 'Too short or empty'),
                         ('challenge', 'Bot challenge'), ('not_found', 'Not found'),
                         ('duplicate', 'Template page'), ('unsafe', 'Unsafe URL'),
                         ('error', 'Fetch error'), ('rejected', 'Rejected by the summariser')],
                help_text='Outcome of the last body fetch (core/news_bodies.py)',
            ),
        ),
        migrations.AddField(
            model_name='newsrelease',
            name='body_attempts',
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='newsrelease',
            name='body_checked_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        AddIndexConcurrently(
            model_name='newsrelease',
            index=GinIndex(SearchVector('full_text', config='english'), name='news_releases_fulltext_gin'),
        ),
        AddIndexConcurrently(
            model_name='documentchunk',
            index=GinIndex(SearchVector('text', config='english'), name='document_chunks_text_gin'),
        ),
    ]
