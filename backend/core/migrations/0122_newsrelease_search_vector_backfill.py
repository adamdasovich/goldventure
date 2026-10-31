"""Backfill NewsRelease.search_vector in chunks, index it concurrently, and
drop the expression index it replaces. Non-atomic: each chunk is its own
short transaction (row locks only), and CREATE INDEX CONCURRENTLY cannot
run inside one. Rows the triggers from 0121 already filled are skipped.

Deploy order matters: code that filters on search_vector (news_search,
people_search_person) finds only title hits for rows this backfill has
not reached yet, with no error. Run migrate to completion before the
gunicorn reload; a worker recycled by --max-requests inside the window
(about four minutes on 19k rows, 2026-10-31) serves thin results until it
ends. create_index_if_missing makes a re-run work after a migrate that
died mid-build (an INVALID index is dropped and rebuilt) or after the
build (a valid index is kept; Django's own CREATE INDEX CONCURRENTLY has
no IF NOT EXISTS and would fail with 'relation already exists').
"""
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.operations import RemoveIndexConcurrently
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


def create_index_if_missing(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cur:
        cur.execute(
            "SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass('news_releases_search_gin')"
        )
        row = cur.fetchone()
        if row is not None and row[0]:
            return
        if row is not None:
            cur.execute('DROP INDEX CONCURRENTLY IF EXISTS news_releases_search_gin')
        cur.execute('CREATE INDEX CONCURRENTLY news_releases_search_gin '
                    'ON news_releases USING gin (search_vector)')


def drop_index(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cur:
        cur.execute('DROP INDEX CONCURRENTLY IF EXISTS news_releases_search_gin')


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
                    index=GinIndex(fields=['search_vector'], name='news_releases_search_gin'),
                ),
            ],
            database_operations=[
                migrations.RunPython(create_index_if_missing, drop_index),
            ],
        ),
        RemoveIndexConcurrently(
            model_name='newsrelease',
            name='news_releases_fulltext_gin',
        ),
    ]
