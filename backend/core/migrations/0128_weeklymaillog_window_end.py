from django.db import migrations, models


def copy_window_end(apps, schema_editor):
    """Alerts rows written before this migration hold the window's end in
    sent_at (run_alerts overwrote it); keep it where digest_window now reads."""
    WeeklyMailLog = apps.get_model('core', 'WeeklyMailLog')
    WeeklyMailLog.objects.filter(kind='alerts', window_end__isnull=True).update(
        window_end=models.F('sent_at'),
    )


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0127_engagement_alerts_broker_recurring'),
    ]

    operations = [
        migrations.AddField(
            model_name='weeklymaillog',
            name='window_end',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(copy_window_end, migrations.RunPython.noop),
    ]
