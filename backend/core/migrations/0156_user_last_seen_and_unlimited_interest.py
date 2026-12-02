from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0155_forum_membership'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='last_seen_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='user',
            name='socrates_unlimited_interest_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
    ]
