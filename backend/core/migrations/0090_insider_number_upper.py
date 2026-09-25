"""Normalise stored SEDI insider numbers to upper case.

The client upper-cases on ingest from 2026-09-24; rows fetched before that
keep TMX's original casing, and the people index, the sitemap and the
person page group on the exact value. One pass brings the old rows in line.
"""

from django.db import migrations
from django.db.models.functions import Upper


def forwards(apps, schema_editor):
    InsiderFiling = apps.get_model('core', 'InsiderFiling')
    (InsiderFiling.objects
     .exclude(insider_number='')
     .exclude(insider_number=Upper('insider_number'))
     .update(insider_number=Upper('insider_number')))


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0089_insider_conviction'),
    ]

    operations = [
        migrations.RunPython(forwards, migrations.RunPython.noop),
    ]
