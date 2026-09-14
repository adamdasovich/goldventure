# Summary provenance on NewsRelease, and the batch ledger that makes the
# summariser resumable (core/news_summaries.py).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0078_linkedin_credential_and_report_post'),
    ]

    operations = [
        migrations.AddField(
            model_name='newsrelease',
            name='summary_model',
            field=models.CharField(blank=True, default='', max_length=60,
                                   help_text='Model that wrote `summary`; empty when hand-written or absent'),
        ),
        migrations.AddField(
            model_name='newsrelease',
            name='summary_generated_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.CreateModel(
            name='NewsSummaryBatch',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('batch_id', models.CharField(max_length=80, unique=True)),
                ('request_count', models.IntegerField(default=0)),
                ('status', models.CharField(default='in_progress', max_length=20)),
                ('written', models.IntegerField(default=0)),
                ('note', models.CharField(blank=True, default='', max_length=200)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('applied_at', models.DateTimeField(blank=True, null=True)),
            ],
            options={'db_table': 'news_summary_batches', 'ordering': ['-created_at']},
        ),
    ]
