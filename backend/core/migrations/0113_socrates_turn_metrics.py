"""Per-answer metrics on socrates_turn: wall time, tool rounds, tokens, a
per-tool log and whether the answer said the platform has nothing."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0112_release_bodies_and_fts_indexes'),
    ]

    operations = [
        migrations.AddField(model_name='socratesturn', name='duration_ms',
                            field=models.IntegerField(blank=True, null=True)),
        migrations.AddField(model_name='socratesturn', name='rounds',
                            field=models.PositiveSmallIntegerField(blank=True, null=True)),
        migrations.AddField(model_name='socratesturn', name='input_tokens',
                            field=models.IntegerField(blank=True, null=True)),
        migrations.AddField(model_name='socratesturn', name='output_tokens',
                            field=models.IntegerField(blank=True, null=True)),
        migrations.AddField(model_name='socratesturn', name='tool_log',
                            field=models.JSONField(blank=True, default=list)),
        migrations.AddField(model_name='socratesturn', name='negative',
                            field=models.BooleanField(default=False)),
    ]
