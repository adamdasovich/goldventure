"""NewsRelease.search_vector becomes a stored generated column.

0121-0124 kept the tsvector with triggers because the first cut avoided a
table rewrite. Every follow-up (the heal trigger for a NULL written by an
unloaded save(), the fold, serialize=False, the deferring manager's effect
on save()) was a consequence of Python being allowed to write the column.
A generated column is Postgres-owned: Model.save() skips it, there is no
NULL case, no trigger pair to keep in step, and no deploy window in which
rows are unfilled.

Cost, paid once: ADD COLUMN ... GENERATED ALWAYS AS ... STORED rewrites the
table under an ACCESS EXCLUSIVE lock (19k rows, 208 MB of bodies; about a
minute on an idle droplet), so run it in a quiet hour. Non-atomic because
the concurrent index build cannot run in a transaction; the ADD COLUMN is
a single statement and rolls itself back if it fails.

Reverse puts back the nullable trigger-kept column of 0124 with the
vectors unfilled (0122's backfill does not re-run); a reverse past 0122
would refill them.
"""
import django.contrib.postgres.search
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.operations import AddIndexConcurrently, RemoveIndexConcurrently
from django.db import migrations, models

DROP_TRIGGERS_SQL = """
DROP TRIGGER IF EXISTS news_releases_search_vector_ins ON news_releases;
DROP TRIGGER IF EXISTS news_releases_search_vector_upd ON news_releases;
DROP TRIGGER IF EXISTS news_releases_search_vector_nul ON news_releases;
"""

# The 0124 pair, for a reverse.
RECREATE_TRIGGERS_SQL = """
CREATE TRIGGER news_releases_search_vector_ins
    BEFORE INSERT ON news_releases
    FOR EACH ROW
    EXECUTE FUNCTION tsvector_update_trigger(search_vector, 'pg_catalog.english', full_text);
CREATE TRIGGER news_releases_search_vector_upd
    BEFORE UPDATE ON news_releases
    FOR EACH ROW
    WHEN (NEW.search_vector IS NULL OR OLD.full_text IS DISTINCT FROM NEW.full_text)
    EXECUTE FUNCTION tsvector_update_trigger(search_vector, 'pg_catalog.english', full_text);
"""


class Migration(migrations.Migration):
    atomic = False

    dependencies = [
        ('core', '0124_newsrelease_search_vector_one_trigger'),
    ]

    operations = [
        # State only: Meta.base_manager_name = 'objects' (the deferring manager
        # serves forward access too). No SQL.
        migrations.AlterModelOptions(
            name='newsrelease',
            options={'base_manager_name': 'objects', 'ordering': ['-release_date']},
        ),
        RemoveIndexConcurrently(
            model_name='newsrelease',
            name='news_releases_search_gin',
        ),
        migrations.RunSQL(DROP_TRIGGERS_SQL, reverse_sql=RECREATE_TRIGGERS_SQL),
        migrations.RemoveField(
            model_name='newsrelease',
            name='search_vector',
        ),
        migrations.AddField(
            model_name='newsrelease',
            name='search_vector',
            field=models.GeneratedField(
                db_persist=True,
                expression=django.contrib.postgres.search.SearchVector('full_text', config='english'),
                output_field=django.contrib.postgres.search.SearchVectorField(),
                serialize=False,
            ),
        ),
        AddIndexConcurrently(
            model_name='newsrelease',
            index=GinIndex(fields=['search_vector'], name='news_releases_search_gin'),
        ),
    ]
