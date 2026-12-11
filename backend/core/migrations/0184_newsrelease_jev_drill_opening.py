from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0183_financing_receipts_in_escrow'),
    ]

    operations = [
        migrations.AddField(
            model_name='newsrelease',
            name='jev_drill_opening',
            field=models.FloatField(
                null=True, blank=True,
                help_text="Jev's probability (0-1) that a drill-typed release reports new results of its own "
                          "drilling, read from the headline and the opening of the stored text "
                          "(core.drill_opening); asked only where jev_reports_result is under the threshold. "
                          "Null when not asked (2026-12-11)",
            ),
        ),
    ]
