from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0072_company_last_discovered_at'),
    ]

    operations = [
        migrations.AddField(
            model_name='scrapingjob',
            name='job_type',
            field=models.CharField(
                choices=[('preview', 'Preview (scrape only)'), ('scrape_and_save', 'Scrape and Save')],
                default='scrape_and_save',
                help_text='Which Celery task should run this job',
                max_length=20,
            ),
        ),
        migrations.AddField(
            model_name='scrapingjob',
            name='requeued_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
