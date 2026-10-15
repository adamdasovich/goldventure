"""Where a company's share count came from and when (tmx / yahoo / admin /
filing), for the weekly refresh from the exchange's own figure."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0113_socrates_turn_metrics'),
    ]

    operations = [
        migrations.AddField(
            model_name='company',
            name='shares_outstanding_source',
            field=models.CharField(blank=True, default='', max_length=20),
        ),
        migrations.AddField(
            model_name='company',
            name='shares_outstanding_as_of',
            field=models.DateField(blank=True, null=True),
        ),
    ]
