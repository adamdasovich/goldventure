"""
JSON backups for the news-release repair commands.

Every command that changes stored releases writes the rows it is about to
touch here first, so an --apply can be undone by hand. Not a command itself:
Django skips modules in commands/ whose names start with an underscore.

The other half of a repair (2026-11-29): once an --apply that deletes,
re-dates or retitles releases has committed, drop the companies' cached
pages, or the old rows stay on them for up to an hour:

    from core.frontend_cache import revalidate_companies, summary
    print(summary(revalidate_companies(company_ids)))

The release repair commands here do it; a one-off script in
c:/tmp/decisions should too.
"""

import json
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core import serializers
from django.core.serializers.json import DjangoJSONEncoder



def default_backup_dir() -> Path:
    """backend/data_backups under the BASE_DIR in force when called.

    Was a module constant evaluated at import, so a BASE_DIR override
    (the command tests point it at a temp directory) applied only to the
    first test that imported this module; every later one looked in a
    fresh temp directory and found nothing. (test run 2026-10-31)"""
    return Path(settings.BASE_DIR) / 'data_backups'


def rows_as_dicts(objects):
    """Full field dump of model instances, in Django's serializer format."""
    return json.loads(serializers.serialize('json', objects))


def write_backup(command_name, payload, backup_dir=None):
    """Write `payload` to data_backups/<command>-<timestamp>.json; return the path."""
    directory = Path(backup_dir) if backup_dir else default_backup_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{command_name}-{datetime.now():%Y%m%d-%H%M%S-%f}.json"
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, cls=DjangoJSONEncoder, indent=1, ensure_ascii=False)
    return str(path)
