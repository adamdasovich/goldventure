from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0174_watchlist_emails_on_by_default'),
    ]

    operations = [
        migrations.CreateModel(
            name='GrowthSnapshot',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('taken_on', models.DateField(unique=True)),
                ('readers', models.PositiveIntegerField()),
                ('seen_7d', models.PositiveIntegerField()),
                ('watching_5', models.PositiveIntegerField()),
                ('returning_watchers', models.PositiveIntegerField()),
                ('saturday_off', models.PositiveIntegerField(default=0)),
                ('alerts_off', models.PositiveIntegerField(default=0)),
                ('data', models.JSONField(default=dict)),
                ('created_at', models.DateTimeField(auto_now=True)),
            ],
            options={
                'db_table': 'growth_snapshots',
                'ordering': ['-taken_on'],
            },
        ),
    ]
