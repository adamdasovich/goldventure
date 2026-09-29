"""NewsRelease release-type provenance for the Jev classifier (roadmap c01).

Five nullable / blank columns, no data migration: existing rows keep '' and
null, which is how the replay command and any later backfill tell the rows no
model has seen from the ones core/release_type_decisions.py wrote.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0091_dismissednewsurl_release_date'),
    ]

    operations = [
        migrations.AddField(
            model_name='newsrelease',
            name='release_type_source',
            field=models.CharField(
                blank=True, choices=[('jev', 'Jev'), ('keywords', 'Keywords'), ('crawler', 'Crawler')],
                default='',
                help_text="What set release_type: Jev at or above the confidence gate, the keyword "
                          "classifier, or the crawler's own type; '' before 2026-09-29",
                max_length=10),
        ),
        migrations.AddField(
            model_name='newsrelease',
            name='jev_release_type',
            field=models.CharField(
                blank=True, default='',
                help_text="Jev's release_type answer, stored even when the gate kept the keyword type",
                max_length=30),
        ),
        migrations.AddField(
            model_name='newsrelease',
            name='jev_release_type_confidence',
            field=models.FloatField(blank=True, help_text="Confidence (0-1) of Jev's release_type Choice",
                                    null=True),
        ),
        migrations.AddField(
            model_name='newsrelease',
            name='jev_reports_result',
            field=models.FloatField(
                blank=True,
                help_text="Jev's probability (0-1) that the headline reports an outcome rather than a plan or notice",
                null=True),
        ),
        migrations.AddField(
            model_name='newsrelease',
            name='jev_model',
            field=models.CharField(
                blank=True, default='',
                help_text='Versioned model id the API reported, for calibration across releases',
                max_length=60),
        ),
    ]
