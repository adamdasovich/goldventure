"""IndexConstituent.split_marker (the latest split-adjust marker the count
accounts for) becomes split_markers, the list of every one: a restatement
run after one with a later `through` date was never picked up, because
only the latest `through` was compared."""
from django.db import migrations, models


def forwards(apps, schema_editor):
    IndexConstituent = apps.get_model('core', 'IndexConstituent')
    for row in IndexConstituent.objects.exclude(split_marker='').iterator():
        row.split_markers = [row.split_marker]
        row.save(update_fields=['split_markers'])


def backwards(apps, schema_editor):
    IndexConstituent = apps.get_model('core', 'IndexConstituent')
    for row in IndexConstituent.objects.exclude(split_markers=[]).iterator():
        row.split_marker = (row.split_markers or [''])[-1][:60]
        row.save(update_fields=['split_marker'])


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0115_indexevent_correction_kind'),
    ]

    operations = [
        migrations.AddField(
            model_name='indexconstituent',
            name='split_markers',
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.RunPython(forwards, backwards),
        migrations.RemoveField(
            model_name='indexconstituent',
            name='split_marker',
        ),
    ]
