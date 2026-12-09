from django.db import migrations, models


class Migration(migrations.Migration):
    """Project.location_verified, location_checked_at, location_note (SEO plan
    of 2026-12-09, the project location audit). Additive."""

    dependencies = [
        ('core', '0179_documentprocessingjob_queued_at'),
    ]

    operations = [
        migrations.AddField(
            model_name='project',
            name='location_verified',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='project',
            name='location_checked_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='project',
            name='location_note',
            field=models.CharField(blank=True, default='', max_length=300),
        ),
    ]
