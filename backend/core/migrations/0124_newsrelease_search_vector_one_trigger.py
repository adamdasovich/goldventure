"""One UPDATE trigger for NewsRelease.search_vector instead of two, and the
field marked serialize=False (a no-op in SQL).

0121 refilled the vector when full_text changed; 0123 refilled it when an
UPDATE would leave it NULL (a save() of an instance that never loaded it).
A body update on a NULL-vector row therefore parsed the body twice. The
two conditions become one WHEN clause on one trigger. BEFORE UPDATE on the
whole row rather than UPDATE OF full_text, because the NULL case has to
catch an update that does not list full_text at all.

serialize=False keeps the derived vector out of dumpdata and of the JSON
backups the release-repair commands write (core/management/commands/
_release_backup.py), which otherwise grew by the vector's size (151 MB
across the table against 208 MB of bodies, 2026-10-31).
"""
import django.contrib.postgres.search
from django.db import migrations

ONE_TRIGGER_SQL = """
DROP TRIGGER IF EXISTS news_releases_search_vector_upd ON news_releases;
DROP TRIGGER IF EXISTS news_releases_search_vector_nul ON news_releases;
CREATE TRIGGER news_releases_search_vector_upd
    BEFORE UPDATE ON news_releases
    FOR EACH ROW
    WHEN (NEW.search_vector IS NULL OR OLD.full_text IS DISTINCT FROM NEW.full_text)
    EXECUTE FUNCTION tsvector_update_trigger(search_vector, 'pg_catalog.english', full_text);
"""

TWO_TRIGGERS_SQL = """
DROP TRIGGER IF EXISTS news_releases_search_vector_upd ON news_releases;
DROP TRIGGER IF EXISTS news_releases_search_vector_nul ON news_releases;
CREATE TRIGGER news_releases_search_vector_upd
    BEFORE UPDATE OF full_text ON news_releases
    FOR EACH ROW
    WHEN (OLD.full_text IS DISTINCT FROM NEW.full_text)
    EXECUTE FUNCTION tsvector_update_trigger(search_vector, 'pg_catalog.english', full_text);
CREATE TRIGGER news_releases_search_vector_nul
    BEFORE UPDATE ON news_releases
    FOR EACH ROW
    WHEN (NEW.search_vector IS NULL)
    EXECUTE FUNCTION tsvector_update_trigger(search_vector, 'pg_catalog.english', full_text);
"""


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0123_newsrelease_search_vector_heal'),
    ]

    operations = [
        migrations.AlterField(
            model_name='newsrelease',
            name='search_vector',
            field=django.contrib.postgres.search.SearchVectorField(
                editable=False, null=True, serialize=False,
                help_text="to_tsvector('english', full_text), kept by database triggers (migrations 0121/0124)",
            ),
        ),
        migrations.RunSQL(ONE_TRIGGER_SQL, reverse_sql=TWO_TRIGGERS_SQL),
    ]
