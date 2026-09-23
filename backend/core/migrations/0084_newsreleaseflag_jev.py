from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0083_financial_document_review_flags'),
    ]

    operations = [
        migrations.AddField(
            model_name='newsreleaseflag',
            name='detection_source',
            field=models.CharField(
                choices=[('keywords', 'Keywords'), ('jev', 'Jev'), ('both', 'Keywords + Jev')],
                default='keywords', max_length=10,
                help_text='What produced the flag: the title keyword list, the Jev decision model, or both',
            ),
        ),
        migrations.AddField(
            model_name='newsreleaseflag',
            name='jev_probability',
            field=models.FloatField(
                blank=True, null=True,
                help_text="Jev's probability (0-1) that the release announces a financing; null when Jev did not run",
            ),
        ),
        migrations.AddField(
            model_name='newsreleaseflag',
            name='jev_financing_type',
            field=models.CharField(blank=True, default='', max_length=30),
        ),
        migrations.AddField(
            model_name='newsreleaseflag',
            name='jev_stage',
            field=models.CharField(
                blank=True, default='', max_length=10,
                help_text="'new' announcement, 'update' on a round announced earlier, or 'none'",
            ),
        ),
        migrations.AddField(
            model_name='newsreleaseflag',
            name='jev_model',
            field=models.CharField(
                blank=True, default='', max_length=60,
                help_text='Versioned model id the API reported, for calibration across releases',
            ),
        ),
    ]
