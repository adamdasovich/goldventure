from django.db import migrations, models


class Migration(migrations.Migration):
    """The Adjective Assay's score on each release (core/adjective_assay.py).
    Three nullable columns with no default: instant on Postgres, and the code
    deployed before it never names them."""

    dependencies = [
        ('core', '0165_socratesturn_receipts'),
    ]

    operations = [
        migrations.AddField(
            model_name='newsrelease',
            name='assay_score',
            field=models.FloatField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='newsrelease',
            name='assay_version',
            field=models.PositiveSmallIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='newsrelease',
            name='assay_scored_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
