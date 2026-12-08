"""New accounts start with the Saturday watchlist email and the evening
alerts digest on (the owner, 2026-12-08). Defaults only: Django keeps a
field's default in Python, so no table is rewritten. The accounts that
existed that day were switched by a separate, backed-up script."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0173_reader_questions'),
    ]

    operations = [
        migrations.AlterField(
            model_name='user',
            name='email_alerts_enabled',
            field=models.BooleanField(default=True),
        ),
        migrations.AlterField(
            model_name='user',
            name='email_briefing_enabled',
            field=models.BooleanField(default=True),
        ),
    ]
