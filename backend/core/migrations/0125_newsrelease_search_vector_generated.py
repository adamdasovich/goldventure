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

Cost, paid once: ADD COLUMN ... GENERATED ALWAYS AS ... STORED rewrites the
table under an ACCESS EXCLUSIVE lock. Measured 2026-10-31 on an idle
droplet: 2 min 28 s for the whole migration (19k rows, 208 MB of bodies,
the rewrite plus the concurrent index build). Every query on
news_releases queues behind the lock, so run it in a quiet hour.
lock_timeout makes the ALTERs fail fast instead of queueing the site
behind a long transaction; it is reset before the index build, whose own
waits must not be cut short (an interrupted CREATE INDEX CONCURRENTLY
leaves an INVALID index).

Non-atomic because the concurrent index build cannot run in a
transaction, so each step commits on its own; every database step checks
what is already there and a re-run after a failure completes the rest.

Reverse puts back the nullable trigger-kept column of 0124 with the
vectors unfilled (0122's backfill does not re-run); a reverse past 0122
would refill them.
"""
import django.contrib.postgres.search
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.operations import RemoveIndexConcurrently
from django.db import migrations, models

TABLE = 'news_releases'
COLUMN = 'search_vector'
INDEX = 'news_releases_search_gin'
GENERATED_SQL = (
    f'ALTER TABLE "{TABLE}" ADD COLUMN "{COLUMN}" tsvector '
    f"GENERATED ALWAYS AS (to_tsvector('english'::regconfig, COALESCE(\"full_text\", ''))) STORED"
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


def _column_kind(cursor):
    """None when the column is absent, 's' for a stored generated column,
    '' for a plain one."""
    cursor.execute(
        "SELECT attgenerated FROM pg_attribute "
        "WHERE attrelid = to_regclass(%s) AND attname = %s AND NOT attisdropped",
        [TABLE, COLUMN],
    )
    row = cursor.fetchone()
    return None if row is None else row[0]


def add_generated_column(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cur:
        kind = _column_kind(cur)
        if kind == 's':
            return
        if kind is not None:
            cur.execute(f'ALTER TABLE "{TABLE}" DROP COLUMN "{COLUMN}"')
        cur.execute(GENERATED_SQL)


def drop_column(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cur:
        cur.execute(f'ALTER TABLE "{TABLE}" DROP COLUMN IF EXISTS "{COLUMN}"')


def add_plain_column(apps, schema_editor):
    """Reverse of the RemoveField: the nullable column of 0121-0124."""
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cur:
        cur.execute(f'ALTER TABLE "{TABLE}" ADD COLUMN IF NOT EXISTS "{COLUMN}" tsvector NULL')


def create_index_if_missing(apps, schema_editor):
    """CREATE INDEX CONCURRENTLY has no IF NOT EXISTS that also repairs an
    INVALID leftover from an interrupted build, so: drop an invalid one,
    keep a valid one, build when absent."""
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cur:
        cur.execute("SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(%s)", [INDEX])
        row = cur.fetchone()
        if row is not None and row[0]:
            return
        if row is not None:
            cur.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{INDEX}"')
        cur.execute(f'CREATE INDEX CONCURRENTLY "{INDEX}" ON "{TABLE}" USING gin ("{COLUMN}")')


def drop_index(apps, schema_editor):
    if schema_editor.connection.vendor != 'postgresql':
        return
    with schema_editor.connection.cursor() as cur:
        cur.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{INDEX}"')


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
        # Django's SQL here is DROP INDEX CONCURRENTLY IF EXISTS: re-runnable.
        RemoveIndexConcurrently(
            model_name='newsrelease',
            name=INDEX,
        ),
        migrations.RunSQL(DROP_TRIGGERS_SQL, reverse_sql=RECREATE_TRIGGERS_SQL),
        # Session-level in this non-atomic migration: fail fast rather than
        # queue every reader behind the ALTERs.
        migrations.RunSQL("SET lock_timeout = '10s'", reverse_sql="SET lock_timeout = '10s'"),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RemoveField(model_name='newsrelease', name=COLUMN),
            ],
            database_operations=[
                migrations.RunPython(drop_column, add_plain_column),
            ],
        ),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddField(
                    model_name='newsrelease',
                    name=COLUMN,
                    field=models.GeneratedField(
                        db_persist=True,
                        expression=django.contrib.postgres.search.SearchVector('full_text', config='english'),
                        output_field=django.contrib.postgres.search.SearchVectorField(),
                        serialize=False,
                    ),
                ),
            ],
            database_operations=[
                migrations.RunPython(add_generated_column, drop_column),
            ],
        ),
        migrations.RunSQL('RESET lock_timeout', reverse_sql='RESET lock_timeout'),
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AddIndex(
                    model_name='newsrelease',
                    index=GinIndex(fields=[COLUMN], name=INDEX),
                ),
            ],
            database_operations=[
                migrations.RunPython(create_index_if_missing, drop_index),
            ],
        ),
    ]
