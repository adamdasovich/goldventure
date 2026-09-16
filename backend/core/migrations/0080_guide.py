# Guide: plain-text copy of each educational guide page, populated by
# `manage.py import_guides`, so the AI assistant can search, quote and link
# to the guides (mcp_servers/guide_server.py).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0079_newsrelease_summary_provenance'),
    ]

    operations = [
        migrations.CreateModel(
            name='Guide',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('slug', models.SlugField(max_length=120, unique=True)),
                ('title', models.CharField(max_length=300)),
                ('url', models.URLField(max_length=300, unique=True)),
                ('description', models.TextField(blank=True, default='')),
                ('sections', models.JSONField(blank=True, default=list, help_text='List of {"heading": str, "text": str} in page order')),
                ('body_text', models.TextField(blank=True, default='')),
                ('word_count', models.PositiveIntegerField(default=0)),
                ('content_hash', models.CharField(blank=True, db_index=True, default='', max_length=64)),
                ('chunk_count', models.PositiveIntegerField(default=0)),
                ('is_active', models.BooleanField(default=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('last_imported_at', models.DateTimeField(blank=True, null=True)),
            ],
            options={
                'db_table': 'guides',
                'ordering': ['title'],
                'verbose_name': 'Guide',
                'verbose_name_plural': 'Guides',
            },
        ),
    ]
