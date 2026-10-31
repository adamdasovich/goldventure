"""Stored tsvector for NewsRelease.full_text, kept by two triggers.

The expression index from 0112 served selective terms, but Postgres costs
to_tsvector() as if it were free, so for a common term, or for the
title/summary regex ORed into the match, it planned a sequential scan and
re-parsed every stored body (83 s a pass on 2026-10-31). A stored column
makes the sequential-scan case a read of the vectors, not a parse.

A nullable column is added without a table rewrite; 0122 backfills it in
chunks and builds the index concurrently, so the live table is never held
under a long lock. Triggers rather than save() hooks: bodies are written
with queryset update() in core/news_bodies.py and rows arrive in bulk.
"""
import django.contrib.postgres.search
from django.db import migrations

TRIGGERS_SQL = """
CREATE TRIGGER news_releases_search_vector_ins
    BEFORE INSERT ON news_releases
    FOR EACH ROW
    EXECUTE FUNCTION tsvector_update_trigger(search_vector, 'pg_catalog.english', full_text);
CREATE TRIGGER news_releases_search_vector_upd
    BEFORE UPDATE OF full_text ON news_releases
    FOR EACH ROW
    WHEN (OLD.full_text IS DISTINCT FROM NEW.full_text)
    EXECUTE FUNCTION tsvector_update_trigger(search_vector, 'pg_catalog.english', full_text);
"""

DROP_TRIGGERS_SQL = """
DROP TRIGGER IF EXISTS news_releases_search_vector_ins ON news_releases;
DROP TRIGGER IF EXISTS news_releases_search_vector_upd ON news_releases;
"""


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0120_audit_2026_10_24_b'),
    ]

    operations = [
        migrations.AddField(
            model_name='newsrelease',
            name='search_vector',
            field=django.contrib.postgres.search.SearchVectorField(
                editable=False, null=True,
                help_text="to_tsvector('english', full_text), kept by database triggers (migration 0121)",
            ),
        ),
        migrations.RunSQL(TRIGGERS_SQL, reverse_sql=DROP_TRIGGERS_SQL),
    ]
