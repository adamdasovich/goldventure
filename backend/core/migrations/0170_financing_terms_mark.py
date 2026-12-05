# The Unimpressed mark (core/terms_mark.py, 2026-12-05): three nullable
# columns on financings, written by the hourly sweep. Additive.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0169_release_record'),
    ]

    operations = [
        migrations.AddField(
            model_name='financing',
            name='terms_mark',
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='financing',
            name='terms_mark_version',
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='financing',
            name='terms_mark_checked_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
