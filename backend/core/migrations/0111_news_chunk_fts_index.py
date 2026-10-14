"""Full-text GIN index on news_chunks.text.

The keyword arm of the news retriever (bm25_search_postgres) used to score
only the 2,000 newest chunks platform-wide, days of news out of 145,000, so
a name or a rare term from months back never reached it. It now filters
candidates through this index first. Built CONCURRENTLY: the table is
284 MB and the scrapers write to it.
"""
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.operations import AddIndexConcurrently
from django.contrib.postgres.search import SearchVector
from django.db import migrations


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ('core', '0110_index_held_price'),
    ]

    operations = [
        AddIndexConcurrently(
            model_name='newschunk',
            index=GinIndex(SearchVector('text', config='english'), name='news_chunks_text_fts_gin'),
        ),
    ]
