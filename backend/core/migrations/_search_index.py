"""Helpers shared by the news_releases.search_vector migrations (0122, 0125).

Not a migration: the loader skips modules whose names start with an
underscore. Postgres only, like the migrations that import it.

CREATE INDEX CONCURRENTLY has no IF NOT EXISTS that also repairs the
INVALID index an interrupted build leaves behind, so the build is: keep a
valid index, drop an invalid one, create when absent.
"""


def index_validity(cursor, index):
    """None when the index is absent, else its indisvalid."""
    cursor.execute("SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(%s)", [index])
    row = cursor.fetchone()
    return None if row is None else row[0]


def create_index_if_missing(cursor, index, table, column, method='gin'):
    valid = index_validity(cursor, index)
    if valid:
        return
    if valid is not None:
        cursor.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{index}"')
    cursor.execute(f'CREATE INDEX CONCURRENTLY "{index}" ON "{table}" USING {method} ("{column}")')


def drop_index(cursor, index):
    cursor.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{index}"')


def column_kind(cursor, table, column):
    """None when the column is absent, 's' for a stored generated column,
    '' for a plain one."""
    cursor.execute(
        "SELECT attgenerated FROM pg_attribute "
        "WHERE attrelid = to_regclass(%s) AND attname = %s AND NOT attisdropped",
        [table, column],
    )
    row = cursor.fetchone()
    return None if row is None else row[0]
