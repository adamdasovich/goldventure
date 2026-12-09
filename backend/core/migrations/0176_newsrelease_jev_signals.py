from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0175_growth_snapshot'),
    ]

    operations = [
        migrations.AddField(
            model_name='newsrelease',
            name='jev_signals',
            field=models.JSONField(
                blank=True, null=True,
                help_text="Jev's answers to the further per-release questions (core/release_signals.py: "
                          "item kind, technical-report status and kind, financing step, identity events), "
                          "with their version; null for a row answered before 2026-12-08"),
        ),
    ]
