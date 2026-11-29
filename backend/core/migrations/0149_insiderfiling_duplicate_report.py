# One trade reported by several insiders is counted once (core/insider_duplicates.py).
# db_default keeps the column's default in the database, so code that does
# not know the field (a worker not yet reloaded) still inserts filings.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0148_release_date_flag'),
    ]

    operations = [
        migrations.AddField(
            model_name='insiderfiling',
            name='duplicate_report',
            field=models.BooleanField(
                default=False, db_default=False,
                help_text='Reports a trade another filing already stands for (core/insider_duplicates.py); '
                          'left out of every sum across insiders.'),
        ),
    ]
