"""Project.aliases (b105): alternative names the project matchers accept.

One column with a default of [], no data migration: every existing row starts
with no aliases, so matching is unchanged until `manage.py upsert_project_rows
--apply` writes some.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0092_newsrelease_jev_release_type'),
    ]

    operations = [
        migrations.AddField(
            model_name='project',
            name='aliases',
            field=models.JSONField(
                blank=True, default=list,
                help_text='Alternative names (JSON list of strings) matched like the project name'),
        ),
    ]
