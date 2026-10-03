from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0103_management_read_without_bios'),
    ]

    operations = [
        migrations.AddField(
            model_name='newsrelease',
            name='jev_management_change',
            field=models.FloatField(
                blank=True, null=True,
                help_text="Jev's probability (0-1) that the headline announces someone joining, leaving or "
                          "changing role on the company's own team or board (the Management tab's news "
                          "trigger); null for a row answered before the question existed (2026-10-03)"),
        ),
    ]
