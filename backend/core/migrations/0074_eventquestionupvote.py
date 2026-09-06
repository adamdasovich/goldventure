from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('core', '0073_scrapingjob_job_type_requeued_at'),
    ]

    operations = [
        migrations.CreateModel(
            name='EventQuestionUpvote',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('question', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='upvote_records', to='core.eventquestion')),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='event_question_upvotes', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'db_table': 'event_question_upvotes',
                'unique_together': {('question', 'user')},
            },
        ),
        migrations.AddIndex(
            model_name='eventquestionupvote',
            index=models.Index(fields=['question', 'user'], name='event_quest_questio_0abbd9_idx'),
        ),
    ]
