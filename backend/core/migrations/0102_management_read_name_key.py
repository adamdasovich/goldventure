import re
import unicodedata

from django.db import migrations


def _name_key(name):
    """core.management_extraction.name_key as of 2026-10-02, copied so this
    migration does not change if that one does."""
    text = unicodedata.normalize('NFKD', name or '')
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return ' '.join(re.sub(r'[\W_]+', ' ', text.lower()).split())


def backfill_read_name_key(apps, schema_editor):
    """Every verified row gets the name it was read under. Without it, reads
    match a row by full_name, and an admin's correction of a name before the
    company's next Claude read made the person look new and the corrected row
    gone."""
    Person = apps.get_model('core', 'CompanyPerson')
    rows = Person.objects.filter(read_name_key='', last_seen_at__isnull=False).only('id', 'full_name')
    batch = []
    for row in rows.iterator(chunk_size=500):
        row.read_name_key = _name_key(row.full_name)[:200]
        batch.append(row)
        if len(batch) >= 500:
            Person.objects.bulk_update(batch, ['read_name_key'])
            batch = []
    if batch:
        Person.objects.bulk_update(batch, ['read_name_key'])


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0101_management_two_read_rule'),
    ]

    operations = [
        migrations.RunPython(backfill_read_name_key, migrations.RunPython.noop),
    ]
