from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0177_servicemention_jev_role_p'),
    ]

    operations = [
        migrations.AddField(
            model_name='socratesturn',
            name='jev_labels',
            field=models.JSONField(blank=True, null=True),
        ),
    ]
