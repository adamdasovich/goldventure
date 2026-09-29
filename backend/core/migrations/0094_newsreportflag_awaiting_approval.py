"""NewsReportFlag.hunt_status gains 'awaiting_approval'.

A Jev-only report pick that clears every gate now waits for a superuser's
approval instead of going to the GPU (owner decision, 2026-09-29;
core/report_queue.py). Choices only: no schema change in PostgreSQL, and
no existing row changes.
"""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0093_project_aliases'),
    ]

    operations = [
        migrations.AlterField(
            model_name='newsreportflag',
            name='hunt_status',
            field=models.CharField(
                choices=[
                    ('pending', 'Not yet searched'),
                    ('found', 'Candidates found, awaiting review'),
                    ('auto_queued', 'High-confidence candidate queued for processing'),
                    ('awaiting_approval', "Jev's pick awaiting approval"),
                    ('not_found', 'Searched, nothing found yet'),
                    ('exhausted', 'Filing window closed without finding a report'),
                    ('not_expected', 'Release does not imply a filed report'),
                ],
                db_index=True, default='pending', max_length=20),
        ),
    ]
