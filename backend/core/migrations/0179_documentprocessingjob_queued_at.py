import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    """DocumentProcessingJob.queued_at (2026-12-09). Added without a default
    first, so the rows on file stay NULL (the orchestrator reads created_at
    for them) rather than all reading as queued at the migration's moment;
    the default then applies to new rows only (no change to the table)."""

    dependencies = [
        ('core', '0178_socratesturn_jev_labels'),
    ]

    operations = [
        migrations.AddField(
            model_name='documentprocessingjob',
            name='queued_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name='documentprocessingjob',
            name='queued_at',
            field=models.DateTimeField(blank=True, default=django.utils.timezone.now, null=True),
        ),
    ]
