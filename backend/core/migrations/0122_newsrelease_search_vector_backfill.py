"""Backfill NewsRelease.search_vector in chunks, index it concurrently, and
drop the expression index it replaces. Non-atomic: each chunk is its own
short transaction (row locks only), and CREATE INDEX CONCURRENTLY cannot
run inside one. Rows the triggers from 0121 already filled are skipped.
"""
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.operations import AddIndexConcurrently, RemoveIndexConcurrently
from django.contrib.postgres.search import SearchVector
from django.db import migrations, transaction

CHUNK = 250


def backfill(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cur:
        cur.execute("SELECT id FROM news_releases WHERE search_vector IS NULL ORDER BY id")
        ids = [r[0] for r in cur.fetchall()]
    for i in range(0, len(ids), CHUNK):
        chunk = ids[i:i + CHUNK]
        with transaction.atomic(using=schema_editor.connection.alias):
            with schema_editor.connection.cursor() as cur:
                cur.execute(
                    "UPDATE news_releases "
                    "SET search_vector = to_tsvector('english', COALESCE(full_text, '')) "
                    "WHERE id = ANY(%s) AND search_vector IS NULL",
                    [chunk],
                )


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ('core', '0121_newsrelease_search_vector'),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
        AddIndexConcurrently(
            model_name='newsrelease',
            index=GinIndex(fields=['search_vector'], name='news_releases_search_gin'),
        ),
        RemoveIndexConcurrently(
            model_name='newsrelease',
            name='news_releases_fulltext_gin',
        ),
    ]
