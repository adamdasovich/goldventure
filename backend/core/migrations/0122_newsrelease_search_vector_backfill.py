"""Backfill NewsRelease.search_vector in chunks, index it concurrently, and
drop the expression index it replaces. Non-atomic: each chunk is its own
short transaction (row locks only), and CREATE INDEX CONCURRENTLY cannot
run inside one. Rows the triggers from 0121 already filled are skipped.

Deploy order matters: code that filters on search_vector (news_search,
people_search_person) finds only title hits for rows this backfill has
not reached yet, with no error. Run migrate to completion before the
gunicorn reload; a worker recycled by --max-requests inside the window
(about four minutes on 19k rows, 2026-10-31) serves thin results until it
ends. The index build (core/migrations/_search_index.py) makes a re-run
work after a migrate that died mid-build (an INVALID index is dropped and
rebuilt) or after the build (a valid index is kept; Django's own CREATE
INDEX CONCURRENTLY has no IF NOT EXISTS and would fail with 'relation
already exists').
"""
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.operations import RemoveIndexConcurrently
from django.contrib.postgres.search import SearchVector
from django.db import migrations, transaction

from core.migrations._search_index import create_index_if_missing, drop_index

CHUNK = 250
INDEX = 'news_releases_search_gin'


def backfill(apps, schema_editor):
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


def build_index(apps, schema_editor):
    with schema_editor.connection.cursor() as cur:
        create_index_if_missing(cur, INDEX, 'news_releases', 'search_vector')


def remove_index(apps, schema_editor):
    with schema_editor.connection.cursor() as cur:
        drop_index(cur, INDEX)


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ('core', '0121_newsrelease_search_vector'),
    ]

    operations = [
        migrations.RunPython(backfill, migrations.RunPython.noop),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddIndex(
                    model_name='newsrelease',
                    index=GinIndex(fields=['search_vector'], name=INDEX),
                ),
            ],
            database_operations=[
                migrations.RunPython(build_index, remove_index),
            ],
        ),
        RemoveIndexConcurrently(
            model_name='newsrelease',
            name='news_releases_fulltext_gin',
        ),
    ]
