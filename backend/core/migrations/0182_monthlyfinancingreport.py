import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):
    """MonthlyFinancingReport: a month's financing report, frozen (SEO plan
    of 2026-12-09; core/financing_month.py). A new table."""

    dependencies = [
        ('core', '0181_company_us_symbol'),
    ]

    operations = [
        migrations.CreateModel(
            name='MonthlyFinancingReport',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('month', models.DateField(unique=True)),
                ('data', models.JSONField(blank=True, default=dict)),
                ('checks', models.JSONField(blank=True, default=dict)),
                ('generated_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('revised_at', models.DateTimeField(blank=True, null=True)),
            ],
            options={
                'db_table': 'monthly_financing_reports',
                'ordering': ['-month'],
            },
        ),
    ]
