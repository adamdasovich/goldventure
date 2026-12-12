from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0184_newsrelease_jev_drill_opening'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='ab_arms',
            field=models.JSONField(blank=True, default=dict),
        ),
    ]
