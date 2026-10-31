"""Refill NewsRelease.search_vector whenever an UPDATE would leave it NULL.

0121's update trigger fires only when full_text itself changes. A Django
save() writes every column from the instance, so an instance built without
the vector loaded (NewsRelease(pk=..., ...).save()) writes search_vector =
NULL with an unchanged full_text, the trigger stays quiet, and the row
silently drops out of every keyword search with nothing to repair it. This
second trigger refills the vector on any UPDATE that would leave it NULL;
the first is unchanged, so an update that does not touch full_text still
compares no bodies. Both are BEFORE ROW triggers and the function is
idempotent, so firing both on one row is harmless.
"""
from django.db import migrations

CREATE_SQL = """
CREATE TRIGGER news_releases_search_vector_nul
    BEFORE UPDATE ON news_releases
    FOR EACH ROW
    WHEN (NEW.search_vector IS NULL)
    EXECUTE FUNCTION tsvector_update_trigger(search_vector, 'pg_catalog.english', full_text);
"""

DROP_SQL = "DROP TRIGGER IF EXISTS news_releases_search_vector_nul ON news_releases;"


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0122_newsrelease_search_vector_backfill'),
    ]

    operations = [
        migrations.RunSQL(CREATE_SQL, reverse_sql=DROP_SQL),
    ]
