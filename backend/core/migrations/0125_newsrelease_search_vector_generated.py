"""NewsRelease.search_vector becomes a stored generated column.

0121-0124 kept the tsvector with triggers because the first cut avoided a
table rewrite. Every follow-up (the heal trigger for a NULL written by an
unloaded save(), the fold, serialize=False, the deferring manager's effect
on save()) was a consequence of Python being allowed to write the column.
A generated column is Postgres-owned: Model.save() skips it, there is no
NULL case, and no trigger pair to keep in step.

Deploy order is the REVERSE of the usual one. Code built before this
migration names search_vector in every INSERT, which Postgres rejects on a
generated column ("cannot insert a non-DEFAULT value"); code built after
it never names the column and works on the 0124 schema. So: pull, reload
gunicorn and restart the workers FIRST, then migrate. (Applied on
2026-10-31 in the documented order; the window held no inserts.)

Cost, paid once: the column swap rewrites the table under an ACCESS
EXCLUSIVE lock. Measured 2026-10-31 on an idle droplet: 2 min 28 s for the
whole migration (19k rows, 208 MB of bodies, the rewrite plus the
concurrent index build). Every query on news_releases queues behind the
lock, so run it in a quiet hour.

Failure behaviour. The swap is ONE statement (DROP COLUMN ..., ADD COLUMN
... GENERATED) inside one transaction opened by the function itself (a
RunPython's atomic flag is ignored inside SeparateDatabaseAndState) with a
10 s lock_timeout: it either completes or rolls back to the 0124 column
and triggers, so the deployed code never meets a table with no
search_vector. The transaction also drops the
triggers; the old index goes with the old column. The migration is
non-atomic only because the index build cannot run in a transaction; the
build keeps a valid index, repairs an INVALID one and creates when
absent, and the swap returns at once when the column is already
generated, so a re-run after any failure completes the rest without a
second rewrite. The DDL for the column is derived from the field the
state op declares (schema_editor.column_sql), so the two cannot drift.

Reverse puts back the nullable trigger-kept column of 0124 with the
vectors unfilled (0122's backfill does not re-run); a reverse past 0122
would refill them.
"""
import django.contrib.postgres.search
from django.contrib.postgres.indexes import GinIndex
from django.db import migrations, models, transaction
from django.db.models.sql import Query

from core.migrations._search_index import column_kind, create_index_if_missing, drop_index

TABLE = 'news_releases'
COLUMN = 'search_vector'
INDEX = 'news_releases_search_gin'
LOCK_TIMEOUT = '10s'

FIELD = models.GeneratedField(
    db_persist=True,
    expression=django.contrib.postgres.search.SearchVector('full_text', config='english'),
    output_field=django.contrib.postgres.search.SearchVectorField(),
    serialize=False,
)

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


def _generated_column_definition(apps, schema_editor):
    """The column clause Django's own AddField would emit for FIELD, built
    against the historical model so the expression resolves."""
    model = apps.get_model('core', 'NewsRelease')
    field = FIELD.clone()
    field.set_attributes_from_name(COLUMN)
    # What GeneratedField.contribute_to_class does, without adding the
    # field to the historical model.
    field.model = model
    field._query = Query(model=model, alias_cols=False)
    return schema_editor.column_sql(model, field)


def swap_to_generated(apps, schema_editor):
    """One transaction: triggers and column go together or not at all.
    (RunPython's own atomic flag is ignored inside SeparateDatabaseAndState,
    so the transaction is opened here.)"""
    qn = schema_editor.quote_name
    with transaction.atomic(using=schema_editor.connection.alias):
        with schema_editor.connection.cursor() as cur:
            cur.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
            cur.execute(DROP_TRIGGERS_SQL)
            if column_kind(cur, TABLE, COLUMN) == 's':
                return
            definition, params = _generated_column_definition(apps, schema_editor)
            cur.execute(
                f'ALTER TABLE {qn(TABLE)} DROP COLUMN IF EXISTS {qn(COLUMN)}, '
                f'ADD COLUMN {qn(COLUMN)} {definition}',
                params,
            )


def swap_to_plain(apps, schema_editor):
    """Reverse: the nullable trigger-kept column of 0121-0124, unfilled."""
    qn = schema_editor.quote_name
    with transaction.atomic(using=schema_editor.connection.alias):
        with schema_editor.connection.cursor() as cur:
            cur.execute(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'")
            cur.execute(
                f'ALTER TABLE {qn(TABLE)} DROP COLUMN IF EXISTS {qn(COLUMN)}, '
                f'ADD COLUMN {qn(COLUMN)} tsvector NULL'
            )
            cur.execute(RECREATE_TRIGGERS_SQL)


def build_index(apps, schema_editor):
    with schema_editor.connection.cursor() as cur:
        create_index_if_missing(cur, INDEX, TABLE, COLUMN)


def remove_index(apps, schema_editor):
    with schema_editor.connection.cursor() as cur:
        drop_index(cur, INDEX)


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
        # The old index goes with the old column in the swap below; nothing
        # to do in the database here.
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RemoveIndex(model_name='newsrelease', name=INDEX),
            ],
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RemoveField(model_name='newsrelease', name=COLUMN),
                migrations.AddField(model_name='newsrelease', name=COLUMN, field=FIELD),
            ],
            database_operations=[
                migrations.RunPython(swap_to_generated, swap_to_plain),
            ],
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddIndex(
                    model_name='newsrelease',
                    index=GinIndex(fields=[COLUMN], name=INDEX),
                ),
            ],
            database_operations=[
                migrations.RunPython(build_index, remove_index),
            ],
        ),
    ]
