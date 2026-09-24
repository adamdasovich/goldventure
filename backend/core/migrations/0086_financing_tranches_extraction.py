"""Tranche closings and Claude-extracted terms on news flags."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0085_financing_structures'),
    ]

    operations = [
        migrations.AddField(
            model_name='financing',
            name='amount_closed_to_date',
            field=models.DecimalField(
                blank=True, decimal_places=2, max_digits=15, null=True,
                help_text='Sum of tranche closings recorded so far; null if none',
            ),
        ),
        migrations.AlterField(
            model_name='financingamendment',
            name='kind',
            field=models.CharField(
                choices=[
                    ('upsize', 'Upsize'),
                    ('downsize', 'Downsize'),
                    ('reprice', 'Repricing'),
                    ('tranche', 'Tranche closing'),
                    ('close', 'Closing'),
                    ('extend', 'Extension'),
                    ('supersede', 'Superseded'),
                ],
                max_length=12,
            ),
        ),
        migrations.AddField(
            model_name='newsreleaseflag',
            name='extracted_terms',
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='newsreleaseflag',
            name='extracted_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='newsreleaseflag',
            name='extraction_model',
            field=models.CharField(blank=True, default='', max_length=60),
        ),
    ]
