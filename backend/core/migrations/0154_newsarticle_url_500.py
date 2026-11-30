# NewsArticle.url and .image_url from 200 to 500 characters (2026-11-30):
# Resource World's article addresses run past 200 and the scraper skipped
# them. Widening a varchar on PostgreSQL rewrites nothing.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0153_companydocument_content_sha256'),
    ]

    operations = [
        migrations.AlterField(
            model_name='newsarticle',
            name='url',
            field=models.URLField(help_text='URL to the full article', max_length=500, unique=True),
        ),
        migrations.AlterField(
            model_name='newsarticle',
            name='image_url',
            field=models.URLField(blank=True, help_text='Featured image URL if available', max_length=500),
        ),
    ]
