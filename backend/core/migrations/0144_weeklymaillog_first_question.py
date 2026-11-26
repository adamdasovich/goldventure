# WeeklyMailLog gains the kind 'first_question': the one-time note about
# Socrates (core/socrates_emails.py). Choices only; the column is unchanged.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0143_socrates_publishing_queue'),
    ]

    operations = [
        migrations.AlterField(
            model_name='weeklymaillog',
            name='kind',
            field=models.CharField(
                choices=[
                    ('briefing', 'Weekly watchlist briefing'),
                    ('industry_report', 'Weekly industry report'),
                    ('alerts', 'Daily watchlist alerts'),
                    ('first_question', 'First-question note'),
                ],
                max_length=20,
            ),
        ),
    ]
