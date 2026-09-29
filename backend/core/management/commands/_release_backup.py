"""
JSON backups for the news-release repair commands.

Every command that changes stored releases writes the rows it is about to
touch here first, so an --apply can be undone by hand. Not a command itself:
Django skips modules in commands/ whose names start with an underscore.
"""

import json
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core import serializers
from django.core.serializers.json import DjangoJSONEncoder

BACKUP_DIR = Path(settings.BASE_DIR) / 'data_backups'


def rows_as_dicts(objects):
    """Full field dump of model instances, in Django's serializer format."""
    return json.loads(serializers.serialize('json', objects))


def write_backup(command_name, payload, backup_dir=None):
    """Write `payload` to data_backups/<command>-<timestamp>.json; return the path."""
    directory = Path(backup_dir) if backup_dir else BACKUP_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{command_name}-{datetime.now():%Y%m%d-%H%M%S-%f}.json"
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, cls=DjangoJSONEncoder, indent=1, ensure_ascii=False)
    return str(path)
