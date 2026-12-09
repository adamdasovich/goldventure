from django.db import migrations, models


class Migration(migrations.Migration):
    """Company.us_symbol, us_market, us_symbol_source, us_symbol_seen_on,
    us_symbol_checked_at (SEO plan of 2026-12-09: the US trading symbol on
    profiles, read from the company's own releases). Additive."""

    dependencies = [
        ('core', '0180_project_location_verified'),
    ]

    operations = [
        migrations.AddField(
            model_name='company',
            name='us_symbol',
            field=models.CharField(blank=True, default='', max_length=10),
        ),
        migrations.AddField(
            model_name='company',
            name='us_market',
            field=models.CharField(blank=True, default='', max_length=20),
        ),
        migrations.AddField(
            model_name='company',
            name='us_symbol_source',
            field=models.CharField(blank=True, default='', max_length=20),
        ),
        migrations.AddField(
            model_name='company',
            name='us_symbol_seen_on',
            field=models.DateField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='company',
            name='us_symbol_checked_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
