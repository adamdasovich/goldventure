from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0176_newsrelease_jev_signals'),
    ]

    operations = [
        migrations.AddField(
            model_name='servicemention',
            name='jev_role_p',
            field=models.FloatField(
                blank=True, null=True,
                help_text="Jev's probability that the text says the firm did this work for the company "
                          "(core.service_mentions.jev_role_probability, 2026-12-08); null when not asked"),
        ),
    ]
